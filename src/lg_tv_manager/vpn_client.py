"""Bounded client for the host VPN Controller Unix socket."""

import asyncio
import json
import re
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from lg_tv_manager.events import EventLog

PROFILE_ID = re.compile(r"[0-9a-f]{64}\Z")
OPERATION_ID = re.compile(r"[0-9a-f]{32}\Z")
MAX_RESPONSE = 65536


class VpnUnavailable(Exception):
    pass


class VpnProfile(BaseModel):
    id: str
    name: str
    checksum: str | None = None


class VpnProfiles(BaseModel):
    profiles: list[VpnProfile] = Field(default_factory=list)
    synced_at: str | None = None
    code: str | None = None


class VpnResult(BaseModel):
    code: str
    connection_verified: bool | None = None
    file_restored: bool | None = None
    connection_restored: bool | None = None
    rollback: "VpnResult | None" = None


class VpnOperation(BaseModel):
    id: str
    profile_id: str | None = None
    kind: str | None = None
    state: str
    started_at: str | None = None
    result: VpnResult | None = None


class VpnState(BaseModel):
    xray_running: bool | None = None
    proxy_reachable: bool | None = None
    checked_at: str | None = None
    active_state: str | None = None
    active_profile_ids: list[str] = Field(default_factory=list)
    synced_at: str | None = None
    code: str | None = None


class VpnStatus(BaseModel):
    controller_available: bool
    vpn: VpnState | None = None
    operation: VpnOperation | None = None
    last_operation: VpnOperation | None = None
    recovery_required: bool = False
    recovering: bool = False


class VpnSwitchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile_id: str

    @field_validator("profile_id")
    @classmethod
    def valid_id(cls, value: str) -> str:
        if not PROFILE_ID.fullmatch(value):
            raise ValueError("invalid profile ID")
        return value


class VpnSwitchResponse(BaseModel):
    code: str
    operation_id: str | None = None


class VpnRoutingSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    smarttwitch_direct: StrictBool
    kinopub_cdn_direct: StrictBool


class VpnOperationResponse(BaseModel):
    operation: VpnOperation | None = None
    code: str | None = None


class VpnSocketClient:
    def __init__(self, path: Path, connect_timeout: float, request_timeout: float):
        self.path, self.connect_timeout, self.request_timeout = (
            path,
            connect_timeout,
            request_timeout,
        )

    async def call(self, operation: str, **fields: object) -> dict:
        writer = None
        timeout = (
            70
            if operation == "speed-test"
            else 44
            if operation == "diagnose"
            else self.request_timeout
        )
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_unix_connection(str(self.path), limit=MAX_RESPONSE),
                self.connect_timeout,
            )
            payload = json.dumps({"op": operation, **fields}, separators=(",", ":")).encode()
            if len(payload) > 4095:
                raise VpnUnavailable
            writer.write(payload + b"\n")
            await asyncio.wait_for(writer.drain(), self.request_timeout)
            raw = await asyncio.wait_for(reader.readline(), timeout)
            if not raw or len(raw) >= MAX_RESPONSE or not raw.endswith(b"\n"):
                raise VpnUnavailable
            response = json.loads(raw)
            if not isinstance(response, dict):
                raise VpnUnavailable
            return response
        except (
            OSError,
            ValueError,
            TimeoutError,
            AttributeError,
            asyncio.LimitOverrunError,
        ) as exc:
            raise VpnUnavailable from exc
        finally:
            if writer is not None:
                writer.close()
                try:
                    await asyncio.wait_for(writer.wait_closed(), self.request_timeout)
                except (OSError, TimeoutError):
                    pass


class VpnService:
    def __init__(self, client: VpnSocketClient | None, events: EventLog):
        self.client, self.events = client, events
        self._seen_operation: str | None = None
        self._unavailable_logged = False
        self._active_ids: list[str] = []

    async def call(self, operation: str, **fields: object) -> dict:
        if self.client is None:
            raise VpnUnavailable
        try:
            result = await self.client.call(operation, **fields)
            self._unavailable_logged = False
        except VpnUnavailable:
            if not self._unavailable_logged:
                self.events.add("vpn_controller", "error", detail="Контроллер недоступен")
                self._unavailable_logged = True
            raise
        if operation == "status":
            vpn = result.get("vpn")
            ids = vpn.get("active_profile_ids") if isinstance(vpn, dict) else None
            self._active_ids = (
                [item for item in ids if isinstance(item, str) and PROFILE_ID.fullmatch(item)]
                if isinstance(ids, list)
                else []
            )
        if operation in {"status", "operation", "last"}:
            item = (
                result.get("last_operation") if operation == "status" else result.get("operation")
            )
            if isinstance(item, dict) and item.get("state") in {"finished", "interrupted"}:
                identifier = item.get("id")
                if (
                    isinstance(identifier, str)
                    and identifier != self._seen_operation
                    and OPERATION_ID.fullmatch(identifier)
                ):
                    self._seen_operation = identifier
                    code = (item.get("result") or {}).get("code", "unknown")
                    safe_code = (
                        code
                        if code
                        in {
                            "switched",
                            "already_active",
                            "validation_failed",
                            "activation_failed",
                            "connection_failed",
                            "restore_failed",
                            "restored_connection_unavailable",
                            "interrupted",
                            "executor_unavailable",
                            "profile_not_found",
                            "busy",
                            "invalid_input",
                            "internal_error",
                            "source_unavailable",
                            "routing_settings_invalid",
                        }
                        else "unknown"
                    )
                    profile_id = item.get("profile_id")
                    rollback = (item.get("result") or {}).get("rollback")
                    rollback_code = rollback.get("code") if isinstance(rollback, dict) else None
                    if rollback_code not in {
                        "connection_failed_rolled_back",
                        "restore_failed",
                        "restored_connection_unavailable",
                    }:
                        rollback_code = None
                    self.events.add(
                        "vpn_routing" if item.get("kind") == "routing" else "vpn_switch",
                        "success" if safe_code in {"switched", "already_active"} else "error",
                        app_id=profile_id
                        if isinstance(profile_id, str) and PROFILE_ID.fullmatch(profile_id)
                        else None,
                        detail=f"{safe_code}; rollback={rollback_code}"
                        if rollback_code
                        else safe_code,
                    )
        return result

    async def switch(self, profile_id: str) -> dict:
        result = await self.call("switch", profile_id=profile_id)
        code = result.get("code")
        safe = (
            code
            if code in {"accepted", "busy", "recovery_required", "profile_not_found"}
            else "error"
        )
        self.events.add(
            "vpn_switch_request",
            "success" if safe == "accepted" else "error",
            app_id=profile_id,
            detail=f"{safe}; previous={','.join(self._active_ids) or 'unknown'}",
        )
        return result

    async def set_routing(self, settings: VpnRoutingSettings) -> dict:
        result = await self.call("set-routing", **settings.model_dump())
        return result

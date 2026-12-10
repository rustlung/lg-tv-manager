"""Read the small, untrusted status file written by the host cron wrapper."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from pydantic import BaseModel


class DevModeStatus(BaseModel):
    configured: bool
    schedule: str | None = None
    state: Literal["not_configured", "unavailable", "stale", "success", "error"]
    last_attempt_at: datetime | None = None
    last_result: Literal["success", "error"] | None = None
    error_code: Literal["script_failed", "service_failed", "invalid_response"] | None = None
    last_success_at: datetime | None = None
    token_source: Literal["ssh", "cache", "unknown"] | None = None
    remaining_seconds: None = None


def _timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def read_devmode_status(
    enabled: bool, path: Path, schedule: str, stale_hours: int, now: datetime | None = None
) -> DevModeStatus:
    if not enabled:
        return DevModeStatus(configured=False, state="not_configured")
    unavailable = DevModeStatus(configured=True, schedule=schedule, state="unavailable")
    try:
        with path.open("rb") as stream:
            raw = stream.read(4097)
        if len(raw) > 4096:
            return unavailable
        data = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeError, ValueError):
        return unavailable
    if not isinstance(data, dict) or set(data) != {
        "version", "last_attempt_at", "last_result", "error_code", "last_success_at", "token_source"
    } or type(data["version"]) is not int or data["version"] != 1:
        return unavailable
    attempt = _timestamp(data["last_attempt_at"])
    success = _timestamp(data["last_success_at"]) if data["last_success_at"] else None
    result = data["last_result"]
    error = data["error_code"]
    source = data["token_source"]
    if (
        attempt is None
        or not isinstance(result, str) or result not in {"success", "error"}
        or (error is not None and not isinstance(error, str))
        or error not in {None, "script_failed", "service_failed", "invalid_response"}
        or not isinstance(source, str) or source not in {"ssh", "cache", "unknown"}
        or (result == "success" and (error is not None or success is None))
        or (result == "error" and error is None)
        or (data["last_success_at"] is not None and success is None)
        or (success is not None and success > attempt)
    ):
        return unavailable
    now = now or datetime.now(UTC)
    if attempt > now + timedelta(minutes=5):
        return unavailable
    state = "stale" if now - attempt > timedelta(hours=stale_hours) else result
    return DevModeStatus(
        configured=True, schedule=schedule, state=state, last_attempt_at=attempt,
        last_result=result, error_code=error, last_success_at=success, token_source=source,
    )

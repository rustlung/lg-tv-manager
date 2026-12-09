"""Bounded JSON-line Unix socket controller, without direct VPN secret access."""

import argparse
import asyncio
import json
import logging
import os
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path

from lg_tv_manager.active_diagnostics import host_checks
from lg_tv_manager.config import Settings
from lg_tv_manager.speed_test import SIZES, host_download

PROFILE_ID = re.compile(r"[0-9a-f]{64}\Z")
MAX_REQUEST = 4096
logger = logging.getLogger(__name__)


class Executor:
    def __init__(self, path: str = "/usr/local/libexec/lg-tv-vpn-exec"):
        self.path = path

    async def call(self, action: str, identity: str | None = None) -> dict:
        argv = ["sudo", "-n", "-u", "rustlung", self.path, action]
        if identity is not None:
            argv.append(identity)
        try:
            process = await asyncio.create_subprocess_exec(
                *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            output, _ = await asyncio.wait_for(
                process.communicate(), 600 if action in {"switch", "recover", "set-routing"} else 40
            )
            if len(output) > 65536:
                raise ValueError("oversized response")
            if process.returncode != 0:
                logger.warning(
                    "vpn executor action=%s reason=nonzero_exit exit_code=%s",
                    action,
                    process.returncode,
                )
                return {"code": "executor_unavailable"}
            return json.loads(output)
        except (TimeoutError, OSError, ValueError) as exc:
            if "process" in locals() and process.returncode is None:
                process.kill()
                await process.communicate()
            reason = (
                "timeout"
                if isinstance(exc, TimeoutError)
                else "invalid_response"
                if isinstance(exc, ValueError)
                else "spawn_error"
            )
            logger.warning("vpn executor action=%s reason=%s", action, reason)
            return {"code": "executor_unavailable"}


class Controller:
    def __init__(self, executor: Executor, state_dir: Path):
        self.executor, self.state_dir = executor, state_dir
        self.current: dict | None = None
        self.last: dict | None = None
        self.recovery_problem = False
        self._maintenance = False
        self._task: asyncio.Task | None = None
        self._cached: dict | None = None
        self._cached_at = 0.0
        self._profile_cache: dict | None = None
        self._profile_cached_at = 0.0
        self._cache_lock = asyncio.Lock()
        self._clients = asyncio.Semaphore(16)

    def _save(self) -> None:
        self.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        temp = self.state_dir / ".operation.tmp"
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump({"current": self.current, "last": self.last}, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, self.state_dir / "operation.json")

    async def start(self) -> None:
        saved = self.state_dir / "operation.json"
        if saved.exists():
            try:
                data = json.loads(saved.read_text(encoding="utf-8"))
                self.last = data.get("last")
                if data.get("current"):
                    self.last = {
                        **data["current"],
                        "state": "interrupted",
                        "result": {"code": "interrupted"},
                    }
            except (OSError, ValueError, TypeError):
                self.last = None
        result = await self.executor.call("recover")
        self.recovery_problem = result.get("code") not in {
            "no_recovery_needed",
            "connection_failed_rolled_back",
        }
        self.current = None
        self._save()
        logger.info("startup recovery result=%s", result.get("code"))

    async def _status(self) -> dict:
        now = asyncio.get_running_loop().time()
        async with self._cache_lock:
            if self._cached is None or now - self._cached_at >= 30:
                self._cached = await self.executor.call("status")
                self._cached_at = now
            return {
                "controller_available": True,
                "vpn": self._cached,
                "operation": self.current,
                "last_operation": self.last,
                "recovery_required": self.recovery_problem,
                "recovering": self._maintenance,
            }

    async def _operate(self, action: str, identity: str) -> None:
        try:
            result = await self.executor.call(action, identity)
            self.last = {**self.current, "state": "finished", "result": result}
            self._cached = None
            logger.info("vpn operation result=%s", result.get("code"))
        except Exception:
            self.last = {
                **self.current,
                "state": "finished",
                "result": {"code": "executor_unavailable"},
            }
            logger.warning("vpn operation executor unavailable")
        finally:
            self.current = None
            self._save()

    async def dispatch(self, request: object) -> dict:
        if not isinstance(request, dict) or not isinstance(request.get("op"), str):
            return {"code": "invalid_request"}
        op = request["op"]
        allowed = {
            "status": {"op"},
            "profiles": {"op"},
            "active": {"op"},
            "last": {"op"},
            "switch": {"op", "profile_id"},
            "operation": {"op", "operation_id"},
            "routing": {"op"},
            "set-routing": {"op", "smarttwitch_direct", "kinopub_cdn_direct"},
            "diagnose": {"op"},
            "speed-test": {"op", "mode", "source"},
        }
        if op not in allowed or set(request) != allowed[op]:
            return {"code": "invalid_request"}
        if op == "diagnose":
            return {"results": await host_checks(Settings().tv_host)}
        if op == "speed-test":
            if not isinstance(request["mode"], str) or not isinstance(request["source"], str):
                return {"code": "invalid_request"}
            if request["mode"] not in SIZES or request["source"] not in {
                "server_direct",
                "server_vpn",
            }:
                return {"code": "invalid_request"}
            return {"result": await host_download(request["mode"], request["source"])}
        if op in {"status", "active"}:
            data = await self._status()
            return (
                data
                if op == "status"
                else {"vpn": data["vpn"], "recovery_required": self.recovery_problem}
            )
        if op == "profiles":
            async with self._cache_lock:
                now = asyncio.get_running_loop().time()
                if self._profile_cache is None or now - self._profile_cached_at >= 30:
                    self._profile_cache = await self.executor.call("profiles")
                    self._profile_cached_at = now
                return self._profile_cache
        if op == "routing":
            return await self.executor.call("routing")
        if op == "last":
            return {"operation": self.last}
        if op == "operation":
            identity = request["operation_id"]
            if not isinstance(identity, str) or not re.fullmatch(r"[0-9a-f]{32}", identity):
                return {"code": "invalid_request"}
            item = next((x for x in (self.current, self.last) if x and x["id"] == identity), None)
            return {"operation": item} if item else {"code": "operation_not_found"}
        if op == "switch":
            identity = request["profile_id"]
            if not isinstance(identity, str) or not PROFILE_ID.fullmatch(identity):
                return {"code": "invalid_request"}
            action = "switch"
        else:
            if (
                type(request["smarttwitch_direct"]) is not bool
                or type(request["kinopub_cdn_direct"]) is not bool
            ):
                return {"code": "invalid_request"}
            identity = f"{int(request['smarttwitch_direct'])}{int(request['kinopub_cdn_direct'])}"
            action = "set-routing"
        if self.recovery_problem:
            return {"code": "recovery_required"}
        if self.current or self._maintenance:
            return {"code": "busy", "operation_id": self.current["id"] if self.current else None}
        self.current = {
            "id": uuid.uuid4().hex,
            "kind": "routing" if action == "set-routing" else "switch",
            **({"profile_id": identity} if action == "switch" else {}),
            "state": "running",
            "started_at": datetime.now(UTC).isoformat(),
        }
        self._save()
        self._task = asyncio.create_task(self._operate(action, identity))
        return {"code": "accepted", "operation_id": self.current["id"]}

    async def serve_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        async with self._clients:
            try:
                raw = await asyncio.wait_for(reader.readline(), 3)
                if len(raw) >= MAX_REQUEST or not raw.endswith(b"\n"):
                    response = {"code": "invalid_request"}
                else:
                    request = json.loads(raw)
                    timeout = (
                        620
                        if isinstance(request, dict) and request.get("op") == "recover"
                        else 70
                        if isinstance(request, dict) and request.get("op") == "speed-test"
                        else 45
                    )
                    response = await asyncio.wait_for(self.dispatch(request), timeout)
            except (TimeoutError, ValueError):
                response = {"code": "invalid_request"}
            except Exception:
                logger.warning("controller request failed")
                response = {"code": "internal_error"}
            writer.write((json.dumps(response, ensure_ascii=False) + "\n").encode())
            await writer.drain()
            writer.close()
            await writer.wait_closed()


async def serve(socket_path: Path, state_dir: Path) -> None:
    controller = Controller(Executor(), state_dir)
    await controller.start()
    if socket_path.exists():
        socket_path.unlink()
    server = await asyncio.start_unix_server(
        controller.serve_client, path=str(socket_path), limit=MAX_REQUEST, backlog=16
    )
    os.chmod(socket_path, 0o660)
    async with server:
        await server.serve_forever()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--socket", type=Path, default=Path("/run/lg-tv-vpn/controller.sock"))
    parser.add_argument("--state", type=Path, default=Path("/var/lib/lg-tv-vpn-controller"))
    args = parser.parse_args()
    asyncio.run(serve(args.socket, args.state))


if __name__ == "__main__":
    main()

import asyncio
import os
import socket
import stat
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from lg_tv_manager import vpn_controller
from lg_tv_manager.config import Settings
from lg_tv_manager.events import EventLog
from lg_tv_manager.main import create_app
from lg_tv_manager.vpn_client import VpnService, VpnUnavailable

UNIT = Path(__file__).resolve().parents[1] / "deploy/vpn-controller/lg-tv-vpn-controller.service"


def test_systemd_preserves_bind_mount_source_across_stop_start():
    service = UNIT.read_text(encoding="utf-8")
    assert "RuntimeDirectory=lg-tv-vpn\n" in service
    assert "RuntimeDirectoryMode=0750\n" in service
    assert "RuntimeDirectoryPreserve=yes\n" in service
    assert "RuntimeDirectoryPreserve=restart" not in service
    assert "StateDirectory=lg-tv-vpn-controller\n" in service
    assert "User=lg-tv-controller\n" in service
    assert "Group=lg-tv-socket\n" in service


def test_same_application_retries_controller_after_unavailable():
    class Client:
        running = True

        async def call(self, operation, **fields):
            if not self.running:
                raise VpnUnavailable
            return {"controller_available": True, "vpn": {"xray_running": True}}

    controller = Client()
    app = create_app(Settings(_env_file=None), vpn_service=VpnService(controller, EventLog(20)))
    with TestClient(app, base_url="http://127.0.0.1:18096") as client:
        assert client.get("/api/v1/vpn/status").json()["controller_available"] is True
        controller.running = False
        assert client.get("/api/v1/vpn/status").json()["controller_available"] is False
        controller.running = True
        assert client.get("/api/v1/vpn/status").json()["controller_available"] is True


@pytest.mark.skipif(os.name != "posix", reason="Unix socket requires POSIX")
def test_same_web_app_recovers_after_controller_stop_start_and_stale_socket(tmp_path, monkeypatch):
    class Executor:
        recoveries = 0

        async def call(self, action, identity=None):
            if action == "recover":
                Executor.recoveries += 1
                return {"code": "no_recovery_needed"}
            if action == "status":
                return {
                    "xray_running": True,
                    "proxy_reachable": True,
                    "active_state": "known",
                    "active_profile_ids": ["a" * 64],
                }
            raise AssertionError(action)

    monkeypatch.setattr(vpn_controller, "Executor", Executor)

    async def scenario():
        runtime = tmp_path / "lg-tv-vpn"
        runtime.mkdir()
        inode = runtime.stat().st_ino
        socket_path = runtime / "controller.sock"
        app = create_app(
            Settings(
                _env_file=None,
                vpn_enabled=True,
                vpn_socket_path=socket_path,
                vpn_connect_timeout_seconds=0.1,
                vpn_request_timeout_seconds=1,
            )
        )

        async def start():
            task = asyncio.create_task(vpn_controller.serve(socket_path, tmp_path / "state"))
            for _ in range(100):
                if socket_path.exists():
                    return task
                await asyncio.sleep(0.01)
            raise AssertionError("controller socket not created")

        task = await start()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:18096"
        ) as client:

            async def available():
                response = await client.get("/api/v1/vpn/status")
                return response.json()["controller_available"]

            assert await available() is True
            assert stat.S_IMODE(socket_path.stat().st_mode) == 0o660
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert runtime.stat().st_ino == inode
            assert await available() is False

            # A killed controller can leave a socket pathname behind.
            if socket_path.exists():
                socket_path.unlink()
            stale = socket.socket(socket.AF_UNIX)
            stale.bind(str(socket_path))
            stale.close()
            assert socket_path.exists()

            task = asyncio.create_task(vpn_controller.serve(socket_path, tmp_path / "state"))
            try:
                assert runtime.stat().st_ino == inode
                for _ in range(100):
                    if await available():
                        break
                    await asyncio.sleep(0.01)
                else:
                    raise AssertionError("web app did not reconnect")
                assert stat.S_IMODE(socket_path.stat().st_mode) == 0o660
                assert Executor.recoveries == 2
            finally:
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task

    asyncio.run(scenario())

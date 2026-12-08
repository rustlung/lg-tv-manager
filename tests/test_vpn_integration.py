import asyncio
import json
import os
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from lg_tv_manager.config import Settings
from lg_tv_manager.events import EventLog
from lg_tv_manager.main import create_app
from lg_tv_manager.vpn_client import VpnService, VpnSocketClient, VpnUnavailable
from lg_tv_manager.vpn_controller import Controller

PROFILE = "a" * 64
OPERATION = "b" * 32


class FakeController:
    def __init__(self):
        self.busy = False
        self.unavailable = False
        self.operation = None

    async def call(self, operation, **fields):
        if self.unavailable:
            raise VpnUnavailable
        if operation == "profiles":
            return {
                "profiles": [
                    {
                        "id": PROFILE,
                        "name": "Тестовый профиль",
                        "checksum": PROFILE,
                        "config": "synthetic-secret",
                    }
                ],
                "synced_at": "2026-01-01T00:00:00+00:00",
            }
        if operation == "routing":
            return {"smarttwitch_direct": True, "kinopub_cdn_direct": False}
        if operation == "set-routing":
            if self.busy:
                return {"code": "busy"}
            self.busy = True
            self.operation = {"id": OPERATION, "kind": "routing", "state": "running"}
            return {"code": "accepted", "operation_id": OPERATION}
        if operation == "switch":
            if self.busy:
                return {"code": "busy", "operation_id": OPERATION}
            self.busy = True
            self.operation = {
                "id": OPERATION,
                "profile_id": PROFILE,
                "state": "running",
                "started_at": "2026-01-01T00:00:00+00:00",
            }
            return {"code": "accepted", "operation_id": OPERATION, "config": "synthetic-secret"}
        if operation == "operation":
            return (
                {"operation": self.operation}
                if fields["operation_id"] == OPERATION
                else {"code": "operation_not_found"}
            )
        if operation == "last":
            return {"operation": self.operation if not self.busy else None}
        return {
            "controller_available": True,
            "vpn": {
                "xray_running": True,
                "proxy_reachable": False,
                "active_state": "external",
                "active_profile_ids": [],
                "checked_at": "2026-01-01T00:00:00+00:00",
            },
            "operation": self.operation if self.busy else None,
            "last_operation": self.operation if not self.busy else None,
            "recovery_required": False,
            "recovering": False,
        }


def test_routing_api_strict_security_and_unavailable():
    fake = FakeController()
    settings = Settings(_env_file=None)
    app = create_app(settings, vpn_service=VpnService(fake, EventLog(20)))
    with TestClient(app, base_url="http://127.0.0.1:18096") as client:
        path = "/api/v1/vpn/routing"
        assert client.get(path).json() == {"smarttwitch_direct": True, "kinopub_cdn_direct": False}
        headers = {"Origin": "http://127.0.0.1:18096", "X-LG-TV-Action": "1"}
        assert (
            client.post(
                path, json={"smarttwitch_direct": False, "kinopub_cdn_direct": True}
            ).status_code
            == 403
        )
        for body in (
            {"smarttwitch_direct": 1, "kinopub_cdn_direct": False},
            {"smarttwitch_direct": True, "kinopub_cdn_direct": "false"},
            {"smarttwitch_direct": True, "kinopub_cdn_direct": False, "domain": "evil"},
        ):
            assert client.post(path, json=body, headers=headers).status_code == 422
        body = {"smarttwitch_direct": False, "kinopub_cdn_direct": True}
        assert client.post(path, json=body, headers=headers).status_code == 202
        assert client.post(path, json=body, headers=headers).status_code == 409
        fake.unavailable = True
        assert client.get(path).status_code == 503
        assert client.get("/healthz").status_code == 200


def test_vpn_api_switch_busy_rollback_reconnect_and_security():
    fake = FakeController()
    settings = Settings(
        _env_file=None,
        app_env="production",
        allowed_client_cidrs=["192.168.0.0/24"],
        allowed_hosts=["192.168.0.129:18096"],
        allowed_origins=["http://192.168.0.129:18096"],
    )
    app = create_app(settings, vpn_service=VpnService(fake, EventLog(20)))
    app.state.vpn_service.events = app.state.events
    with TestClient(
        app, base_url="http://192.168.0.129:18096", client=("192.168.0.55", 1234)
    ) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/api/v1/vpn/status").json()["vpn"]["active_state"] == "external"
        assert (
            client.get("/api/v1/vpn/profiles").json()["profiles"][0]["name"] == "Тестовый профиль"
        )
        assert "synthetic-secret" not in client.get("/api/v1/vpn/profiles").text
        headers = {"Origin": "http://192.168.0.129:18096", "X-LG-TV-Action": "1"}
        path = "/api/v1/vpn/switch"
        assert client.post(path, json={"profile_id": PROFILE}).status_code == 403
        assert (
            client.post(
                path, json={"profile_id": PROFILE}, headers={"X-LG-TV-Action": "1"}
            ).status_code
            == 403
        )
        assert (
            client.post(
                path, json={"profile_id": PROFILE}, headers={**headers, "Origin": "http://evil"}
            ).status_code
            == 403
        )
        assert client.get("/api/v1/vpn/status", headers={"Host": "evil.local"}).status_code == 403
        assert (
            client.post(
                path, json={"profile_id": PROFILE, "config": "secret"}, headers=headers
            ).status_code
            == 422
        )
        assert (
            client.post(path, json={"profile_id": "../secret"}, headers=headers).status_code == 422
        )
        assert (
            client.post(path, json={"profile_id": PROFILE + "\n"}, headers=headers).status_code
            == 422
        )
        accepted = client.post(path, json={"profile_id": PROFILE}, headers=headers)
        assert accepted.status_code == 202
        assert "synthetic-secret" not in accepted.text
        assert client.post(path, json={"profile_id": PROFILE}, headers=headers).status_code == 409
        assert (
            client.get(f"/api/v1/vpn/operations/{OPERATION}").json()["operation"]["state"]
            == "running"
        )
        assert client.get("/api/v1/vpn/operations/bad").status_code == 422
        fake.busy = False
        fake.operation = {
            **fake.operation,
            "state": "finished",
            "result": {
                "code": "connection_failed",
                "rollback": {
                    "code": "connection_failed_rolled_back",
                    "file_restored": True,
                    "connection_restored": True,
                },
            },
        }
        assert client.get("/api/v1/vpn/operations/last").json()["operation"]["result"]["rollback"][
            "connection_restored"
        ]
        assert client.get("/api/v1/vpn/status").json()["last_operation"]["state"] == "finished"
        events = client.get("/api/v1/tv/events").text
        assert "connection_failed_rolled_back" in events
        assert "secret" not in events
        fake.unavailable = True
        assert client.get("/api/v1/vpn/status").json() == {
            "controller_available": False,
            "vpn": None,
            "operation": None,
            "last_operation": None,
            "recovery_required": False,
            "recovering": False,
        }
        assert client.get("/api/v1/vpn/profiles").status_code == 503
        assert client.post(path, json={"profile_id": PROFILE}, headers=headers).status_code == 503
        assert client.get("/healthz").status_code == 200
    with TestClient(
        app, base_url="http://192.168.0.129:18096", client=("10.0.0.5", 1234)
    ) as client:
        assert client.get("/api/v1/vpn/status").status_code == 403


def test_socket_client_bounded_response_and_timeout(monkeypatch):
    class Writer:
        def write(self, data):
            self.data = data

        async def drain(self):
            pass

        def close(self):
            pass

        async def wait_closed(self):
            pass

    async def connect(*args, **kwargs):
        reader = asyncio.StreamReader(limit=65536)
        reader.feed_data(json.dumps({"profiles": []}).encode() + b"\n")
        reader.feed_eof()
        return reader, Writer()

    monkeypatch.setattr(asyncio, "open_unix_connection", connect, raising=False)
    client = VpnSocketClient(Path("/unused.sock"), 0.1, 0.1)
    assert asyncio.run(client.call("profiles")) == {"profiles": []}

    async def huge(*args, **kwargs):
        reader = asyncio.StreamReader(limit=65536)
        reader.feed_data(b"x" * 65536 + b"\n")
        reader.feed_eof()
        return reader, Writer()

    monkeypatch.setattr(asyncio, "open_unix_connection", huge)
    with pytest.raises(VpnUnavailable):
        asyncio.run(client.call("profiles"))

    async def stalled(*args, **kwargs):
        return asyncio.StreamReader(), Writer()

    monkeypatch.setattr(asyncio, "open_unix_connection", stalled)
    with pytest.raises(VpnUnavailable):
        asyncio.run(client.call("profiles"))
    monkeypatch.setattr(asyncio, "open_unix_connection", connect)
    assert asyncio.run(client.call("profiles")) == {"profiles": []}


def test_vpn_interface_and_disabled_mode():
    app = create_app(Settings(_env_file=None, vpn_enabled=False))
    with TestClient(app, base_url="http://127.0.0.1:18096") as client:
        page = client.get("/").text
        assert 'id="panel-vpn"' in page
        assert 'id="vpn-dialog"' in page
        assert 'id="vpn-search"' in page
        assert 'id="vpn-operation"' in page
        assert "соединение кратковременно прервётся" in page
        assert client.get("/api/v1/vpn/status").json()["controller_available"] is False
        assert client.get("/healthz").status_code == 200


@pytest.mark.skipif(os.name != "posix", reason="Unix socket requires POSIX")
def test_real_unix_socket_client_reconnect(tmp_path):
    async def scenario():
        socket_path = tmp_path / "controller.sock"

        async def handler(reader, writer):
            request = json.loads(await reader.readline())
            writer.write(json.dumps({"profiles": [], "requested": request["op"]}).encode() + b"\n")
            await writer.drain()
            writer.close()
            await writer.wait_closed()

        client = VpnSocketClient(socket_path, 1, 1)
        with pytest.raises(VpnUnavailable):
            await client.call("profiles")
        server = await asyncio.start_unix_server(handler, path=str(socket_path))
        try:
            assert (await client.call("profiles"))["requested"] == "profiles"
            assert (await client.call("profiles"))["requested"] == "profiles"
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())


@pytest.mark.skipif(os.name != "posix", reason="Unix socket requires POSIX")
def test_api_socket_controller_chain(tmp_path):
    class Executor:
        async def call(self, action, identity=None):
            if action == "recover":
                return {"code": "no_recovery_needed"}
            if action == "profiles":
                return {
                    "profiles": [{"id": PROFILE, "name": "Тест", "checksum": PROFILE}],
                    "synced_at": None,
                }
            if action == "status":
                return {
                    "xray_running": True,
                    "proxy_reachable": True,
                    "active_state": "known",
                    "active_profile_ids": [PROFILE],
                }
            return {"code": "switched", "connection_verified": True}

    async def scenario():
        controller = Controller(Executor(), tmp_path / "state")
        await controller.start()
        socket_path = tmp_path / "controller.sock"
        server = await asyncio.start_unix_server(controller.serve_client, path=str(socket_path))
        settings = Settings(_env_file=None, vpn_enabled=True, vpn_socket_path=socket_path)
        app = create_app(settings)
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:18096"
            ) as client:
                assert (await client.get("/api/v1/vpn/status")).json()["vpn"][
                    "active_state"
                ] == "known"
                assert (await client.get("/api/v1/vpn/profiles")).json()["profiles"][0][
                    "name"
                ] == "Тест"
                reply = await client.post(
                    "/api/v1/vpn/switch",
                    json={"profile_id": PROFILE},
                    headers={"Origin": "http://127.0.0.1:18096", "X-LG-TV-Action": "1"},
                )
                assert reply.status_code == 202
                identity = reply.json()["operation_id"]
                await controller._task
                result = await client.get(f"/api/v1/vpn/operations/{identity}")
                assert result.json()["operation"]["result"]["code"] == "switched"
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())

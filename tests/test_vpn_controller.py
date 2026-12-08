import asyncio
import json
import os

import pytest

from lg_tv_manager import vpn_controller
from lg_tv_manager.vpn_controller import Controller, Executor
from lg_tv_manager.vpn_executor import execute, profiles, status
from lg_tv_manager.vpn_store import import_upload


class FakeExecutor:
    def __init__(self):
        self.calls = []
        self.gate = asyncio.Event()
        self.recovery = {"code": "no_recovery_needed"}

    async def call(self, action, identity=None):
        self.calls.append((action, identity))
        if action == "recover":
            return self.recovery
        if action == "status":
            return {
                "xray_running": False,
                "proxy_reachable": False,
                "active_state": "external",
                "checked_at": "2026-01-01T00:00:00Z",
            }
        if action == "profiles":
            return {"profiles": [{"id": "a" * 64, "name": "Тест"}], "synced_at": None}
        await self.gate.wait()
        return {"code": "switched"}


def test_executor_sudo_argv_and_safe_diagnostics(monkeypatch):
    calls = []

    class Process:
        returncode = 0

        async def communicate(self):
            return b'{"code":"no_recovery_needed"}', b"SENSITIVE sudo stderr"

    async def spawn(*argv, **kwargs):
        calls.append((argv, kwargs))
        return Process()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    executor = Executor()
    assert asyncio.run(executor.call("recover")) == {"code": "no_recovery_needed"}
    assert calls[0][0] == (
        "sudo",
        "-n",
        "-u",
        "rustlung",
        "/usr/local/libexec/lg-tv-vpn-exec",
        "recover",
    )
    assert calls[0][1]["stderr"] == asyncio.subprocess.PIPE
    assert asyncio.run(executor.call("switch", "a" * 64)) == {"code": "no_recovery_needed"}
    assert calls[1][0][-2:] == ("switch", "a" * 64)

    class FailedProcess(Process):
        returncode = 1

    async def failed_spawn(*argv, **kwargs):
        return FailedProcess()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", failed_spawn)
    warnings = []
    monkeypatch.setattr(vpn_controller.logger, "warning", lambda *args: warnings.append(args))
    assert asyncio.run(executor.call("status")) == {"code": "executor_unavailable"}
    assert warnings == [("vpn executor action=%s reason=nonzero_exit exit_code=%s", "status", 1)]
    assert "SENSITIVE" not in repr(warnings)


def test_switch_busy_reconnect_and_cache(tmp_path):
    async def scenario():
        fake = FakeExecutor()
        controller = Controller(fake, tmp_path)
        await controller.start()
        assert (await controller.dispatch({"op": "switch", "profile_id": "../bad"}))[
            "code"
        ] == "invalid_request"
        accepted = await controller.dispatch({"op": "switch", "profile_id": "a" * 64})
        assert accepted["code"] == "accepted"
        assert (await controller.dispatch({"op": "switch", "profile_id": "a" * 64}))[
            "code"
        ] == "busy"
        assert (
            await controller.dispatch({"op": "operation", "operation_id": accepted["operation_id"]})
        )["operation"]["state"] == "running"
        await controller.dispatch({"op": "status"})
        await controller.dispatch({"op": "status"})
        assert fake.calls.count(("status", None)) == 1
        fake.gate.set()
        await controller._task
        assert (await controller.dispatch({"op": "last"}))["operation"]["result"] == {
            "code": "switched"
        }
        restored = Controller(fake, tmp_path)
        await restored.start()
        assert (
            await restored.dispatch({"op": "operation", "operation_id": accepted["operation_id"]})
        )["operation"]["state"] == "finished"
        assert (await restored.dispatch({"op": "profiles"}))["profiles"][0]["name"] == "Тест"

    asyncio.run(scenario())


def test_failed_recovery_prevents_switch(tmp_path):
    async def scenario():
        fake = FakeExecutor()
        fake.recovery = {"code": "restore_failed"}
        controller = Controller(fake, tmp_path)
        await controller.start()
        assert (await controller.dispatch({"op": "switch", "profile_id": "a" * 64}))[
            "code"
        ] == "recovery_required"
        assert (await controller.dispatch({"op": "status"}))["recovery_required"] is True
        assert (await controller.dispatch({"op": "recover"}))["code"] == "invalid_request"
        fake.recovery = {"code": "connection_failed_rolled_back"}
        await controller.start()
        assert (await controller.dispatch({"op": "status"}))["recovery_required"] is False

    asyncio.run(scenario())


def test_routing_operation_is_serialized_and_survives_restart(tmp_path):
    async def scenario():
        fake = FakeExecutor()
        controller = Controller(fake, tmp_path)
        await controller.start()
        assert (
            await controller.dispatch(
                {"op": "set-routing", "smarttwitch_direct": 1, "kinopub_cdn_direct": False}
            )
        )["code"] == "invalid_request"
        assert (
            await controller.dispatch(
                {
                    "op": "set-routing",
                    "smarttwitch_direct": True,
                    "kinopub_cdn_direct": False,
                    "domain": "evil",
                }
            )
        )["code"] == "invalid_request"
        accepted = await controller.dispatch(
            {"op": "set-routing", "smarttwitch_direct": True, "kinopub_cdn_direct": False}
        )
        assert accepted["code"] == "accepted"
        assert (await controller.dispatch({"op": "switch", "profile_id": "a" * 64}))[
            "code"
        ] == "busy"
        assert (
            await controller.dispatch(
                {"op": "set-routing", "smarttwitch_direct": False, "kinopub_cdn_direct": False}
            )
        )["code"] == "busy"
        fake.gate.set()
        await controller._task
        assert ("set-routing", "10") in fake.calls
        assert (await controller.dispatch({"op": "last"}))["operation"]["kind"] == "routing"
        restored = Controller(fake, tmp_path)
        await restored.start()
        assert (await restored.dispatch({"op": "last"}))["operation"]["kind"] == "routing"

    asyncio.run(scenario())


def test_interrupted_routing_operation_recovers_on_start(tmp_path):
    async def scenario():
        fake = FakeExecutor()
        controller = Controller(fake, tmp_path)
        await controller.start()
        accepted = await controller.dispatch(
            {"op": "set-routing", "smarttwitch_direct": True, "kinopub_cdn_direct": True}
        )
        restarted = Controller(fake, tmp_path)
        await restarted.start()
        last = (await restarted.dispatch({"op": "last"}))["operation"]
        assert last["id"] == accepted["operation_id"]
        assert last["kind"] == "routing" and last["state"] == "interrupted"
        assert fake.calls.count(("recover", None)) == 2
        fake.gate.set()
        await controller._task

    asyncio.run(scenario())


def test_protocol_rejects_extra_fields_and_executor_inputs(tmp_path):
    async def scenario():
        controller = Controller(FakeExecutor(), tmp_path)
        await controller.start()
        assert (await controller.dispatch({"op": "status", "command": "id"}))[
            "code"
        ] == "invalid_request"
        assert (await controller.dispatch({"op": "upload", "config": "secret"}))[
            "code"
        ] == "invalid_request"
        assert (await controller.dispatch({"op": "operation", "operation_id": "bad"}))[
            "code"
        ] == "invalid_request"
        assert "secret" not in json.dumps(await controller.dispatch({"op": "status"}))

    asyncio.run(scenario())
    assert execute("switch", "../bad", tmp_path) == {"code": "invalid_input"}
    assert profiles(tmp_path) == {"profiles": [], "synced_at": None}


def test_executor_status_reports_unavailable_xray_without_secrets(tmp_path, monkeypatch):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "config.json").write_text('{"token":"private-secret"}')

    def failed_docker(*args, **kwargs):
        raise OSError("Docker unavailable")

    monkeypatch.setattr("lg_tv_manager.vpn_executor.subprocess.run", failed_docker)
    result = status(tmp_path, run=lambda *args: False)
    assert result["xray_running"] is None
    assert result["proxy_reachable"] is False
    assert result["active_state"] == "external"
    assert "private-secret" not in json.dumps(result)


def test_executor_matches_actual_active_config(tmp_path, monkeypatch):
    import subprocess

    (tmp_path / "config").mkdir()
    (tmp_path / "profile-incoming").mkdir(mode=0o700)
    identity = "a" * 32
    (tmp_path / "profile-incoming" / f"{identity}.json").write_text(
        json.dumps(
            {
                "format": 1,
                "profiles": [
                    {
                        "source_key": "flutter.config_x",
                        "name": "Тест",
                        "config": {
                            "inbounds": [{"protocol": "socks"}, {"protocol": "http"}],
                            "outbounds": [{"secret": "hidden-value"}],
                        },
                    }
                ],
            }
        )
    )
    manifest = import_upload(tmp_path, identity)
    profile = manifest["profiles"][0]
    (tmp_path / "config" / "config.json").write_text(
        (
            tmp_path
            / "profile-store"
            / "generations"
            / identity
            / "configs"
            / f"{profile['id']}.json"
        ).read_text()
    )
    monkeypatch.setattr(
        "lg_tv_manager.vpn_executor.subprocess.run",
        lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout="xray\n"),
    )
    result = status(tmp_path, run=lambda *a: True)
    assert result["active_state"] == "known"
    assert result["active_profile_ids"] == [profile["id"]]
    assert result["xray_running"] and result["proxy_reachable"]
    assert "hidden-value" not in json.dumps(result)


@pytest.mark.skipif(os.name != "posix", reason="Unix socket permissions require POSIX")
def test_unix_socket_permissions_and_protocol(tmp_path):
    async def scenario():
        from lg_tv_manager.vpn_controller import Controller

        controller = Controller(FakeExecutor(), tmp_path / "state")
        await controller.start()
        socket_path = tmp_path / "controller.sock"
        server = await asyncio.start_unix_server(
            controller.serve_client, path=str(socket_path), limit=4096
        )
        os.chmod(socket_path, 0o660)
        assert socket_path.stat().st_mode & 0o777 == 0o660
        async with server:
            reader, writer = await asyncio.open_unix_connection(str(socket_path))
            writer.write(b'{"op":"status"}\n')
            await writer.drain()
            response = json.loads(await reader.readline())
            assert response["controller_available"] is True
            writer.close()
            await writer.wait_closed()
        socket_path.unlink()

    asyncio.run(scenario())

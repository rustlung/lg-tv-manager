import asyncio

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from lg_tv_manager.config import Settings
from lg_tv_manager.infrastructure.command import (
    CommandFailed,
    CommandResult,
    CommandTimeout,
    ConnectionFailure,
    ExecutableMissing,
)
from lg_tv_manager.infrastructure.webos import WebOsCli, parse_app_list
from lg_tv_manager.main import create_app
from lg_tv_manager.services.apps import AppOperationError, AppService, AppState

TWITCH = "com.tbsniller.smarttwitchwebostv.m1"
KINO = "kinopub.webos"
REGISTRY = {TWITCH: "SmartTwitch Legacy", KINO: "КиноПаб"}


class FakeCli:
    def __init__(self):
        self.installed = {TWITCH, KINO}
        self.running = set()
        self.calls = []
        self.fail_close = set()
        self.no_confirm = False
        self.error = None
        self.started = None
        self.release = None

    async def installed_apps(self):
        if self.error:
            raise self.error
        return set(self.installed)

    async def running_apps(self):
        if self.error:
            raise self.error
        return set(self.running)

    async def launch_app(self, app_id):
        self.calls.append(("launch", app_id))
        if self.started:
            self.started.set()
            await self.release.wait()
        if not self.no_confirm:
            self.running.add(app_id)

    async def close_app(self, app_id):
        self.calls.append(("close", app_id))
        if app_id in self.fail_close:
            raise CommandFailed("failure")
        if not self.no_confirm:
            self.running.discard(app_id)


def test_list_parser_and_registry():
    assert parse_app_list("[Info] Set target device : lgtv\n" + TWITCH + "\n" + KINO) == {
        TWITCH,
        KINO,
    }
    assert parse_app_list("[Info] Set target device : lgtv\n") == set()
    with pytest.raises(CommandFailed):
        parse_app_list("unexpected output with spaces")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, managed_apps={"youtube.leanback.v4": "YouTube"})


def test_cli_command_formation():
    calls = []

    async def runner(argv, timeout):
        calls.append((argv, timeout))
        return CommandResult("", "", 0)

    async def scenario():
        cli = WebOsCli("lgtv", 8, runner)
        await cli.launch_app(KINO)
        await cli.close_app(KINO)

    asyncio.run(scenario())
    assert calls == [
        (["ares-launch", "--device", "lgtv", KINO], 8),
        (["ares-launch", "--device", "lgtv", "--close", KINO], 8),
    ]


def test_app_states_and_unavailable():
    async def scenario():
        cli = FakeCli()
        cli.running.add(KINO)
        views = (await AppService(cli, REGISTRY).list_apps()).apps
        assert [view.state for view in views] == [AppState.STOPPED, AppState.RUNNING]
        cli.installed.remove(TWITCH)
        assert (await AppService(cli, REGISTRY).list_apps()).apps[0].state == AppState.NOT_INSTALLED
        cli.error = ConnectionFailure("offline")
        assert all(
            view.state == AppState.OFFLINE
            for view in (await AppService(cli, REGISTRY).list_apps()).apps
        )
        cli.error = CommandFailed("unknown")
        assert all(
            view.state == AppState.UNKNOWN
            for view in (await AppService(cli, REGISTRY).list_apps()).apps
        )

    asyncio.run(scenario())


def test_launch_close_restart_switch_and_close_all():
    async def scenario():
        cli = FakeCli()
        service = AppService(cli, REGISTRY)
        await service.operate("launch", KINO)
        assert KINO in cli.running
        await service.operate("close", KINO)
        assert KINO not in cli.running
        await service.operate("close", KINO)
        assert cli.calls.count(("close", KINO)) == 1
        await service.operate("restart", KINO)
        assert cli.calls[-1] == ("launch", KINO)
        await service.operate("switch", TWITCH)
        assert cli.calls[-2:] == [("close", KINO), ("launch", TWITCH)]
        assert cli.running == {TWITCH}
        await service.operate("close-all")
        assert cli.running == set()

    asyncio.run(scenario())


def test_denied_uninstalled_partial_and_switch_abort():
    async def scenario():
        cli = FakeCli()
        service = AppService(cli, REGISTRY)
        with pytest.raises(AppOperationError) as err:
            await service.operate("launch", "youtube.leanback.v4")
        assert err.value.code == "unknown_app" and cli.calls == []
        cli.installed.remove(KINO)
        with pytest.raises(AppOperationError) as err:
            await service.operate("launch", KINO)
        assert err.value.code == "not_installed"
        cli.installed.add(KINO)
        cli.running = {TWITCH, KINO}
        cli.fail_close.add(KINO)
        result = await service.operate("close-all")
        assert not result.success and len(result.results) == 2
        assert KINO in cli.running and TWITCH not in cli.running
        cli.running = {KINO}
        cli.calls.clear()
        with pytest.raises(AppOperationError):
            await service.operate("switch", TWITCH)
        assert ("launch", TWITCH) not in cli.calls

    asyncio.run(scenario())


def test_timeout_unconfirmed_and_conflict():
    async def scenario():
        cli = FakeCli()
        cli.error = CommandTimeout("timeout")
        service = AppService(cli, REGISTRY)
        with pytest.raises(AppOperationError) as err:
            await service.operate("launch", KINO)
        assert err.value.code == "command_timeout"
        cli.error = ExecutableMissing("missing")
        with pytest.raises(AppOperationError) as err:
            await service.operate("launch", KINO)
        assert err.value.code == "cli_unavailable"
        cli.error = ConnectionFailure("offline")
        with pytest.raises(AppOperationError) as err:
            await service.operate("launch", KINO)
        assert err.value.code == "tv_unavailable"
        cli.error = None
        cli.no_confirm = True
        with pytest.raises(AppOperationError) as err:
            await service.operate("launch", KINO)
        assert err.value.code == "unconfirmed"
        cli.no_confirm = False
        cli.started, cli.release = asyncio.Event(), asyncio.Event()
        first = asyncio.create_task(service.operate("launch", KINO))
        await cli.started.wait()
        with pytest.raises(AppOperationError) as err:
            await service.operate("close", KINO)
        assert err.value.code == "operation_conflict"
        cli.release.set()
        await first

    asyncio.run(scenario())


def test_http_api_and_cross_origin():
    cli = FakeCli()
    app = create_app(
        Settings(_env_file=None, app_env="test"), app_service=AppService(cli, REGISTRY)
    )
    with TestClient(app, base_url="http://127.0.0.1:18096") as client:
        assert len(client.get("/api/v1/tv/apps").json()["apps"]) == 2
        path = f"/api/v1/tv/apps/{KINO}/launch"
        assert client.post(path).status_code == 403
        headers = {"X-LG-TV-Action": "1", "Origin": "http://attacker.example"}
        assert client.post(path, headers=headers).status_code == 403
        headers["Origin"] = "http://127.0.0.1:18096"
        assert client.post(path, headers=headers).status_code == 200
        assert KINO in cli.running
        assert (
            client.post("/api/v1/tv/apps/youtube.leanback.v4/close", headers=headers).status_code
            == 404
        )
        assert client.post("/api/v1/tv/apps/close-all", headers=headers).status_code == 200
        assert cli.running == set()


def test_http_partial_close_all_and_monitor_refresh():
    class MonitorStub:
        def __init__(self):
            self.calls = 0

        async def refresh_after_action(self):
            self.calls += 1

    cli = FakeCli()
    cli.running = {TWITCH, KINO}
    cli.fail_close = {KINO}
    monitor = MonitorStub()
    service = AppService(cli, REGISTRY, monitor)
    app = create_app(Settings(_env_file=None, app_env="test"), app_service=service)
    with TestClient(app, base_url="http://127.0.0.1:18096") as client:
        response = client.post("/api/v1/tv/apps/close-all", headers={"X-LG-TV-Action": "1"})
        assert response.status_code == 207
        assert response.json()["success"] is False
        assert len(response.json()["results"]) == 2
        assert monitor.calls == 1

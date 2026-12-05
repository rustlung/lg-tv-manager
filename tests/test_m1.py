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
    run_command,
)
from lg_tv_manager.infrastructure.webos import WebOsCli
from lg_tv_manager.main import create_app
from lg_tv_manager.models import ConnectionState
from lg_tv_manager.services.tv import TvService


def test_settings(monkeypatch):
    monkeypatch.setenv("APP_PORT", "18097")
    assert Settings(_env_file=None).app_port == 18097
    assert Settings(_env_file=None).app_host == "127.0.0.1"
    assert Settings(_env_file=None, tv_ssh_key_path="").tv_ssh_key_path is None
    with pytest.raises(ValidationError):
        Settings(_env_file=None, tv_ssh_port=0)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, command_timeout_seconds=1, connect_timeout_seconds=2)


def test_cli_success():
    async def runner(argv, timeout):
        assert argv == ["ares-device", "--device", "lgtv", "--system-info"]
        assert timeout == 5
        return CommandResult("modelName : LG UJ631V\nwebOSVersion : 3.5\n", "", 0)

    info = asyncio.run(WebOsCli("lgtv", 5, runner).system_info())
    assert info.model_name == "LG UJ631V"
    assert info.webos_version == "3.5"


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (CommandResult("", "connection refused", 1), ConnectionFailure),
        (CommandResult("", "unexpected failure", 1), CommandFailed),
    ],
)
def test_cli_errors(result, expected):
    async def runner(argv, timeout):
        return result

    with pytest.raises(expected):
        asyncio.run(WebOsCli("lgtv", 5, runner).system_info())


def test_missing_cli():
    async def runner(argv, timeout):
        raise ExecutableMissing("required executable is unavailable")

    with pytest.raises(ExecutableMissing):
        asyncio.run(WebOsCli("lgtv", 5, runner).system_info())


def test_command_timeout():
    async def runner(argv, timeout):
        raise CommandTimeout("external command timed out")

    with pytest.raises(CommandTimeout):
        asyncio.run(WebOsCli("lgtv", 5, runner).system_info())


def test_real_runner_missing_executable():
    with pytest.raises(ExecutableMissing):
        asyncio.run(run_command(["definitely-not-an-executable-lg-tv-manager"], 1))


def test_api_offline_and_health():
    class Offline:
        async def system_info(self):
            raise ConnectionFailure("TV connection unavailable")

    with TestClient(create_app(Settings(_env_file=None), TvService(Offline()))) as client:
        assert client.get("/healthz").json() == {"status": "ok"}
        assert client.get("/api/v1/tv/status").json()["state"] == ConnectionState.OFFLINE
        assert client.get("/api/v1/tv/info").json()["info"] is None
        assert client.get("/").status_code == 200


def test_api_online():
    async def runner(argv, timeout):
        return CommandResult("modelName: UJ631V\nwebOSVersion: 3.5", "", 0)

    service = TvService(WebOsCli("lgtv", 5, runner))
    with TestClient(create_app(Settings(_env_file=None), service)) as client:
        status = client.get("/api/v1/tv/status").json()
        assert status["state"] == "online"
        assert status["info"]["model_name"] == "UJ631V"
        assert client.get("/api/v1/tv/info").json()["info"]["webos_version"] == "3.5"

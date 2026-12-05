import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from lg_tv_manager.bootstrap import configure_cli, prepare_container_ssh
from lg_tv_manager.config import Settings
from lg_tv_manager.events import EventLog
from lg_tv_manager.infrastructure.command import CommandFailed, CommandResult
from lg_tv_manager.infrastructure.ssh import SshDiagnostics
from lg_tv_manager.main import create_app
from lg_tv_manager.services.apps import AppOperationError, AppService
from lg_tv_manager.services.monitor import MonitorService
from lg_tv_manager.services.parsers import parse_tv_clock


def production_settings():
    return Settings(
        _env_file=None,
        app_env="production",
        allowed_client_cidrs=["192.168.0.0/24", "127.0.0.0/8"],
        allowed_hosts=["192.168.0.129:18096", "127.0.0.1:18096"],
        allowed_origins=["http://192.168.0.129:18096"],
    )


def test_network_host_origin_and_forwarded_headers():
    app = create_app(production_settings())
    with TestClient(
        app, base_url="http://192.168.0.129:18096", client=("192.168.0.55", 12345)
    ) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/api/v1/tv/events").json() == {"events": []}
        path = "/api/v1/tv/apps/kinopub.webos/launch"
        assert (
            client.post(
                "/api/v1/tv/apps/unlisted/launch",
                headers={"Origin": "http://192.168.0.129:18096", "X-LG-TV-Action": "1"},
            ).status_code
            == 404
        )
        assert client.post(path, headers={"X-LG-TV-Action": "1"}).status_code == 403
        assert (
            client.post(path, headers={"Origin": "http://192.168.0.129:18096"}).status_code == 403
        )
        assert (
            client.post(
                path, headers={"Origin": "http://attacker.local", "X-LG-TV-Action": "1"}
            ).status_code
            == 403
        )
        assert client.get("/healthz", headers={"Host": "evil.local"}).status_code == 403
        assert (
            client.get(
                "/healthz",
                headers={"Host": "evil.local", "X-Forwarded-Host": "192.168.0.129:18096"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                path,
                headers={
                    "Origin": "http://192.168.0.129:18096",
                    "X-LG-TV-Action": "1",
                    "Sec-Fetch-Site": "cross-site",
                },
            ).status_code
            == 403
        )
    with TestClient(
        app, base_url="http://192.168.0.129:18096", client=("10.0.0.5", 12345)
    ) as client:
        assert (
            client.get("/healthz", headers={"X-Forwarded-For": "192.168.0.55"}).status_code == 403
        )
    with TestClient(app, base_url="http://127.0.0.1:18096", client=("127.0.0.1", 12345)) as client:
        assert client.get("/healthz").status_code == 200


def test_default_local_mode_and_config_validation():
    with TestClient(
        create_app(Settings(_env_file=None)),
        base_url="http://127.0.0.1:18096",
        client=("127.0.0.1", 1234),
    ) as client:
        assert client.get("/healthz").status_code == 200
    with pytest.raises(ValidationError):
        Settings(_env_file=None, allowed_client_cidrs=["0.0.0.0/0", "invalid"])
    with pytest.raises(ValidationError):
        Settings(_env_file=None, allowed_client_cidrs=["0.0.0.0/0"])
    with pytest.raises(ValidationError):
        Settings(_env_file=None, allowed_origins=["http://evil.local/path"])
    with pytest.raises(ValidationError):
        Settings(_env_file=None, event_log_max_records=0)


def test_lan_settings_from_environment(monkeypatch):
    monkeypatch.setenv("ALLOWED_CLIENT_CIDRS", '["192.168.0.0/24","127.0.0.0/8"]')
    monkeypatch.setenv("ALLOWED_HOSTS", '["192.168.0.129:18096","127.0.0.1:18096"]')
    monkeypatch.setenv("ALLOWED_ORIGINS", '["http://192.168.0.129:18096"]')
    monkeypatch.setenv("EVENT_LOG_MAX_RECORDS", "50")
    settings = Settings(_env_file=None)
    assert settings.allowed_client_cidrs[0] == "192.168.0.0/24"
    assert settings.allowed_hosts[0] == "192.168.0.129:18096"
    assert settings.allowed_origins[0] == "http://192.168.0.129:18096"
    assert settings.event_log_max_records == 50


def test_clock_with_midpoint_and_missing_fields():
    raw = "__LGTV_UPTIME__\n12345.67 890.0\n__LGTV_EPOCH__\n101\n"
    uptime, tv_time, skew = parse_tv_clock(raw, 100, 102)
    assert uptime == 12345.67
    assert tv_time == datetime.fromtimestamp(101, UTC)
    assert skew == 0
    assert parse_tv_clock("__LGTV_UPTIME__\ninvalid\n__LGTV_EPOCH__\nmissing", 100, 102) == (
        None,
        None,
        None,
    )
    assert parse_tv_clock("__LGTV_UPTIME__\n10 20\n__LGTV_EPOCH__\ninvalid", 100, 102) == (
        10,
        None,
        None,
    )


def test_extended_diagnostics_are_fixed_and_optional(tmp_path):
    async def runner(argv, timeout):
        assert argv[-1].endswith("cat /proc/uptime; printf '\\n__LGTV_EPOCH__\\n'; date +%s")
        assert "StrictHostKeyChecking=yes" in argv
        return CommandResult("__LGTV_UPTIME__\n12.5 9\n__LGTV_EPOCH__\n101", "", 0)

    ssh = SshDiagnostics(
        "192.168.0.146", 9922, "prisoner", Path("key"), tmp_path / "known_hosts", 5, 15, runner
    )
    assert "__LGTV_UPTIME__" in asyncio.run(ssh.extended())

    class FakeDiagnostics:
        async def sample(self):
            return (
                "Mem: 100 80 20 0 5 10\nSwap: 50 10 40\n"
                "__LGTV_PROCESSES__\nPID RSS VSZ COMMAND\n1 100 200 init\n"
            )

        async def extended(self):
            return (
                "__LGTV_PAGESIZE__\ninvalid\n__LGTV_CPU__\n"
                "__LGTV_UPTIME__\ninvalid\n__LGTV_EPOCH__\ninvalid"
            )

    async def scenario():
        monitor = MonitorService(FakeDiagnostics(), Settings(_env_file=None))
        assert (await monitor.metrics()).is_fresh
        await asyncio.sleep(0)
        extra = (await monitor.metrics()).extended
        assert extra.uptime_seconds is None and extra.tv_time_utc is None
        await monitor.close()

    asyncio.run(scenario())


def test_monitor_exposes_tv_clock_without_extra_polling():
    class FakeDiagnostics:
        def __init__(self):
            self.sample_calls = 0
            self.extended_calls = 0

        async def sample(self):
            self.sample_calls += 1
            return (
                "Mem: 100 80 20 0 5 10\nSwap: 50 10 40\n"
                "__LGTV_PROCESSES__\nPID RSS VSZ COMMAND\n1 100 200 init\n"
            )

        async def extended(self):
            self.extended_calls += 1
            return (
                "__LGTV_PAGESIZE__\n4096\n__LGTV_CPU__\n"
                "__LGTV_UPTIME__\n42.5 10\n__LGTV_EPOCH__\n101\n"
            )

    async def scenario():
        fake = FakeDiagnostics()
        monitor = MonitorService(fake, Settings(_env_file=None))
        await monitor.metrics()
        await monitor._extended_task
        result = await monitor.metrics()
        assert result.extended.uptime_seconds == 42.5
        assert result.extended.tv_time_utc == datetime.fromtimestamp(101, UTC)
        assert isinstance(result.extended.clock_skew_seconds, float)
        assert fake.sample_calls == fake.extended_calls == 1
        await monitor.close()

    asyncio.run(scenario())


@pytest.mark.skipif(os.name != "posix", reason="POSIX symlinks used in container")
def test_container_ssh_links(tmp_path):
    (tmp_path / ".ssh").mkdir()
    prepare_container_ssh(tmp_path)
    prepare_container_ssh(tmp_path)
    assert (tmp_path / ".ssh" / "lg_tv_key").readlink() == Path("/run/lg-tv-key")
    assert (tmp_path / ".ssh" / "known_hosts").readlink() == Path("/run/lg-tv-known-hosts")


def test_cli_profile_bootstrap_is_idempotent(tmp_path, monkeypatch):
    home = tmp_path / "home"
    ssh_dir = home / ".ssh"
    ssh_dir.mkdir(parents=True)
    key = ssh_dir / "lg_tv_key"
    known_hosts = ssh_dir / "known_hosts"
    key.write_text("dummy", encoding="utf-8")
    key.chmod(0o400)
    known_hosts.write_text("dummy", encoding="utf-8")
    settings = Settings(_env_file=None, tv_ssh_key_path=key, tv_ssh_known_hosts_path=known_hosts)
    profile_file = home / ".webos" / "tv" / "novacom-devices.json"
    calls = []

    def fake_run(argv, **kwargs):
        if argv[0] == "ssh-keygen":
            assert argv[1:4] == ["-y", "-P", ""]
            return SimpleNamespace(returncode=0)
        calls.append(argv)
        profile_file.parent.mkdir(parents=True, exist_ok=True)
        profile_file.write_text(
            json.dumps(
                [
                    {
                        "name": "lgtv",
                        "profile": "tv",
                        "host": "192.168.0.146",
                        "port": 9922,
                        "username": "prisoner",
                        "privateKey": {"openSsh": "lg_tv_key"},
                    }
                ]
            ),
            encoding="utf-8",
        )
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr("lg_tv_manager.bootstrap.subprocess.run", fake_run)
    configure_cli(settings, home)
    configure_cli(settings, home)
    assert len(calls) == 1
    assert calls[0][0:3] == ["ares-setup-device", "--add", "lgtv"]
    assert "privatekey=lg_tv_key" in calls[0]
    profile_file.unlink()

    def failed_run(argv, **kwargs):
        if argv[0] == "ssh-keygen":
            return SimpleNamespace(returncode=0)
        return SimpleNamespace(returncode=1, stderr="EROFS SECRET_PRIVATE_KEY", stdout="")

    monkeypatch.setattr("lg_tv_manager.bootstrap.subprocess.run", failed_run)
    with pytest.raises(RuntimeError) as failure:
        configure_cli(settings, home)
    assert "только для чтения" in str(failure.value)
    assert "SECRET_PRIVATE_KEY" not in str(failure.value)
    profile_file.write_text("broken", encoding="utf-8")
    with pytest.raises(RuntimeError, match="повреждён"):
        configure_cli(settings, home)
    if os.name == "posix":
        key.chmod(0o644)
        with pytest.raises(RuntimeError, match="права"):
            configure_cli(settings, home)


def test_event_buffer_and_safe_errors():
    events = EventLog(2)
    events.add("launch", "success", "kinopub.webos")
    events.add("close", "success", "kinopub.webos")
    events.add("switch", "error", detail="Телевизор недоступен")
    assert [item.kind for item in events.recent().events] == ["switch", "close"]

    class BrokenCli:
        async def installed_apps(self):
            raise CommandFailed("SECRET_PRIVATE_KEY_MATERIAL")

        async def running_apps(self):
            return set()

    async def scenario():
        service = AppService(BrokenCli(), {"kinopub.webos": "КиноПаб"}, events=events)
        with pytest.raises(AppOperationError):
            await service.operate("launch", "kinopub.webos")

    asyncio.run(scenario())
    serialized = events.recent().model_dump_json()
    assert "SECRET_PRIVATE_KEY_MATERIAL" not in serialized
    assert events.recent().events[0].kind == "launch"

    class BrokenDiagnostics:
        async def sample(self):
            raise CommandFailed("SECRET_PRIVATE_KEY_MATERIAL")

        async def extended(self):
            return ""

    async def monitor_scenario():
        monitor = MonitorService(BrokenDiagnostics(), Settings(_env_file=None), events)
        response = await monitor.metrics()
        assert response.error == "Ошибка диагностической команды"
        await monitor.close()

    asyncio.run(monitor_scenario())
    assert "SECRET_PRIVATE_KEY_MATERIAL" not in events.recent().model_dump_json()

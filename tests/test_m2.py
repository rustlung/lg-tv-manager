import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from lg_tv_manager.config import Settings
from lg_tv_manager.infrastructure.command import CommandResult, ConnectionFailure
from lg_tv_manager.infrastructure.ssh import SshDiagnostics
from lg_tv_manager.main import create_app
from lg_tv_manager.metrics import HistoryPoint
from lg_tv_manager.models import ConnectionState
from lg_tv_manager.services.monitor import HistoryBuffer, MonitorService
from lg_tv_manager.services.parsers import (
    ParseError,
    counter_rates,
    parse_counters,
    parse_free,
    parse_processes,
)

FREE = """             total  used  free  shared  buffers  cached
Mem:           860   823    37       0       13      85
-/+ buffers/cache:   724   136
Swap:          599   380   219
"""
PS = """ PID   RSS    VSZ COMMAND
6062 200108 1083524 WebAppMgr
1940  64488  500212 WebAppMgr
1170  55436  454636 surface-manager
5824  21912   94664 com.webos.app.i
"""
SAMPLE = FREE + "__LGTV_PROCESSES__\n" + PS
EXT = "pswpin 100\npswpout 200\n__LGTV_PAGESIZE__\n8192\n__LGTV_CPU__\ncpu  10 0 10 70 10 0 0 0\n"


def settings(**overrides):
    return Settings(
        _env_file=None,
        metrics_interval_seconds=1,
        metrics_idle_seconds=5,
        metrics_retry_seconds=5,
        **overrides,
    )


def test_free_real_format_and_percent():
    ram, swap = parse_free(FREE)
    assert (ram.total_mib, ram.used_excluding_cache_mib, ram.available_estimate_mib) == (
        860,
        724,
        136,
    )
    assert ram.used_excluding_cache_percent == round(724 / 860 * 100, 2)
    assert (swap.total_mib, swap.used_mib, swap.used_percent) == (
        599,
        380,
        round(380 / 599 * 100, 2),
    )


def test_free_fallback_and_no_swap():
    ram, swap = parse_free("Mem: 100 80 20 0 5 10\n")
    assert (ram.used_excluding_cache_mib, ram.available_estimate_mib) == (65, 35)
    assert swap.total_mib == 0 and swap.used_percent is None


def test_malformed():
    for output in ("", "Mem: 100 80", "Mem: 0 0 0 0 0 0"):
        with pytest.raises(ParseError):
            parse_free(output)
    with pytest.raises(ParseError):
        parse_processes("PID RSS VSZ COMMAND\nabc 10 20 x", 860, 25)


def test_config_limits():
    assert Settings(_env_file=None, tv_ssh_legacy_rsa=False).tv_ssh_legacy_rsa is False
    assert Settings(_env_file=None, tv_ssh_legacy_rsa=True).tv_ssh_legacy_rsa is True
    with pytest.raises(ValidationError):
        Settings(_env_file=None, max_processes=101)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, metrics_interval_seconds=0)


def test_processes():
    processes = parse_processes(PS, 860, 2)
    assert [p.pid for p in processes] == [6062, 1940]
    assert processes[0].rss_kib == 200108
    assert processes[0].rss_of_total_ram_percent == round(200108 / (860 * 1024) * 100, 2)


def test_extended_rates_and_unavailable():
    first = parse_counters(EXT, 10)
    second = parse_counters(
        EXT.replace("pswpin 100", "pswpin 104")
        .replace("pswpout 200", "pswpout 202")
        .replace("cpu  10 0 10 70 10", "cpu  20 0 20 80 20"),
        12,
    )
    assert counter_rates(first, second).swap_in_kib_per_second == 16
    assert counter_rates(first, second).swap_out_kib_per_second == 8
    assert counter_rates(None, first).swap_in_kib_per_second is None
    missing = parse_counters("__LGTV_PAGESIZE__\nunknown\n__LGTV_CPU__\n", 20)
    assert counter_rates(first, missing).swap_in_kib_per_second is None


@pytest.mark.parametrize("legacy_rsa", [False, True])
def test_ssh_fixed_command_and_host_verification(tmp_path, legacy_rsa):
    async def runner(argv, timeout):
        assert "BatchMode=yes" in argv
        assert "StrictHostKeyChecking=yes" in argv
        assert f"UserKnownHostsFile={tmp_path / 'known_hosts'}" in argv
        assert ("HostKeyAlgorithms=+ssh-rsa" in argv) is legacy_rsa
        assert ("PubkeyAcceptedAlgorithms=+ssh-rsa" in argv) is legacy_rsa
        assert argv[-1].startswith("free -m; printf")
        assert timeout == 15
        return CommandResult(SAMPLE, "", 0)

    ssh = SshDiagnostics(
        "192.168.0.146",
        9922,
        "prisoner",
        tmp_path / "key",
        tmp_path / "known_hosts",
        5,
        15,
        runner,
        legacy_rsa=legacy_rsa,
    )
    assert asyncio.run(ssh.sample()) == SAMPLE


def test_history_limits():
    history = HistoryBuffer(60, 2)
    now = datetime.now(UTC)
    for minutes in (2, 1, 0):
        history.append(
            HistoryPoint(timestamp=now - timedelta(minutes=minutes), state=ConnectionState.ONLINE)
        )
    assert len(history.snapshot(now).points) == 2
    assert len(history.snapshot(now + timedelta(minutes=2)).points) == 0


class FakeDiagnostics:
    def __init__(self):
        self.calls = 0
        self.fail = False

    async def sample(self):
        self.calls += 1
        await asyncio.sleep(0.01)
        if self.fail:
            raise ConnectionFailure("TV connection unavailable")
        return SAMPLE

    async def extended(self):
        return EXT


def test_cache_parallel_offline_and_resume():
    async def scenario():
        fake = FakeDiagnostics()
        monitor = MonitorService(fake, settings())
        first, second = await asyncio.gather(monitor.metrics(), monitor.processes())
        assert first.is_fresh and second.is_fresh and fake.calls == 1
        await monitor.metrics()
        assert fake.calls == 1
        monitor._last_attempt -= 6
        fake.fail = True
        offline = await monitor.metrics()
        assert offline.state == ConnectionState.OFFLINE
        assert not offline.is_fresh and offline.ram is None
        assert offline.collected_at == first.collected_at
        assert (
            monitor.history.snapshot(datetime.now(UTC)).points[-1].state == ConnectionState.OFFLINE
        )
        monitor._last_access -= 6
        await asyncio.sleep(1.05)
        assert monitor._loop_task.done()
        assert monitor.history.snapshot(datetime.now(UTC)).points[-1].state is None
        fake.fail = False
        monitor._last_attempt -= 6
        resumed = await monitor.metrics()
        assert resumed.is_fresh and fake.calls == 3
        await monitor.close()

    asyncio.run(scenario())


def test_http_endpoints():
    fake = FakeDiagnostics()
    monitor = MonitorService(fake, settings())
    with TestClient(create_app(settings(), monitor_service=monitor)) as client:
        metrics = client.get("/api/v1/tv/metrics").json()
        assert metrics["state"] == "online" and metrics["ram"]["total_mib"] == 860
        assert len(client.get("/api/v1/tv/processes").json()["processes"]) == 4
        points = client.get("/api/v1/tv/metrics/history").json()["points"]
        assert len(points) == 1 and points[0]["state"] == "online"
        assert client.get("/healthz").status_code == 200


def test_extended_failure_does_not_hide_core():
    class NoExtended(FakeDiagnostics):
        async def extended(self):
            raise ConnectionFailure("unavailable")

    async def scenario():
        monitor = MonitorService(NoExtended(), settings())
        result = await monitor.metrics()
        await asyncio.sleep(0)
        assert result.is_fresh and result.ram.total_mib == 860
        assert (await monitor.metrics()).extended.swap_in_kib_per_second is None
        await monitor.close()

    asyncio.run(scenario())

import asyncio

import pytest
from fastapi.testclient import TestClient

from lg_tv_manager import vpn_controller
from lg_tv_manager.active_diagnostics import ActiveDiagnostics, curl_args, host_checks, parse_https
from lg_tv_manager.config import Settings
from lg_tv_manager.infrastructure.command import CommandResult, ConnectionFailure
from lg_tv_manager.infrastructure.ssh import SshDiagnostics
from lg_tv_manager.main import create_app
from lg_tv_manager.vpn_client import VpnUnavailable
from lg_tv_manager.vpn_controller import Controller


def curl_result(code=200, exit_code=0):
    return CommandResult(f"LGTV:{code},0.010,0.030,0.090,0.150,0.200", "SECRET", exit_code)


def test_https_status_phase_math_and_proxy_limitations():
    for code in (200, 401, 403, 404, 503):
        item = parse_https(curl_result(code), "twitch", "server_direct")
        assert item["reachable"] is True
        assert item["http_status"] == code
        assert (
            item["dns_ms"],
            item["tcp_ms"],
            item["tls_ms"],
            item["ttfb_ms"],
            item["total_ms"],
        ) == (10, 20, 60, 60, 200)
        assert item["error"] is None
    proxy = parse_https(curl_result(), "twitch", "server_vpn")
    assert proxy["total_ms"] == 200
    assert all(proxy[name] is None for name in ("dns_ms", "tcp_ms", "tls_ms", "ttfb_ms"))
    for exit_code, category in (
        (6, "dns_error"),
        (7, "tcp_error"),
        (28, "timeout"),
        (35, "tls_error"),
    ):
        result = parse_https(CommandResult("", "SECRET", exit_code), "google", "server_direct")
        assert result["error"] == category
        assert "SECRET" not in str(result)


def test_fixed_targets_and_no_direct_fallback():
    with pytest.raises(ValueError):
        curl_args("https://evil.example/", "server_vpn")
    direct = curl_args("google", "server_direct")
    proxy = curl_args("google", "server_vpn")
    assert "--noproxy" in direct and "*" in direct
    assert "socks5h://127.0.0.1:18088" in proxy
    assert "https://www.google.com/" == proxy[-1]
    assert "https://www.google.com/" == direct[-1]


def test_host_checks_bounded_and_partial():
    async def scenario():
        active = 0
        peak = 0
        calls = []

        async def runner(argv, timeout):
            nonlocal active, peak
            active += 1
            peak = max(active, peak)
            calls.append(argv)
            await asyncio.sleep(0.001)
            active -= 1
            if argv[0] == "ping":
                return CommandResult("", "", 1)
            if argv[0] == "getent":
                return CommandResult("1.2.3.4", "", 0)
            if "socks5h://127.0.0.1:18088" in argv:
                return CommandResult("", "", 7)
            return curl_result(403)

        async def unavailable():
            return False

        results = await host_checks("192.168.0.146", runner, unavailable)
        assert len(results) == 12
        assert peak <= 3
        assert results[0]["error"] == "tv_unavailable"
        assert results[1]["reachable"] is True
        assert all(
            r["error"] == "proxy_unavailable" for r in results if r["source"] == "server_vpn"
        )
        assert len(calls) == 12

    asyncio.run(scenario())


def test_partial_results_cache_and_duplicate_runs():
    class Ssh:
        async def network_check(self, kind, target):
            if kind == "dns":
                return CommandResult("Address 1: 1.1.1.1", "", 0)
            if target == "twitch":
                raise ConnectionFailure("SECRET")
            return curl_result()

    class Vpn:
        async def call(self, operation):
            if operation == "diagnose":
                raise VpnUnavailable
            return {"operation": None, "last_operation": None, "vpn": {"active_profile_ids": []}}

    async def scenario():
        service = ActiveDiagnostics(Ssh(), Vpn(), "192.168.0.146")
        first, code = await service.start()
        duplicate, duplicate_code = await service.start()
        assert code == duplicate_code == 202
        assert first["id"] == duplicate["id"]
        await service._task
        item = service.status(first["id"])
        assert len(item["results"]) == 18
        assert any(r["error"] == "controller_unavailable" for r in item["results"])
        assert any(r["error"] == "ssh_unavailable" for r in item["results"])
        cached, status = await service.start()
        assert status == 200 and cached["id"] == first["id"]
        service._cached_at -= 31
        fresh, status = await service.start()
        assert status == 202 and fresh["id"] != first["id"]
        await service._task
        await service.close()

    asyncio.run(scenario())


def test_http_security_and_operation_contract():
    settings = Settings(
        _env_file=None,
        app_env="production",
        allowed_client_cidrs=["192.168.0.0/24"],
        allowed_hosts=["192.168.0.129:18096"],
        allowed_origins=["http://192.168.0.129:18096"],
    )

    class Fake:
        async def start(self):
            return {"id": "a" * 32, "state": "running", "results": []}, 202

        def status(self, identity):
            return None

        async def close(self):
            pass

    with TestClient(
        create_app(settings, active_service=Fake()),
        base_url="http://192.168.0.129:18096",
        client=("192.168.0.55", 12345),
    ) as client:
        path = "/api/v1/tv/diagnostics"
        assert client.post(path).status_code == 403
        assert (
            client.post(
                path, headers={"Origin": "http://evil.local", "X-LG-TV-Action": "1"}
            ).status_code
            == 403
        )
        assert (
            client.post(
                path,
                json={"url": "https://evil.local"},
                headers={"Origin": "http://192.168.0.129:18096", "X-LG-TV-Action": "1"},
            ).status_code
            == 422
        )
        headers = {"Origin": "http://192.168.0.129:18096", "X-LG-TV-Action": "1"}
        assert client.post(path, headers=headers).status_code == 202
        assert client.get(path + "/bad").status_code == 422
        assert client.get(path + "/" + "a" * 32).status_code == 404


def test_controller_rejects_fields_and_ssh_uses_fixed_commands(tmp_path, monkeypatch):
    async def scenario():
        class Executor:
            async def call(self, action, identity=None):
                raise AssertionError("diagnosis must not invoke privileged executor")

        controller = Controller(Executor(), tmp_path)
        assert (await controller.dispatch({"op": "diagnose", "url": "https://evil.local"}))[
            "code"
        ] == "invalid_request"
        assert (await controller.dispatch({"op": "diagnose", "command": "id"}))[
            "code"
        ] == "invalid_request"
        assert (await controller.dispatch({"op": "diagnose", "target": "google"}))[
            "code"
        ] == "invalid_request"

        async def fake_host_checks(host):
            assert host == "192.168.0.146"
            return [{"target": "internet"}]

        monkeypatch.setattr(vpn_controller, "host_checks", fake_host_checks)
        assert (await controller.dispatch({"op": "diagnose"}))["results"] == [
            {"target": "internet"}
        ]

        calls = []

        async def runner(argv, timeout):
            calls.append(argv)
            return CommandResult("LGTV:200,0.01,0.02,0.03,0.04,0.05", "", 0)

        ssh = SshDiagnostics(
            "192.168.0.146",
            9922,
            "prisoner",
            tmp_path / "key",
            tmp_path / "known_hosts",
            3,
            10,
            runner,
        )
        with pytest.raises(ValueError):
            await ssh.network_check("https", "https://evil.local/")
        await ssh.network_check("https", "google")
        assert "StrictHostKeyChecking=yes" in calls[0]
        assert calls[0][-1].endswith("https://www.google.com/")
        assert len(calls) == 1

    asyncio.run(scenario())

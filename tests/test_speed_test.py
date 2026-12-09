import asyncio
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lg_tv_manager import speed_test, vpn_controller
from lg_tv_manager.active_diagnostics import ActiveDiagnostics
from lg_tv_manager.config import Settings
from lg_tv_manager.infrastructure.command import (
    CommandFailed,
    CommandResult,
    CommandTimeout,
    run_bounded_command,
)
from lg_tv_manager.infrastructure.ssh import SshDiagnostics
from lg_tv_manager.main import create_app
from lg_tv_manager.operation_gate import OperationGate
from lg_tv_manager.speed_test import (
    SIZES,
    TV_EXIT,
    SpeedTest,
    curl_args,
    parse_result,
    tv_stream_pipeline,
)
from lg_tv_manager.vpn_controller import Controller


def trailer(size=10_000_000, code=200, first="0.100", total="2.000"):
    return f"\nLGTV_SPEED:{code},{size},{first},{total}".encode()


def test_fixed_modes_and_proxy_isolation():
    for mode, size in SIZES.items():
        for source in ("server_direct", "server_vpn", "tv"):
            args = curl_args(mode, source)
            assert args[-1] == f"https://speed.cloudflare.com/__down?bytes={size}"
            assert args[args.index("--max-filesize") + 1] == str(size)
            assert "--ipv4" in args and "--max-redirs" in args
            assert "--insecure" not in args and "--location" not in args
            if source == "server_vpn":
                assert "socks5h://127.0.0.1:18088" in args
                assert args[args.index("--noproxy") + 1] == ""
            else:
                assert args[args.index("--proxy") + 1] == ""
                assert args[args.index("--noproxy") + 1] == "*"
    with pytest.raises(ValueError):
        curl_args("other", "server_direct")
    with pytest.raises(ValueError):
        curl_args("quick", "custom")


def test_parse_success_failure_timing_and_colo():
    headers = b"HTTP/2 200\r\ncf-ray: abc123-ams\r\ncontent-length: 10000000\r\n"
    item = parse_result("tv", 10_000_000, trailer(), headers, 0)
    assert item["status"] == "success" and item["error"] is None
    assert item["colo"] == "AMS" and item["http_status"] == 200
    assert (item["total_ms"], item["ttfb_ms"]) == (2000, 100)
    assert (item["average_mbps"], item["transfer_mbps"]) == (40, 42.11)
    assert parse_result("tv", 10_000_000, trailer(), b"HTTP/2 200\r\n", 0)["colo"] is None
    for code, error in ((302, "http_error"), (503, "http_error")):
        item = parse_result("tv", 10_000_000, trailer(code=code), b"", 0)
        assert item["error"] == error and item["average_mbps"] is None
    for exit_code, error in ((35, "tls_error"), (28, "timeout"), (63, "size_exceeded")):
        assert parse_result("tv", 10_000_000, trailer(size=100), b"", exit_code)["error"] == error
    assert parse_result("tv", 10_000_000, trailer(size=5), b"", 0)["error"] == "incomplete_download"
    assert (
        parse_result("tv", 10_000_000, trailer(size=10_000_001), b"", 0)["error"] == "size_exceeded"
    )
    assert (
        parse_result("tv", 10_000_000, b"body", b"HTTP/2 200\r\n", 0, True)["error"]
        == "size_exceeded"
    )
    for first, total in (("0", "2"), ("2", "2"), ("2.01", "2"), ("0.0001", "0.0002")):
        item = parse_result("tv", 10_000_000, trailer(first=first, total=total), b"", 0)
        assert item["average_mbps"] is None and item["transfer_mbps"] is None
    assert (
        parse_result("tv", 10_000_000, trailer(), b"HTTP/2 200\r\ncontent-length: garbage\r\n", 0)[
            "status"
        ]
        == "success"
    )
    assert (
        parse_result(
            "tv",
            10_000_000,
            trailer(size=0),
            b"HTTP/2 200\r\nContent-Length: 10000001\r\ncurl: (63) too big\n",
            0,
        )["error"]
        == "size_exceeded"
    )
    assert (
        parse_result("tv", 10_000_000, trailer(size=0, code=0), b"curl: (35) TLS failed\n", 0)[
            "error"
        ]
        == "tls_error"
    )
    assert (
        parse_result("tv", 10_000_000, b"", b"sh: head: not found\n", 0)["error"]
        == "unsupported_command"
    )


def test_operations_sequence_partial_dedup_conflict_route_and_gate():
    class Vpn:
        def __init__(self):
            self.calls = []
            self.route = 0
            self.pause = asyncio.Event()

        async def call(self, operation, **kwargs):
            if operation == "status":
                return {
                    "operation": None,
                    "vpn": {"active_profile_ids": [str(self.route)]},
                    "last_operation": None,
                }
            self.calls.append(kwargs["source"])
            if kwargs["source"] == "server_direct":
                await self.pause.wait()
                return {"result": parse_result("server_direct", 10_000_000, trailer(), b"", 0)}
            self.route = 1
            raise RuntimeError("controller down")

    class Ssh:
        async def speed_download(self, mode):
            return CommandResult(trailer().decode(), "HTTP/2 200\r\nLGTV_EXIT:0\n", 0)

    async def scenario():
        vpn = Vpn()
        gate = OperationGate()
        active = ActiveDiagnostics(None, vpn, "localhost", gate)
        service = SpeedTest(Ssh(), vpn, gate)
        first, status = await service.start("quick")
        assert status == 202
        duplicate, status = await service.start("quick")
        assert status == 202 and duplicate["id"] == first["id"]
        conflict, status = await service.start("extended")
        assert status == 409 and conflict["error"]["code"] == "busy"
        assert (await active.start())[1] == 409
        vpn.pause.set()
        await service._task
        result = service.status(first["id"])
        assert vpn.calls == ["server_direct", "server_vpn"]
        assert [x["source"] for x in result["results"]] == list(speed_test.SOURCES)
        assert result["results"][1]["error"] == "controller_unavailable"
        assert result["route_consistent"] is False
        cached, status = await service.start("quick")
        assert status == 200 and cached["id"] == first["id"]
        assert gate.owner is None
        _, status = await active.start()
        assert status == 202
        conflict, status = await service.start("extended")
        assert status == 409 and conflict["error"]["code"] == "busy"
        await active._task
        assert gate.owner is None
        await service.close()

    asyncio.run(scenario())


def test_controller_protocol_and_fixed_ssh_command(tmp_path, monkeypatch):
    async def scenario():
        class Executor:
            async def call(self, action, identity=None):
                raise AssertionError("must not invoke privileged executor")

        controller = Controller(Executor(), tmp_path)
        for request in (
            {"op": "speed-test", "mode": "quick", "source": "tv"},
            {"op": "speed-test", "mode": "quick", "source": "server_direct", "url": "https://evil"},
            {"op": "speed-test", "mode": "bad", "source": "server_direct"},
        ):
            assert (await controller.dispatch(request))["code"] == "invalid_request"

        async def fake_download(mode, source):
            assert (mode, source) == ("quick", "server_vpn")
            return {"source": source}

        monkeypatch.setattr(vpn_controller, "host_download", fake_download)
        assert (
            await controller.dispatch({"op": "speed-test", "mode": "quick", "source": "server_vpn"})
        )["result"] == {"source": "server_vpn"}

        ssh = SshDiagnostics(
            "192.168.0.146", 9922, "prisoner", tmp_path / "key", tmp_path / "known", 10, 10
        )
        calls = []

        async def bounded(argv, timeout, stdout_limit, stderr_limit):
            calls.append((argv, timeout, stdout_limit, stderr_limit))
            return CommandResult(trailer().decode(), "HTTP/2 200\r\n", 0)

        monkeypatch.setattr("lg_tv_manager.infrastructure.ssh.run_bounded_command", bounded)
        await ssh.speed_download("quick")
        argv, _, stdout_limit, stderr_limit = calls[0]
        assert "StrictHostKeyChecking=yes" in argv
        assert "head -c 10000512 | tail -c 512" in argv[-1]
        assert "/dev/stderr" not in argv[-1]
        assert "-D - -o -" in argv[-1]
        assert "LGTV_EXIT:%s" in argv[-1] and " >&2" in argv[-1]
        assert "--proxy '' --noproxy '*'" in argv[-1]
        assert stdout_limit == 512 and stderr_limit == 8192
        with pytest.raises(ValueError):
            await ssh.speed_download("bad")

    asyncio.run(scenario())


def test_tv_shell_pipeline_with_synthetic_streams():
    shell = (
        Path("C:/Program Files/Git/usr/bin/dash.exe")
        if os.name == "nt"
        else Path(shutil.which("sh") or "")
    )
    if not shell.is_file():
        pytest.skip("POSIX shell unavailable")

    def run(producer):
        command = tv_stream_pipeline(producer, 10)
        assert "/dev/stderr" not in command
        result = subprocess.run(
            [str(shell), "-c", command],
            capture_output=True,
            timeout=5,
            check=False,
            env={**os.environ, "PATH": str(shell.parent) + os.pathsep + os.environ.get("PATH", "")},
        )
        match = TV_EXIT.search(result.stderr)
        assert match is not None, result.stderr
        assert result.returncode == 0  # tail's status does not represent the producer's status
        return result.stdout, result.stderr, int(match[1])

    headers = "printf 'HTTP/1.1 200\\r\\ncf-ray: abc-AMS\\r\\n\\r\\n'; "
    exact = headers + "printf '1234567890\\nLGTV_SPEED:200,10,0.1,1.0'"
    tail, diagnostics, code = run(exact)
    assert b"1234567890" in tail, diagnostics
    assert b"cf-ray: abc-AMS" in diagnostics
    assert b"cf-ray" not in tail
    assert parse_result("tv", 10, tail, diagnostics, code)["status"] == "success"

    partial = headers + "printf '12345\\nLGTV_SPEED:200,5,0.1,1.0'"
    tail, diagnostics, code = run(partial)
    assert parse_result("tv", 10, tail, diagnostics, code)["error"] == "incomplete_download"

    overflow = headers + "printf '%0600d' 0; printf '\\nLGTV_SPEED:200,600,0.1,1.0'"
    tail, diagnostics, code = run(overflow)
    assert len(tail) == 512 and b"LGTV_SPEED" not in tail
    assert (
        parse_result("tv", 10, tail, diagnostics, code, exceeded=True)["error"] == "size_exceeded"
    )

    failure = headers + "printf '12345\\nLGTV_SPEED:200,5,0.1,1.0'; (exit 35)"
    tail, diagnostics, code = run(failure)
    assert code == 35
    assert parse_result("tv", 10, tail, diagnostics, code)["error"] == "tls_error"

    # A producer writing indefinitely must terminate when head reaches the cap.
    tail, diagnostics, code = run(headers + "yes 1")
    assert len(tail) == 512 and code != 0


def test_tv_requires_curl_exit_marker():
    class Ssh:
        async def speed_download(self, mode):
            return CommandResult(trailer().decode(), "HTTP/1.1 200\r\n\r\n", 0)

    async def scenario():
        service = SpeedTest(Ssh(), None, OperationGate())
        item = await service._measure("tv", "quick")
        assert item["status"] == "failed" and item["error"] == "execution_error"

    asyncio.run(scenario())


def test_http_validation_and_security():
    settings = Settings(
        _env_file=None,
        app_env="production",
        allowed_client_cidrs=["192.168.0.0/24"],
        allowed_hosts=["192.168.0.129:18096"],
        allowed_origins=["http://192.168.0.129:18096"],
    )
    with TestClient(
        create_app(settings), base_url="http://192.168.0.129:18096", client=("192.168.0.55", 12345)
    ) as client:
        path = "/api/v1/tv/speed-test"
        assert client.post(path, json={"mode": "quick"}).status_code == 403
        headers = {"Origin": "http://192.168.0.129:18096", "X-LG-TV-Action": "1"}
        assert (
            client.post(
                path, json={"mode": "quick", "url": "https://evil"}, headers=headers
            ).status_code
            == 422
        )
        assert client.post(path, json={"mode": "other"}, headers=headers).status_code == 422
        assert client.post(path, json={"mode": 1}, headers=headers).status_code == 422
        response = client.post(path, json={"mode": "quick"}, headers=headers)
        assert response.status_code == 202
        identity = response.json()["id"]
        assert client.get(path + "/" + identity).status_code == 200
        assert client.get(path + "/bad").status_code == 422
        assert client.get(path + "/" + "a" * 32).status_code == 404


def test_streaming_without_content_length_and_process_limits(monkeypatch):
    async def scenario():
        monkeypatch.setitem(SIZES, "quick", 100)
        script = (
            "import sys; sys.stderr.write('HTTP/1.1 200\\r\\n\\r\\n'); "
            "sys.stdout.buffer.write(b'x'*100 + b'\\nLGTV_SPEED:200,100,0.1,1.0')"
        )
        monkeypatch.setattr(
            speed_test, "curl_args", lambda mode, source: [sys.executable, "-c", script]
        )
        item = await speed_test.host_download("quick", "server_direct")
        assert item["status"] == "success" and item["downloaded_bytes"] == 100

        large = "import sys; sys.stdout.buffer.write(b'x'*10000); sys.stdout.flush()"
        monkeypatch.setattr(
            speed_test, "curl_args", lambda mode, source: [sys.executable, "-c", large]
        )
        item = await speed_test.host_download("quick", "server_direct")
        assert item["error"] == "size_exceeded"

        with pytest.raises(CommandFailed):
            await run_bounded_command([sys.executable, "-c", large], 2, 10, 10)
        with pytest.raises(CommandTimeout):
            await run_bounded_command([sys.executable, "-c", "import time; time.sleep(2)"], 0.05)

    asyncio.run(scenario())

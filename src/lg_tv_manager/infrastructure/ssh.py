from collections.abc import Awaitable, Callable
from pathlib import Path

from lg_tv_manager.infrastructure.command import (
    AuthenticationFailure,
    CommandFailed,
    CommandResult,
    ConnectionFailure,
    run_bounded_command,
    run_command,
)

Runner = Callable[[list[str], float], Awaitable[CommandResult]]


class SshDiagnostics:
    """Fixed, read-only diagnostics. No caller-supplied remote command."""

    def __init__(
        self,
        host: str,
        port: int,
        user: str,
        key_path: Path,
        known_hosts_path: Path,
        connect_timeout: float,
        command_timeout: float,
        runner: Runner = run_command,
        legacy_rsa: bool = False,
    ):
        self.host, self.port, self.user = host, port, user
        self.key_path, self.known_hosts_path = key_path, known_hosts_path
        self.legacy_rsa = legacy_rsa
        self.connect_timeout, self.command_timeout, self.runner = (
            connect_timeout,
            command_timeout,
            runner,
        )

    async def _run_result(self, command: str) -> CommandResult:
        argv = [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=yes",
            "-o",
            "IdentitiesOnly=yes",
            "-o",
            f"UserKnownHostsFile={self.known_hosts_path}",
            "-o",
            f"ConnectTimeout={max(1, int(self.connect_timeout))}",
        ]
        if self.legacy_rsa:
            argv.extend(
                ["-o", "HostKeyAlgorithms=+ssh-rsa", "-o", "PubkeyAcceptedAlgorithms=+ssh-rsa"]
            )
        argv.extend(
            [
                "-i",
                str(self.key_path),
                "-p",
                str(self.port),
                f"{self.user}@{self.host}",
                command,
            ]
        )
        result = await self.runner(argv, self.command_timeout)
        if result.returncode == 255:
            error = result.stderr.lower()
            if "permission denied" in error or "publickey" in error:
                raise AuthenticationFailure("SSH authentication failed")
            if any(
                s in error
                for s in ("host key verification failed", "remote host identification has changed")
            ):
                raise AuthenticationFailure("SSH host verification failed")
            if any(
                s in error
                for s in (
                    "connection refused",
                    "timed out",
                    "no route to host",
                    "could not resolve",
                )
            ):
                raise ConnectionFailure("SSH connection unavailable")
            raise ConnectionFailure("SSH connection unavailable")
        return result

    async def _run(self, command: str) -> str:
        result = await self._run_result(command)
        if result.returncode:
            raise CommandFailed("SSH diagnostic command failed")
        return result.stdout

    async def network_check(self, kind: str, target: str) -> CommandResult:
        from lg_tv_manager.active_diagnostics import TARGETS, WRITE_OUT

        if target not in TARGETS or kind not in {"dns", "https"}:
            raise ValueError("unsupported diagnostic operation")
        host = TARGETS[target]
        if kind == "dns":
            if target != "internet":
                raise ValueError("unsupported DNS target")
            command = f"nslookup {host}"
        else:
            command = (
                "curl -sS -I -o /dev/null -w '" + WRITE_OUT + "' "
                "--connect-timeout 3 --max-time 6 --noproxy '*' https://" + host + "/"
            )
        return await self._run_result(command)

    async def speed_download(self, mode: str) -> CommandResult:
        from lg_tv_manager.speed_test import SIZES, URLS, WRITE_OUT

        if mode not in SIZES:
            raise ValueError("unsupported speed test mode")
        # head caps the streamed body even when curl 7.50.1 receives no Content-Length.
        # tail retains only the tiny write-out trailer. curl's own max-time bounds
        # remote execution if the SSH transport disconnects.
        size = SIZES[mode]
        seconds = 30 if mode == "quick" else 60
        command = (
            "curl -q -sS -4 --connect-timeout 10 --max-time "
            + str(seconds)
            + " --max-filesize "
            + str(size)
            + " --max-redirs 0 --proxy '' --noproxy '*'"
            + " -D /dev/stderr -o - -w '"
            + WRITE_OUT
            + "' '"
            + URLS[mode]
            + "'"
            + " | head -c "
            + str(size + 512)
            + " | tail -c 512"
        )
        argv = [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=yes",
            "-o",
            "IdentitiesOnly=yes",
            "-o",
            f"UserKnownHostsFile={self.known_hosts_path}",
            "-o",
            f"ConnectTimeout={max(1, int(self.connect_timeout))}",
        ]
        if self.legacy_rsa:
            argv += ["-o", "HostKeyAlgorithms=+ssh-rsa", "-o", "PubkeyAcceptedAlgorithms=+ssh-rsa"]
        argv += [
            "-i",
            str(self.key_path),
            "-p",
            str(self.port),
            f"{self.user}@{self.host}",
            command,
        ]
        result = await run_bounded_command(argv, seconds + self.connect_timeout + 7, 512, 8192)
        if result.returncode == 255:
            raise ConnectionFailure("SSH connection unavailable")
        return result

    async def memory(self) -> str:
        return await self._run("free -m")

    async def processes(self) -> str:
        return await self._run("ps -eo pid,rss,vsz,comm --sort=-rss | head -n 25")

    async def sample(self) -> str:
        return await self._run(
            "free -m; printf '\\n__LGTV_PROCESSES__\\n'; "
            "ps -eo pid,rss,vsz,comm --sort=-rss | head -n 101"
        )

    async def extended(self) -> str:
        return await self._run(
            "cat /proc/vmstat; printf '\\n__LGTV_PAGESIZE__\\n'; "
            "getconf PAGESIZE; printf '\\n__LGTV_CPU__\\n'; "
            "cat /proc/stat; printf '\\n__LGTV_UPTIME__\\n'; "
            "cat /proc/uptime; printf '\\n__LGTV_EPOCH__\\n'; date +%s; "
            "printf '\\n__LGTV_NETWORK__\\n'; cat /proc/net/dev; "
            "printf '\\n__LGTV_ROUTE__\\n'; cat /proc/net/route; "
            "printf '\\n__LGTV_WIRELESS__\\n'; cat /proc/net/wireless; "
            "for iface in wlan0 eth0; do printf '\\n__LGTV_IFACE_%s__\\n' \"$iface\"; "
            'cat /sys/class/net/"$iface"/operstate '
            '/sys/class/net/"$iface"/carrier '
            '/sys/class/net/"$iface"/mtu 2>/dev/null; done'
        )

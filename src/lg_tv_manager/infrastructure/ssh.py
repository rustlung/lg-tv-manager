from collections.abc import Awaitable, Callable
from pathlib import Path

from lg_tv_manager.infrastructure.command import (
    AuthenticationFailure,
    CommandFailed,
    CommandResult,
    ConnectionFailure,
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

    async def _run(self, command: str) -> str:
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
        if result.returncode:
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
            raise CommandFailed("SSH diagnostic command failed")
        return result.stdout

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
            "cat /sys/class/net/\"$iface\"/operstate "
            "/sys/class/net/\"$iface\"/carrier "
            "/sys/class/net/\"$iface\"/mtu 2>/dev/null; done"
        )

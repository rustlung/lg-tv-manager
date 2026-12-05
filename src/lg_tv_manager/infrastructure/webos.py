import re
from collections.abc import Awaitable, Callable

from lg_tv_manager.infrastructure.command import (
    AuthenticationFailure,
    CommandFailed,
    CommandResult,
    ConnectionFailure,
    run_command,
)
from lg_tv_manager.models import TvInfo

Runner = Callable[[list[str], float], Awaitable[CommandResult]]

APP_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


def parse_app_list(output: str) -> set[str]:
    apps: set[str] = set()
    for line in output.splitlines():
        value = line.strip()
        if not value or value.startswith("[Info]"):
            continue
        if not APP_ID.fullmatch(value):
            raise CommandFailed("unexpected webOS CLI application list")
        apps.add(value)
    return apps


def parse_system_info(output: str, device_name: str) -> TvInfo:
    fields: dict[str, str] = {}
    for line in output.splitlines():
        key, separator, value = line.partition(":")
        if not separator:
            key, separator, value = line.partition("=")
        if separator and key.strip() and value.strip():
            fields[key.strip()] = value.strip()
    normalized = {key.lower().replace(" ", "").replace("_", ""): val for key, val in fields.items()}
    return TvInfo(
        device_name=device_name,
        model_name=normalized.get("modelname") or normalized.get("model"),
        webos_version=normalized.get("webosversion") or normalized.get("webosrelease"),
        firmware_version=normalized.get("firmwareversion") or normalized.get("swversion"),
        raw_fields=fields,
    )


class WebOsCli:
    def __init__(self, device_name: str, timeout: float, runner: Runner = run_command):
        self.device_name = device_name
        self.timeout = timeout
        self.runner = runner

    async def system_info(self) -> TvInfo:
        result = await self.runner(
            ["ares-device", "--device", self.device_name, "--system-info"], self.timeout
        )
        if result.returncode:
            message = result.stderr.lower() + result.stdout.lower()
            if any(
                word in message for word in ("permission denied", "authentication", "passphrase")
            ):
                raise AuthenticationFailure("webOS CLI authentication failed")
            if any(
                word in message
                for word in (
                    "econnrefused",
                    "timed out",
                    "unreachable",
                    "offline",
                    "could not connect",
                    "connection refused",
                )
            ):
                raise ConnectionFailure("TV connection unavailable")
            raise CommandFailed("webOS CLI system-info failed")
        if not result.stdout.strip():
            raise CommandFailed("webOS CLI returned empty system info")
        return parse_system_info(result.stdout, self.device_name)

    async def _invoke(self, executable: str, *args: str) -> str:
        result = await self.runner([executable, "--device", self.device_name, *args], self.timeout)
        if result.returncode:
            message = (result.stderr + result.stdout).lower()
            if any(
                word in message for word in ("permission denied", "authentication", "passphrase")
            ):
                raise AuthenticationFailure("webOS CLI authentication failed")
            if any(
                word in message
                for word in (
                    "econnrefused",
                    "timed out",
                    "unreachable",
                    "offline",
                    "could not connect",
                    "connection refused",
                    "connection closed",
                )
            ):
                raise ConnectionFailure("TV connection unavailable")
            raise CommandFailed("webOS CLI application command failed")
        return result.stdout

    async def installed_apps(self) -> set[str]:
        return parse_app_list(await self._invoke("ares-install", "--list"))

    async def running_apps(self) -> set[str]:
        return parse_app_list(await self._invoke("ares-launch", "--running"))

    async def launch_app(self, app_id: str) -> None:
        await self._invoke("ares-launch", app_id)

    async def close_app(self, app_id: str) -> None:
        await self._invoke("ares-launch", "--close", app_id)

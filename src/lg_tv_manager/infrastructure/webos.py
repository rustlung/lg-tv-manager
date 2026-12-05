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

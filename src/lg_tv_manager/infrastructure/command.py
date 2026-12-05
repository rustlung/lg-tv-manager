import asyncio
import os
import shutil
from dataclasses import dataclass
from pathlib import Path


class CommandError(Exception):
    """Base error with safe, nonsecret text."""


class ConnectionFailure(CommandError):
    pass


class AuthenticationFailure(CommandError):
    pass


class CommandTimeout(CommandError):
    pass


class ExecutableMissing(CommandError):
    pass


class CommandFailed(CommandError):
    pass


@dataclass(frozen=True)
class CommandResult:
    stdout: str
    stderr: str
    returncode: int


async def run_command(argv: list[str], timeout: float) -> CommandResult:
    if os.name == "nt" and argv[0] == "ares-device":
        wrapper = shutil.which("ares-device.cmd")
        if wrapper is None:
            raise ExecutableMissing("required executable is unavailable")
        entry = (
            Path(wrapper).parent
            / "node_modules"
            / "@webos-tools"
            / "cli"
            / "bin"
            / "ares-device.js"
        )
        if not entry.is_file():
            raise ExecutableMissing("webOS CLI entry point is unavailable")
        argv = ["node", str(entry), *argv[1:]]
    try:
        process = await asyncio.create_subprocess_exec(
            *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
    except FileNotFoundError as exc:
        raise ExecutableMissing("required executable is unavailable") from exc
    except OSError as exc:
        raise ConnectionFailure("could not start external command") from exc
    try:
        out, err = await asyncio.wait_for(process.communicate(), timeout)
    except TimeoutError as exc:
        process.kill()
        await process.communicate()
        raise CommandTimeout("external command timed out") from exc
    return CommandResult(
        out.decode(errors="replace"), err.decode(errors="replace"), process.returncode
    )

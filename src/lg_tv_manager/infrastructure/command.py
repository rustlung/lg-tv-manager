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
    if os.name == "nt" and argv[0] in {"ares-device", "ares-install", "ares-launch"}:
        wrapper = shutil.which(f"{argv[0]}.cmd")
        if wrapper is None:
            raise ExecutableMissing("required executable is unavailable")
        entry = (
            Path(wrapper).parent / "node_modules" / "@webos-tools" / "cli" / "bin" / f"{argv[0]}.js"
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


async def run_bounded_command(
    argv: list[str], timeout: float, stdout_limit: int = 1024, stderr_limit: int = 8192
) -> CommandResult:
    """Capture only bounded diagnostic output and terminate on excess or timeout."""
    try:
        process = await asyncio.create_subprocess_exec(
            *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
    except FileNotFoundError as exc:
        raise ExecutableMissing("required executable is unavailable") from exc

    async def read_bounded(stream, limit):
        result = bytearray()
        while chunk := await stream.read(min(2048, limit + 1 - len(result))):
            result.extend(chunk)
            if len(result) > limit:
                process.kill()
                raise CommandFailed("diagnostic output too large")
        return bytes(result)

    tasks = [
        asyncio.create_task(read_bounded(process.stdout, stdout_limit)),
        asyncio.create_task(read_bounded(process.stderr, stderr_limit)),
        asyncio.create_task(process.wait()),
    ]
    try:
        out, err, _ = await asyncio.wait_for(asyncio.gather(*tasks), timeout)
        return CommandResult(out.decode("latin1"), err.decode("latin1"), process.returncode)
    except TimeoutError as exc:
        raise CommandTimeout("external command timed out") from exc
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await process.wait()

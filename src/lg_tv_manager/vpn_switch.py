"""Host-side VPN activation. Only fixed Xray commands; no HTTP or Docker access in TV Manager."""

import argparse
import json
import os
import re
import subprocess
import tempfile
import time
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path

from lg_tv_manager.vpn_profiles import config_checksum
from lg_tv_manager.vpn_store import current_manifest

HEX32 = re.compile(r"[0-9a-f]{32}\Z")
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
Run = Callable[[list[str], Path, int], bool]


def run_fixed(argv: list[str], cwd: Path, timeout: int) -> bool:
    try:
        return (
            subprocess.run(
                argv, cwd=cwd, timeout=timeout, capture_output=True, check=False
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


@contextmanager
def operation_lock(root: Path):
    with (root / ".update.lock").open("a+b") as stream:
        if os.name == "posix":
            import fcntl

            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
                return
        else:
            import msvcrt

            stream.seek(0)
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                yield False
                return
        try:
            yield True
        finally:
            if os.name == "posix":
                fcntl.flock(stream, fcntl.LOCK_UN)
            else:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)


def _atomic_bytes(path: Path, data: bytes) -> None:
    fd, name = tempfile.mkstemp(prefix=".vpn-", dir=path.parent)
    try:
        os.fchmod(fd, 0o600) if os.name == "posix" else None
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def _json(path: Path) -> dict:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("unsafe input file")
    if os.name == "posix" and path.stat().st_uid != os.getuid():
        raise ValueError("input owner mismatch")
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise ValueError("configuration must be an object")
    return value


def _result(code: str, **fields) -> dict:
    return {"code": code, **fields}


def _probe(root: Path, run: Run, sleep: Callable[[float], None]) -> bool:
    argv = [
        "curl",
        "--silent",
        "--fail",
        "--proxy",
        "socks5h://127.0.0.1:18088",
        "--connect-timeout",
        "5",
        "--max-time",
        "15",
        "https://api.service-kp.com/",
        "-o",
        "/dev/null",
    ]
    for attempt in range(3):
        if run(argv, root, 20):
            return True
        if attempt < 2:
            sleep(2)
    return False


def _restart(root: Path, run: Run) -> bool:
    return run(["docker", "compose", "restart", "xray"], root, 90)


def _rollback(root: Path, run: Run, sleep: Callable[[float], None]) -> dict:
    config = root / "config"
    backup = config / "previous.json"
    try:
        if backup.is_symlink() or not backup.is_file():
            raise OSError("unsafe backup")
        _atomic_bytes(config / "config.json", backup.read_bytes())
    except OSError:
        return _result("restore_failed", file_restored=False, connection_restored=False)
    if not _restart(root, run):
        return _result("restore_failed", file_restored=True, connection_restored=False)
    if not _probe(root, run, sleep):
        return _result(
            "restored_connection_unavailable", file_restored=True, connection_restored=False
        )
    return _result("connection_failed_rolled_back", file_restored=True, connection_restored=True)


def recover_locked(root: Path, run: Run = run_fixed, sleep=time.sleep) -> dict:
    journal = root / "config" / ".switch-state.json"
    if not journal.exists():
        return _result("no_recovery_needed")
    try:
        state = _json(journal)
        if state.get("version") != 1 or state.get("phase") not in {
            "prepared",
            "activated",
            "checking",
            "rollback",
        }:
            return _result("restore_failed", file_restored=False, connection_restored=False)
        result = _rollback(root, run, sleep)
        if result["code"] == "connection_failed_rolled_back":
            journal.unlink()
        return result
    except (OSError, ValueError, json.JSONDecodeError):
        return _result("restore_failed", file_restored=False, connection_restored=False)


def recover(root: Path, run: Run = run_fixed, sleep=time.sleep) -> dict:
    root = root.resolve()
    with operation_lock(root) as acquired:
        return recover_locked(root, run, sleep) if acquired else _result("busy")


def switch(root: Path, kind: str, identity: str, run: Run = run_fixed, sleep=time.sleep) -> dict:
    root = root.resolve()
    if kind == "profile" and not HEX64.fullmatch(identity):
        return _result("invalid_input")
    if kind == "upload" and not HEX32.fullmatch(identity):
        return _result("invalid_input")
    if kind not in {"profile", "upload"}:
        return _result("invalid_input")
    with operation_lock(root) as acquired:
        if not acquired:
            return _result("busy")
        pending = recover_locked(root, run, sleep)
        if pending["code"] not in {"no_recovery_needed", "connection_failed_rolled_back"}:
            return pending
        config_dir = root / "config"
        incoming = root / "profile-incoming" / f"switch-{identity}.json"
        try:
            if kind == "upload" and incoming.parent.is_symlink():
                return _result("invalid_input")
            if kind == "profile":
                store = root / "profile-store"
                manifest = current_manifest(store)
                entry = next(
                    (p for p in (manifest or {}).get("profiles", []) if p.get("id") == identity),
                    None,
                )
                if entry is None:
                    return _result("profile_not_found")
                pointer = json.loads((store / "current.json").read_text(encoding="utf-8"))
                generation = pointer["generation"]
                if not HEX32.fullmatch(generation):
                    return _result("invalid_input")
                candidate = _json(
                    store / "generations" / generation / "configs" / f"{identity}.json"
                )
                if config_checksum(candidate) != entry["checksum"]:
                    return _result("invalid_input")
            else:
                candidate = _json(incoming)
            current_path = config_dir / "config.json"
            current = _json(current_path)
            if config_checksum(current) == config_checksum(candidate):
                return _result("already_active", connection_verified=False)
            # Only now does the shared candidate path become writable.
            _atomic_bytes(config_dir / "candidate.json", json.dumps(candidate).encode())
            if not run(
                [
                    "docker",
                    "compose",
                    "run",
                    "--rm",
                    "--no-deps",
                    "-T",
                    "xray",
                    "run",
                    "-test",
                    "-config",
                    "/etc/xray/candidate.json",
                ],
                root,
                90,
            ):
                return _result("validation_failed")
            _atomic_bytes(config_dir / "previous.json", current_path.read_bytes())
            journal = config_dir / ".switch-state.json"
            _atomic_bytes(journal, b'{"version":1,"phase":"prepared"}')
            _atomic_bytes(current_path, (config_dir / "candidate.json").read_bytes())
            _atomic_bytes(journal, b'{"version":1,"phase":"activated"}')
            if not _restart(root, run):
                failure = "activation_failed"
            else:
                _atomic_bytes(journal, b'{"version":1,"phase":"checking"}')
                if _probe(root, run, sleep):
                    journal.unlink()
                    return _result("switched", connection_verified=True)
                failure = "connection_failed"
            _atomic_bytes(journal, b'{"version":1,"phase":"rollback"}')
            rollback = _rollback(root, run, sleep)
            if rollback["code"] == "connection_failed_rolled_back":
                journal.unlink()
            return _result(failure, rollback=rollback)
        except (ValueError, KeyError, json.JSONDecodeError):
            return _result("invalid_input")
        except OSError:
            return _result("internal_error")
        finally:
            (config_dir / "candidate.json").unlink(missing_ok=True)
            if kind == "upload":
                incoming.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["profile", "upload", "recover"])
    parser.add_argument("identity", nargs="?")
    parser.add_argument("--root", type=Path, default=Path.home() / "services" / "tv-vpn")
    args = parser.parse_args()
    result = (
        recover(args.root)
        if args.action == "recover"
        else switch(args.root, args.action, args.identity or "")
    )
    print(json.dumps(result, ensure_ascii=False))
    if result["code"] not in {
        "switched",
        "already_active",
        "no_recovery_needed",
        "connection_failed_rolled_back",
    }:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

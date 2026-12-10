#!/usr/bin/env python3
"""Run the existing renewal script and publish a small status for LG TV Manager."""

import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path


def utc_now():
    return datetime.now(UTC).isoformat(timespec="seconds")


def previous_success(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        value = data.get("last_success_at")
        if data.get("version") == 1 and isinstance(value, str):
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is not None:
                return value
    except (OSError, ValueError, AttributeError):
        pass
    return None


def run(script, state_dir, cache_marker="", ssh_marker="", shell="/bin/sh"):
    path = state_dir / "state.json"
    old_success = previous_success(path)
    found_success = False
    found_failure = False
    cache_seen = False
    ssh_seen = False
    try:
        with subprocess.Popen(
            [shell, str(script)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT
        ) as process:
            for raw in process.stdout:
                sys.stdout.buffer.write(raw)
                sys.stdout.buffer.flush()
                line = raw.decode("utf-8", errors="replace")
                cache_seen |= bool(cache_marker and cache_marker in line)
                ssh_seen |= bool(ssh_marker and ssh_marker in line)
                for candidate in re.findall(r"\{[^{}\n]{1,512}\}", line):
                    try:
                        response = json.loads(candidate)
                    except ValueError:
                        continue
                    if isinstance(response, dict) and response.get("result") == "success":
                        found_success = True
                    elif isinstance(response, dict) and "result" in response:
                        found_failure = True
            code = process.wait()
    except OSError:
        print("devmode monitor: renewal script could not start", file=sys.stderr)
        code = 127
    success = code == 0 and found_success and not found_failure
    now = utc_now()
    source = "unknown"
    if cache_seen != ssh_seen:
        source = "cache" if cache_seen else "ssh"
    error_code = None
    if not success:
        if code:
            error_code = "script_failed"
        elif found_failure:
            error_code = "service_failed"
        else:
            error_code = "invalid_response"
    status = {
        "version": 1,
        "last_attempt_at": now,
        "last_result": "success" if success else "error",
        "error_code": error_code,
        "last_success_at": now if success else old_success,
        "token_source": source,
    }
    try:
        state_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=state_dir, prefix=".state-", delete=False
        ) as stream:
            temporary = Path(stream.name)
            json.dump(status, stream, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o644)
        os.replace(temporary, path)
    except OSError:
        print("devmode monitor: state write failed", file=sys.stderr)
        if "temporary" in locals():
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
    return code


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: renew-devmode-monitor.py SCRIPT STATE_DIRECTORY")
    raise SystemExit(
        run(
            Path(sys.argv[1]), Path(sys.argv[2]),
            os.environ.get("WEBOS_DEVMODE_CACHE_MARKER", ""),
            os.environ.get("WEBOS_DEVMODE_SSH_MARKER", ""),
        )
    )

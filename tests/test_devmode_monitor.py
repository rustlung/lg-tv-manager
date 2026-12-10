import json
import runpy
import shutil
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from lg_tv_manager.config import Settings
from lg_tv_manager.devmode_monitor import read_devmode_status
from lg_tv_manager.main import create_app

WRAPPER = Path(__file__).parents[1] / "tools" / "renew-devmode-monitor.py"


def synthetic_attempt(tmp_path, output, exit_code, cache_marker="", ssh_marker=""):
    script = tmp_path / "synthetic.py"
    script.write_text(
        f"import sys\nprint({output!r})\nsys.exit({exit_code})\n", encoding="utf-8"
    )
    state_dir = tmp_path / "state"
    wrapper = runpy.run_path(str(WRAPPER))
    code = wrapper["run"](script, state_dir, cache_marker, ssh_marker, shell=sys.executable)
    return code, json.loads((state_dir / "state.json").read_text(encoding="utf-8"))


def test_success_cache_failure_and_secret_filter(tmp_path):
    secret = "SYNTHETIC_SECRET_TOKEN"
    code, first = synthetic_attempt(
        tmp_path, f"SSH token acquired {secret}\n{{\"result\":\"success\"}}", 0,
        ssh_marker="SSH token acquired",
    )
    assert code == 0
    assert first["last_result"] == "success"
    assert first["token_source"] == "ssh"
    assert secret not in json.dumps(first)

    code, cached = synthetic_attempt(
        tmp_path, f"Using cached token {secret}\n{{\"result\":\"success\"}}", 0,
        cache_marker="Using cached token",
    )
    assert code == 0
    assert cached["last_result"] == "success"
    assert cached["token_source"] == "cache"
    assert secret not in json.dumps(cached)

    code, failed = synthetic_attempt(tmp_path, '{"result":"error"}', 1)
    assert code == 1
    assert failed["last_result"] == "error"
    assert failed["error_code"] == "script_failed"
    assert failed["last_success_at"] == cached["last_success_at"]


def test_missing_corrupt_stale_and_api(tmp_path):
    path = tmp_path / "state.json"
    now = datetime.now(UTC)
    assert read_devmode_status(True, path, "12:00", 36, now).state == "unavailable"
    path.write_text("{broken", encoding="utf-8")
    assert read_devmode_status(True, path, "12:00", 36, now).state == "unavailable"
    old = (now - timedelta(hours=40)).isoformat()
    state = {
        "version": 1, "last_attempt_at": old, "last_result": "success",
        "error_code": None, "last_success_at": old, "token_source": "unknown",
    }
    path.write_text(json.dumps({**state, "session_token": "SYNTHETIC_SECRET"}), encoding="utf-8")
    assert read_devmode_status(True, path, "12:00", 36, now).state == "unavailable"
    path.write_text(json.dumps(state), encoding="utf-8")
    assert read_devmode_status(True, path, "12:00", 36, now).state == "stale"
    settings = Settings(
        _env_file=None, devmode_monitor_enabled=True, devmode_state_path=path,
        devmode_schedule="12:00",
    )
    with TestClient(create_app(settings)) as client:
        response = client.get("/api/v1/devmode/renewal")
        assert response.status_code == 200
        data = response.json()
        assert data["state"] == "stale"
        assert data["remaining_seconds"] is None
        assert data["token_source"] == "unknown"
        assert data["schedule"] == "12:00"
        assert "session_token" not in data


def test_success_response_requires_zero_exit(tmp_path):
    code, result = synthetic_attempt(tmp_path, '{"result":"success"}', 1)
    assert code == 1
    assert result["last_result"] == "error"
    assert result["error_code"] == "script_failed"


def test_state_write_failure_does_not_change_renewal_result(tmp_path):
    script = tmp_path / "synthetic.py"
    script.write_text('print(\'{"result":"success"}\')\n', encoding="utf-8")
    invalid_dir = tmp_path / "file-instead-of-directory"
    invalid_dir.write_text("x", encoding="utf-8")
    wrapper = runpy.run_path(str(WRAPPER))
    assert wrapper["run"](script, invalid_dir, shell=sys.executable) == 0


def test_devmode_frontend():
    node = shutil.which("node")
    if node is None:
        return
    result = subprocess.run(
        [node, str(Path(__file__).with_name("devmode_ui.cjs"))],
        capture_output=True, text=True, timeout=15, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr

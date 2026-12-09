import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from runpy import run_path

import pytest
from fastapi.testclient import TestClient

from lg_tv_manager.config import Settings
from lg_tv_manager.main import create_app


def test_network_page_and_existing_navigation():
    settings = Settings(_env_file=None, metrics_interval_seconds=7, history_retention_seconds=1800)
    with TestClient(create_app(settings)) as client:
        response = client.get("/")
        assert response.status_code == 200
        html = response.text
        for tab in ("home", "resources", "network", "vpn", "settings"):
            assert f'data-tab="{tab}"' in html
            assert f'id="panel-{tab}"' in html
        for marker in (
            "network-details", "network-vpn-details", "chart-network-traffic",
            "diagnostics-check", "diagnostics-state", "diagnostics-https-body",
            "speed-quick", "speed-extended", "speed-results", "speed-empty",
        ):
            assert f'id="{marker}"' in html
        assert 'rel="icon"' in html
        for asset in (
            "style.css", "app.js", "charts.js", "diagnostics.js", "speed-test.js", "favicon.svg"
        ):
            assert client.get(f"/static/{asset}").status_code == 200
        assert client.get("/healthz").json() == {"status": "ok"}


def test_network_frontend_partial_error_and_history():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is unavailable")
    script = Path(__file__).with_name("network_ui.cjs")
    result = subprocess.run(
        [node, str(script)], capture_output=True, text=True, timeout=15, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_active_diagnostics_frontend():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is unavailable")
    script = Path(__file__).with_name("diagnostics_ui.cjs")
    result = subprocess.run(
        [node, str(script)], capture_output=True, text=True, timeout=15, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_speed_test_frontend():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is unavailable")
    script = Path(__file__).with_name("speed_test_ui.cjs")
    result = subprocess.run(
        [node, str(script)], capture_output=True, text=True, timeout=15, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_visual_fixture_has_regular_samples_and_an_intentional_gap():
    fixture = run_path(str(Path(__file__).with_name("network_visual_fixture.py")))
    points = fixture["history"]()["points"]
    assert len(points) > 300
    assert sum(point["state"] is None for point in points) == 1
    valid = [
        datetime.fromisoformat(point["timestamp"])
        for point in points
        if point["state"] == "online"
    ]
    gaps = [
        (later - earlier).total_seconds()
        for earlier, later in zip(valid, valid[1:], strict=False)
    ]
    assert set(gap for gap in gaps if gap <= 12.5) == {5}
    assert len([gap for gap in gaps if gap > 12.5]) == 1

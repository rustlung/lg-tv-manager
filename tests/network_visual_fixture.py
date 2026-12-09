"""Local-only browser fixture for the network page; never contacts a TV."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

root = Path(__file__).resolve().parents[1] / "src" / "lg_tv_manager"
app = FastAPI()
app.mount("/static", StaticFiles(directory=root / "static"), name="static")
templates = Jinja2Templates(directory=root / "templates")
diagnostic_calls = 0
diagnostic_started = None
diagnostic_id = "a" * 32
speed_calls = 0
speed_started = None
speed_mode = "quick"
speed_id = "b" * 32


@app.get("/")
def index(request: Request):
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "refresh_ms": 5000,
            "refresh_seconds": "5",
            "history_seconds": 1800,
            "history_label": "30 мин",
            "tv_host": "192.0.2.10",
            "app_version": "test fixture",
        },
    )


@app.get("/network", response_class=HTMLResponse)
def network_page(request: Request):
    html = index(request).body.decode()
    return html.replace(
        "</body>",
        "<script>window.addEventListener('load', () => "
        "setTimeout(() => document.querySelector('[data-tab=network]').click(), 100))</script>"
        "</body>",
    )


@app.get("/api/v1/tv/status")
def status():
    return {"state": "online", "info": {"model_name": "Test TV"}}


@app.get("/api/v1/tv/metrics")
def metrics():
    return {
        "state": "online", "is_fresh": True, "collected_at": datetime.now(UTC).isoformat(),
        "network": {
            "interface": "wlan0", "gateway_ipv4": "192.0.2.1", "wifi_signal_dbm": -52,
            "wifi_noise_dbm": -90, "wifi_snr_db": 38, "rx_errors": 0, "rx_dropped": 2,
            "tx_errors": 0, "tx_dropped": 0, "rx_bytes_per_second": 500000,
            "tx_bytes_per_second": 125000,
        },
    }


@app.get("/api/v1/tv/metrics/history")
def history():
    now = datetime.now(UTC)
    points = []
    for seconds_ago in range(29 * 60, -1, -5):
        timestamp = (now - timedelta(seconds=seconds_ago)).isoformat()
        if 11 * 60 < seconds_ago < 14 * 60:
            if seconds_ago == 12 * 60:
                points.append({"timestamp": timestamp, "state": None})
            continue
        sample = seconds_ago // 5
        points.append({
            "timestamp": timestamp,
            "state": "online",
            "network": {
                "rx_bytes_per_second": 180000 + (sample % 24) * 15000 + (sample // 24 % 3) * 55000,
                "tx_bytes_per_second": 60000 + (sample % 18) * 4500 + (sample // 18 % 3) * 18000,
            },
        })
    return {"points": points}


@app.get("/api/v1/vpn/status")
def vpn_status():
    return {"controller_available": True, "vpn": {"active_state": "known",
            "active_profile_ids": ["test"], "xray_running": True, "proxy_reachable": True}}


@app.get("/api/v1/vpn/profiles")
def vpn_profiles():
    return {"profiles": [{"id": "test", "name": "Тестовый профиль"}]}


@app.get("/api/v1/tv/apps")
def apps():
    return {"apps": []}


def diagnostic_results():
    checked_at = datetime.now(UTC).isoformat()

    def item(source, kind, target, reachable=True, code=None, error=None):
        return {
            "source": source, "kind": kind, "target": target, "checked_at": checked_at,
            "reachable": reachable, "http_status": code, "error": error,
            "dns_ms": 8.5 if kind == "https" and source != "server_vpn" else None,
            "tcp_ms": 21.3 if kind == "https" and source != "server_vpn" else None,
            "tls_ms": 45.2 if kind == "https" and source != "server_vpn" else None,
            "ttfb_ms": 64.8 if kind == "https" and source != "server_vpn" else None,
            "total_ms": 188.4 if kind == "https" and reachable else None,
        }

    results = [item("server_direct", "icmp", "tv"),
               item("server_direct", "dns", "internet"), item("tv", "dns", "internet")]
    for source in ("server_direct", "server_vpn", "tv"):
        for target in ("internet", "kinopub", "twitch", "youtube", "google"):
            failed = source == "tv" and target == "youtube"
            results.append(item(source, "https", target, not failed,
                                None if failed else 401 if target == "twitch" else 200,
                                "timeout" if failed else None))
    return results


@app.post("/api/v1/tv/diagnostics")
def start_diagnostics():
    global diagnostic_calls, diagnostic_started
    diagnostic_calls = 0
    diagnostic_started = datetime.now(UTC)
    return JSONResponse(status_code=202, content={
        "id": diagnostic_id, "state": "running", "started_at": diagnostic_started.isoformat(),
        "finished_at": None, "results": [], "route_consistent": None,
    })


@app.get("/api/v1/tv/diagnostics/{operation_id}")
def diagnostics_status(operation_id: str):
    global diagnostic_calls
    if operation_id != diagnostic_id or diagnostic_started is None:
        return JSONResponse(status_code=404, content={"error": {"code": "operation_not_found"}})
    diagnostic_calls += 1
    results = diagnostic_results()
    finished = diagnostic_calls >= 2
    return {
        "id": diagnostic_id, "state": "finished" if finished else "running",
        "started_at": diagnostic_started.isoformat(),
        "finished_at": datetime.now(UTC).isoformat() if finished else None,
        "results": results if finished else results[:6],
        "route_consistent": False if finished else None,
    }


def speed_results(mode: str):
    size = 10_000_000 if mode == "quick" else 50_000_000
    return [
        {"source": source, "status": "success", "error": None,
         "requested_bytes": size, "downloaded_bytes": size, "http_status": 200,
         "total_ms": total, "ttfb_ms": ttfb, "average_mbps": average,
         "transfer_mbps": transfer, "colo": colo}
        for source, total, ttfb, average, transfer, colo in (
            ("server_direct", 580, 40, 137.91, 148.15, "ARN"),
            ("server_vpn", 5100, 130, 15.69, 16.10, "AMS"),
            ("tv", 3277, 210, 24.41, 26.08, "AMS"),
        )
    ]


@app.post("/api/v1/tv/speed-test")
async def start_speed_test(request: Request):
    global speed_calls, speed_started, speed_mode
    speed_mode = (await request.json())["mode"]
    speed_calls = 0
    speed_started = datetime.now(UTC)
    return JSONResponse(status_code=202, content={
        "id": speed_id, "mode": speed_mode, "state": "running",
        "started_at": speed_started.isoformat(), "finished_at": None,
        "results": [], "route_consistent": None,
    })


@app.get("/api/v1/tv/speed-test/{operation_id}")
def speed_status(operation_id: str):
    global speed_calls
    if operation_id != speed_id or speed_started is None:
        return JSONResponse(status_code=404, content={"error": {"code": "operation_not_found"}})
    speed_calls += 1
    finished = speed_calls >= 3
    return {
        "id": speed_id, "mode": speed_mode,
        "state": "finished" if finished else "running",
        "started_at": speed_started.isoformat(),
        "finished_at": datetime.now(UTC).isoformat() if finished else None,
        "results": speed_results(speed_mode)[:speed_calls],
        "route_consistent": True if finished else None,
    }


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=18765, log_level="warning")

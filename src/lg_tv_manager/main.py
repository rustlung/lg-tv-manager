from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from lg_tv_manager.config import Settings
from lg_tv_manager.infrastructure.ssh import SshDiagnostics
from lg_tv_manager.infrastructure.webos import WebOsCli
from lg_tv_manager.metrics import HistoryResponse, MetricsResponse, ProcessesResponse
from lg_tv_manager.services.monitor import MonitorService
from lg_tv_manager.services.tv import TvService

PACKAGE_DIR = Path(__file__).parent


def create_app(
    settings: Settings | None = None,
    tv_service: TvService | None = None,
    monitor_service: MonitorService | None = None,
) -> FastAPI:
    settings = settings or Settings()
    if monitor_service is None:
        diagnostics = None
        if settings.tv_ssh_key_path and settings.tv_ssh_known_hosts_path:
            diagnostics = SshDiagnostics(
                settings.tv_host,
                settings.tv_ssh_port,
                settings.tv_ssh_user,
                settings.tv_ssh_key_path,
                settings.tv_ssh_known_hosts_path,
                settings.connect_timeout_seconds,
                settings.command_timeout_seconds,
                legacy_rsa=settings.tv_ssh_legacy_rsa,
            )
        monitor_service = MonitorService(diagnostics, settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        try:
            yield
        finally:
            await monitor_service.close()

    app = FastAPI(title="LG TV Manager", lifespan=lifespan)
    app.state.monitor_service = monitor_service
    app.state.tv_service = tv_service or TvService(
        WebOsCli(settings.webos_device_name, settings.command_timeout_seconds)
    )
    app.mount("/static", StaticFiles(directory=PACKAGE_DIR / "static"), name="static")
    templates = Jinja2Templates(directory=PACKAGE_DIR / "templates")

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/v1/tv/status")
    async def status(request: Request):
        return await request.app.state.tv_service.status()

    @app.get("/api/v1/tv/info")
    async def info(request: Request):
        return await request.app.state.tv_service.status()

    @app.get("/api/v1/tv/metrics", response_model=MetricsResponse)
    async def metrics(request: Request):
        return await request.app.state.monitor_service.metrics()

    @app.get("/api/v1/tv/processes", response_model=ProcessesResponse)
    async def processes(request: Request):
        return await request.app.state.monitor_service.processes()

    @app.get("/api/v1/tv/metrics/history", response_model=HistoryResponse)
    async def history(request: Request):
        return await request.app.state.monitor_service.history_response()

    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request):
        return templates.TemplateResponse(
            request, "index.html", {"refresh_ms": int(settings.metrics_interval_seconds * 1000)}
        )

    return app


app = create_app()

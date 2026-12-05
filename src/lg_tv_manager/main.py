from contextlib import asynccontextmanager
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from lg_tv_manager.config import Settings
from lg_tv_manager.infrastructure.ssh import SshDiagnostics
from lg_tv_manager.infrastructure.webos import WebOsCli
from lg_tv_manager.metrics import HistoryResponse, MetricsResponse, ProcessesResponse
from lg_tv_manager.services.apps import (
    AppOperationError,
    AppService,
    AppsResponse,
    ErrorDetail,
    ErrorResponse,
    OperationResponse,
)
from lg_tv_manager.services.monitor import MonitorService
from lg_tv_manager.services.tv import TvService

PACKAGE_DIR = Path(__file__).parent


def create_app(
    settings: Settings | None = None,
    tv_service: TvService | None = None,
    monitor_service: MonitorService | None = None,
    app_service: AppService | None = None,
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
    cli = WebOsCli(settings.webos_device_name, settings.command_timeout_seconds)
    app.state.tv_service = tv_service or TvService(cli)
    app.state.app_service = app_service or AppService(cli, settings.managed_apps, monitor_service)
    app.mount("/static", StaticFiles(directory=PACKAGE_DIR / "static"), name="static")
    templates = Jinja2Templates(directory=PACKAGE_DIR / "templates")

    @app.exception_handler(AppOperationError)
    async def app_error(_: Request, exc: AppOperationError):
        return JSONResponse(
            status_code=exc.status,
            content=ErrorResponse(
                error=ErrorDetail(code=exc.code, message=exc.detail)
            ).model_dump(),
        )

    def check_write_request(request: Request) -> None:
        host = request.url.hostname
        if host not in {"localhost", "127.0.0.1", "::1"}:
            raise AppOperationError("forbidden_origin", "Доступ разрешён только с loopback", 403)
        if request.headers.get("X-LG-TV-Action") != "1":
            raise AppOperationError("forbidden_origin", "Требуется заголовок действия", 403)
        origin = request.headers.get("Origin")
        expected = f"{request.url.scheme}://{request.headers.get('host')}"
        if origin is not None and origin != expected:
            raise AppOperationError("forbidden_origin", "Сторонний источник запроса", 403)
        if request.headers.get("Sec-Fetch-Site") == "cross-site":
            raise AppOperationError("forbidden_origin", "Сторонний источник запроса", 403)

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

    @app.get("/api/v1/tv/apps", response_model=AppsResponse)
    async def apps(request: Request):
        return await request.app.state.app_service.list_apps()

    @app.post("/api/v1/tv/apps/close-all", response_model=OperationResponse)
    async def close_all(request: Request):
        check_write_request(request)
        result = await request.app.state.app_service.operate("close-all")
        if not result.success:
            return JSONResponse(status_code=207, content=result.model_dump(mode="json"))
        return result

    @app.post("/api/v1/tv/apps/{app_id}/launch", response_model=OperationResponse)
    async def launch(request: Request, app_id: str):
        check_write_request(request)
        return await request.app.state.app_service.operate("launch", app_id)

    @app.post("/api/v1/tv/apps/{app_id}/close", response_model=OperationResponse)
    async def close(request: Request, app_id: str):
        check_write_request(request)
        return await request.app.state.app_service.operate("close", app_id)

    @app.post("/api/v1/tv/apps/{app_id}/restart", response_model=OperationResponse)
    async def restart(request: Request, app_id: str):
        check_write_request(request)
        return await request.app.state.app_service.operate("restart", app_id)

    @app.post("/api/v1/tv/apps/{app_id}/switch", response_model=OperationResponse)
    async def switch(request: Request, app_id: str):
        check_write_request(request)
        return await request.app.state.app_service.operate("switch", app_id)

    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request):
        try:
            app_version = version("lg-tv-manager")
        except PackageNotFoundError:
            app_version = "—"
        return templates.TemplateResponse(
            request,
            "index.html",
            {
                "refresh_ms": int(settings.metrics_interval_seconds * 1000),
                "refresh_seconds": f"{settings.metrics_interval_seconds:g}",
                "history_seconds": settings.history_retention_seconds,
                "history_label": (
                    f"{settings.history_retention_seconds // 60} мин"
                    if settings.history_retention_seconds % 60 == 0
                    else f"{settings.history_retention_seconds} с"
                ),
                "tv_host": settings.tv_host,
                "app_version": app_version,
            },
        )

    return app


app = create_app()

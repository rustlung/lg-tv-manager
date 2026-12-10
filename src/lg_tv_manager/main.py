import logging
from contextlib import asynccontextmanager
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, ConfigDict

from lg_tv_manager.active_diagnostics import ActiveDiagnostics
from lg_tv_manager.config import Settings
from lg_tv_manager.devmode_monitor import DevModeStatus, read_devmode_status
from lg_tv_manager.events import EventLog, EventsResponse
from lg_tv_manager.infrastructure.ssh import SshDiagnostics
from lg_tv_manager.infrastructure.webos import WebOsCli
from lg_tv_manager.metrics import HistoryResponse, MetricsResponse, ProcessesResponse
from lg_tv_manager.operation_gate import OperationGate
from lg_tv_manager.security import check_request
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
from lg_tv_manager.speed_test import SpeedTest
from lg_tv_manager.vpn_client import (
    OPERATION_ID,
    VpnOperationResponse,
    VpnProfiles,
    VpnRoutingSettings,
    VpnService,
    VpnSocketClient,
    VpnStatus,
    VpnSwitchRequest,
    VpnSwitchResponse,
    VpnUnavailable,
)

PACKAGE_DIR = Path(__file__).parent


def create_app(
    settings: Settings | None = None,
    tv_service: TvService | None = None,
    monitor_service: MonitorService | None = None,
    app_service: AppService | None = None,
    vpn_service: VpnService | None = None,
    active_service: ActiveDiagnostics | None = None,
    speed_service: SpeedTest | None = None,
) -> FastAPI:
    settings = settings or Settings()
    events = EventLog(settings.event_log_max_records)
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
    if monitor_service is None:
        monitor_service = MonitorService(diagnostics, settings, events)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        service_logger = logging.getLogger("lg_tv_manager")
        service_logger.setLevel(settings.log_level)
        if not service_logger.handlers:
            handler = logging.StreamHandler()
            handler.setFormatter(
                logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
            )
            service_logger.addHandler(handler)
        service_logger.propagate = False
        try:
            yield
        finally:
            await monitor_service.close()
            await app.state.active_service.close()
            await app.state.speed_service.close()

    app = FastAPI(title="LG TV Manager", lifespan=lifespan)

    @app.middleware("http")
    async def local_access(request: Request, call_next):
        denied = check_request(request, settings)
        return denied if denied is not None else await call_next(request)

    app.state.monitor_service = monitor_service
    app.state.events = events
    app.state.vpn_service = vpn_service or VpnService(
        VpnSocketClient(
            settings.vpn_socket_path,
            settings.vpn_connect_timeout_seconds,
            settings.vpn_request_timeout_seconds,
        )
        if settings.vpn_enabled
        else None,
        events,
    )
    gate = OperationGate()
    app.state.active_service = active_service or ActiveDiagnostics(
        diagnostics, app.state.vpn_service, settings.tv_host, gate
    )
    app.state.speed_service = speed_service or SpeedTest(diagnostics, app.state.vpn_service, gate)
    cli = WebOsCli(settings.webos_device_name, settings.command_timeout_seconds)
    app.state.tv_service = tv_service or TvService(cli)
    app.state.app_service = app_service or AppService(
        cli, settings.managed_apps, monitor_service, events
    )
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

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/v1/devmode/renewal", response_model=DevModeStatus)
    async def devmode_renewal():
        return read_devmode_status(
            settings.devmode_monitor_enabled,
            settings.devmode_state_path,
            settings.devmode_schedule,
            settings.devmode_stale_hours,
        )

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

    @app.get("/api/v1/tv/events", response_model=EventsResponse)
    async def recent_events(request: Request):
        return request.app.state.events.recent()

    @app.post("/api/v1/tv/diagnostics")
    async def start_diagnostics(request: Request):
        if request.headers.get("content-length", "0") != "0" or request.headers.get(
            "transfer-encoding"
        ):
            return JSONResponse(
                status_code=422,
                content={
                    "error": {"code": "invalid_request", "message": "Тело запроса не допускается"}
                },
            )
        result, status_code = await request.app.state.active_service.start()
        return JSONResponse(status_code=status_code, content=result)

    class SpeedRequest(BaseModel):
        model_config = ConfigDict(extra="forbid", strict=True)
        mode: Literal["quick", "extended"]

    @app.post("/api/v1/tv/speed-test")
    async def start_speed_test(request: Request, body: SpeedRequest):
        result, status_code = await request.app.state.speed_service.start(body.mode)
        return JSONResponse(status_code=status_code, content=result)

    @app.get("/api/v1/tv/speed-test/{operation_id}")
    async def speed_test_operation(request: Request, operation_id: str):
        if not OPERATION_ID.fullmatch(operation_id):
            return JSONResponse(
                status_code=422,
                content={
                    "error": {
                        "code": "invalid_operation",
                        "message": "Недопустимый идентификатор операции",
                    }
                },
            )
        result = request.app.state.speed_service.status(operation_id)
        if result is None:
            return JSONResponse(
                status_code=404,
                content={
                    "error": {"code": "operation_not_found", "message": "Операция не найдена"}
                },
            )
        return result

    @app.get("/api/v1/tv/diagnostics/{operation_id}")
    async def diagnostic_operation(request: Request, operation_id: str):
        if not OPERATION_ID.fullmatch(operation_id):
            return JSONResponse(
                status_code=422,
                content={
                    "error": {
                        "code": "invalid_operation",
                        "message": "Недопустимый идентификатор операции",
                    }
                },
            )
        result = request.app.state.active_service.status(operation_id)
        if result is None:
            return JSONResponse(
                status_code=404,
                content={
                    "error": {"code": "operation_not_found", "message": "Операция не найдена"}
                },
            )
        return result

    def vpn_error(code: str, status: int) -> JSONResponse:
        messages = {
            "controller_unavailable": "VPN Controller недоступен",
            "busy": "Переключение уже выполняется",
            "profile_not_found": "Профиль не найден",
            "recovery_required": "Требуется восстановление VPN",
            "operation_not_found": "Операция не найдена",
            "invalid_operation": "Недопустимый идентификатор операции",
            "routing_settings_invalid": "Настройки маршрутизации повреждены",
        }
        return JSONResponse(
            status_code=status, content={"error": {"code": code, "message": messages[code]}}
        )

    @app.get("/api/v1/vpn/status", response_model=VpnStatus)
    async def vpn_status(request: Request):
        try:
            return await request.app.state.vpn_service.call("status")
        except VpnUnavailable:
            return VpnStatus(controller_available=False)

    @app.get("/api/v1/vpn/profiles", response_model=VpnProfiles)
    async def vpn_profiles(request: Request):
        try:
            result = await request.app.state.vpn_service.call("profiles")
        except VpnUnavailable:
            return vpn_error("controller_unavailable", 503)
        if result.get("code"):
            return vpn_error("controller_unavailable", 503)
        return result

    @app.get("/api/v1/vpn/routing", response_model=VpnRoutingSettings)
    async def vpn_routing(request: Request):
        try:
            result = await request.app.state.vpn_service.call("routing")
        except VpnUnavailable:
            return vpn_error("controller_unavailable", 503)
        if result.get("code"):
            return vpn_error(
                "routing_settings_invalid"
                if result["code"] == "routing_settings_invalid"
                else "controller_unavailable",
                503,
            )
        return result

    @app.post("/api/v1/vpn/routing", response_model=VpnSwitchResponse)
    async def vpn_set_routing(request: Request, body: VpnRoutingSettings):
        try:
            result = await request.app.state.vpn_service.set_routing(body)
        except VpnUnavailable:
            return vpn_error("controller_unavailable", 503)
        code = result.get("code")
        if code == "accepted":
            return JSONResponse(
                status_code=202, content=VpnSwitchResponse.model_validate(result).model_dump()
            )
        return vpn_error(
            code if code in {"busy", "recovery_required"} else "controller_unavailable",
            409 if code == "busy" else 503,
        )

    @app.post("/api/v1/vpn/switch", response_model=VpnSwitchResponse)
    async def vpn_switch(request: Request, body: VpnSwitchRequest):
        try:
            result = await request.app.state.vpn_service.switch(body.profile_id)
        except VpnUnavailable:
            return vpn_error("controller_unavailable", 503)
        code = result.get("code")
        if code == "accepted":
            return JSONResponse(
                status_code=202, content=VpnSwitchResponse.model_validate(result).model_dump()
            )
        return vpn_error(
            code
            if code in {"busy", "profile_not_found", "recovery_required"}
            else "controller_unavailable",
            {"busy": 409, "profile_not_found": 404}.get(code, 503),
        )

    @app.get("/api/v1/vpn/operations/last", response_model=VpnOperationResponse)
    async def vpn_last_operation(request: Request):
        try:
            return await request.app.state.vpn_service.call("last")
        except VpnUnavailable:
            return vpn_error("controller_unavailable", 503)

    @app.get("/api/v1/vpn/operations/{operation_id}", response_model=VpnOperationResponse)
    async def vpn_operation(request: Request, operation_id: str):
        if not OPERATION_ID.fullmatch(operation_id):
            return vpn_error("invalid_operation", 422)
        try:
            result = await request.app.state.vpn_service.call(
                "operation", operation_id=operation_id
            )
        except VpnUnavailable:
            return vpn_error("controller_unavailable", 503)
        if result.get("code") == "operation_not_found":
            return vpn_error("operation_not_found", 404)
        return result

    @app.post("/api/v1/tv/apps/close-all", response_model=OperationResponse)
    async def close_all(request: Request):
        result = await request.app.state.app_service.operate("close-all")
        if not result.success:
            return JSONResponse(status_code=207, content=result.model_dump(mode="json"))
        return result

    @app.post("/api/v1/tv/apps/{app_id}/launch", response_model=OperationResponse)
    async def launch(request: Request, app_id: str):
        return await request.app.state.app_service.operate("launch", app_id)

    @app.post("/api/v1/tv/apps/{app_id}/close", response_model=OperationResponse)
    async def close(request: Request, app_id: str):
        return await request.app.state.app_service.operate("close", app_id)

    @app.post("/api/v1/tv/apps/{app_id}/restart", response_model=OperationResponse)
    async def restart(request: Request, app_id: str):
        return await request.app.state.app_service.operate("restart", app_id)

    @app.post("/api/v1/tv/apps/{app_id}/switch", response_model=OperationResponse)
    async def switch(request: Request, app_id: str):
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
                "vpn_enabled": settings.vpn_enabled,
            },
        )

    return app


app = create_app()

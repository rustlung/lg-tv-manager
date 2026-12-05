from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from lg_tv_manager.config import Settings
from lg_tv_manager.infrastructure.webos import WebOsCli
from lg_tv_manager.services.tv import TvService

PACKAGE_DIR = Path(__file__).parent


def create_app(settings: Settings | None = None, tv_service: TvService | None = None) -> FastAPI:
    settings = settings or Settings()
    app = FastAPI(title="LG TV Manager")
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

    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request):
        return templates.TemplateResponse(request, "index.html")

    return app


app = create_app()

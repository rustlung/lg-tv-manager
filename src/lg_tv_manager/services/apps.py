import asyncio
import logging
from enum import StrEnum
from typing import Protocol

from pydantic import BaseModel

from lg_tv_manager.events import EventLog
from lg_tv_manager.infrastructure.command import (
    AuthenticationFailure,
    CommandError,
    CommandTimeout,
    ConnectionFailure,
    ExecutableMissing,
)

logger = logging.getLogger(__name__)


class AppState(StrEnum):
    RUNNING = "running"
    STOPPED = "stopped"
    NOT_INSTALLED = "not_installed"
    UNKNOWN = "unknown"
    OFFLINE = "offline"


class AppView(BaseModel):
    app_id: str
    name: str
    manageable: bool = True
    installed: bool | None = None
    running: bool | None = None
    state: AppState


class AppsResponse(BaseModel):
    apps: list[AppView]


class ActionResult(BaseModel):
    app_id: str
    action: str
    success: bool
    detail: str


class OperationResponse(BaseModel):
    success: bool
    results: list[ActionResult]


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorDetail


class AppOperationError(Exception):
    def __init__(self, code: str, detail: str, status: int):
        self.code, self.detail, self.status = code, detail, status
        super().__init__(detail)


class AppsCli(Protocol):
    async def installed_apps(self) -> set[str]: ...
    async def running_apps(self) -> set[str]: ...
    async def launch_app(self, app_id: str) -> None: ...
    async def close_app(self, app_id: str) -> None: ...


def _mapped_error(exc: CommandError) -> AppOperationError:
    if isinstance(exc, ConnectionFailure):
        return AppOperationError("tv_unavailable", "Телевизор недоступен", 503)
    if isinstance(exc, ExecutableMissing):
        return AppOperationError("cli_unavailable", "webOS CLI недоступен", 503)
    if isinstance(exc, CommandTimeout):
        return AppOperationError("command_timeout", "Истекло время выполнения команды", 504)
    if isinstance(exc, AuthenticationFailure):
        return AppOperationError("authentication_failed", "Ошибка аутентификации CLI", 503)
    return AppOperationError("cli_failed", "Команда webOS CLI завершилась с ошибкой", 502)


class AppService:
    def __init__(
        self, cli: AppsCli, registry: dict[str, str], monitor=None, events: EventLog | None = None
    ):
        self.cli, self.registry, self.monitor = cli, dict(registry), monitor
        self.events = events
        self._lock = asyncio.Lock()
        self._cached: AppsResponse | None = None

    def _allowed(self, app_id: str) -> None:
        if app_id not in self.registry:
            raise AppOperationError(
                "unknown_app", "Приложение отсутствует в разрешённом реестре", 404
            )

    async def list_apps(self) -> AppsResponse:
        try:
            installed = await self.cli.installed_apps()
        except ConnectionFailure:
            state = AppState.OFFLINE
            installed = None
        except CommandError:
            state = AppState.UNKNOWN
            installed = None
        else:
            state = None
        running = None
        if installed is not None:
            try:
                running = await self.cli.running_apps()
            except ConnectionFailure:
                state = AppState.OFFLINE
            except CommandError:
                state = AppState.UNKNOWN
        apps = []
        for app_id, name in self.registry.items():
            is_installed = app_id in installed if installed is not None else None
            is_running = app_id in running if running is not None and is_installed else None
            app_state = (
                state
                if state is not None
                else AppState.NOT_INSTALLED
                if not is_installed
                else AppState.RUNNING
                if is_running
                else AppState.STOPPED
            )
            apps.append(
                AppView(
                    app_id=app_id,
                    name=name,
                    manageable=app_state in {AppState.RUNNING, AppState.STOPPED},
                    installed=is_installed,
                    running=is_running,
                    state=app_state,
                )
            )
        self._cached = AppsResponse(apps=apps)
        return self._cached

    async def _state(self) -> tuple[set[str], set[str]]:
        try:
            installed = await self.cli.installed_apps()
            running = await self.cli.running_apps()
        except CommandError as exc:
            raise _mapped_error(exc) from exc
        return installed, running

    async def _confirm(self, app_id: str, expected_running: bool) -> None:
        for attempt in range(3):
            try:
                running = await self.cli.running_apps()
            except CommandError as exc:
                raise _mapped_error(exc) from exc
            if (app_id in running) == expected_running:
                return
            if attempt < 2:
                await asyncio.sleep(0.4)
        raise AppOperationError("unconfirmed", "Изменение состояния не подтверждено", 502)

    async def _close(self, app_id: str, running: set[str]) -> ActionResult:
        if app_id not in running:
            return ActionResult(app_id=app_id, action="close", success=True, detail="Уже закрыто")
        try:
            await self.cli.close_app(app_id)
        except CommandError as exc:
            raise _mapped_error(exc) from exc
        await self._confirm(app_id, False)
        running.discard(app_id)
        return ActionResult(app_id=app_id, action="close", success=True, detail="Закрыто")

    async def _launch(self, app_id: str) -> ActionResult:
        try:
            await self.cli.launch_app(app_id)
        except CommandError as exc:
            raise _mapped_error(exc) from exc
        await self._confirm(app_id, True)
        return ActionResult(app_id=app_id, action="launch", success=True, detail="Запущено")

    async def operate(self, action: str, app_id: str | None = None) -> OperationResponse:
        if app_id is not None:
            self._allowed(app_id)
        if self._lock.locked():
            raise AppOperationError("operation_conflict", "Другая операция уже выполняется", 409)
        async with self._lock:
            results: list[ActionResult] = []
            try:
                installed, running = await self._state()
                if app_id is not None and app_id not in installed:
                    raise AppOperationError("not_installed", "Приложение не установлено", 409)
                if action == "launch":
                    results.append(await self._launch(app_id))
                elif action == "close":
                    results.append(await self._close(app_id, running))
                elif action == "restart":
                    results.append(await self._close(app_id, running))
                    results.append(await self._launch(app_id))
                elif action == "switch":
                    for other in self.registry:
                        if other != app_id and other in running:
                            results.append(await self._close(other, running))
                    results.append(await self._launch(app_id))
                elif action == "close-all":
                    for other in self.registry:
                        if other in running:
                            try:
                                results.append(await self._close(other, running))
                            except AppOperationError as exc:
                                results.append(
                                    ActionResult(
                                        app_id=other,
                                        action="close",
                                        success=False,
                                        detail=exc.detail,
                                    )
                                )
                    if not results:
                        results.append(
                            ActionResult(
                                app_id="",
                                action="close-all",
                                success=True,
                                detail="Нет запущенных управляемых приложений",
                            )
                        )
                else:
                    raise ValueError("unsupported action")
                success = all(r.success for r in results)
                if self.events is not None:
                    self.events.add(
                        action,
                        "success" if success else "partial",
                        app_id,
                        None if success else "Часть приложений не закрыта",
                    )
                else:
                    logger.info("TV app action=%s app_id=%s success=%s", action, app_id, success)
                return OperationResponse(success=success, results=results)
            except AppOperationError as exc:
                if self.events is not None:
                    self.events.add(action, "error", app_id, exc.detail)
                else:
                    logger.warning("TV app action=%s app_id=%s error=%s", action, app_id, exc.code)
                raise
            finally:
                await self.list_apps()
                if self.monitor is not None:
                    try:
                        await self.monitor.refresh_after_action()
                    except Exception:
                        logger.warning("TV metrics refresh after app action failed")

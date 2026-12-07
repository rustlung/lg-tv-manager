import asyncio
import time
from collections import deque
from datetime import UTC, datetime, timedelta
from threading import Lock
from typing import Protocol

from lg_tv_manager.config import Settings
from lg_tv_manager.events import EventLog
from lg_tv_manager.infrastructure.command import (
    AuthenticationFailure,
    CommandError,
    CommandTimeout,
    ConnectionFailure,
    ExecutableMissing,
)
from lg_tv_manager.metrics import (
    ExtendedMetrics,
    HistoryPoint,
    HistoryResponse,
    MetricsResponse,
    NetworkMetrics,
    ProcessesResponse,
)
from lg_tv_manager.models import ConnectionState
from lg_tv_manager.services.network import parse_network, with_rates
from lg_tv_manager.services.parsers import (
    Counters,
    ParseError,
    counter_rates,
    parse_counters,
    parse_sample,
    parse_tv_clock,
)


class Diagnostics(Protocol):
    async def sample(self) -> str: ...
    async def extended(self) -> str: ...


def _safe_error(exc: CommandError | ParseError) -> str:
    if isinstance(exc, ConnectionFailure):
        return "Телевизор недоступен"
    if isinstance(exc, AuthenticationFailure):
        return "Ошибка SSH-аутентификации или проверки хоста"
    if isinstance(exc, CommandTimeout):
        return "Таймаут диагностической команды"
    if isinstance(exc, ExecutableMissing):
        return "SSH-клиент недоступен"
    if isinstance(exc, ParseError):
        return "Некорректный ответ диагностики"
    return "Ошибка диагностической команды"


class HistoryBuffer:
    def __init__(self, retention_seconds: int, max_records: int):
        self.retention = timedelta(seconds=retention_seconds)
        self.points: deque[HistoryPoint] = deque(maxlen=max_records)
        self.lock = Lock()

    def _trim(self, now: datetime) -> None:
        cutoff = now - self.retention
        while self.points and self.points[0].timestamp < cutoff:
            self.points.popleft()

    def append(self, point: HistoryPoint) -> None:
        with self.lock:
            self._trim(point.timestamp)
            self.points.append(point)

    def snapshot(self, now: datetime) -> HistoryResponse:
        with self.lock:
            self._trim(now)
            return HistoryResponse(points=[point.model_copy(deep=True) for point in self.points])

    def update_extended(
        self, timestamp: datetime, extended: ExtendedMetrics, network: NetworkMetrics | None = None
    ) -> None:
        with self.lock:
            for point in reversed(self.points):
                if point.timestamp == timestamp:
                    point.extended = extended
                    point.network = network
                    return


class MonitorService:
    def __init__(
        self, diagnostics: Diagnostics | None, settings: Settings, events: EventLog | None = None
    ):
        self.diagnostics = diagnostics
        self.settings = settings
        self.events = events
        self.history = HistoryBuffer(
            settings.history_retention_seconds, settings.history_max_records
        )
        self._lock = asyncio.Lock()
        self._latest = MetricsResponse(state=ConnectionState.OFFLINE)
        self._processes = []
        self._last_attempt = 0.0
        self._last_access = 0.0
        self._loop_task: asyncio.Task | None = None
        self._extended_task: asyncio.Task | None = None
        self._previous_counters: Counters | None = None
        self._previous_network: tuple[float, NetworkMetrics] | None = None
        self._previous_uptime: float | None = None
        self._closed = False

    async def close(self) -> None:
        self._closed = True
        tasks = [task for task in (self._loop_task, self._extended_task) if task]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def _touch(self) -> None:
        self._last_access = time.monotonic()
        if not self._closed and (self._loop_task is None or self._loop_task.done()):
            self._loop_task = asyncio.create_task(self._poll_loop())

    async def _poll_loop(self) -> None:
        try:
            while not self._closed:
                if time.monotonic() - self._last_access >= self.settings.metrics_idle_seconds:
                    self._previous_network = None
                    self.history.append(HistoryPoint(timestamp=datetime.now(UTC), state=None))
                    return
                await self._refresh_if_due()
                await asyncio.sleep(self.settings.metrics_interval_seconds)
        except asyncio.CancelledError:
            raise

    async def _refresh_if_due(self) -> None:
        async with self._lock:
            now = time.monotonic()
            interval = (
                self.settings.metrics_interval_seconds
                if self._latest.state == ConnectionState.ONLINE
                else self.settings.metrics_retry_seconds
            )
            if now - self._last_attempt < interval:
                return
            self._last_attempt = now
            if self.diagnostics is None:
                self._mark_offline("SSH key and known_hosts paths are not configured")
                return
            try:
                raw = await self.diagnostics.sample()
                ram, swap, processes = parse_sample(raw, self.settings.max_processes)
            except (CommandError, ParseError) as exc:
                self._mark_offline(_safe_error(exc))
                return
            timestamp = datetime.now(UTC)
            previous_state = self._latest.state
            self._latest = MetricsResponse(
                state=ConnectionState.ONLINE,
                collected_at=timestamp,
                is_fresh=True,
                ram=ram,
                swap=swap,
            )
            self._processes = processes
            if self.events is not None and previous_state == ConnectionState.OFFLINE:
                self.events.add("tv_connection", "online")
            self.history.append(
                HistoryPoint(
                    timestamp=timestamp,
                    state=ConnectionState.ONLINE,
                    ram_used_excluding_cache_mib=ram.used_excluding_cache_mib,
                    ram_available_estimate_mib=ram.available_estimate_mib,
                    swap_used_mib=swap.used_mib,
                )
            )
            if self._extended_task is None or self._extended_task.done():
                self._extended_task = asyncio.create_task(self._collect_extended(timestamp))

    def _mark_offline(self, error: str) -> None:
        previous_error = self._latest.error
        previous_state = self._latest.state
        previous_time = self._latest.collected_at
        self._latest = MetricsResponse(
            state=ConnectionState.OFFLINE,
            collected_at=previous_time,
            is_fresh=False,
            error=error,
        )
        self._processes = []
        self._previous_counters = None
        self._previous_network = None
        self._previous_uptime = None
        self.history.append(
            HistoryPoint(timestamp=datetime.now(UTC), state=ConnectionState.OFFLINE)
        )
        if self.events is not None and (
            previous_state != ConnectionState.OFFLINE or previous_error != error
        ):
            self.events.add("tv_connection", "error", detail=error)

    async def _collect_extended(self, timestamp: datetime) -> None:
        try:
            started_at = time.time()
            raw = await self.diagnostics.extended()
            finished_at = time.time()
            measured_at = time.monotonic()
            current = parse_counters(raw, measured_at)
            extended = counter_rates(self._previous_counters, current)
            (extended.uptime_seconds, extended.tv_time_utc, extended.clock_skew_seconds) = (
                parse_tv_clock(raw, started_at, finished_at)
            )
            if (
                self._previous_uptime is not None
                and extended.uptime_seconds is not None
                and extended.uptime_seconds < self._previous_uptime
            ):
                self._previous_network = None
            network = with_rates(
                self._previous_network,
                parse_network(raw),
                measured_at,
                self.settings.metrics_interval_seconds * 2.5,
            )
            self._previous_network = (measured_at, network) if network else None
            self._previous_uptime = extended.uptime_seconds
            self._previous_counters = current
        except (CommandError, ParseError, ValueError):
            self._previous_counters = None
            self._previous_network = None
            return
        if self._latest.collected_at == timestamp and self._latest.state == ConnectionState.ONLINE:
            self._latest.extended = extended
            self._latest.network = network
            self.history.update_extended(timestamp, extended, network)

    async def metrics(self) -> MetricsResponse:
        self._touch()
        await self._refresh_if_due()
        return self._latest.model_copy(deep=True)

    async def processes(self) -> ProcessesResponse:
        self._touch()
        await self._refresh_if_due()
        return ProcessesResponse(
            state=self._latest.state,
            collected_at=self._latest.collected_at,
            is_fresh=self._latest.is_fresh,
            processes=list(self._processes),
        )

    async def history_response(self) -> HistoryResponse:
        self._touch()
        await self._refresh_if_due()
        return self.history.snapshot(datetime.now(UTC))

    async def refresh_after_action(self) -> None:
        self._touch()
        self._last_attempt = 0.0
        await self._refresh_if_due()

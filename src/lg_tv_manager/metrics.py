from datetime import datetime

from pydantic import BaseModel

from lg_tv_manager.models import ConnectionState


class RamMetrics(BaseModel):
    total_mib: int
    used_mib: int
    free_mib: int
    buffers_mib: int
    cached_mib: int
    used_excluding_cache_mib: int
    available_estimate_mib: int
    used_excluding_cache_percent: float


class SwapMetrics(BaseModel):
    total_mib: int
    used_mib: int
    free_mib: int
    used_percent: float | None


class ProcessMetrics(BaseModel):
    pid: int
    name: str
    rss_kib: int
    vsz_kib: int
    rss_of_total_ram_percent: float


class ExtendedMetrics(BaseModel):
    swap_in_kib_per_second: float | None = None
    swap_out_kib_per_second: float | None = None
    cpu_percent: float | None = None
    io_wait_percent: float | None = None
    uptime_seconds: float | None = None
    tv_time_utc: datetime | None = None
    clock_skew_seconds: float | None = None


class MetricsResponse(BaseModel):
    state: ConnectionState
    collected_at: datetime | None = None
    is_fresh: bool = False
    ram: RamMetrics | None = None
    swap: SwapMetrics | None = None
    extended: ExtendedMetrics = ExtendedMetrics()
    error: str | None = None


class ProcessesResponse(BaseModel):
    state: ConnectionState
    collected_at: datetime | None = None
    is_fresh: bool = False
    processes: list[ProcessMetrics] = []


class HistoryPoint(BaseModel):
    timestamp: datetime
    state: ConnectionState | None  # null marks an idle polling gap
    ram_used_excluding_cache_mib: int | None = None
    ram_available_estimate_mib: int | None = None
    swap_used_mib: int | None = None
    extended: ExtendedMetrics = ExtendedMetrics()


class HistoryResponse(BaseModel):
    points: list[HistoryPoint]

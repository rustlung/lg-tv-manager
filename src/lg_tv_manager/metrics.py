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


class NetworkMetrics(BaseModel):
    interface: str | None = None
    operstate: str | None = None
    carrier: bool | None = None
    mtu: int | None = None
    gateway_ipv4: str | None = None
    rx_bytes: int | None = None
    tx_bytes: int | None = None
    rx_packets: int | None = None
    tx_packets: int | None = None
    rx_errors: int | None = None
    tx_errors: int | None = None
    rx_dropped: int | None = None
    tx_dropped: int | None = None
    wifi_link_quality_raw: float | None = None
    wifi_signal_dbm: float | None = None
    wifi_noise_dbm: float | None = None
    wifi_snr_db: float | None = None
    rx_bytes_per_second: float | None = None
    tx_bytes_per_second: float | None = None


class MetricsResponse(BaseModel):
    state: ConnectionState
    collected_at: datetime | None = None
    is_fresh: bool = False
    ram: RamMetrics | None = None
    swap: SwapMetrics | None = None
    extended: ExtendedMetrics = ExtendedMetrics()
    network: NetworkMetrics | None = None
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
    network: NetworkMetrics | None = None


class HistoryResponse(BaseModel):
    points: list[HistoryPoint]

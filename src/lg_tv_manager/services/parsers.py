import re
from dataclasses import dataclass
from datetime import UTC, datetime

from lg_tv_manager.metrics import ProcessMetrics, RamMetrics, SwapMetrics


class ParseError(ValueError):
    pass


def _numbers(line: str, minimum: int) -> list[int]:
    parts = line.split(":", 1)[1].split() if ":" in line else []
    if len(parts) < minimum or any(not part.isdecimal() for part in parts[:minimum]):
        raise ParseError("incomplete memory output")
    return [int(part) for part in parts[:minimum]]


def parse_free(output: str) -> tuple[RamMetrics, SwapMetrics]:
    lines = output.splitlines()
    mem_line = next((line for line in lines if line.strip().startswith("Mem:")), None)
    if mem_line is None:
        raise ParseError("missing Mem row")
    values = _numbers(mem_line, 6)
    total, used, free, _, buffers, cached = values
    if total <= 0:
        raise ParseError("invalid total RAM")
    adjusted = next((line for line in lines if line.strip().startswith("-/+ buffers/cache:")), None)
    if adjusted:
        adjusted_used, available = _numbers(adjusted, 2)
    else:
        adjusted_used = max(0, used - buffers - cached)
        available = max(0, free + buffers + cached)
    swap_line = next((line for line in lines if line.strip().startswith("Swap:")), None)
    if swap_line:
        swap_total, swap_used, swap_free = _numbers(swap_line, 3)
    else:
        swap_total = swap_used = swap_free = 0
    if min(*values, adjusted_used, available, swap_total, swap_used, swap_free) < 0:
        raise ParseError("negative memory value")
    if adjusted_used > total + 2 or swap_used > swap_total + 2:
        raise ParseError("memory values outside total")
    return (
        RamMetrics(
            total_mib=total,
            used_mib=used,
            free_mib=free,
            buffers_mib=buffers,
            cached_mib=cached,
            used_excluding_cache_mib=adjusted_used,
            available_estimate_mib=available,
            used_excluding_cache_percent=round(100 * adjusted_used / total, 2),
        ),
        SwapMetrics(
            total_mib=swap_total,
            used_mib=swap_used,
            free_mib=swap_free,
            used_percent=round(100 * swap_used / swap_total, 2) if swap_total else None,
        ),
    )


def parse_processes(output: str, total_ram_mib: int, limit: int) -> list[ProcessMetrics]:
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    if not lines or not re.match(r"PID\s+RSS\s+VSZ\s+COMMAND", lines[0], re.I):
        raise ParseError("invalid process header")
    processes = []
    for line in lines[1:]:
        parts = line.split(maxsplit=3)
        if len(parts) != 4 or any(not value.isdecimal() for value in parts[:3]):
            raise ParseError("invalid process row")
        pid, rss, vsz = map(int, parts[:3])
        processes.append(
            ProcessMetrics(
                pid=pid,
                name=parts[3],
                rss_kib=rss,
                vsz_kib=vsz,
                rss_of_total_ram_percent=round(100 * rss / (total_ram_mib * 1024), 2),
            )
        )
    return sorted(processes, key=lambda item: item.rss_kib, reverse=True)[:limit]


def parse_sample(output: str, limit: int):
    marker = "__LGTV_PROCESSES__"
    if marker not in output:
        raise ParseError("missing process section")
    memory, processes = output.split(marker, 1)
    ram, swap = parse_free(memory)
    return ram, swap, parse_processes(processes, ram.total_mib, limit)


@dataclass(frozen=True)
class Counters:
    timestamp: float
    swap_in_pages: int | None
    swap_out_pages: int | None
    page_size_bytes: int | None
    cpu_total: int | None
    cpu_idle: int | None
    cpu_iowait: int | None


def parse_counters(output: str, timestamp: float) -> Counters:
    vm, sep, remainder = output.partition("__LGTV_PAGESIZE__")
    page, sep2, cpu = remainder.partition("__LGTV_CPU__")
    if not sep or not sep2:
        raise ParseError("incomplete extended output")
    entries = dict(re.findall(r"^(pswpin|pswpout)\s+(\d+)\s*$", vm, re.M))
    page_text = page.strip().splitlines()
    size = int(page_text[0]) if page_text and page_text[0].isdecimal() else None
    if size is not None and not 512 <= size <= 65536:
        size = None
    cpu_line = next((line for line in cpu.splitlines() if line.startswith("cpu ")), None)
    ticks = cpu_line.split()[1:] if cpu_line else []
    if len(ticks) >= 5 and all(item.isdecimal() for item in ticks[:8]):
        # Linux includes guest counters in user/nice already.
        numbers = list(map(int, ticks[:8]))
        total, idle = sum(numbers), numbers[3] + numbers[4]
        iowait = numbers[4]
    else:
        total = idle = iowait = None
    return Counters(
        timestamp,
        int(entries["pswpin"]) if "pswpin" in entries else None,
        int(entries["pswpout"]) if "pswpout" in entries else None,
        size,
        total,
        idle,
        iowait,
    )


def counter_rates(previous: Counters | None, current: Counters):
    from lg_tv_manager.metrics import ExtendedMetrics

    result = ExtendedMetrics()
    if previous is None or current.timestamp <= previous.timestamp:
        return result
    elapsed = current.timestamp - previous.timestamp
    if (
        current.page_size_bytes is not None
        and current.page_size_bytes == previous.page_size_bytes
        and current.swap_in_pages is not None
        and previous.swap_in_pages is not None
        and current.swap_out_pages is not None
        and previous.swap_out_pages is not None
        and current.swap_in_pages >= previous.swap_in_pages
        and current.swap_out_pages >= previous.swap_out_pages
    ):
        scale = current.page_size_bytes / 1024 / elapsed
        result.swap_in_kib_per_second = round(
            (current.swap_in_pages - previous.swap_in_pages) * scale, 2
        )
        result.swap_out_kib_per_second = round(
            (current.swap_out_pages - previous.swap_out_pages) * scale, 2
        )
    if current.cpu_total is not None and previous.cpu_total is not None:
        delta = current.cpu_total - previous.cpu_total
        if delta > 0 and current.cpu_idle is not None and previous.cpu_idle is not None:
            idle_delta = current.cpu_idle - previous.cpu_idle
            wait_delta = current.cpu_iowait - previous.cpu_iowait
            if 0 <= idle_delta <= delta and 0 <= wait_delta <= delta:
                result.cpu_percent = round(100 * (1 - idle_delta / delta), 2)
                result.io_wait_percent = round(100 * wait_delta / delta, 2)
    return result


def parse_tv_clock(output: str, started_at: float, finished_at: float):
    """Return optional uptime, TV UTC time and TV minus server midpoint in seconds."""
    _, uptime_marker, remainder = output.partition("__LGTV_UPTIME__")
    uptime_text, epoch_marker, epoch_text = remainder.partition("__LGTV_EPOCH__")
    uptime = tv_time = skew = None
    if uptime_marker:
        token = uptime_text.strip().split()
        try:
            value = float(token[0]) if token else -1
            if 0 <= value < 1e10:
                uptime = value
        except ValueError:
            pass
    if epoch_marker:
        token = epoch_text.strip().split()
        if token and token[0].isdecimal() and finished_at >= started_at:
            epoch = int(token[0])
            try:
                tv_time = datetime.fromtimestamp(epoch, UTC)
                skew = round(epoch - (started_at + finished_at) / 2, 2)
            except (OverflowError, OSError, ValueError):
                pass
    return uptime, tv_time, skew

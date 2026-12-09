"""Fixed Cloudflare download tests; times returned to HTTP clients are milliseconds."""

import asyncio
import math
import re
import time
import uuid

from lg_tv_manager.active_diagnostics import command_error, now, proxy_open
from lg_tv_manager.infrastructure.command import CommandError

SIZES = {"quick": 10_000_000, "extended": 50_000_000}
SOURCES = ("server_direct", "server_vpn", "tv")
URLS = {mode: f"https://speed.cloudflare.com/__down?bytes={size}" for mode, size in SIZES.items()}
MARKER = re.compile(rb"\nLGTV_SPEED:(\d{3}),(\d+(?:\.\d+)?),([\d.]+),([\d.]+)\s*\Z")
STATUS = re.compile(rb"^HTTP/\S+\s+(\d{3})\b", re.M | re.I)
COLO = re.compile(rb"^cf-ray:\s*[0-9a-f]+-([a-z]{3})\s*$", re.M | re.I)
CURL_ERROR = re.compile(rb"^curl: \((\d+)\)", re.M)
TV_EXIT = re.compile(rb"^LGTV_EXIT:(\d{1,3})\s*$", re.M)
CONTENT_LENGTH = re.compile(rb"^content-length:\s*(\d+)\s*$", re.M | re.I)
MISSING_COMMAND = re.compile(
    rb"(?:^|\n)(?:[^\n]*: )?(?:curl|head|tail): (?:not found|command not found)", re.I
)
ERRORS = {
    5: "proxy_unavailable",
    6: "dns_error",
    7: "tcp_error",
    28: "timeout",
    35: "tls_error",
    51: "tls_error",
    60: "tls_error",
    63: "size_exceeded",
}
WRITE_OUT = "\\nLGTV_SPEED:%{http_code},%{size_download},%{time_starttransfer},%{time_total}"


def tv_stream_pipeline(producer: str, size: int) -> str:
    """Use only POSIX shell descriptors: headers and exit status on fd 2, body on fd 1.

    The producer is a fixed command assembled by the SSH adapter, never HTTP input.
    """
    return (
        "{ " + producer + "; lg_rc=$?; printf '\\nLGTV_EXIT:%s\\n' \"$lg_rc\" >&2; }"
        " | { lg_cr=$(printf '\\r'); lg_header_bytes=0;"
        " while IFS= read -r lg_line; do"
        " lg_header_bytes=$((lg_header_bytes + ${#lg_line} + 1));"
        ' if [ "$lg_header_bytes" -gt 7600 ]; then'
        " printf 'LGTV_HEADER_LIMIT\\n' >&2; exit 0; fi;"
        " printf '%s\\n' \"$lg_line\" >&2;"
        ' [ "$lg_line" = "$lg_cr" ] && break;'
        " done; head -c " + str(size + 512) + " | tail -c 512; }"
    )


def curl_args(mode: str, source: str) -> list[str]:
    if mode not in SIZES or source not in SOURCES:
        raise ValueError("unsupported speed test")
    size = SIZES[mode]
    args = [
        "curl",
        "-q",
        "--silent",
        "--show-error",
        "--ipv4",
        "--connect-timeout",
        "10",
        "--max-time",
        "30" if mode == "quick" else "60",
        "--max-filesize",
        str(size),
        "--max-redirs",
        "0",
        "--dump-header",
        "/dev/stderr",
        "--output",
        "-",
        "--write-out",
        WRITE_OUT,
    ]
    if source == "server_vpn":
        args += ["--proxy", "socks5h://127.0.0.1:18088", "--noproxy", ""]
    else:
        args += ["--proxy", "", "--noproxy", "*"]
    return args + [URLS[mode]]


def empty_result(source: str, size: int, error: str) -> dict:
    return {
        "source": source,
        "status": "failed",
        "error": error,
        "requested_bytes": size,
        "downloaded_bytes": None,
        "http_status": None,
        "total_ms": None,
        "ttfb_ms": None,
        "average_mbps": None,
        "transfer_mbps": None,
        "colo": None,
    }


def parse_result(
    source: str, size: int, tail: bytes, headers: bytes, returncode: int, exceeded: bool = False
) -> dict:
    if source == "tv" and returncode == 0:
        # Legacy test fixtures may supply curl stderr without a shell exit marker.
        curl_error = CURL_ERROR.search(headers)
        if curl_error:
            returncode = int(curl_error[1])
    if source == "tv" and (returncode == 127 or MISSING_COMMAND.search(headers)):
        return empty_result(source, size, "unsupported_command")
    item = empty_result(source, size, ERRORS.get(returncode, "execution_error"))
    codes = STATUS.findall(headers)
    if codes:
        code = int(codes[-1])
        item["http_status"] = code if 100 <= code <= 599 else None
    colo = COLO.search(headers)
    if colo:
        item["colo"] = colo[1].decode("ascii").upper()
    lengths = CONTENT_LENGTH.findall(headers)
    if lengths and int(lengths[-1]) > size:
        exceeded = True
    marker = MARKER.search(tail)
    if marker:
        try:
            code, count, ttfb, total = marker.groups()
            count_int = int(float(count))
            if count_int < 0 or count_int > size + 512 or float(count) != count_int:
                raise ValueError
            item["downloaded_bytes"] = count_int
            marker_code = int(code)
            if 100 <= marker_code <= 599:
                item["http_status"] = marker_code
            ttfb_s, total_s = float(ttfb), float(total)
            if all(math.isfinite(x) and x >= 0 for x in (ttfb_s, total_s)):
                item["total_ms"] = round(total_s * 1000, 2) if total_s > 0 else None
                item["ttfb_ms"] = round(ttfb_s * 1000, 2) if ttfb_s > 0 else None
                if total_s >= 0.001 and ttfb_s >= 0.001 and total_s - ttfb_s >= 0.001:
                    item["average_mbps"] = round(count_int * 8 / total_s / 1_000_000, 2)
                    item["transfer_mbps"] = round(count_int * 8 / (total_s - ttfb_s) / 1_000_000, 2)
        except (ValueError, OverflowError):
            pass
    if exceeded or item["downloaded_bytes"] is not None and item["downloaded_bytes"] > size:
        item["error"] = "size_exceeded"
    elif returncode == 0:
        if item["http_status"] != 200:
            item["error"] = "http_error" if item["http_status"] is not None else "invalid_response"
        elif item["downloaded_bytes"] != size:
            item["error"] = "incomplete_download"
        else:
            item["status"] = "success"
            item["error"] = None
    # A partial transfer is diagnostic data, never a successful speed result.
    if item["status"] != "success":
        item["average_mbps"] = item["transfer_mbps"] = None
    return item


async def host_download(mode: str, source: str) -> dict:
    """Stream stdout into a bounded tail, with no download file or full-body buffer."""
    size = SIZES[mode]
    proc = None
    tasks = []
    try:
        proc = await asyncio.create_subprocess_exec(
            *curl_args(mode, source), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        tail = bytearray()
        headers = bytearray()
        exceeded = False

        async def body():
            nonlocal exceeded
            count = 0
            while chunk := await proc.stdout.read(65536):
                count += len(chunk)
                tail.extend(chunk)
                if len(tail) > 512:
                    del tail[:-512]
                if count > size + 512:
                    exceeded = True
                    if proc.returncode is None:
                        proc.kill()
                    break

        async def header():
            while chunk := await proc.stderr.read(2048):
                headers.extend(chunk)
                if len(headers) > 8192:
                    if proc.returncode is None:
                        proc.kill()
                    raise ValueError("headers too large")

        tasks = [
            asyncio.create_task(body()),
            asyncio.create_task(header()),
            asyncio.create_task(proc.wait()),
        ]
        await asyncio.wait_for(asyncio.gather(*tasks), 35 if mode == "quick" else 65)
        item = parse_result(source, size, bytes(tail), bytes(headers), proc.returncode, exceeded)
        if source == "server_vpn" and proc.returncode == 7 and not await proxy_open():
            item["error"] = "proxy_unavailable"
        return item
    except TimeoutError:
        return empty_result(source, size, "timeout")
    except (OSError, ValueError):
        return empty_result(source, size, "execution_error")
    finally:
        if proc and proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if proc:
            await proc.wait()


class SpeedTest:
    def __init__(self, ssh, vpn_service, gate):
        self.ssh, self.vpn_service, self.gate = ssh, vpn_service, gate
        self.current = None
        self.latest = None
        self._cached_at = 0.0
        self._task = None

    async def start(self, mode: str) -> tuple[dict, int]:
        if mode not in SIZES:
            raise ValueError("unsupported mode")
        if self.current and self.current["state"] == "running":
            return (
                (self.current.copy(), 202)
                if self.current["mode"] == mode
                else ({"error": {"code": "busy", "message": "Другой режим уже выполняется"}}, 409)
            )
        if not self.gate.acquire("speed-test"):
            return {
                "error": {"code": "busy", "message": "Активная сетевая операция выполняется"}
            }, 409
        if self.latest and self.latest["mode"] == mode and time.monotonic() - self._cached_at < 30:
            self.gate.release("speed-test")
            return self.latest.copy(), 200
        self.current = {
            "id": uuid.uuid4().hex,
            "mode": mode,
            "state": "running",
            "started_at": now(),
            "finished_at": None,
            "results": [],
            "route_consistent": None,
        }
        self._task = asyncio.create_task(self._run(self.current))
        return self.current.copy(), 202

    def status(self, identity: str) -> dict | None:
        for item in (self.current, self.latest):
            if item and item["id"] == identity:
                return {**item, "results": item["results"].copy()}
        return None

    async def close(self):
        if self._task and not self._task.done():
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _route_state(self):
        try:
            value = await asyncio.wait_for(self.vpn_service.call("status"), 2)
            return (
                value.get("operation"),
                (value.get("vpn") or {}).get("active_profile_ids"),
                (value.get("last_operation") or {}).get("id"),
            )
        except Exception:
            return None

    async def _measure(self, source: str, mode: str) -> dict:
        size = SIZES[mode]
        if source == "tv":
            if self.ssh is None:
                return empty_result(source, size, "ssh_unavailable")
            try:
                response = await self.ssh.speed_download(mode)
                tail = response.stdout.encode("latin1")
                headers = response.stderr.encode("latin1")
                exit_marker = TV_EXIT.search(headers)
                curl_code = int(exit_marker[1]) if exit_marker else -1
                if b"LGTV_HEADER_LIMIT\n" in headers:
                    return empty_result(source, size, "invalid_response")
                return parse_result(
                    source,
                    size,
                    tail,
                    headers,
                    curl_code,
                    not bool(MARKER.search(tail))
                    and curl_code in {0, 23}
                    and bool(STATUS.search(headers)),
                )
            except CommandError as exc:
                return empty_result(source, size, command_error(exc))
            except Exception:
                return empty_result(source, size, "internal_error")
        try:
            response = await self.vpn_service.call("speed-test", mode=mode, source=source)
            if response.get("code") or not isinstance(response.get("result"), dict):
                raise ValueError
            item = response["result"]
            if item.get("source") != source or item.get("requested_bytes") != size:
                raise ValueError
            return item
        except Exception:
            return empty_result(source, size, "controller_unavailable")

    async def _run(self, operation: dict):
        try:
            before = await self._route_state()

            async def measure_all():
                for source in SOURCES:
                    operation["results"].append(await self._measure(source, operation["mode"]))

            try:
                await asyncio.wait_for(measure_all(), 225)
            except TimeoutError:
                for source in SOURCES[len(operation["results"]) :]:
                    operation["results"].append(
                        empty_result(source, SIZES[operation["mode"]], "timeout")
                    )
            after = await self._route_state()
            operation["route_consistent"] = (
                None
                if before is None or after is None
                else before == after and not before[0] and not after[0]
            )
        finally:
            operation["state"] = "finished"
            operation["finished_at"] = now()
            self.latest = {**operation, "results": operation["results"].copy()}
            self._cached_at = time.monotonic()
            self.gate.release("speed-test")

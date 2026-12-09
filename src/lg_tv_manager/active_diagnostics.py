"""Fixed, read-only M7.3 checks. All durations exposed to clients are milliseconds."""

import asyncio
import re
import time
import uuid
from datetime import UTC, datetime

from lg_tv_manager.infrastructure.command import (
    AuthenticationFailure,
    CommandError,
    CommandResult,
    CommandTimeout,
    ConnectionFailure,
    ExecutableMissing,
    run_command,
)
from lg_tv_manager.vpn_client import VpnUnavailable

TARGETS = {
    "internet": "www.cloudflare.com",
    "kinopub": "api.service-kp.com",
    "twitch": "api.twitch.tv",
    "youtube": "www.youtube.com",
    "google": "www.google.com",
}
WRITE_OUT = (
    "LGTV:%{http_code},%{time_namelookup},%{time_connect},"
    "%{time_appconnect},%{time_starttransfer},%{time_total}"
)
ERRORS = {
    5: "proxy_unavailable",
    6: "dns_error",
    7: "tcp_error",
    28: "timeout",
    35: "tls_error",
    51: "tls_error",
    52: "execution_error",
    60: "tls_error",
}
ERROR_CATEGORIES = {
    "tv_unavailable",
    "ssh_unavailable",
    "dns_error",
    "tcp_error",
    "tls_error",
    "timeout",
    "proxy_unavailable",
    "unsupported_command",
    "execution_error",
    "controller_unavailable",
    "internal_error",
}
MARKER = re.compile(r"LGTV:(\d{3}),([\d.]+),([\d.]+),([\d.]+),([\d.]+),([\d.]+)\s*\Z")


def now() -> str:
    return datetime.now(UTC).isoformat()


def failed(target: str, source: str, category: str, kind: str = "https") -> dict:
    return {
        "target": target,
        "source": source,
        "kind": kind,
        "checked_at": now(),
        "reachable": False,
        "http_status": None,
        "dns_ms": None,
        "tcp_ms": None,
        "tls_ms": None,
        "ttfb_ms": None,
        "total_ms": None,
        "error": category,
    }


def valid_host_results(items: object) -> bool:
    if not isinstance(items, list) or len(items) != 12:
        return False
    expected = {("server_direct", "icmp", "tv"), ("server_direct", "dns", "internet")}
    expected |= {
        (source, "https", target)
        for source in ("server_direct", "server_vpn")
        for target in TARGETS
    }
    if not all(isinstance(item, dict) for item in items):
        return False
    actual = {(item.get("source"), item.get("kind"), item.get("target")) for item in items}
    return actual == expected and all(
        set(item)
        == {
            "target",
            "source",
            "kind",
            "checked_at",
            "reachable",
            "http_status",
            "dns_ms",
            "tcp_ms",
            "tls_ms",
            "ttfb_ms",
            "total_ms",
            "error",
        }
        and type(item["reachable"]) is bool
        and item["error"] in ERROR_CATEGORIES | {None}
        and isinstance(item["checked_at"], str)
        and len(item["checked_at"]) <= 40
        and (
            item["http_status"] is None
            or type(item["http_status"]) is int
            and 100 <= item["http_status"] <= 599
        )
        and all(
            item[name] is None or type(item[name]) in (int, float) and 0 <= item[name] <= 30000
            for name in ("dns_ms", "tcp_ms", "tls_ms", "ttfb_ms", "total_ms")
        )
        for item in items
    )


def parse_https(result: CommandResult, target: str, source: str) -> dict:
    category = ERRORS.get(result.returncode, "execution_error")
    if source == "tv" and result.returncode in {2, 127}:
        category = "unsupported_command"
    item = failed(
        target,
        source,
        category,
    )
    match = MARKER.search(result.stdout.strip())
    if not match:
        return item
    code = int(match[1])
    values = [float(value) for value in match.groups()[1:]]
    if any(not 0 <= value <= 30 for value in values):
        return item
    dns, connect, appconnect, start, total = values
    item["http_status"] = code if 100 <= code <= 599 else None
    item["reachable"] = item["http_status"] is not None
    item["error"] = None if item["reachable"] else item["error"]
    item["total_ms"] = round(total * 1000, 2) if total else None
    # curl values are cumulative from request start. SOCKS connect is to the proxy,
    # and SOCKS DNS is remote, so neither is reported as an endpoint phase.
    if source != "server_vpn":
        item["dns_ms"] = round(dns * 1000, 2) if dns else None
        item["tcp_ms"] = round((connect - dns) * 1000, 2) if connect >= dns and connect else None
        item["tls_ms"] = (
            round((appconnect - connect) * 1000, 2)
            if appconnect >= connect and appconnect
            else None
        )
        item["ttfb_ms"] = (
            round((start - appconnect) * 1000, 2) if start >= appconnect and start else None
        )
    return item


def curl_args(target: str, source: str) -> list[str]:
    if target not in TARGETS or source not in {"server_direct", "server_vpn"}:
        raise ValueError("unsupported diagnostic target")
    args = [
        "curl",
        "--silent",
        "--show-error",
        "--head",
        "--output",
        "/dev/null",
        "--write-out",
        WRITE_OUT,
        "--connect-timeout",
        "3",
        "--max-time",
        "6",
    ]
    if source == "server_direct":
        args += ["--noproxy", "*", "--proxy", ""]
    else:
        args += ["--proxy", "socks5h://127.0.0.1:18088", "--noproxy", ""]
    return args + [f"https://{TARGETS[target]}/"]


def command_error(exc: CommandError) -> str:
    if isinstance(exc, CommandTimeout):
        return "timeout"
    if isinstance(exc, AuthenticationFailure):
        return "ssh_unavailable"
    if isinstance(exc, ConnectionFailure):
        return "ssh_unavailable"
    if isinstance(exc, ExecutableMissing):
        return "unsupported_command"
    return "execution_error"


async def proxy_open() -> bool:
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", 18088), 1)
        writer.close()
        await writer.wait_closed()
        return True
    except (OSError, TimeoutError):
        return False


async def host_checks(tv_host: str, runner=run_command, probe_proxy=proxy_open) -> list[dict]:
    """Runs in the unprivileged host controller. No caller-provided targets."""
    semaphore = asyncio.Semaphore(3)

    async def check(kind: str, target: str, source: str) -> dict:
        async with semaphore:
            try:
                if kind == "https":
                    result = await runner(curl_args(target, source), 7)
                    item = parse_https(result, target, source)
                    if source == "server_vpn" and result.returncode == 7:
                        if not await probe_proxy():
                            item["error"] = "proxy_unavailable"
                    return item
                if kind == "icmp":
                    result = await runner(["ping", "-n", "-c", "1", "-W", "2", tv_host], 3)
                else:
                    result = await runner(["getent", "ahostsv4", TARGETS[target]], 3)
                item = failed(target, source, "execution_error", kind)
                item["reachable"] = result.returncode == 0 and bool(result.stdout.strip())
                item["error"] = (
                    None
                    if item["reachable"]
                    else ("tv_unavailable" if kind == "icmp" else "dns_error")
                )
                return item
            except CommandError as exc:
                return failed(target, source, command_error(exc), kind)
            except Exception:
                return failed(target, source, "internal_error", kind)

    jobs = [check("icmp", "tv", "server_direct"), check("dns", "internet", "server_direct")]
    jobs += [
        check("https", target, source)
        for source in ("server_direct", "server_vpn")
        for target in TARGETS
    ]
    return await asyncio.gather(*jobs)


class ActiveDiagnostics:
    def __init__(self, ssh, vpn_service, tv_host: str, gate=None):
        self.ssh, self.vpn_service, self.tv_host = ssh, vpn_service, tv_host
        self.current: dict | None = None
        self.latest: dict | None = None
        self._task: asyncio.Task | None = None
        self._lock = asyncio.Lock()
        self._cached_at = 0.0
        self.gate = gate

    async def start(self) -> tuple[dict, int]:
        async with self._lock:
            if self.current and self.current["state"] == "running":
                return self.current.copy(), 202
            if self.gate and not self.gate.acquire("diagnostics"):
                return {
                    "error": {"code": "busy", "message": "Активная сетевая операция выполняется"}
                }, 409
            if self.latest and time.monotonic() - self._cached_at < 30:
                if self.gate:
                    self.gate.release("diagnostics")
                return self.latest.copy(), 200
            self.current = {
                "id": uuid.uuid4().hex,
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
                return item.copy()
        return None

    async def close(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _tv_checks(self, collected: list[dict]) -> None:
        if self.ssh is None:
            collected.extend(
                [failed("internet", "tv", "ssh_unavailable", "dns")]
                + [failed(t, "tv", "ssh_unavailable") for t in TARGETS]
            )
            return
        commands = [("dns", "internet")] + [("https", t) for t in TARGETS]
        for index, (kind, target) in enumerate(commands):
            try:
                if kind == "dns":
                    response = await self.ssh.network_check("dns", target)
                    item = failed(target, "tv", "dns_error", kind)
                    item["reachable"] = response.returncode == 0 and bool(response.stdout.strip())
                    item["error"] = (
                        None
                        if item["reachable"]
                        else "unsupported_command"
                        if response.returncode == 127
                        else "dns_error"
                    )
                else:
                    item = parse_https(await self.ssh.network_check(kind, target), target, "tv")
                collected.append(item)
            except CommandError as exc:
                category = command_error(exc)
                collected.append(failed(target, "tv", category, kind))
                if category == "ssh_unavailable":
                    collected.extend(
                        failed(t, "tv", category, next_kind)
                        for next_kind, t in commands[index + 1 :]
                    )
                    break
            except Exception:
                collected.append(failed(target, "tv", "internal_error", kind))

    async def _host_checks(self) -> list[dict]:
        try:
            response = await self.vpn_service.call("diagnose")
            if response.get("code") or not valid_host_results(response.get("results")):
                raise VpnUnavailable
            return response["results"]
        except Exception:
            return [
                failed("tv", "server_direct", "controller_unavailable", "icmp"),
                failed("internet", "server_direct", "controller_unavailable", "dns"),
            ] + [
                failed(t, s, "controller_unavailable")
                for s in ("server_direct", "server_vpn")
                for t in TARGETS
            ]

    async def _route_state(self):
        try:
            value = await asyncio.wait_for(self.vpn_service.call("status"), 2)
            vpn = value.get("vpn") or {}
            last = value.get("last_operation") or {}
            return (value.get("operation"), vpn.get("active_profile_ids"), last.get("id"))
        except (VpnUnavailable, AttributeError, TimeoutError, TypeError):
            return None

    async def _run(self, operation: dict) -> None:
        try:
            await self._run_inner(operation)
        finally:
            if self.gate:
                self.gate.release("diagnostics")

    async def _run_inner(self, operation: dict) -> None:
        before = await self._route_state()
        host_task = asyncio.create_task(self._host_checks())
        tv_task = asyncio.create_task(self._tv_checks(operation["results"]))
        try:
            await asyncio.wait_for(asyncio.gather(tv_task, host_task), 42)
        except TimeoutError:
            pass
        if host_task.done() and not host_task.cancelled():
            operation["results"].extend(host_task.result())
        else:
            operation["results"].extend(
                [
                    failed("tv", "server_direct", "timeout", "icmp"),
                    failed("internet", "server_direct", "timeout", "dns"),
                ]
                + [
                    failed(t, s, "timeout")
                    for s in ("server_direct", "server_vpn")
                    for t in TARGETS
                ]
            )
        if not tv_task.done() or tv_task.cancelled():
            seen = {(r["kind"], r["target"]) for r in operation["results"] if r["source"] == "tv"}
            operation["results"].extend(
                failed(t, "tv", "timeout", kind)
                for kind, t in [("dns", "internet")] + [("https", t) for t in TARGETS]
                if (kind, t) not in seen
            )
        after = await self._route_state()
        operation["route_consistent"] = (
            None
            if before is None or after is None
            else before == after and not before[0] and not after[0]
        )
        operation["state"] = "finished"
        operation["finished_at"] = now()
        self.latest = operation.copy()
        self._cached_at = time.monotonic()

"""Optional read-only network counters from the existing extended SSH sample."""

import ipaddress
import re

from lg_tv_manager.metrics import NetworkMetrics


def _section(raw: str, start: str, end: str | None = None) -> str:
    if start not in raw:
        return ""
    value = raw.split(start, 1)[1]
    return value.split(end, 1)[0] if end and end in value else value


def parse_network(raw: str) -> NetworkMetrics | None:
    dev = _section(raw, "__LGTV_NETWORK__", "__LGTV_ROUTE__")
    route = _section(raw, "__LGTV_ROUTE__", "__LGTV_WIRELESS__")
    wireless = _section(raw, "__LGTV_WIRELESS__", "__LGTV_IFACE_wlan0__")
    counters = {}
    for line in dev.splitlines():
        if ":" not in line:
            continue
        name, values = line.split(":", 1)
        name = name.strip()
        fields = values.split()
        if (
            name in {"wlan0", "eth0"}
            and len(fields) >= 16
            and all(field.isdecimal() for field in fields[:16])
        ):
            counters[name] = list(map(int, fields[:16]))
    states = {}
    for name in ("wlan0", "eth0"):
        values = _section(
            raw, f"__LGTV_IFACE_{name}__", "__LGTV_IFACE_eth0__" if name == "wlan0" else None
        ).split()
        state = values[0] if values and values[0] in {"up", "down", "unknown", "dormant"} else None
        carrier = next((token == "1" for token in values[1:] if token in {"0", "1"}), None)
        mtu = next(
            (int(token) for token in values[1:] if token.isdecimal() and int(token) >= 576), None
        )
        states[name] = (state, carrier, mtu)
    defaults = []
    for line in route.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 8 or fields[0] not in {"wlan0", "eth0"}:
            continue
        try:
            if fields[1] == "00000000" and int(fields[3], 16) & 1:
                gateway = str(ipaddress.IPv4Address(bytes.fromhex(fields[2])[::-1]))
                defaults.append((int(fields[6]), fields[0], gateway))
        except (ValueError, ipaddress.AddressValueError):
            continue
    defaults.sort()
    active = next((name for _, name, _ in defaults if states[name][0] == "up"), None)
    if active is None:
        active = next((name for name in ("wlan0", "eth0") if states[name][0] == "up"), None)
    if active is None and defaults:
        active = defaults[0][1]
    if active is None:
        return None
    result = NetworkMetrics(
        interface=active,
        operstate=states[active][0],
        carrier=states[active][1],
        mtu=states[active][2],
        gateway_ipv4=next((gw for _, name, gw in defaults if name == active), None),
    )
    values = counters.get(active)
    if values:
        result.rx_bytes, result.rx_packets, result.rx_errors, result.rx_dropped = values[:4]
        result.tx_bytes, result.tx_packets, result.tx_errors, result.tx_dropped = values[8:12]
    if active == "wlan0":
        line = next(
            (line for line in wireless.splitlines() if line.strip().startswith("wlan0:")), ""
        )
        tokens = line.split(":", 1)[1].split() if ":" in line else []
        if len(tokens) >= 4:

            def number(token: str) -> float | None:
                return float(token.rstrip(".")) if re.fullmatch(r"-?\d+(?:\.\d*)?", token) else None

            result.wifi_link_quality_raw = number(tokens[1])
            result.wifi_signal_dbm = number(tokens[2])
            result.wifi_noise_dbm = number(tokens[3])
            if result.wifi_signal_dbm is not None and result.wifi_noise_dbm is not None:
                result.wifi_snr_db = result.wifi_signal_dbm - result.wifi_noise_dbm
    return result


def with_rates(
    previous: tuple[float, NetworkMetrics] | None,
    current: NetworkMetrics | None,
    timestamp: float,
    max_elapsed: float = 15,
) -> NetworkMetrics | None:
    if current is None or previous is None:
        return current
    old_time, old = previous
    elapsed = timestamp - old_time
    if (
        elapsed <= 0
        or elapsed > max_elapsed
        or current.interface != old.interface
        or current.operstate != "up"
        or old.operstate != "up"
        or current.carrier is False
        or old.carrier is False
    ):
        return current
    for side in ("rx", "tx"):
        before, after = getattr(old, f"{side}_bytes"), getattr(current, f"{side}_bytes")
        if before is not None and after is not None and after >= before:
            setattr(current, f"{side}_bytes_per_second", round((after - before) / elapsed, 2))
    return current

from lg_tv_manager.services.network import parse_network, with_rates

RAW = """__LGTV_NETWORK__
Inter-| Receive | Transmit
 face |bytes packets errs drop fifo frame compressed multicast
wlan0: 1129249 1435 0 0 0 0 0 121 255446 616 0 0 0 0 0 0
eth0: 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0
__LGTV_ROUTE__
Iface Destination Gateway Flags RefCnt Use Metric Mask MTU Window IRTT
wlan0 00000000 8100A8C0 0003 0 0 0 00000000 0 0 0
__LGTV_WIRELESS__
Inter-| sta-| Quality
wlan0: 0000 100. -52 -78 0 0 0 0 0 0
__LGTV_IFACE_wlan0__
up
1
1500
__LGTV_IFACE_eth0__
down
0
1500
"""


def test_wifi_real_format_and_rates():
    first = parse_network(RAW)
    assert first.interface == "wlan0"
    assert first.gateway_ipv4 == "192.168.0.129"
    assert (first.rx_bytes, first.tx_bytes, first.rx_packets) == (1129249, 255446, 1435)
    assert (
        first.wifi_link_quality_raw,
        first.wifi_signal_dbm,
        first.wifi_noise_dbm,
        first.wifi_snr_db,
    ) == (100, -52, -78, 26)
    assert with_rates(None, first, 10).rx_bytes_per_second is None
    second = parse_network(RAW.replace("1129249", "1139249").replace("255446", "260446"))
    assert with_rates((10, first), second, 15).rx_bytes_per_second == 2000
    assert second.tx_bytes_per_second == 1000
    assert with_rates((10, first), parse_network(RAW), 30).rx_bytes_per_second is None
    assert with_rates((10, second), parse_network(RAW), 15).rx_bytes_per_second is None


def test_ethernet_missing_route_and_malformed_fields():
    ethernet = (
        RAW.replace("wlan0 00000000", "eth0 00000000")
        .replace("__LGTV_IFACE_wlan0__\nup\n1", "__LGTV_IFACE_wlan0__\ndown\n0")
        .replace("__LGTV_IFACE_eth0__\ndown\n0", "__LGTV_IFACE_eth0__\nup\n1")
    )
    parsed = parse_network(ethernet)
    assert parsed.interface == "eth0"
    assert parsed.wifi_signal_dbm is None
    assert parsed.gateway_ipv4 == "192.168.0.129"
    no_route = RAW.replace("wlan0 00000000 8100A8C0", "wlan0 0000A8C0 8100A8C0")
    assert parse_network(no_route).gateway_ipv4 is None
    assert parse_network("bad output") is None
    assert with_rates((1, parsed), parse_network(RAW), 2).rx_bytes_per_second is None

import json
import subprocess
from copy import deepcopy
from unittest.mock import patch

import pytest

from lg_tv_manager.vpn_executor import status
from lg_tv_manager.vpn_profiles import config_checksum
from lg_tv_manager.vpn_routing import (
    KINOPUB_DOMAINS,
    TWITCH_DOMAINS,
    RoutingSettings,
    load_settings,
    matching_profiles,
    overlay,
)
from lg_tv_manager.vpn_store import current_profiles, import_upload
from lg_tv_manager.vpn_switch import apply_routing_settings, operation_lock, recover, switch


def config(marker="one"):
    return {
        "log": {"loglevel": "warning"},
        "inbounds": [{"tag": "tv-transparent"}],
        "outbounds": [{"tag": "direct"}, {"tag": "proxy", "marker": marker}],
        "routing": {"domainStrategy": "AsIs", "rules": [{"type": "field", "outboundTag": "proxy"}]},
    }


def prepare(root):
    (root / "config").mkdir()
    (root / "profile-incoming").mkdir()
    (root / "config/config.json").write_text(json.dumps(config("old")))


def upload(root, source, identity="a" * 32):
    (root / "profile-incoming" / f"switch-{identity}.json").write_text(json.dumps(source))
    return identity


class Runner:
    def __init__(self, failures=()):
        self.calls = []
        self.failures = list(failures)

    def __call__(self, argv, root, timeout):
        self.calls.append(argv)
        return not self.failures.pop(0) if self.failures else True


@pytest.mark.parametrize(
    "twitch,kinopub", [(False, False), (True, False), (False, True), (True, True)]
)
def test_overlay_combinations_exact_rules_and_idempotence(twitch, kinopub):
    source = config()
    original = deepcopy(source)
    settings = RoutingSettings(twitch, kinopub)
    result = overlay(source, settings)
    expected = []
    for enabled, domains in ((twitch, TWITCH_DOMAINS), (kinopub, KINOPUB_DOMAINS)):
        if enabled:
            expected.append(
                {
                    "type": "field",
                    "inboundTag": ["tv-transparent"],
                    "domain": list(domains),
                    "outboundTag": "direct",
                }
            )
    assert result["routing"]["rules"] == expected + source["routing"]["rules"]
    assert source == original
    assert overlay(result, settings) == result
    assert result["log"] == source["log"]
    assert result["routing"]["domainStrategy"] == "AsIs"


def test_overlay_preserves_similar_profile_rules_and_rejects_incompatible():
    source = config()
    source["routing"]["rules"].insert(
        0,
        {
            "type": "field",
            "inboundTag": ["tv-transparent"],
            "domain": ["domain:twitch.tv"],
            "outboundTag": "direct",
        },
    )
    result = overlay(source, RoutingSettings(True, False))
    assert result["routing"]["rules"][1] == source["routing"]["rules"][0]
    for key in ("routing", "inbounds", "outbounds"):
        broken = config()
        broken.pop(key)
        with pytest.raises(ValueError):
            overlay(broken, RoutingSettings(True, False))


def test_settings_validation_missing_file_and_corruption(tmp_path):
    path = tmp_path / "routing-settings.json"
    assert load_settings(path) == RoutingSettings()
    for value in (
        [],
        {},
        {"smarttwitch_direct": 1, "kinopub_cdn_direct": False},
        {"smarttwitch_direct": True, "kinopub_cdn_direct": False, "extra": False},
    ):
        path.write_text(json.dumps(value))
        with pytest.raises(ValueError):
            load_settings(path)
    path.write_text("{")
    with pytest.raises(json.JSONDecodeError):
        load_settings(path)


def test_upload_switch_settings_change_and_noop(tmp_path):
    prepare(tmp_path)
    desired = RoutingSettings(True, True)
    first = apply_routing_settings(tmp_path, desired, Runner(), lambda _: None)
    assert first["code"] == "source_unavailable"
    identity = upload(tmp_path, config("new"))
    assert switch(tmp_path, "upload", identity, Runner(), lambda _: None)["code"] == "switched"
    run = Runner()
    assert apply_routing_settings(tmp_path, desired, run, lambda _: None)["code"] == "switched"
    assert len(run.calls) == 3
    active = json.loads((tmp_path / "config/config.json").read_text())
    assert active == overlay(config("new"), desired)
    assert json.loads((tmp_path / "config/active-base.json").read_text()) == config("new")
    assert load_settings(tmp_path / "config/routing-settings.json") == desired
    assert (
        apply_routing_settings(tmp_path, desired, run, lambda _: None)["code"] == "already_active"
    )
    assert len(run.calls) == 3
    identity = upload(tmp_path, config("next"), "b" * 32)
    assert switch(tmp_path, "upload", identity, run, lambda _: None)["code"] == "switched"
    assert json.loads((tmp_path / "config/config.json").read_text()) == overlay(
        config("next"), desired
    )


@pytest.mark.parametrize(
    "failures,code",
    [
        ([True], "validation_failed"),
        ([False, True], "activation_failed"),
        ([False, False, True, True, True], "connection_failed"),
    ],
)
def test_settings_failure_preserves_config_and_settings(tmp_path, failures, code):
    prepare(tmp_path)
    identity = upload(tmp_path, config("new"))
    assert switch(tmp_path, "upload", identity, Runner(), lambda _: None)["code"] == "switched"
    before = (tmp_path / "config/config.json").read_bytes()
    result = apply_routing_settings(
        tmp_path, RoutingSettings(True, False), Runner(failures), lambda _: None
    )
    assert result["code"] == code
    assert (tmp_path / "config/config.json").read_bytes() == before
    assert load_settings(tmp_path / "config/routing-settings.json") == RoutingSettings()
    assert not (tmp_path / "config/.switch-state.json").exists()


def test_crash_recovery_restores_settings_base_and_config(tmp_path):
    prepare(tmp_path)
    identity = upload(tmp_path, config("new"))
    switch(tmp_path, "upload", identity, Runner(), lambda _: None)
    old = (tmp_path / "config/config.json").read_bytes()
    base = (tmp_path / "config/active-base.json").read_bytes()
    (tmp_path / "config/previous.json").write_bytes(old)
    (tmp_path / "config/previous-base.json").write_bytes(base)
    (tmp_path / "config/config.json").write_text(
        json.dumps(overlay(config("new"), RoutingSettings(True, True)))
    )
    (tmp_path / "config/routing-settings.json").write_text(
        json.dumps(RoutingSettings(True, True).as_dict())
    )
    (tmp_path / "config/active-base.json").write_text(json.dumps(config("wrong")))
    (tmp_path / "config/.switch-state.json").write_text(
        json.dumps(
            {
                "version": 2,
                "phase": "checking",
                "old_settings": RoutingSettings().as_dict(),
                "had_settings": False,
                "had_base": True,
            }
        )
    )
    assert recover(tmp_path, Runner(), lambda _: None)["connection_restored"] is True
    assert (tmp_path / "config/config.json").read_bytes() == old
    assert (tmp_path / "config/active-base.json").read_bytes() == base
    assert not (tmp_path / "config/routing-settings.json").exists()


def test_profile_switch_matching_unknown_ambiguous_and_busy(tmp_path):
    prepare(tmp_path)
    identity = "c" * 32
    raw = config("new")
    raw["inbounds"].extend([{"protocol": "socks"}, {"protocol": "http"}])
    (tmp_path / "profile-incoming" / f"{identity}.json").write_text(
        json.dumps(
            {
                "format": 1,
                "profiles": [
                    {"source_key": "flutter.config_a", "name": "A", "config": raw},
                    {"source_key": "flutter.config_b", "name": "B", "config": raw},
                ],
            }
        )
    )
    manifest = import_upload(tmp_path, identity)
    profile_id = manifest["profiles"][0]["id"]
    assert switch(tmp_path, "profile", profile_id, Runner(), lambda _: None)["code"] == "switched"
    settings = RoutingSettings(True, False)
    assert (
        apply_routing_settings(tmp_path, settings, Runner(), lambda _: None)["code"] == "switched"
    )
    active = json.loads((tmp_path / "config/config.json").read_text())
    profiles = current_profiles(tmp_path / "profile-store")
    assert matching_profiles(active, profiles, settings) == [p["id"] for p in profiles]
    assert matching_profiles(config("external"), profiles, settings) == []
    # The executor's state is derived from the active bytes, not a remembered ID.
    with patch(
        "lg_tv_manager.vpn_executor.subprocess.run",
        return_value=subprocess.CompletedProcess([], 0, stdout="xray\n"),
    ):
        reported = status(tmp_path, run=lambda *args: True)
    assert reported["active_state"] == "ambiguous"
    assert reported["active_profile_ids"] == [p["id"] for p in profiles]
    with operation_lock(tmp_path) as acquired:
        assert acquired
        assert apply_routing_settings(tmp_path, RoutingSettings(), Runner())["code"] == "busy"


def test_existing_profile_without_base_and_status_matches_actual(tmp_path, monkeypatch):
    prepare(tmp_path)
    identity = "d" * 32
    raw = config("new")
    raw["inbounds"].extend([{"protocol": "socks"}, {"protocol": "http"}])
    (tmp_path / "profile-incoming" / f"{identity}.json").write_text(
        json.dumps(
            {
                "format": 1,
                "profiles": [{"source_key": "flutter.config_a", "name": "A", "config": raw}],
            }
        )
    )
    manifest = import_upload(tmp_path, identity)
    source = current_profiles(tmp_path / "profile-store")[0]["config"]
    (tmp_path / "config/config.json").write_text(json.dumps(source))
    monkeypatch.setattr(
        "lg_tv_manager.vpn_executor.subprocess.run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, stdout="xray\n"),
    )
    assert status(tmp_path, run=lambda *args: True)["active_profile_ids"] == [
        manifest["profiles"][0]["id"]
    ]
    assert (
        apply_routing_settings(tmp_path, RoutingSettings(True, True), Runner(), lambda _: None)[
            "code"
        ]
        == "switched"
    )
    assert status(tmp_path, run=lambda *args: True)["active_state"] == "known"
    assert (
        switch(tmp_path, "profile", manifest["profiles"][0]["id"], Runner(), lambda _: None)["code"]
        == "already_active"
    )
    (tmp_path / "config/config.json").write_text(json.dumps(config("external")))
    assert status(tmp_path, run=lambda *args: True)["active_state"] == "external"
    assert (
        apply_routing_settings(tmp_path, RoutingSettings(False, False), Runner(), lambda _: None)[
            "code"
        ]
        == "source_unavailable"
    )


def test_corrupt_settings_prevents_switch(tmp_path):
    prepare(tmp_path)
    (tmp_path / "config/routing-settings.json").write_text("broken")
    identity = upload(tmp_path, config("new"))
    run = Runner()
    assert (
        switch(tmp_path, "upload", identity, run, lambda _: None)["code"]
        == "routing_settings_invalid"
    )
    assert not run.calls
    assert config_checksum(
        json.loads((tmp_path / "config/config.json").read_text())
    ) == config_checksum(config("old"))

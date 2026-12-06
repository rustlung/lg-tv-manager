import json

import pytest

from lg_tv_manager.vpn_profiles import (
    active_profiles,
    config_checksum,
    extract_profiles,
    profile_id,
)


def test_extract_and_match_duplicate_names_and_configs():
    raw = json.dumps(
        {
            "remarks": "Одинаковое",
            "xrayFullConfig": json.dumps(
                {
                    "inbounds": [
                        {"protocol": "socks"},
                        {"protocol": "http"},
                        {"tag": "tv-transparent"},
                    ]
                }
            ),
        }
    )
    profiles = extract_profiles({"flutter.config_a": raw, "flutter.config_b": raw})
    assert len(profiles) == 2 and profiles[0]["id"] != profiles[1]["id"]
    assert profiles[0]["name"] == profiles[1]["name"]
    assert [x["port"] for x in profiles[0]["config"]["inbounds"]] == [18088, 18089, 18090]
    assert len(active_profiles(profiles[0]["config"], profiles)) == 2
    assert active_profiles({"inbounds": []}, profiles) == []
    assert config_checksum({"a": 1, "b": 2}) == config_checksum({"b": 2, "a": 1})


def test_reject_bad_inputs():
    with pytest.raises(ValueError):
        profile_id("../../other")
    assert (
        extract_profiles({"flutter.config_a": json.dumps({"remarks": "x", "xrayFullConfig": "{}"})})
        == []
    )

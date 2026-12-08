"""Fixed, host-side split-tunnel rules and strictly validated persistent switches."""

import json
import os
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from lg_tv_manager.vpn_profiles import config_checksum

TWITCH_DOMAINS = (
    "domain:twitch.tv",
    "domain:ttvnw.net",
    "domain:jtvnw.net",
    "domain:twitchcdn.net",
)
KINOPUB_DOMAINS = ("domain:cdntogo.net",)


@dataclass(frozen=True)
class RoutingSettings:
    smarttwitch_direct: bool = False
    kinopub_cdn_direct: bool = False

    @classmethod
    def parse(cls, value: object) -> "RoutingSettings":
        if (
            not isinstance(value, dict)
            or set(value) != {"smarttwitch_direct", "kinopub_cdn_direct"}
            or any(type(item) is not bool for item in value.values())
        ):
            raise ValueError("invalid routing settings")
        return cls(**value)

    def as_dict(self) -> dict[str, bool]:
        return {
            "smarttwitch_direct": self.smarttwitch_direct,
            "kinopub_cdn_direct": self.kinopub_cdn_direct,
        }


def load_settings(path: Path) -> RoutingSettings:
    if not path.exists() and not path.is_symlink():
        return RoutingSettings()
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024:
        raise ValueError("unsafe routing settings")
    if os.name == "posix" and path.stat().st_uid != os.getuid():
        raise ValueError("routing settings owner mismatch")
    return RoutingSettings.parse(json.loads(path.read_bytes()))


def settings_bytes(settings: RoutingSettings) -> bytes:
    return json.dumps(settings.as_dict(), sort_keys=True, separators=(",", ":")).encode()


def _rule(domains: tuple[str, ...]) -> dict:
    return {
        "type": "field",
        "inboundTag": ["tv-transparent"],
        "domain": list(domains),
        "outboundTag": "direct",
    }


def overlay(config: dict, settings: RoutingSettings) -> dict:
    result = deepcopy(config)
    if not any(settings.as_dict().values()):
        return result
    inbound = result.get("inbounds")
    outbound = result.get("outbounds")
    routing = result.get("routing")
    if (
        not isinstance(inbound, list)
        or not isinstance(outbound, list)
        or not isinstance(routing, dict)
        or not isinstance(routing.get("rules"), list)
        or not any(isinstance(x, dict) and x.get("tag") == "tv-transparent" for x in inbound)
        or not any(isinstance(x, dict) and x.get("tag") == "direct" for x in outbound)
    ):
        raise ValueError("routing requires tv-transparent inbound, direct outbound and rules")
    rules = result["routing"]["rules"]
    additions = []
    for enabled, domains in (
        (settings.smarttwitch_direct, TWITCH_DOMAINS),
        (settings.kinopub_cdn_direct, KINOPUB_DOMAINS),
    ):
        rule = _rule(domains)
        if enabled and rule not in rules:
            additions.append(rule)
    rules[:0] = additions
    return result


def matching_profiles(config: dict, profiles: list[dict], settings: RoutingSettings) -> list[str]:
    actual = config_checksum(config)
    matches = []
    for profile in profiles:
        try:
            if config_checksum(overlay(profile["config"], settings)) == actual:
                matches.append(profile["id"])
        except (KeyError, ValueError, TypeError):
            continue
    return matches

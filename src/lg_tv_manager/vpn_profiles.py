"""Pure profile normalization and matching shared by VPN integration tooling."""

import hashlib
import json
from copy import deepcopy
from typing import Any


def canonical_config(config: dict[str, Any]) -> bytes:
    if not isinstance(config, dict):
        raise ValueError("Xray configuration must be an object")
    return json.dumps(
        config, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def config_checksum(config: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_config(config)).hexdigest()


def profile_id(source_key: str) -> str:
    if not source_key.startswith("flutter.config_") or len(source_key) <= len("flutter.config_"):
        raise ValueError("invalid profile source key")
    return hashlib.sha256(source_key.encode("utf-8")).hexdigest()


def normalize_config(config: dict[str, Any]) -> dict[str, Any]:
    result = deepcopy(config)
    inbounds = result.get("inbounds")
    if not isinstance(inbounds, list) or not all(isinstance(item, dict) for item in inbounds):
        raise ValueError("invalid inbounds")
    result["inbounds"] = []
    protocols = set()
    for inbound in inbounds:
        if inbound.get("tag") == "tv-transparent":
            continue
        inbound["listen"] = "127.0.0.1"
        if inbound.get("protocol") in {"socks", "http"}:
            protocols.add(inbound["protocol"])
            inbound["port"] = 18088 if inbound["protocol"] == "socks" else 18089
        result["inbounds"].append(inbound)
    if not {"socks", "http"}.issubset(protocols):
        raise ValueError("SOCKS and HTTP inbounds are required")
    result["inbounds"].append(
        {
            "tag": "tv-transparent",
            "listen": "192.168.0.129",
            "port": 18090,
            "protocol": "dokodemo-door",
            "settings": {"network": "tcp", "followRedirect": True},
            "streamSettings": {"sockopt": {"tproxy": "redirect"}},
            "sniffing": {"enabled": True, "destOverride": ["http", "tls"]},
        }
    )
    return result


def extract_profiles(preferences: dict[str, Any]) -> list[dict[str, Any]]:
    profiles = []
    for key, raw in preferences.items():
        if not key.startswith("flutter.config_"):
            continue
        try:
            item = json.loads(raw)
            if (
                not isinstance(item, dict)
                or not item.get("xrayFullConfig")
                or item.get("isEncoded")
            ):
                continue
            config = normalize_config(json.loads(item["xrayFullConfig"]))
            name = item.get("remarks")
            if not isinstance(name, str) or not name.strip():
                continue
            identity = profile_id(key)
        except (TypeError, ValueError):
            continue
        profiles.append(
            {
                "id": identity,
                "name": name,
                "checksum": config_checksum(config),
                "config": config,
            }
        )
    return profiles


def active_profiles(config: dict[str, Any], profiles: list[dict[str, Any]]) -> list[str]:
    checksum = config_checksum(config)
    return [profile["id"] for profile in profiles if profile["checksum"] == checksum]

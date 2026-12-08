"""Fixed host-side privileged operations; invoked only by the controller launcher."""

import argparse
import json
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from lg_tv_manager.vpn_routing import RoutingSettings, load_settings, matching_profiles
from lg_tv_manager.vpn_store import current_manifest, current_profiles
from lg_tv_manager.vpn_switch import _json, apply_routing_settings, recover, run_fixed, switch

PROFILE_ID = re.compile(r"[0-9a-f]{64}\Z")
ROOT = Path("/home/rustlung/services/tv-vpn")


def profiles(root: Path) -> dict:
    manifest = current_manifest(root / "profile-store")
    safe = [
        {"id": item["id"], "name": item["name"], "checksum": item["checksum"]}
        for item in (manifest or {}).get("profiles", [])
    ]
    return {
        "profiles": safe,
        "synced_at": (manifest or {}).get("synced_at"),
    }


def status(root: Path, run=run_fixed) -> dict:
    try:
        listing = profiles(root)
        actual = _json(root / "config" / "config.json")
        settings = load_settings(root / "config" / "routing-settings.json")
        matches = matching_profiles(actual, current_profiles(root / "profile-store"), settings)
        active = "known" if len(matches) == 1 else "ambiguous" if matches else "external"
    except (OSError, ValueError, KeyError):
        listing, matches, active = {"profiles": [], "synced_at": None}, [], "unknown"
    try:
        process = subprocess.run(
            ["docker", "compose", "ps", "--status", "running", "--services", "xray"],
            cwd=root,
            timeout=15,
            capture_output=True,
            check=False,
            text=True,
        )
        xray = ("xray" in process.stdout.splitlines()) if process.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        xray = None
    proxy = run(
        [
            "curl",
            "--silent",
            "--fail",
            "--proxy",
            "socks5h://127.0.0.1:18088",
            "--connect-timeout",
            "5",
            "--max-time",
            "15",
            "https://api.service-kp.com/",
            "-o",
            "/dev/null",
        ],
        root,
        20,
    )
    return {
        "xray_running": xray,
        "proxy_reachable": proxy,
        "checked_at": datetime.now(UTC).isoformat(),
        "active_state": active,
        "active_profile_ids": matches,
        "synced_at": listing["synced_at"],
    }


def execute(action: str, identity: str | None = None, root: Path = ROOT) -> dict:
    if action == "routing" and identity is None:
        try:
            return load_settings(root / "config" / "routing-settings.json").as_dict()
        except (OSError, ValueError):
            return {"code": "routing_settings_invalid"}
    if action == "set-routing" and identity in {"00", "01", "10", "11"}:
        return apply_routing_settings(root, RoutingSettings(identity[0] == "1", identity[1] == "1"))
    if action == "profiles" and identity is None:
        return profiles(root)
    if action == "status" and identity is None:
        return status(root)
    if action == "recover" and identity is None:
        return recover(root)
    if action == "switch" and identity and PROFILE_ID.fullmatch(identity):
        return switch(root, "profile", identity)
    return {"code": "invalid_input"}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action", choices=["profiles", "status", "recover", "switch", "routing", "set-routing"]
    )
    parser.add_argument("identity", nargs="?")
    args = parser.parse_args()
    try:
        result = execute(args.action, args.identity)
    except Exception:
        result = {"code": "executor_error"}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()

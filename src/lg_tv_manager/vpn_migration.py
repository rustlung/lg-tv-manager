"""One-purpose, host-side migration of the verified December 2026 experiment."""

import argparse
import json
import time
from copy import deepcopy
from pathlib import Path

from lg_tv_manager.vpn_profiles import config_checksum
from lg_tv_manager.vpn_routing import RoutingSettings, load_settings, overlay
from lg_tv_manager.vpn_switch import (
    HEX64,
    _apply_locked,
    _json,
    _result,
    operation_lock,
    recover_locked,
    run_fixed,
)

BACKUPS = (
    "config.json.before-twitch-direct.20261207T124915Z",
    "config.json.before-access-log.20261207T130230Z",
    "config.json.before-kinopub-direct.20261207T132139Z",
)
TWITCH = RoutingSettings(True, False)
BOTH = RoutingSettings(True, True)
KINOPUB = RoutingSettings(False, True)


def _verified_source(config_dir: Path, active: dict) -> dict:
    baseline, before_log, before_kinopub = [_json(config_dir / name) for name in BACKUPS]
    if (
        before_log == baseline
        or before_log != overlay(baseline, TWITCH)
        or "log" not in before_kinopub
        or ("log" in baseline and before_kinopub["log"] == baseline["log"])
    ):
        raise ValueError("unverified migration lineage")
    restored_log = deepcopy(before_kinopub)
    if "log" in baseline:
        restored_log["log"] = deepcopy(baseline["log"])
    else:
        del restored_log["log"]
    if (
        restored_log != before_log
        or active == before_kinopub
        or active != overlay(before_kinopub, KINOPUB)
    ):
        raise ValueError("unverified migration lineage")
    return baseline


def migration(
    root: Path, action: str, expected_checksum: str | None = None, run=run_fixed, sleep=time.sleep
) -> dict:
    if action not in {"audit", "apply"} or (
        action == "apply"
        and (not isinstance(expected_checksum, str) or not HEX64.fullmatch(expected_checksum))
    ):
        return _result("invalid_input")
    root = root.resolve()
    with operation_lock(root) as acquired:
        if not acquired:
            return _result("busy")
        config_dir = root / "config"
        if (config_dir / ".switch-state.json").exists():
            return _result("recovery_required")
        try:
            settings_path = config_dir / "routing-settings.json"
            if settings_path.exists() or settings_path.is_symlink():
                # This migration is only for the pre-M9 experimental state.
                return _result("migration_state_mismatch")
            if (config_dir / "active-base.json").exists():
                return _result("migration_state_mismatch")
            active = _json(config_dir / "config.json")
            source = _verified_source(config_dir, active)
            checksum = config_checksum(active)
            if action == "audit":
                return _result(
                    "migration_ready",
                    active_checksum=checksum,
                    base_checksum=config_checksum(source),
                    target_checksum=config_checksum(overlay(source, BOTH)),
                )
            if checksum != expected_checksum:
                return _result("migration_state_mismatch")
            return _apply_locked(root, source, BOTH, load_settings(settings_path), run, sleep)
        except (OSError, ValueError, KeyError, json.JSONDecodeError):
            if (config_dir / ".switch-state.json").exists():
                return _result("internal_error", rollback=recover_locked(root, run, sleep))
            return _result("migration_state_mismatch")
        finally:
            (config_dir / "candidate.json").unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["audit", "apply"])
    parser.add_argument("expected_checksum", nargs="?")
    parser.add_argument("--root", type=Path, default=Path.home() / "services" / "tv-vpn")
    args = parser.parse_args()
    result = migration(args.root, args.action, args.expected_checksum)
    print(json.dumps(result, ensure_ascii=False))
    if result["code"] not in {"migration_ready", "switched", "already_active"}:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

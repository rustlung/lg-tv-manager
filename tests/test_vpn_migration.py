import json

import pytest

from lg_tv_manager.vpn_migration import BACKUPS, BOTH, KINOPUB, TWITCH, migration
from lg_tv_manager.vpn_routing import load_settings, overlay


def config():
    return {
        "log": {"loglevel": "warning"},
        "inbounds": [{"tag": "tv-transparent"}],
        "outbounds": [{"tag": "direct"}],
        "routing": {
            "rules": [
                {"type": "field", "outboundTag": "proxy", "domain": ["domain:one.test"]},
                {"type": "field", "outboundTag": "proxy", "domain": ["domain:two.test"]},
                {"type": "field", "outboundTag": "direct", "domain": ["domain:three.test"]},
            ]
        },
    }


class Runner:
    def __init__(self, fails=()):
        self.calls = []
        self.fails = list(fails)

    def __call__(self, argv, root, timeout):
        self.calls.append(argv)
        return not self.fails.pop(0) if self.fails else True


def prepare(root, *, original_log=True):
    directory = root / "config"
    directory.mkdir()
    base = config()
    if not original_log:
        del base["log"]
    twitch = overlay(base, TWITCH)
    access = json.loads(json.dumps(twitch))
    access["log"] = {"access": "", "loglevel": "warning"}
    active = overlay(access, KINOPUB)
    for name, value in zip(BACKUPS, (base, twitch, access), strict=True):
        (directory / name).write_text(json.dumps(value))
    (directory / "config.json").write_text(json.dumps(active))
    return base, active


def test_missing_original_log_audit_apply_and_exact_rules(tmp_path):
    base, active = prepare(tmp_path, original_log=False)
    assert [
        len(base["routing"]["rules"]),
        len(overlay(base, TWITCH)["routing"]["rules"]),
        len(active["routing"]["rules"]),
    ] == [3, 4, 5]
    assert (
        active["routing"]["rules"][0]
        == overlay(overlay(base, TWITCH), KINOPUB)["routing"]["rules"][0]
    )
    assert active["routing"]["rules"][1] == overlay(base, TWITCH)["routing"]["rules"][0]
    audit = migration(tmp_path, "audit")
    assert audit["code"] == "migration_ready"
    assert json.loads((tmp_path / "config/config.json").read_text()) == active
    run = Runner()
    assert (
        migration(tmp_path, "apply", audit["active_checksum"], run, lambda _: None)["code"]
        == "switched"
    )
    result = json.loads((tmp_path / "config/config.json").read_text())
    assert result == overlay(base, BOTH)
    assert "log" not in result
    assert "log" not in json.loads((tmp_path / "config/active-base.json").read_text())
    assert load_settings(tmp_path / "config/routing-settings.json") == BOTH
    assert len(run.calls) == 3


@pytest.mark.parametrize("changed_file", [BACKUPS[1], BACKUPS[2], "config.json"])
def test_missing_original_log_rejects_unrelated_change(tmp_path, changed_file):
    prepare(tmp_path, original_log=False)
    path = tmp_path / "config" / changed_file
    changed = json.loads(path.read_text())
    changed["extra"] = "unexpected"
    path.write_text(json.dumps(changed))
    run = Runner()
    assert migration(tmp_path, "audit", run=run)["code"] == "migration_state_mismatch"
    assert run.calls == []


def test_missing_original_log_rejects_rule_reordering_or_missing_access_log(tmp_path):
    prepare(tmp_path, original_log=False)
    before_access = tmp_path / "config" / BACKUPS[1]
    reordered = json.loads(before_access.read_text())
    reordered["routing"]["rules"][:2] = reversed(reordered["routing"]["rules"][:2])
    before_access.write_text(json.dumps(reordered))
    assert migration(tmp_path, "audit")["code"] == "migration_state_mismatch"
    # Restore the actual no-log stage before testing the diagnostic stage.
    no_log = config()
    del no_log["log"]
    before_access.write_text(json.dumps(overlay(no_log, TWITCH)))
    before_kinopub = tmp_path / "config" / BACKUPS[2]
    changed = json.loads(before_kinopub.read_text())
    del changed["log"]
    before_kinopub.write_text(json.dumps(changed))
    assert migration(tmp_path, "audit")["code"] == "migration_state_mismatch"


def test_audit_and_atomic_migration(tmp_path):
    base, active = prepare(tmp_path)
    audit = migration(tmp_path, "audit")
    assert audit["code"] == "migration_ready"
    assert json.loads((tmp_path / "config/config.json").read_text()) == active
    run = Runner()
    assert (
        migration(tmp_path, "apply", audit["active_checksum"], run, lambda _: None)["code"]
        == "switched"
    )
    assert len(run.calls) == 3
    assert json.loads((tmp_path / "config/config.json").read_text()) == overlay(base, BOTH)
    assert json.loads((tmp_path / "config/active-base.json").read_text()) == base
    assert load_settings(tmp_path / "config/routing-settings.json") == BOTH
    assert not (tmp_path / "config/.switch-state.json").exists()


def test_migration_refuses_changed_provenance_and_checksum(tmp_path):
    _, active = prepare(tmp_path)
    audit = migration(tmp_path, "audit")
    assert migration(tmp_path, "apply", "0" * 64)["code"] == "migration_state_mismatch"
    (tmp_path / "config/config.json").write_text(json.dumps({**active, "extra": True}))
    assert (
        migration(tmp_path, "apply", audit["active_checksum"])["code"] == "migration_state_mismatch"
    )
    (tmp_path / "config/config.json").write_text(json.dumps(active))
    (tmp_path / "config" / BACKUPS[1]).write_text(json.dumps(config()))
    assert migration(tmp_path, "audit")["code"] == "migration_state_mismatch"


@pytest.mark.parametrize(
    "failures,expected",
    [
        ([True], "validation_failed"),
        ([False, True, False, False], "activation_failed"),
        ([False, False, True, True, True, False, False], "connection_failed"),
    ],
)
def test_migration_rollback_keeps_experiment(tmp_path, failures, expected):
    _, active = prepare(tmp_path)
    checksum = migration(tmp_path, "audit")["active_checksum"]
    run = Runner(failures)
    result = migration(tmp_path, "apply", checksum, run, lambda _: None)
    assert result["code"] == expected
    assert json.loads((tmp_path / "config/config.json").read_text()) == active
    assert not (tmp_path / "config/routing-settings.json").exists()
    assert not (tmp_path / "config/active-base.json").exists()

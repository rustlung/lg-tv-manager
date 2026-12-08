import json

import pytest

from lg_tv_manager.vpn_migration import BACKUPS, BOTH, KINOPUB, TWITCH, migration
from lg_tv_manager.vpn_routing import load_settings, overlay


def config():
    return {
        "log": {"loglevel": "warning"},
        "inbounds": [{"tag": "tv-transparent"}],
        "outbounds": [{"tag": "direct"}],
        "routing": {"rules": [{"type": "field", "outboundTag": "proxy"}]},
    }


class Runner:
    def __init__(self, fails=()):
        self.calls = []
        self.fails = list(fails)

    def __call__(self, argv, root, timeout):
        self.calls.append(argv)
        return not self.fails.pop(0) if self.fails else True


def prepare(root):
    directory = root / "config"
    directory.mkdir()
    base = config()
    twitch = overlay(base, TWITCH)
    access = json.loads(json.dumps(twitch))
    access["log"] = {"loglevel": "warning", "access": "/tmp/access.log"}
    active = overlay(access, KINOPUB)
    for name, value in zip(BACKUPS, (base, twitch, access), strict=True):
        (directory / name).write_text(json.dumps(value))
    (directory / "config.json").write_text(json.dumps(active))
    return base, active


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

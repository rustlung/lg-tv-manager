import json
import os
import threading

import pytest

from lg_tv_manager.vpn_profiles import config_checksum
from lg_tv_manager.vpn_store import import_upload
from lg_tv_manager.vpn_switch import operation_lock, recover, switch


def cfg(secret):
    return {
        "inbounds": [{"protocol": "socks"}, {"protocol": "http"}],
        "outbounds": [{"secret": secret}],
    }


def setup(root, secret="old"):
    (root / "config").mkdir()
    (root / "profile-incoming").mkdir(mode=0o700)
    (root / "config" / "config.json").write_text(json.dumps(cfg(secret)))


def uploaded(root, identity="a" * 32):
    (root / "profile-incoming" / f"switch-{identity}.json").write_text(json.dumps(cfg("new")))
    return identity


class Runner:
    def __init__(self, fails=()):
        self.calls = []
        self.fails = list(fails)

    def __call__(self, argv, cwd, timeout):
        self.calls.append(argv)
        return not self.fails.pop(0) if self.fails else True


def test_switch_success_and_already_active(tmp_path):
    setup(tmp_path)
    identity = uploaded(tmp_path)
    run = Runner()
    assert switch(tmp_path, "upload", identity, run, lambda _: None)["code"] == "switched"
    assert config_checksum(
        json.loads((tmp_path / "config/config.json").read_text())
    ) == config_checksum(cfg("new"))
    uploaded(tmp_path)
    before = len(run.calls)
    assert switch(tmp_path, "upload", identity, run, lambda _: None) == {
        "code": "already_active",
        "connection_verified": False,
    }
    assert len(run.calls) == before
    assert not (tmp_path / "config/candidate.json").exists()


def test_validation_and_rollback(tmp_path):
    setup(tmp_path)
    identity = uploaded(tmp_path)
    run = Runner([True])
    assert switch(tmp_path, "upload", identity, run, lambda _: None)["code"] == "validation_failed"
    assert json.loads((tmp_path / "config/config.json").read_text()) == cfg("old")
    uploaded(tmp_path)
    run = Runner([False, True, False, False])
    result = switch(tmp_path, "upload", identity, run, lambda _: None)
    assert result["code"] == "activation_failed"
    assert result["rollback"]["connection_restored"] is True
    assert json.loads((tmp_path / "config/config.json").read_text()) == cfg("old")


def test_recovery_and_invalid_ids(tmp_path):
    setup(tmp_path)
    assert switch(tmp_path, "profile", "../bad")["code"] == "invalid_input"
    assert switch(tmp_path, "profile", "a" * 64)["code"] == "profile_not_found"
    (tmp_path / "profile-incoming" / f"switch-{'f' * 32}.json").write_text("invalid json")
    assert switch(tmp_path, "upload", "f" * 32)["code"] == "invalid_input"
    config = tmp_path / "config"
    (config / "previous.json").write_text(json.dumps(cfg("old")))
    (config / "config.json").write_text(json.dumps(cfg("new")))
    (config / ".switch-state.json").write_text('{"version":1,"phase":"checking"}')
    assert recover(tmp_path, Runner(), lambda _: None)["connection_restored"] is True
    assert json.loads((config / "config.json").read_text()) == cfg("old")
    assert not (config / ".switch-state.json").exists()


def test_profile_snapshot_integrity(tmp_path):
    setup(tmp_path)
    identity = "b" * 32
    (tmp_path / "profile-incoming" / f"{identity}.json").write_text(
        json.dumps(
            {
                "format": 1,
                "profiles": [
                    {"source_key": "flutter.config_x", "name": "Test", "config": cfg("new")}
                ],
            }
        )
    )
    manifest = import_upload(tmp_path, identity)
    profile = manifest["profiles"][0]["id"]
    assert switch(tmp_path, "profile", profile, Runner(), lambda _: None)["code"] == "switched"


def test_busy_and_failed_restoration(tmp_path):
    setup(tmp_path)
    identity = uploaded(tmp_path)
    with operation_lock(tmp_path) as acquired:
        assert acquired
        assert switch(tmp_path, "upload", identity)["code"] == "busy"
        assert (tmp_path / "profile-incoming" / f"switch-{identity}.json").exists()
        assert not (tmp_path / "config/candidate.json").exists()
    run = Runner([False, True, False, True, True, True])
    result = switch(tmp_path, "upload", identity, run, lambda _: None)
    assert result["rollback"]["code"] == "restored_connection_unavailable"
    assert (tmp_path / "config/.switch-state.json").exists()
    assert recover(tmp_path, Runner(), lambda _: None)["connection_restored"] is True


def test_recovery_before_activation(tmp_path):
    setup(tmp_path)
    config = tmp_path / "config"
    (config / "previous.json").write_text(json.dumps(cfg("old")))
    (config / ".switch-state.json").write_text('{"version":1,"phase":"prepared"}')
    assert recover(tmp_path, Runner(), lambda _: None)["code"] == "connection_failed_rolled_back"
    assert json.loads((config / "config.json").read_text()) == cfg("old")


def test_failed_restore_restart_keeps_recovery_state(tmp_path):
    setup(tmp_path, "secret-value")
    identity = uploaded(tmp_path)
    run = Runner([False, True, True])
    result = switch(tmp_path, "upload", identity, run, lambda _: None)
    assert result["rollback"] == {
        "code": "restore_failed",
        "file_restored": True,
        "connection_restored": False,
    }
    assert "secret-value" not in json.dumps(result)
    assert (tmp_path / "config/.switch-state.json").exists()


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX flock")
def test_import_waits_for_shared_switch_lock(tmp_path):
    setup(tmp_path)
    identity = "c" * 32
    (tmp_path / "profile-incoming" / f"{identity}.json").write_text(
        json.dumps(
            {
                "format": 1,
                "profiles": [
                    {"source_key": "flutter.config_x", "name": "Test", "config": cfg("new")}
                ],
            }
        )
    )
    finished = threading.Event()

    def importer():
        import_upload(tmp_path, identity)
        finished.set()

    with operation_lock(tmp_path) as acquired:
        assert acquired
        worker = threading.Thread(target=importer)
        worker.start()
        assert not finished.wait(0.1)
    worker.join(timeout=3)
    assert finished.is_set()

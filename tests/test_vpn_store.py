import json

import pytest

import lg_tv_manager.vpn_store as vpn_store
from lg_tv_manager.vpn_store import current_manifest, import_upload


def config(secret="test-placeholder"):
    return {
        "inbounds": [{"protocol": "socks"}, {"protocol": "http"}],
        "outbounds": [{"protocol": "vless", "settings": {"id": secret}}],
    }


def upload(root, identity, profiles):
    incoming = root / "profile-incoming"
    incoming.mkdir(exist_ok=True)
    (incoming / f"{identity}.json").write_text(
        json.dumps({"format": 1, "profiles": profiles}), encoding="utf-8"
    )


def entry(key, name, data=None):
    return {"source_key": key, "name": name, "config": data or config()}


def test_atomic_import_and_previous_generation(tmp_path):
    first = "a" * 32
    second = "b" * 32
    upload(tmp_path, first, [entry("flutter.config_a", "Один"), entry("flutter.config_b", "Один")])
    manifest = import_upload(tmp_path, first)
    assert len(manifest["profiles"]) == 2
    assert manifest["profiles"][0]["id"] != manifest["profiles"][1]["id"]
    assert "test-placeholder" not in json.dumps(manifest)
    assert current_manifest(tmp_path / "profile-store") == manifest
    old_pointer = (tmp_path / "profile-store" / "current.json").read_bytes()
    upload(tmp_path, second, [entry("flutter.config_c", "bad", {"inbounds": []})])
    with pytest.raises(ValueError):
        import_upload(tmp_path, second)
    assert (tmp_path / "profile-store" / "current.json").read_bytes() == old_pointer
    assert current_manifest(tmp_path / "profile-store") == manifest
    assert (tmp_path / "profile-store" / "generations" / first).is_dir()


def test_reject_traversal_and_empty_set(tmp_path):
    with pytest.raises(ValueError):
        import_upload(tmp_path, "../../etc/passwd")
    identity = "c" * 32
    upload(tmp_path, identity, [])
    with pytest.raises(ValueError):
        import_upload(tmp_path, identity)
    assert not (tmp_path / "profile-store" / "current.json").exists()


def test_write_failure_keeps_published_generation(tmp_path, monkeypatch):
    first, second = "d" * 32, "e" * 32
    upload(tmp_path, first, [entry("flutter.config_a", "Первый")])
    import_upload(tmp_path, first)
    upload(tmp_path, second, [entry("flutter.config_b", "Второй")])
    original = current_manifest(tmp_path / "profile-store")
    write = vpn_store._write_json

    def broken_write(path, value):
        if path.name == "manifest.json":
            raise OSError("simulated disk failure")
        write(path, value)

    monkeypatch.setattr(vpn_store, "_write_json", broken_write)
    with pytest.raises(OSError):
        import_upload(tmp_path, second)
    assert current_manifest(tmp_path / "profile-store") == original

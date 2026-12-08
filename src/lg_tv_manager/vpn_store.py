"""Host-side, offline import of VPN profiles. No Xray operations are performed."""

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from lg_tv_manager.vpn_profiles import config_checksum, normalize_config, profile_id

UPLOAD_ID = re.compile(r"[0-9a-f]{32}\Z")
GENERATION_ID = re.compile(r"[0-9a-f]{32}\Z")
MAX_UPLOAD_BYTES = 16 * 1024 * 1024
MAX_PROFILES = 500


def _write_json(path: Path, value: object) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        stream.flush()
        os.fsync(stream.fileno())


def _fsync_dir(path: Path) -> None:
    if os.name == "posix":
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _profiles(payload: object) -> list[dict]:
    if not isinstance(payload, dict) or payload.get("format") != 1:
        raise ValueError("unsupported upload format")
    items = payload.get("profiles")
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_PROFILES:
        raise ValueError("upload must contain 1 to 500 profiles")
    profiles = []
    seen = set()
    for item in items:
        if not isinstance(item, dict) or set(item) != {"source_key", "name", "config"}:
            raise ValueError("invalid profile entry")
        source_key, name = item["source_key"], item["name"]
        if not isinstance(source_key, str) or not isinstance(name, str) or not name.strip():
            raise ValueError("invalid profile metadata")
        if len(name) > 200 or any(ord(char) < 32 for char in name):
            raise ValueError("invalid profile name")
        identity = profile_id(source_key)
        if identity in seen:
            raise ValueError("duplicate profile source")
        seen.add(identity)
        config = normalize_config(item["config"])
        profiles.append(
            {"id": identity, "name": name, "checksum": config_checksum(config), "config": config}
        )
    return profiles


def current_manifest(store: Path) -> dict | None:
    pointer = store / "current.json"
    if not pointer.exists():
        return None
    data = json.loads(pointer.read_text(encoding="utf-8"))
    generation = data.get("generation")
    if not isinstance(generation, str) or not GENERATION_ID.fullmatch(generation):
        raise ValueError("invalid store pointer")
    return json.loads(
        (store / "generations" / generation / "manifest.json").read_text(encoding="utf-8")
    )


def current_profiles(store: Path) -> list[dict]:
    """Return verified source configs from one published generation."""
    pointer = store / "current.json"
    if not pointer.exists():
        return []
    data = json.loads(pointer.read_text(encoding="utf-8"))
    generation = data["generation"]
    if not isinstance(generation, str) or not GENERATION_ID.fullmatch(generation):
        raise ValueError("invalid store pointer")
    directory = store / "generations" / generation
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("unsafe store generation")
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    profiles = []
    for entry in manifest["profiles"]:
        identity = entry["id"]
        if not isinstance(identity, str) or not re.fullmatch(r"[0-9a-f]{64}", identity):
            raise ValueError("invalid profile ID")
        config_path = directory / "configs" / f"{identity}.json"
        if (
            config_path.is_symlink()
            or not config_path.is_file()
            or config_path.stat().st_size > MAX_UPLOAD_BYTES
        ):
            raise ValueError("unsafe stored profile")
        if os.name == "posix" and config_path.stat().st_uid != os.getuid():
            raise ValueError("profile owner mismatch")
        config = json.loads(config_path.read_text(encoding="utf-8"))
        if config_checksum(config) != entry["checksum"]:
            raise ValueError("profile checksum mismatch")
        profiles.append({**entry, "config": config})
    return profiles


def import_upload(root: Path, upload_id: str) -> dict:
    if not UPLOAD_ID.fullmatch(upload_id):
        raise ValueError("invalid upload ID")
    root = root.resolve()
    incoming = root / "profile-incoming"
    store = root / "profile-store"
    if incoming.is_symlink() or not incoming.is_dir():
        raise ValueError("upload directory missing")
    if os.name == "posix" and (
        incoming.stat().st_uid != os.getuid() or incoming.stat().st_mode & 0o077
    ):
        raise ValueError("upload directory permissions are too broad")
    upload = incoming / f"{upload_id}.json"
    if upload.is_symlink() or not upload.is_file() or upload.stat().st_size > MAX_UPLOAD_BYTES:
        raise ValueError("upload missing or too large")
    if os.name == "posix" and upload.stat().st_uid != os.getuid():
        raise ValueError("upload owner mismatch")
    with upload.open("rb") as stream:
        payload = json.loads(stream.read(MAX_UPLOAD_BYTES + 1))
    profiles = _profiles(payload)
    store.mkdir(mode=0o700, exist_ok=True)
    os.chmod(store, 0o700)
    (store / "generations").mkdir(mode=0o700, exist_ok=True)
    os.chmod(store / "generations", 0o700)
    # Shared with vpn_switch and the host-side update script.
    lock_path = root / ".update.lock"
    lock_fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    with os.fdopen(lock_fd, "a+b") as lock:
        if os.name == "posix":
            import fcntl

            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        generation = upload_id
        stage = Path(tempfile.mkdtemp(prefix=".stage-", dir=store))
        os.chmod(stage, 0o700)
        try:
            configs = stage / "configs"
            configs.mkdir(mode=0o700)
            manifest = {"format": 1, "synced_at": datetime.now(UTC).isoformat(), "profiles": []}
            for profile in profiles:
                _write_json(configs / f"{profile['id']}.json", profile["config"])
                manifest["profiles"].append({k: profile[k] for k in ("id", "name", "checksum")})
            _write_json(stage / "manifest.json", manifest)
            _fsync_dir(configs)
            _fsync_dir(stage)
            target = store / "generations" / generation
            if target.exists():
                raise ValueError("generation already exists")
            os.replace(stage, target)
            _fsync_dir(target.parent)
            pointer_tmp = store / f".current-{generation}.json"
            _write_json(pointer_tmp, {"generation": generation})
            os.replace(pointer_tmp, store / "current.json")
            _fsync_dir(store)
            return manifest
        finally:
            if stage.exists():
                shutil.rmtree(stage)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("upload_id")
    parser.add_argument("--root", type=Path, default=Path.home() / "services" / "tv-vpn")
    args = parser.parse_args()
    try:
        manifest = import_upload(args.root, args.upload_id)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        # Never print raw exceptions: upload content and paths may be sensitive.
        print(f"VPN profile import failed: {type(exc).__name__}", file=sys.stderr)
        raise SystemExit(1) from None
    finally:
        if UPLOAD_ID.fullmatch(args.upload_id):
            (args.root / "profile-incoming" / f"{args.upload_id}.json").unlink(missing_ok=True)
    print(f"Imported {len(manifest['profiles'])} profiles")


if __name__ == "__main__":
    main()

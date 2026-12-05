"""Container startup: register the existing key with the official webOS CLI."""

import json
import os
import stat
import subprocess
from pathlib import Path

from lg_tv_manager.config import Settings


def prepare_container_ssh(home: Path) -> None:
    ssh_dir = home / ".ssh"
    for name, source in (
        ("lg_tv_key", "/run/lg-tv-key"),
        ("known_hosts", "/run/lg-tv-known-hosts"),
    ):
        target = ssh_dir / name
        try:
            if target.is_symlink():
                if target.readlink() != Path(source):
                    raise RuntimeError("Некорректная ссылка на SSH-файл")
            else:
                target.symlink_to(source)
        except OSError as exc:
            raise RuntimeError("Не удалось подготовить каталог SSH для webOS CLI") from exc


def _readable_file(path: Path | None, label: str, private: bool = False) -> Path:
    if path is None or not path.is_file():
        raise RuntimeError(f"{label}: файл не найден")
    if path.stat().st_size == 0:
        raise RuntimeError(f"{label}: пустой файл")
    try:
        with path.open("rb") as stream:
            stream.read(1)
    except PermissionError as exc:
        raise RuntimeError(f"{label}: нет прав на чтение") from exc
    if private and os.name == "posix" and path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise RuntimeError(f"{label}: права должны исключать доступ группы и остальных")
    return path


def configure_cli(settings: Settings, home: Path) -> None:
    key = _readable_file(settings.tv_ssh_key_path, "SSH-ключ", private=True)
    _readable_file(settings.tv_ssh_known_hosts_path, "known_hosts")
    if key.parent != home / ".ssh":
        raise RuntimeError("SSH-ключ для webOS CLI должен находиться в $HOME/.ssh")
    if os.name == "posix":
        try:
            key_check = subprocess.run(
                ["ssh-keygen", "-y", "-P", "", "-f", str(key)],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError("Не удалось проверить SSH-ключ") from exc
        if key_check.returncode:
            raise RuntimeError("SSH-ключ повреждён или требует passphrase")
    profile_file = home / ".webos" / "tv" / "novacom-devices.json"
    devices = []
    if profile_file.exists():
        try:
            devices = json.loads(profile_file.read_text(encoding="utf-8"))
            if not isinstance(devices, list) or not all(isinstance(d, dict) for d in devices):
                raise ValueError("invalid profile")
        except (OSError, ValueError) as exc:
            raise RuntimeError("Профиль webOS CLI повреждён") from exc
    existing = next(
        (
            d
            for d in devices
            if d.get("name") == settings.webos_device_name and d.get("profile") == "tv"
        ),
        None,
    )
    desired = {
        "host": settings.tv_host,
        "port": settings.tv_ssh_port,
        "username": settings.tv_ssh_user,
        "privateKey": {"openSsh": key.name},
    }
    if existing is not None and all(existing.get(k) == v for k, v in desired.items()):
        return
    action = "--modify" if existing is not None else "--add"
    argv = ["ares-setup-device", action, settings.webos_device_name]
    for field, value in (
        ("host", settings.tv_host),
        ("port", settings.tv_ssh_port),
        ("username", settings.tv_ssh_user),
        ("privatekey", key.name),
    ):
        argv.extend(["--info", f"{field}={value}"])
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=20, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("Не удалось настроить профиль webOS CLI") from exc
    if result.returncode:
        output = result.stderr + "\n" + result.stdout
        known_errors = {
            "EROFS": "файловая система доступна только для чтения",
            "EACCES": "нет прав доступа к рабочему каталогу",
            "ENOENT": "не найден необходимый файл или каталог",
            "ENOSPC": "недостаточно места в рабочем каталоге",
        }
        reason = next((message for code, message in known_errors.items() if code in output), None)
        raise RuntimeError(f"webOS CLI отклонил настройку профиля: {reason or 'ошибка CLI'}")
    try:
        updated = json.loads(profile_file.read_text(encoding="utf-8"))
        if not isinstance(updated, list) or not all(isinstance(d, dict) for d in updated):
            raise ValueError("invalid profile")
    except (OSError, ValueError) as exc:
        raise RuntimeError("webOS CLI не сохранил профиль") from exc
    if not any(
        d.get("name") == settings.webos_device_name
        and d.get("profile") == "tv"
        and all(d.get(k) == v for k, v in desired.items())
        for d in updated
    ):
        raise RuntimeError("Профиль webOS CLI не совпадает с конфигурацией")


def main() -> None:
    try:
        settings = Settings()
        prepare_container_ssh(Path.home())
        configure_cli(settings, Path.home())
    except (RuntimeError, ValueError) as exc:
        raise SystemExit(f"Ошибка конфигурации: {exc}") from None
    os.execvp(
        "uvicorn",
        [
            "uvicorn",
            "lg_tv_manager.main:app",
            "--host",
            "0.0.0.0",
            "--port",
            str(settings.app_port),
            "--workers",
            "1",
            "--no-proxy-headers",
        ],
    )


if __name__ == "__main__":
    main()

import re
from pathlib import Path

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    tv_host: str = "192.168.0.146"
    tv_ssh_port: int = Field(default=9922, ge=1, le=65535)
    tv_ssh_user: str = "prisoner"
    tv_ssh_key_path: Path | None = None
    tv_ssh_known_hosts_path: Path | None = None
    tv_ssh_legacy_rsa: bool = False
    webos_device_name: str = "lgtv"
    app_host: str = "127.0.0.1"
    app_port: int = Field(default=18096, ge=1, le=65535)
    app_env: str = "development"
    connect_timeout_seconds: float = Field(default=5, gt=0, le=60)
    command_timeout_seconds: float = Field(default=15, gt=0, le=120)
    log_level: str = "INFO"
    metrics_interval_seconds: float = Field(default=5, ge=1, le=60)
    metrics_idle_seconds: float = Field(default=60, ge=5, le=3600)
    metrics_retry_seconds: float = Field(default=15, ge=5, le=300)
    history_retention_seconds: int = Field(default=1800, ge=60, le=86400)
    history_max_records: int = Field(default=720, ge=10, le=10000)
    max_processes: int = Field(default=25, ge=1, le=100)
    managed_apps: dict[str, str] = Field(
        default_factory=lambda: {
            "com.tbsniller.smarttwitchwebostv.m1": "SmartTwitch Legacy",
            "kinopub.webos": "КиноПаб",
        }
    )

    @field_validator("managed_apps")
    @classmethod
    def valid_managed_apps(cls, apps: dict[str, str]) -> dict[str, str]:
        if not apps or len(apps) > 20:
            raise ValueError("managed_apps must contain 1 to 20 applications")
        for app_id, name in apps.items():
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", app_id):
                raise ValueError("invalid managed App ID")
            if app_id == "youtube.leanback.v4" or not name.strip() or len(name) > 80:
                raise ValueError("unsupported managed application")
        return apps

    @field_validator("tv_ssh_key_path", "tv_ssh_known_hosts_path", mode="before")
    @classmethod
    def empty_path_is_unset(cls, value: str | Path | None) -> str | Path | None:
        return None if value == "" else value

    @field_validator("tv_host", "tv_ssh_user", "webos_device_name")
    @classmethod
    def safe_argument(cls, value: str) -> str:
        if not value or value.startswith("-") or any(c.isspace() or ord(c) < 32 for c in value):
            raise ValueError("must be a nonempty single command argument")
        return value

    @field_validator("log_level")
    @classmethod
    def valid_log_level(cls, value: str) -> str:
        value = value.upper()
        if value not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("invalid log level")
        return value

    @field_validator("app_env")
    @classmethod
    def valid_env(cls, value: str) -> str:
        if value not in {"development", "production", "test"}:
            raise ValueError("invalid app environment")
        return value

    @model_validator(mode="after")
    def validate_timeouts(self) -> "Settings":
        if self.command_timeout_seconds < self.connect_timeout_seconds:
            raise ValueError("command timeout must be at least connection timeout")
        return self

import re
from ipaddress import ip_network
from pathlib import Path
from urllib.parse import urlsplit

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
    allowed_client_cidrs: list[str] = Field(default_factory=lambda: ["127.0.0.0/8", "::1/128"])
    allowed_hosts: list[str] = Field(default_factory=lambda: ["127.0.0.1:18096", "localhost:18096"])
    allowed_origins: list[str] = Field(
        default_factory=lambda: ["http://127.0.0.1:18096", "http://localhost:18096"]
    )
    event_log_max_records: int = Field(default=100, ge=10, le=1000)
    vpn_enabled: bool = False
    vpn_socket_path: Path = Path("/run/lg-tv-vpn/controller.sock")
    vpn_connect_timeout_seconds: float = Field(default=2, gt=0, le=10)
    vpn_request_timeout_seconds: float = Field(default=10, gt=0, le=45)
    devmode_monitor_enabled: bool = False
    devmode_state_path: Path = Path("/run/lg-tv-devmode-state/state.json")
    devmode_schedule: str = "Ежедневно в 12:00 (время сервера)"
    devmode_stale_hours: int = Field(default=36, ge=24, le=168)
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

    @field_validator("allowed_client_cidrs")
    @classmethod
    def valid_cidrs(cls, values: list[str]) -> list[str]:
        if not values or len(values) > 16:
            raise ValueError("allowed_client_cidrs must contain 1 to 16 networks")
        for value in values:
            network = ip_network(value, strict=True)
            if not (network.is_private or network.is_loopback):
                raise ValueError("only private or loopback client networks are allowed")
        return values

    @field_validator("allowed_hosts")
    @classmethod
    def valid_hosts(cls, values: list[str]) -> list[str]:
        if not values or len(values) > 16:
            raise ValueError("explicit hosts are required")
        for value in values:
            parsed = urlsplit(f"http://{value}")
            if (
                not parsed.hostname
                or parsed.path
                or parsed.query
                or parsed.fragment
                or parsed.username
                or parsed.password
                or "*" in value
                or parsed.netloc != value
                or any(c.isspace() or ord(c) < 32 for c in value)
                or parsed.port is None
            ):
                raise ValueError("invalid allowed host")
        return values

    @field_validator("allowed_origins")
    @classmethod
    def valid_origins(cls, values: list[str]) -> list[str]:
        if not values or len(values) > 16:
            raise ValueError("explicit origins are required")
        for value in values:
            parsed = urlsplit(value)
            if (
                parsed.scheme != "http"
                or not parsed.hostname
                or parsed.port is None
                or parsed.path
                or parsed.query
                or parsed.fragment
                or parsed.username
                or parsed.password
                or "*" in value
                or any(c.isspace() or ord(c) < 32 for c in value)
                or value != f"http://{parsed.netloc}"
            ):
                raise ValueError("invalid allowed origin")
        return values

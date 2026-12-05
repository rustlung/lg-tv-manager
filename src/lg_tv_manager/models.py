from enum import StrEnum

from pydantic import BaseModel


class ConnectionState(StrEnum):
    ONLINE = "online"
    OFFLINE = "offline"


class TvInfo(BaseModel):
    device_name: str
    model_name: str | None = None
    webos_version: str | None = None
    firmware_version: str | None = None
    raw_fields: dict[str, str] = {}


class TvStatus(BaseModel):
    state: ConnectionState
    info: TvInfo | None = None
    error: str | None = None

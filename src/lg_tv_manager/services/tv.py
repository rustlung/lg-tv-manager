from typing import Protocol

from lg_tv_manager.infrastructure.command import CommandError
from lg_tv_manager.models import ConnectionState, TvInfo, TvStatus


class InfoProvider(Protocol):
    async def system_info(self) -> TvInfo: ...


class TvService:
    def __init__(self, cli: InfoProvider):
        self.cli = cli

    async def status(self) -> TvStatus:
        try:
            info = await self.cli.system_info()
        except CommandError as exc:
            return TvStatus(state=ConnectionState.OFFLINE, error=str(exc))
        return TvStatus(state=ConnectionState.ONLINE, info=info)

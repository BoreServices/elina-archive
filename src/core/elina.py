import logging
from pathlib import Path

import rum
from rum.ext import commands

from src.core.context import ElinaContext
from src.core.database import Database

PLUGINS_PATH = Path(__file__).resolve().parent.parent / "plugins"

logger = logging.getLogger(__name__)


class Elina(commands.Bot):
    def __init__(self, *, prefix: str, database_path: str, intents: rum.Intents) -> None:
        super().__init__(command_prefix=prefix, intents=intents, help_command=None)
        self.database = Database(database_path)

    async def get_context(
        self, message: rum.Message, *, cls: type[ElinaContext] = ElinaContext
    ) -> ElinaContext:
        return await super().get_context(message, cls=cls)

    async def login(self, token: str) -> None:
        await self.database.connect()
        await self.load_plugins()
        await super().login(token)

    async def close(self) -> None:
        await super().close()
        await self.database.close()

    async def load_plugins(self) -> None:
        if not PLUGINS_PATH.exists():
            return

        for plugin in sorted(PLUGINS_PATH.iterdir()):
            if plugin.is_dir() and plugin.name.isidentifier():
                await self.load_extension(f"src.plugins.{plugin.name}.{plugin.name}")

    async def on_command_error(
        self, context: ElinaContext, exception: commands.CommandError
    ) -> None:
        if isinstance(exception, commands.CommandNotFound):
            return

        logger.exception("command failed", exc_info=exception)
        await context.deny("Something went wrong.")

import sys
import tomllib
from pathlib import Path

import rum
import rum.http
from loguru import logger
from rum.ext import commands

# rum's star import shadows the rum.http submodule with the stdlib http module,
# which breaks rum.ext.tasks loops.
rum.http = sys.modules["rum.http"]

from src.core.context import ElinaContext
from src.core.database import Database
from src.core.settings import Settings
from src.core.ui.help import Help

PYPROJECT_PATH = Path(__file__).resolve().parents[2] / "pyproject.toml"
VERSION = tomllib.loads(PYPROJECT_PATH.read_text())["project"]["version"]


class Elina(commands.Bot):
    def __init__(
        self,
        *,
        prefix: str,
        database_url: str,
        database_auth_token: str = "",
        intents: rum.Intents,
    ) -> None:
        super().__init__(command_prefix=prefix, intents=intents, help_command=None)
        self.prefix = prefix
        self.database = Database(database_url, database_auth_token)
        self.settings = Settings(self.database)

    async def get_prefix(self, message: rum.Message) -> list[str]:
        prefixes = [self.prefix]

        if message.guild:
            guild_prefix = await self.settings.guild_prefix(message.guild.id)
            if guild_prefix:
                prefixes.insert(0, guild_prefix)

        user_prefix = await self.settings.user_prefix(message.author.id)
        if user_prefix:
            prefixes.insert(0, user_prefix)

        return list(dict.fromkeys(prefixes))

    async def get_context(
        self, message: rum.Message, *, cls: type[ElinaContext] = ElinaContext
    ) -> ElinaContext:
        return await super().get_context(message, cls=cls)

    async def login(self, token: str) -> None:
        await self.database.connect()
        await self.load_plugins()
        self.add_cog(Help(self))
        await super().login(token)
        logger.info(f"Logged in as {self.user}")


    async def close(self) -> None:
        await super().close()
        await self.database.close()

    async def load_plugins(self) -> None:
        PLUGINS_PATH = Path(__file__).resolve().parent.parent / "plugins"
        if not PLUGINS_PATH.exists():
            return

        for plugin in sorted(PLUGINS_PATH.iterdir()):
            if plugin.is_dir() and plugin.name.isidentifier():
                self.load_extension(f"src.plugins.{plugin.name}.{plugin.name}")
                logger.info(f"Loaded extension {plugin.name}")

    async def on_command_error(
        self, context: ElinaContext, exception: commands.CommandError
    ) -> None:
        if isinstance(exception, commands.CommandNotFound):
            return

        if isinstance(exception, commands.MissingRequiredArgument):
            if isinstance(context.command, commands.Group):
                await context.send_group_help(context.command)
            else:
                await context.send_command_help(context.command)
            return

        if isinstance(exception, commands.CommandError):
            await context.warn(str(exception))
            return

        logger.opt(exception=exception).error("command failed")
        await context.deny("Something went wrong.")

import psutil
import rum
from rum.ext import commands

from src.core.context import ElinaContext
from src.core.elina import VERSION
from src.core.ui.embed import card


class Information(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @commands.command(name="ping")
    async def ping(self, context: ElinaContext) -> None:
        await context.approve(f"pong! `{round(self.bot.latency * 1000)}ms`")

    @commands.command(name="botinfo", aliases=["bi", "about"])
    async def botinfo(self, context: ElinaContext) -> None:
        guilds = len(self.bot.guilds)
        users = sum(guild.member_count or 0 for guild in self.bot.guilds)
        cpu = round(psutil.cpu_percent())
        memory = round(psutil.Process().memory_info().rss / 1024**2)

        await context.reply(
            view=card(
                f"## bore.\n"
                f"Advanced utility bot with hundreds of commands to choose from.\n"
                f"**Trusted by** `{guilds}` **Guilds with** `{users}` **users combined.**\n"
                f"{{separator.small}}\n"
                f"**System**\n"
                f"CPU: `{cpu}%`\n"
                f"Ram: `{memory} MB`\n"
                f"Rum Version: `{rum.__version__}`\n"
                f"{{separator.small}}\n"
                f"-# running elina {VERSION}"
            ),
            mention_author=False,
            allowed_mentions=rum.AllowedMentions.none(),
        )


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Information(bot))

from collections.abc import Sequence

import rum
from rum.ext import commands

from src.core.ui.command_help import GroupHelpView, command_help_text
from src.core.ui.confirm import ConfirmView
from src.core.ui.embed import card
from src.core.ui.paginator import Paginator

WARN_EMOJI = "<:bwarn:1568491077042708612>"
APPROVE_EMOJI = "<:bapprove:1568491069308407838>"
DENY_EMOJI = "<:bdeny:1568491072978550815>"


class ElinaContext(commands.Context):
    async def _status(self, emoji: str, message: str) -> None:
        await self.reply(
            view=card(f"{emoji} {self.author.mention}: {message}"),
            mention_author=False,
            allowed_mentions=rum.AllowedMentions.none(),
        )

    async def warn(self, message: str) -> None:
        await self._status(WARN_EMOJI, message)

    async def approve(self, message: str) -> None:
        await self._status(APPROVE_EMOJI, message)

    async def deny(self, message: str) -> None:
        await self._status(DENY_EMOJI, message)

    async def show(self, view: rum.ui.DesignerView) -> None:
        await self.reply(
            view=view,
            mention_author=False,
            allowed_mentions=rum.AllowedMentions.none(),
        )

    async def send_command_help(self, command: commands.Command) -> None:
        await self.show(card(command_help_text(self.clean_prefix, command)))

    async def send_group_help(self, group: commands.Group) -> None:
        if not group.commands:
            await self.send_command_help(group)
            return

        await self.reply(
            view=GroupHelpView(self.clean_prefix, group),
            mention_author=False,
            allowed_mentions=rum.AllowedMentions.none(),
        )

    async def paginate(self, pages: Sequence[str]) -> None:
        await self.reply(
            view=Paginator(pages, self.author.id),
            mention_author=False,
            allowed_mentions=rum.AllowedMentions.none(),
        )

    async def yes_no(self, prompt: str) -> bool:
        view = ConfirmView(self.author.id, prompt)
        message = await self.reply(
            view=view,
            mention_author=False,
            allowed_mentions=rum.AllowedMentions.none(),
        )
        await view.wait()
        await message.delete()
        return bool(view.value)

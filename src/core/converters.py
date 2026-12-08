from __future__ import annotations

import re
from datetime import timedelta

import rum
from rum.ext import commands

DURATION_PATTERN = r"\s?".join(
    [
        r"((?P<years>\d+?)\s?(years?|y))?",
        r"((?P<months>\d+?)\s?(months?|mo))?",
        r"((?P<weeks>\d+?)\s?(weeks?|w))?",
        r"((?P<days>\d+?)\s?(days?|d))?",
        r"((?P<hours>\d+?)\s?(hours?|hrs|hr?))?",
        r"((?P<minutes>\d+?)\s?(minutes?|mins?|m(?!o)))?",
        r"((?P<seconds>\d+?)\s?(seconds?|secs?|s))?",
    ]
)


class Duration(commands.Converter):
    """Parse values such as ``1d2h30m`` into a :class:`datetime.timedelta`."""

    def __init__(
        self,
        *,
        minimum: timedelta | None = None,
        maximum: timedelta | None = None,
    ) -> None:
        self.minimum = minimum
        self.maximum = maximum

    async def convert(self, ctx: commands.Context, argument: str) -> timedelta:
        matches = re.fullmatch(DURATION_PATTERN, argument, re.IGNORECASE)
        if not matches:
            raise commands.BadArgument("That isn't a valid duration.")

        units = {
            unit: int(amount)
            for unit, amount in matches.groupdict().items()
            if amount
        }
        if not units:
            raise commands.BadArgument("That isn't a valid duration.")

        try:
            duration = timedelta(**units)
        except OverflowError as error:
            raise commands.BadArgument("That duration is too long.") from error

        if self.minimum and duration < self.minimum:
            raise commands.BadArgument("That duration is too short.")

        if self.maximum and duration > self.maximum:
            raise commands.BadArgument("That duration is too long.")

        return duration


class MemberOrUser(commands.Converter):
    """Resolve a member when possible, falling back to a user."""

    async def convert(self, ctx: commands.Context, argument: str):
        try:
            return await commands.MemberConverter().convert(ctx, argument)
        except commands.BadArgument:
            return await commands.UserConverter().convert(ctx, argument)


class TouchableMember(commands.MemberConverter):
    """A member the author is allowed to moderate."""

    def __init__(self, *, allow_author: bool = False) -> None:
        self.allow_author = allow_author
        super().__init__()

    async def check(self, ctx: commands.Context, member: rum.Member) -> None:
        if ctx.author.id == ctx.guild.owner_id:
            return

        if member.id == ctx.guild.owner_id:
            raise commands.BadArgument("You can't moderate the server owner.")

        if member == ctx.author and not self.allow_author:
            raise commands.BadArgument(
                f"You can't {ctx.command.qualified_name} yourself."
            )

        if member.top_role >= ctx.author.top_role:
            raise commands.BadArgument(
                f"You can't {ctx.command.qualified_name} {member.mention} because of role hierarchy."
            )

        if member.top_role >= ctx.guild.me.top_role:
            raise commands.BadArgument(
                f"I can't {ctx.command.qualified_name} {member.mention} because of role hierarchy."
            )

    async def convert(self, ctx: commands.Context, argument: str) -> rum.Member:
        member = await super().convert(ctx, argument)
        await self.check(ctx, member)
        return member


class GoodRole(commands.RoleConverter):
    """A role that sits below both the author and the bot."""

    async def convert(self, ctx: commands.Context, argument: str) -> rum.Role:
        role = await super().convert(ctx, argument)

        if ctx.author.id == ctx.guild.owner_id:
            return role

        if role >= ctx.guild.me.top_role:
            raise commands.BadArgument(
                f"{role.mention} is higher than my highest role."
            )

        if role >= ctx.author.top_role:
            raise commands.BadArgument(
                f"{role.mention} is higher than your highest role."
            )

        return role

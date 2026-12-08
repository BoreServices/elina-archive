from __future__ import annotations

import asyncio
import re
import time
from contextlib import suppress
from datetime import datetime, timedelta, timezone

import rum
from rum import ui
from rum.ext import commands
from rum.utils import format_dt, utcnow

from src.core.context import ElinaContext
from src.core.converters import Duration, GoodRole, MemberOrUser, TouchableMember
from src.core.formatting import codeblock, format_timespan, human_join, plural
from src.core.ui.embed import ACCENT_COLOUR, card, container, media_card

ENTRIES_PER_PAGE = 10
MAX_PURGE = 1000
POSITIVE_ACTIONS = {
    "unban",
    "untimeout",
    "unjail",
    "role add",
    "role restore",
    "hardunban",
}


def in_guild(function):
    return commands.guild_only()(function)


def timestamp() -> int:
    return int(time.time())


async def replied(ctx: ElinaContext) -> rum.Message | None:
    reference = ctx.message.reference
    if reference is None or reference.message_id is None:
        return None

    resolved = getattr(reference, "resolved", None)
    if isinstance(resolved, rum.Message):
        return resolved

    with suppress(rum.NotFound, rum.HTTPException):
        return await ctx.channel.fetch_message(reference.message_id)
    return None


def pages(title: str, entries: list[str], per_page: int = ENTRIES_PER_PAGE) -> list[str]:
    return [
        f"## {title}\n" + "\n".join(entries[index : index + per_page])
        for index in range(0, len(entries), per_page)
    ]


class Moderation(commands.Cog):
    """Moderation commands to keep your server in order."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    # ------------------------------------------------------------------ helpers

    async def _setting(self, guild_id: int, key: str, default: str | None = None):
        return await self.bot.settings.get(guild_id, key, default)

    async def _setting_int(self, guild_id: int, key: str, default: int = 0) -> int:
        return await self.bot.settings.get_int(guild_id, key, default)

    async def _listing(self, ctx: ElinaContext, title: str, entries: list[str]) -> None:
        if not entries:
            await ctx.warn(f"No **{title.lower()}** found.")
            return

        built = pages(title, entries)
        if len(built) == 1:
            await ctx.show(card(built[0]))
        else:
            await ctx.paginate(built)

    async def _immune(self, ctx: ElinaContext, member: rum.Member) -> bool:
        if ctx.author.id == ctx.guild.owner_id:
            return False

        records = await self.bot.database.fetchall(
            "SELECT entity_type, entity_id FROM mod_immune WHERE guild_id = ?",
            (ctx.guild.id,),
        )
        users = {r["entity_id"] for r in records if r["entity_type"] == "user"}
        roles = {r["entity_id"] for r in records if r["entity_type"] == "role"}

        if member.id in users:
            await ctx.warn(f"**{member}** is **immune** to moderation actions.")
            return True

        for role in member.roles:
            if role.id in roles:
                await ctx.warn(f"{role.mention} is **immune** to moderation actions.")
                return True

        return False

    async def _touchable(
        self, ctx: ElinaContext, member: rum.Member, *, allow_author: bool = False
    ) -> bool:
        try:
            await TouchableMember(allow_author=allow_author).check(ctx, member)
        except commands.BadArgument as error:
            await ctx.warn(str(error))
            return False
        return True

    async def _notify(
        self,
        ctx: ElinaContext,
        target: rum.Member | rum.User,
        action: str,
        reason: str,
        duration: timedelta | None = None,
    ) -> str | None:
        lines = [
            f"## You have been {action}",
            f"**Server**: {ctx.guild.name}",
            f"**Moderator**: {ctx.author}",
            f"**Reason**: {reason}",
        ]
        if duration:
            lines.append(f"**Duration**: {format_timespan(duration)}")

        with suppress(AttributeError):
            try:
                await target.send(view=card("\n".join(lines)))
                return None
            except (rum.HTTPException, rum.Forbidden):
                return "I was unable to DM the user."
        return None

    async def _case(
        self,
        ctx: ElinaContext,
        action: str,
        target: rum.Member | rum.User,
        reason: str,
        *,
        duration: timedelta | None = None,
        role: rum.Role | None = None,
        active: int = 1,
    ) -> int:
        record = await self.bot.database.fetchone(
            "SELECT COALESCE(MAX(case_id), 0) + 1 AS case_id FROM mod_case WHERE guild_id = ?",
            (ctx.guild.id,),
        )
        case_id = record["case_id"]

        await self.bot.database.execute(
            """
            INSERT INTO mod_case
            (guild_id, case_id, user_id, moderator_id, action, reason, duration, role_id, active, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ctx.guild.id,
                case_id,
                target.id,
                ctx.author.id,
                action,
                reason,
                int(duration.total_seconds()) if duration else None,
                role.id if role else None,
                active,
                timestamp(),
            ),
        )

        channel_id = await self._setting(ctx.guild.id, "modlog_channel")
        if channel_id:
            channel = ctx.guild.get_channel(int(channel_id))
            if channel is not None:
                duration_text = (
                    f"\n**Duration**: {format_timespan(duration)}" if duration else ""
                )
                role_text = f"\n**Role**: {role.mention}" if role else ""
                with suppress(rum.HTTPException, rum.Forbidden):
                    await channel.send(
                        view=card(
                            f"## Case #{case_id} | {action.title()}\n"
                            f"**User**: {target} (`{target.id}`)\n"
                            f"**Moderator**: {ctx.author} (`{ctx.author.id}`)\n"
                            f"**Reason**: {reason}{duration_text}{role_text}"
                        )
                    )

        return case_id

    # ------------------------------------------------------------------- config

    @commands.group(
        name="modlog", invoke_without_command=True, usage="[#channel]"
    )
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def modlog(
        self, ctx: ElinaContext, channel: rum.TextChannel = None
    ) -> None:
        """View or set the channel moderation cases are logged to."""

        if channel is None:
            current = await self._setting(ctx.guild.id, "modlog_channel")
            if current is None:
                await ctx.warn("No **modlog channel** is configured.")
                return
            await ctx.approve(f"Moderation cases are logged to <#{int(current)}>.")
            return

        await self.bot.settings.set(ctx.guild.id, "modlog_channel", channel.id)
        await ctx.approve(f"Moderation cases will now be logged to {channel.mention}.")

    @modlog.command(name="remove", aliases=["reset", "off"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def modlog_remove(self, ctx: ElinaContext) -> None:
        """Stop logging moderation cases."""
        await self.bot.settings.remove(ctx.guild.id, "modlog_channel")
        await ctx.approve("Moderation logging has been disabled.")

    # -------------------------------------------------------------------- bans

    @commands.command(name="ban", aliases=["deport"], usage="@user [days] [reason]")
    @commands.has_permissions(ban_members=True)
    @commands.bot_has_permissions(ban_members=True)
    @commands.max_concurrency(1, commands.BucketType.member)
    @in_guild
    async def ban(
        self,
        ctx: ElinaContext,
        user: MemberOrUser,
        history: int = 0,
        *,
        reason: str = "No reason provided",
    ) -> None:
        """Ban a user from the server."""

        if isinstance(user, rum.Member):
            if not await self._touchable(ctx, user):
                return
            if await self._immune(ctx, user):
                return
            if user.premium_since and not await ctx.yes_no(
                f"**{user.mention}** is boosting this server. Are you sure you want to ban them?"
            ):
                return

        if not 0 <= history <= 7:
            await ctx.warn("You can only delete messages up to **7 days** back.")
            return

        await ctx.guild.ban(
            user,
            delete_message_seconds=history * 86400,
            reason=f"{ctx.author} / {reason}",
        )
        case_id = await self._case(ctx, "ban", user, reason)
        note = await self._notify(ctx, user, "banned", reason)
        await ctx.approve(
            f"**{user}** has been banned. (Case `#{case_id}`)"
            + (f"\n> {note}" if note else "")
        )

    @commands.command(name="softban", usage="@member [days] [reason]")
    @commands.has_permissions(ban_members=True)
    @commands.bot_has_permissions(ban_members=True)
    @commands.max_concurrency(1, commands.BucketType.member)
    @in_guild
    async def softban(
        self,
        ctx: ElinaContext,
        member: TouchableMember,
        history: int = 1,
        *,
        reason: str = "No reason provided",
    ) -> None:
        """Ban then unban a member to clean up their messages."""

        if await self._immune(ctx, member):
            return

        if not 1 <= history <= 7:
            await ctx.warn("You can only delete messages between **1 and 7 days** back.")
            return

        await ctx.guild.ban(
            member,
            delete_message_seconds=history * 86400,
            reason=f"{ctx.author} / {reason}",
        )
        await ctx.guild.unban(member, reason="Softban")
        case_id = await self._case(ctx, "softban", member, reason)
        await ctx.approve(f"**{member}** has been softbanned. (Case `#{case_id}`)")

    @commands.group(
        name="unban", aliases=["pardon", "unb"], invoke_without_command=True
    )
    @commands.has_permissions(ban_members=True)
    @commands.bot_has_permissions(ban_members=True)
    @in_guild
    async def unban(
        self, ctx: ElinaContext, user: rum.User, *, reason: str = "No reason provided"
    ) -> None:
        """Unban a user from the server."""

        hardban = await self.bot.database.fetchone(
            "SELECT user_id FROM mod_hardban WHERE guild_id = ? AND user_id = ?",
            (ctx.guild.id, user.id),
        )
        if hardban and ctx.author.id != ctx.guild.owner_id:
            await ctx.warn(
                "Only the **server owner** can unban a hard banned user."
            )
            return

        if hardban:
            await self.bot.database.execute(
                "DELETE FROM mod_hardban WHERE guild_id = ? AND user_id = ?",
                (ctx.guild.id, user.id),
            )

        try:
            await ctx.guild.unban(user, reason=f"{ctx.author} / {reason}")
        except rum.NotFound:
            await ctx.warn("That user is not banned.")
            return

        case_id = await self._case(ctx, "unban", user, reason)
        await ctx.approve(f"**{user}** has been unbanned. (Case `#{case_id}`)")

    @unban.command(name="all")
    @commands.has_permissions(ban_members=True)
    @commands.bot_has_permissions(ban_members=True)
    @commands.max_concurrency(1, commands.BucketType.guild)
    @in_guild
    async def unban_all(self, ctx: ElinaContext) -> None:
        """Unban every banned user except hard banned ones."""

        hardbans = await self.bot.database.fetchall(
            "SELECT user_id FROM mod_hardban WHERE guild_id = ?", (ctx.guild.id,)
        )
        hardban_ids = {record["user_id"] for record in hardbans}

        users = [
            entry.user
            async for entry in ctx.guild.bans()
            if entry.user.id not in hardban_ids
        ]
        if not users:
            await ctx.warn("There are no banned users.")
            return

        if not await ctx.yes_no(
            f"Are you sure you want to unban {plural(users, 'user', markdown='`')}?"
        ):
            return

        async with ctx.typing():
            for user in users:
                with suppress(rum.HTTPException):
                    await ctx.guild.unban(user, reason=f"{ctx.author} / UNBAN ALL")

        await ctx.approve(f"Unbanned {plural(users, 'user', markdown='`')}.")

    @commands.group(
        name="hardban", aliases=["hb"], invoke_without_command=True,
        usage="[user] [days] [reason]",
    )
    @commands.has_permissions(ban_members=True)
    @commands.bot_has_permissions(ban_members=True)
    @in_guild
    async def hardban(
        self,
        ctx: ElinaContext,
        user: MemberOrUser = None,
        history: int = 0,
        *,
        reason: str = "No reason provided",
    ) -> None:
        """Keep a user banned. Re-running the command removes the hard ban."""

        if user is None:
            await ctx.send_command_help(ctx.command)
            return

        if isinstance(user, rum.Member) and not await self._touchable(ctx, user):
            return

        record = await self.bot.database.fetchone(
            "SELECT user_id FROM mod_hardban WHERE guild_id = ? AND user_id = ?",
            (ctx.guild.id, user.id),
        )

        if record:
            await self.bot.database.execute(
                "DELETE FROM mod_hardban WHERE guild_id = ? AND user_id = ?",
                (ctx.guild.id, user.id),
            )
            with suppress(rum.NotFound):
                await ctx.guild.unban(
                    user, reason=f"Hard ban removed by {ctx.author}"
                )
            case_id = await self._case(ctx, "hardunban", user, reason)
            await ctx.approve(
                f"Hard ban removed for **{user}**. (Case `#{case_id}`)"
            )
            return

        if not 0 <= history <= 7:
            await ctx.warn("You can only delete messages up to **7 days** back.")
            return

        await self.bot.database.execute(
            "INSERT INTO mod_hardban (guild_id, user_id, moderator_id, reason, created_at) VALUES (?, ?, ?, ?, ?)",
            (ctx.guild.id, user.id, ctx.author.id, reason, timestamp()),
        )
        await ctx.guild.ban(
            user,
            delete_message_seconds=history * 86400,
            reason=f"{ctx.author} / {reason}",
        )
        case_id = await self._case(ctx, "hardban", user, reason)
        await ctx.approve(f"**{user}** has been hard banned. (Case `#{case_id}`)")

    @hardban.command(name="list", aliases=["ls"])
    @commands.has_permissions(ban_members=True)
    @in_guild
    async def hardban_list(self, ctx: ElinaContext) -> None:
        """View every hard banned user."""
        records = await self.bot.database.fetchall(
            "SELECT user_id, reason FROM mod_hardban WHERE guild_id = ? ORDER BY created_at DESC",
            (ctx.guild.id,),
        )
        await self._listing(
            ctx,
            "Hard Banned Users",
            [
                f"**{self.bot.get_user(record['user_id']) or 'Unknown User'}** "
                f"(`{record['user_id']}`) - {record['reason']}"
                for record in records
            ],
        )

    @commands.command(name="massban", aliases=["massb"], usage="@a @b ... [days] [reason]")
    @commands.has_permissions(ban_members=True)
    @commands.bot_has_permissions(ban_members=True)
    @in_guild
    async def massban(
        self,
        ctx: ElinaContext,
        users: commands.Greedy[MemberOrUser],
        history: int = 0,
        *,
        reason: str = "No reason provided",
    ) -> None:
        """Ban several users at once."""

        if not users:
            await ctx.warn("You need to provide at least one user.")
            return
        if len(users) > 150:
            await ctx.warn("You can only ban up to **150 users** at a time.")
            return
        if not 0 <= history <= 7:
            await ctx.warn("You can only delete messages up to **7 days** back.")
            return
        if len(users) > 5 and not await ctx.yes_no(
            f"Are you sure you want to ban {plural(users, 'user', markdown='`')}?"
        ):
            return

        banned = 0
        async with ctx.typing():
            for user in users:
                if isinstance(user, rum.Member):
                    if not await self._touchable(ctx, user):
                        continue
                    if await self._immune(ctx, user):
                        continue
                with suppress(rum.HTTPException):
                    await ctx.guild.ban(
                        user,
                        delete_message_seconds=history * 86400,
                        reason=f"{ctx.author} / {reason} (MASS BAN)",
                    )
                    banned += 1

        await self._case(
            ctx,
            "massban",
            users[0] if len(users) == 1 else ctx.author,
            f"{reason} ({banned} users)",
        )
        await ctx.approve(f"Banned {plural(banned, 'user', markdown='`')}.")

    # -------------------------------------------------------------------- kicks

    @commands.command(name="kick", aliases=["boot", "k"], usage="@member [reason]")
    @commands.has_permissions(kick_members=True)
    @commands.bot_has_permissions(kick_members=True)
    @commands.max_concurrency(1, commands.BucketType.member)
    @in_guild
    async def kick(
        self,
        ctx: ElinaContext,
        member: TouchableMember,
        *,
        reason: str = "No reason provided",
    ) -> None:
        """Kick a member from the server."""

        if await self._immune(ctx, member):
            return

        if member.premium_since and not await ctx.yes_no(
            f"**{member.mention}** is boosting this server. Are you sure you want to kick them?"
        ):
            return

        await member.kick(reason=f"{ctx.author} / {reason}")
        case_id = await self._case(ctx, "kick", member, reason)
        note = await self._notify(ctx, member, "kicked", reason)
        await ctx.approve(
            f"**{member}** has been kicked. (Case `#{case_id}`)"
            + (f"\n> {note}" if note else "")
        )

    # ----------------------------------------------------------------- timeouts

    @commands.group(
        name="timeout", aliases=["mute", "tmo", "to"], invoke_without_command=True,
        usage="@member [duration] [reason]",
    )
    @commands.has_permissions(moderate_members=True)
    @commands.bot_has_permissions(moderate_members=True)
    @in_guild
    async def timeout(
        self,
        ctx: ElinaContext,
        member: TouchableMember,
        duration: Duration(
            minimum=timedelta(seconds=60), maximum=timedelta(days=27)
        ) = timedelta(minutes=5),
        *,
        reason: str = "No reason provided",
    ) -> None:
        """Timeout a member. Durations look like `10m`, `2h` or `1d`."""

        if await self._immune(ctx, member):
            return

        await member.timeout_for(duration, reason=f"{ctx.author} / {reason}")
        case_id = await self._case(
            ctx, "timeout", member, reason, duration=duration
        )
        note = await self._notify(ctx, member, "timed out", reason, duration)
        await ctx.approve(
            f"**{member}** has been timed out for **{format_timespan(duration)}**. "
            f"(Case `#{case_id}`)" + (f"\n> {note}" if note else "")
        )

    @timeout.command(name="list", aliases=["ls"])
    @commands.has_permissions(moderate_members=True)
    @in_guild
    async def timeout_list(self, ctx: ElinaContext) -> None:
        """View every timed out member."""

        members = sorted(
            (member for member in ctx.guild.members if member.timed_out),
            key=lambda member: member.communication_disabled_until or utcnow(),
        )
        await self._listing(
            ctx,
            "Timed Out Members",
            [
                f"{member.mention} - expires {format_dt(member.communication_disabled_until or utcnow(), 'R')}"
                for member in members
            ],
        )

    @commands.group(
        name="untimeout",
        aliases=["unmute", "untmo", "unto", "utmo"],
        invoke_without_command=True,
    )
    @commands.has_permissions(moderate_members=True)
    @commands.bot_has_permissions(moderate_members=True)
    @in_guild
    async def untimeout(
        self,
        ctx: ElinaContext,
        member: TouchableMember,
        *,
        reason: str = "No reason provided",
    ) -> None:
        """Lift a member's timeout."""

        if not member.timed_out:
            await ctx.warn("That member isn't timed out.")
            return

        await member.timeout(None, reason=f"{ctx.author} / {reason}")
        case_id = await self._case(ctx, "untimeout", member, reason)
        await ctx.approve(
            f"**{member}**'s timeout has been lifted. (Case `#{case_id}`)"
        )

    @untimeout.command(name="all")
    @commands.has_permissions(moderate_members=True)
    @commands.bot_has_permissions(moderate_members=True)
    @commands.max_concurrency(1, commands.BucketType.guild)
    @in_guild
    async def untimeout_all(self, ctx: ElinaContext) -> None:
        """Lift every timeout in the server."""

        members = [member for member in ctx.guild.members if member.timed_out]
        if not members:
            await ctx.warn("No members are currently timed out.")
            return

        async with ctx.typing():
            for member in members:
                with suppress(rum.HTTPException):
                    await member.timeout(
                        None, reason=f"{ctx.author} / lifted all timeouts"
                    )

        await ctx.approve(f"Lifted {plural(members, 'timeout', markdown='`')}.")

    # ----------------------------------------------------------------- warnings

    @commands.group(name="warn", invoke_without_command=True, usage="@member [reason]")
    @commands.has_permissions(moderate_members=True)
    @in_guild
    async def warn(
        self,
        ctx: ElinaContext,
        member: TouchableMember,
        *,
        reason: str = "No reason provided",
    ) -> None:
        """Warn a member and store the warning as a case."""

        if await self._immune(ctx, member):
            return

        case_id = await self._case(ctx, "warn", member, reason)
        note = await self._notify(ctx, member, "warned", reason)

        total = await self.bot.database.fetchone(
            "SELECT COUNT(*) AS count FROM mod_case WHERE guild_id = ? AND user_id = ? AND action = 'warn' AND active = 1",
            (ctx.guild.id, member.id),
        )
        await ctx.approve(
            f"**{member}** has been warned ({plural(total['count'], 'warning')} total). "
            f"(Case `#{case_id}`)" + (f"\n> {note}" if note else "")
        )

    @warn.command(name="list", aliases=["ls"])
    @commands.has_permissions(moderate_members=True)
    @in_guild
    async def warn_list(self, ctx: ElinaContext, member: rum.Member = None) -> None:
        """View a member's active warnings."""

        member = member or ctx.author
        records = await self.bot.database.fetchall(
            "SELECT case_id, reason, created_at FROM mod_case WHERE guild_id = ? AND user_id = ? AND action = 'warn' AND active = 1 ORDER BY case_id DESC",
            (ctx.guild.id, member.id),
        )
        await self._listing(
            ctx,
            f"Warnings for {member}",
            [
                f"**#{record['case_id']}** "
                f"{format_dt(datetime.fromtimestamp(record['created_at'], tz=timezone.utc), 'R')}"
                f" - {record['reason']}"
                for record in records
            ],
        )

    @warn.command(name="remove", aliases=["rm", "delete", "del"])
    @commands.has_permissions(moderate_members=True)
    @in_guild
    async def warn_remove(
        self, ctx: ElinaContext, member: rum.Member, case_id: int
    ) -> None:
        """Remove one of a member's warnings."""

        record = await self.bot.database.fetchone(
            "SELECT case_id FROM mod_case WHERE guild_id = ? AND user_id = ? AND case_id = ? AND action = 'warn' AND active = 1",
            (ctx.guild.id, member.id, case_id),
        )
        if record is None:
            await ctx.warn(f"**{member}** has no active warning with that ID.")
            return

        await self.bot.database.execute(
            "UPDATE mod_case SET active = 0 WHERE guild_id = ? AND user_id = ? AND case_id = ?",
            (ctx.guild.id, member.id, case_id),
        )
        await ctx.approve(f"Removed warning `#{case_id}` from **{member}**.")

    @warn.command(name="clear")
    @commands.has_permissions(moderate_members=True)
    @in_guild
    async def warn_clear(self, ctx: ElinaContext, member: rum.Member) -> None:
        """Clear every warning from a member."""

        records = await self.bot.database.fetchall(
            "SELECT case_id FROM mod_case WHERE guild_id = ? AND user_id = ? AND action = 'warn' AND active = 1",
            (ctx.guild.id, member.id),
        )
        if not records:
            await ctx.warn(f"**{member}** has no active warnings.")
            return

        await self.bot.database.execute(
            "UPDATE mod_case SET active = 0 WHERE guild_id = ? AND user_id = ? AND action = 'warn'",
            (ctx.guild.id, member.id),
        )
        await ctx.approve(
            f"Cleared {plural(records, 'warning', markdown='`')} from **{member}**."
        )

    # ------------------------------------------------------------------ history

    @commands.group(
        name="history", aliases=["cases"], invoke_without_command=True, usage="[user]"
    )
    @commands.has_permissions(moderate_members=True)
    @in_guild
    async def history(
        self, ctx: ElinaContext, user: MemberOrUser = None
    ) -> None:
        """View a user's moderation history."""

        user = user or ctx.author
        records = await self.bot.database.fetchall(
            "SELECT * FROM mod_case WHERE guild_id = ? AND user_id = ? ORDER BY case_id DESC",
            (ctx.guild.id, user.id),
        )
        await self._listing(
            ctx,
            f"History for {user}",
            [
                f"**#{record['case_id']}** {record['action'].title()} by <@{record['moderator_id']}>"
                f" - {record['reason']}"
                for record in records
            ],
        )

    @history.command(name="moderator", aliases=["mod"])
    @commands.has_permissions(moderate_members=True)
    @in_guild
    async def history_moderator(
        self, ctx: ElinaContext, user: rum.Member = None
    ) -> None:
        """View the cases a moderator has issued."""

        user = user or ctx.author
        records = await self.bot.database.fetchall(
            "SELECT * FROM mod_case WHERE guild_id = ? AND moderator_id = ? ORDER BY case_id DESC",
            (ctx.guild.id, user.id),
        )
        await self._listing(
            ctx,
            f"Cases by {user}",
            [
                f"**#{record['case_id']}** {record['action'].title()} on <@{record['user_id']}>"
                f" - {record['reason']}"
                for record in records
            ],
        )

    @history.command(name="remove", aliases=["rm", "delete", "del"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def history_remove(self, ctx: ElinaContext, case_id: int) -> None:
        """Delete a case from the history."""

        record = await self.bot.database.fetchone(
            "SELECT case_id FROM mod_case WHERE guild_id = ? AND case_id = ?",
            (ctx.guild.id, case_id),
        )
        if record is None:
            await ctx.warn(f"No case with ID `#{case_id}` exists.")
            return

        await self.bot.database.execute(
            "DELETE FROM mod_case WHERE guild_id = ? AND case_id = ?",
            (ctx.guild.id, case_id),
        )
        await ctx.approve(f"Deleted case `#{case_id}`.")

    @history.command(name="clear")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def history_clear(
        self, ctx: ElinaContext, user: MemberOrUser
    ) -> None:
        """Clear every case for a user."""

        if not await ctx.yes_no(
            f"Are you sure you want to clear the history of **{user}**?"
        ):
            return

        await self.bot.database.execute(
            "DELETE FROM mod_case WHERE guild_id = ? AND user_id = ?",
            (ctx.guild.id, user.id),
        )
        await ctx.approve(f"Cleared the history of **{user}**.")

    @commands.command(name="modstats", aliases=["mstats"])
    @commands.has_permissions(moderate_members=True)
    @in_guild
    async def modstats(self, ctx: ElinaContext, member: rum.Member = None) -> None:
        """View how many actions a moderator has taken."""

        member = member or ctx.author
        records = await self.bot.database.fetchall(
            "SELECT action, COUNT(*) AS count FROM mod_case WHERE guild_id = ? AND moderator_id = ? GROUP BY action ORDER BY count DESC",
            (ctx.guild.id, member.id),
        )
        total = sum(record["count"] for record in records)
        await ctx.show(
            card(
                f"## Moderation Stats for {member}\n"
                f"**Total Cases**: `{total}`\n"
                f"{{separator.small}}\n"
                + (
                    "\n".join(
                        f"**{record['action'].title()}**: `{record['count']}`"
                        for record in records
                    )
                    or "No cases yet."
                )
            )
        )

    # -------------------------------------------------------------------- purge

    async def _remove(
        self,
        ctx: ElinaContext,
        amount: int,
        predicate=lambda _: True,
        *,
        before: rum.Message = None,
        after: rum.Message = None,
    ) -> None:
        if not ctx.channel.permissions_for(ctx.guild.me).manage_messages:
            raise commands.CommandError("I don't have permission to delete messages.")

        before = before or ctx.message

        def check(message: rum.Message) -> bool:
            if message.created_at < utcnow() - timedelta(weeks=2):
                return False
            if message.pinned:
                return False
            return predicate(message)

        with suppress(rum.NotFound, rum.HTTPException):
            await ctx.message.delete()

        removed = await ctx.channel.purge(
            limit=amount, check=check, before=before, after=after
        )
        if not removed:
            raise commands.CommandError("No messages were found, try a larger search?")

        await ctx.approve(f"Removed {plural(removed, 'message', markdown='`')}.")

    @commands.group(
        name="purge",
        aliases=["prune", "rm", "c"],
        invoke_without_command=True,
        usage="[amount] [member]",
    )
    @commands.has_permissions(manage_messages=True)
    @commands.bot_has_permissions(manage_messages=True)
    @commands.max_concurrency(1, commands.BucketType.channel)
    @in_guild
    async def purge(
        self,
        ctx: ElinaContext,
        amount: int = 10,
        member: rum.Member = None,
    ) -> None:
        """Remove messages, optionally only from one member."""

        if not 1 <= amount <= MAX_PURGE:
            await ctx.warn(f"The amount must be between **1 and {MAX_PURGE}**.")
            return

        await self._remove(
            ctx,
            amount,
            lambda message: message.author == member if member else True,
        )

    @purge.command(name="embeds", aliases=["embed"])
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def purge_embeds(self, ctx: ElinaContext, amount: int = 100) -> None:
        """Remove messages with embeds."""
        await self._remove(ctx, amount, lambda message: bool(message.embeds))

    @purge.command(name="files", aliases=["file"])
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def purge_files(self, ctx: ElinaContext, amount: int = 100) -> None:
        """Remove messages with files."""
        await self._remove(ctx, amount, lambda message: bool(message.attachments))

    @purge.command(name="images", aliases=["image"])
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def purge_images(self, ctx: ElinaContext, amount: int = 100) -> None:
        """Remove messages with images."""
        await self._remove(
            ctx, amount, lambda message: bool(message.attachments or message.embeds)
        )

    @purge.command(name="stickers", aliases=["sticker"])
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def purge_stickers(self, ctx: ElinaContext, amount: int = 100) -> None:
        """Remove messages with stickers."""
        await self._remove(ctx, amount, lambda message: bool(message.stickers))

    @purge.command(name="voice", aliases=["vm"])
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def purge_voice(self, ctx: ElinaContext, amount: int = 100) -> None:
        """Remove voice messages."""
        await self._remove(
            ctx,
            amount,
            lambda message: any(
                attachment.waveform for attachment in message.attachments
            ),
        )

    @purge.command(name="system", aliases=["sys"])
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def purge_system(self, ctx: ElinaContext, amount: int = 100) -> None:
        """Remove system messages."""
        await self._remove(ctx, amount, lambda message: message.is_system())

    @purge.command(name="mentions", aliases=["mention"])
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def purge_mentions(self, ctx: ElinaContext, amount: int = 100) -> None:
        """Remove messages with mentions."""
        await self._remove(ctx, amount, lambda message: bool(message.mentions))

    @purge.command(name="emojis", aliases=["emotes", "emoji", "emote"])
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def purge_emojis(self, ctx: ElinaContext, amount: int = 100) -> None:
        """Remove messages with custom emojis."""
        custom = re.compile(r"<a?:[a-zA-Z0-9\_]+:([0-9]+)>")
        await self._remove(
            ctx,
            amount,
            lambda message: bool(message.content) and bool(custom.search(message.content)),
        )

    @purge.command(name="invites", aliases=["invite", "inv"])
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def purge_invites(self, ctx: ElinaContext, amount: int = 100) -> None:
        """Remove messages with invites."""
        invite = re.compile(r"(?:https?://)?discord(?:\.gg|app\.com/invite)/[a-zA-Z0-9]+/?")
        await self._remove(
            ctx,
            amount,
            lambda message: bool(message.content) and bool(invite.search(message.content)),
        )

    @purge.command(name="links", aliases=["link"])
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def purge_links(self, ctx: ElinaContext, amount: int = 100) -> None:
        """Remove messages with links."""
        await self._remove(
            ctx,
            amount,
            lambda message: bool(message.content) and "http" in message.content.lower(),
        )

    @purge.command(name="contains", aliases=["contain"])
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def purge_contains(
        self, ctx: ElinaContext, substring: str, amount: int = 100
    ) -> None:
        """Remove messages containing a substring."""
        await self._remove(
            ctx,
            amount,
            lambda message: bool(message.content)
            and substring.lower() in message.content.lower(),
        )

    @purge.command(name="startswith", aliases=["prefix", "start", "sw"])
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def purge_startswith(
        self, ctx: ElinaContext, substring: str, amount: int = 100
    ) -> None:
        """Remove messages starting with a substring."""
        await self._remove(
            ctx,
            amount,
            lambda message: bool(message.content)
            and message.content.lower().startswith(substring.lower()),
        )

    @purge.command(name="endswith", aliases=["suffix", "end", "ew"])
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def purge_endswith(
        self, ctx: ElinaContext, substring: str, amount: int = 100
    ) -> None:
        """Remove messages ending with a substring."""
        await self._remove(
            ctx,
            amount,
            lambda message: bool(message.content)
            and message.content.lower().endswith(substring.lower()),
        )

    @purge.command(name="humans", aliases=["human"])
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def purge_humans(self, ctx: ElinaContext, amount: int = 100) -> None:
        """Remove messages not sent by bots."""
        await self._remove(ctx, amount, lambda message: not message.author.bot)

    @purge.command(name="bots", aliases=["bot"])
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def purge_bots(self, ctx: ElinaContext, amount: int = 100) -> None:
        """Remove messages sent by bots."""
        await self._remove(ctx, amount, lambda message: message.author.bot)

    @purge.command(name="webhooks", aliases=["webhook"])
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def purge_webhooks(self, ctx: ElinaContext, amount: int = 100) -> None:
        """Remove messages sent by webhooks."""
        await self._remove(ctx, amount, lambda message: bool(message.webhook_id))

    @purge.command(name="before")
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def purge_before(
        self, ctx: ElinaContext, message: rum.Message = None
    ) -> None:
        """Remove messages before a target message."""
        message = message or await replied(ctx)
        if message is None or message.channel != ctx.channel:
            await ctx.send_command_help(ctx.command)
            return
        await self._remove(ctx, 300, before=message)

    @purge.command(name="after", aliases=["upto", "up"])
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def purge_after(
        self, ctx: ElinaContext, message: rum.Message = None
    ) -> None:
        """Remove messages after a target message."""
        message = message or await replied(ctx)
        if message is None or message.channel != ctx.channel:
            await ctx.send_command_help(ctx.command)
            return
        await self._remove(ctx, 300, after=message)

    @purge.command(name="between")
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def purge_between(
        self, ctx: ElinaContext, start: rum.Message, finish: rum.Message
    ) -> None:
        """Remove messages between two messages."""
        if start.channel != ctx.channel or finish.channel != ctx.channel:
            await ctx.send_command_help(ctx.command)
            return
        await self._remove(ctx, 2000, before=finish, after=start)

    @purge.command(name="except", aliases=["besides"])
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def purge_except(
        self, ctx: ElinaContext, member: rum.Member, amount: int = 500
    ) -> None:
        """Remove messages not sent by a member."""
        await self._remove(ctx, amount, lambda message: message.author != member)

    @purge.command(name="reactions", aliases=["reaction", "react"])
    @commands.has_permissions(manage_messages=True)
    @commands.max_concurrency(1, commands.BucketType.channel)
    @in_guild
    async def purge_reactions(self, ctx: ElinaContext, amount: int = 100) -> None:
        """Remove reactions from recent messages."""

        total = 0
        async with ctx.typing():
            async for message in ctx.channel.history(limit=amount, before=ctx.message):
                if message.reactions:
                    total += sum(reaction.count for reaction in message.reactions)
                    await message.clear_reactions()

        await ctx.approve(f"Removed {plural(total, 'reaction', markdown='`')}.")

    @commands.command(name="cleanup", aliases=["bc"])
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def cleanup(self, ctx: ElinaContext, amount: int = 100) -> None:
        """Remove bot messages and command invocations."""

        await self._remove(
            ctx,
            amount,
            lambda message: message.author.bot
            or message.content.startswith(
                (ctx.clean_prefix, ",", ";", ".", "!", "$")
            ),
        )

    @commands.command(name="pin", usage="[message]")
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def pin(self, ctx: ElinaContext, message: rum.Message = None) -> None:
        """Pin a message."""

        message = message or await replied(ctx)
        if message is None:
            async for candidate in ctx.channel.history(limit=1, before=ctx.message):
                message = candidate
                break

        if message is None:
            await ctx.send_command_help(ctx.command)
            return
        if message.guild != ctx.guild:
            await ctx.warn("The message must be in this server.")
            return
        if message.pinned:
            await ctx.warn(f"That [message]({message.jump_url}) is already pinned.")
            return

        await message.pin(reason=f"{ctx.author}")
        await ctx.approve("Pinned the message.")

    @commands.command(name="unpin", usage="[message]")
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def unpin(self, ctx: ElinaContext, message: rum.Message = None) -> None:
        """Unpin a message."""

        message = message or await replied(ctx)
        if message is None:
            await ctx.send_command_help(ctx.command)
            return
        if message.guild != ctx.guild:
            await ctx.warn("The message must be in this server.")
            return
        if not message.pinned:
            await ctx.warn(f"That [message]({message.jump_url}) is not pinned.")
            return

        await message.unpin(reason=f"{ctx.author}")
        await ctx.approve("Unpinned the message.")

    # ----------------------------------------------------------------- channels

    async def _lock_role(self, guild: rum.Guild) -> rum.Role:
        role_id = await self._setting_int(guild.id, "lock_role")
        return guild.get_role(role_id) or guild.default_role

    @commands.command(name="lock", aliases=["lockdown"], usage="[channel] [reason]")
    @commands.has_permissions(manage_channels=True)
    @commands.bot_has_permissions(manage_channels=True)
    @in_guild
    async def lock(
        self,
        ctx: ElinaContext,
        channel: rum.TextChannel = None,
        *,
        reason: str = "No reason provided",
    ) -> None:
        """Prevent members from sending messages in a channel."""

        channel = channel or ctx.channel
        role = await self._lock_role(ctx.guild)

        overwrite = channel.overwrites_for(role)
        if overwrite.send_messages is False:
            await ctx.warn(f"{channel.mention} is already locked.")
            return

        overwrite.send_messages = False
        await channel.set_permissions(
            role, overwrite=overwrite, reason=f"{ctx.author} / {reason}"
        )
        await ctx.approve(f"Locked {channel.mention}.")

    @commands.command(name="unlock", aliases=["unlockdown"], usage="[channel] [reason]")
    @commands.has_permissions(manage_channels=True)
    @commands.bot_has_permissions(manage_channels=True)
    @in_guild
    async def unlock(
        self,
        ctx: ElinaContext,
        channel: rum.TextChannel = None,
        *,
        reason: str = "No reason provided",
    ) -> None:
        """Allow members to send messages in a channel."""

        channel = channel or ctx.channel
        role = await self._lock_role(ctx.guild)

        overwrite = channel.overwrites_for(role)
        if overwrite.send_messages is True:
            await ctx.warn(f"{channel.mention} is already unlocked.")
            return

        overwrite.send_messages = True
        await channel.set_permissions(
            role, overwrite=overwrite, reason=f"{ctx.author} / {reason}"
        )
        await ctx.approve(f"Unlocked {channel.mention}.")

    @commands.command(name="lockrole", usage="[role]")
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def lockrole(self, ctx: ElinaContext, role: rum.Role = None) -> None:
        """Set the role that lock and unlock affect."""

        role = role or ctx.guild.default_role
        await self.bot.settings.set(ctx.guild.id, "lock_role", role.id)
        await ctx.approve(f"Lock commands will now affect {role.mention}.")

    @commands.command(name="hide", aliases=["private", "priv"], usage="[channel] [target]")
    @commands.has_permissions(manage_channels=True)
    @commands.bot_has_permissions(manage_channels=True)
    @in_guild
    async def hide(
        self,
        ctx: ElinaContext,
        channel: rum.TextChannel = None,
        target: rum.Member = None,
        *,
        reason: str = "No reason provided",
    ) -> None:
        """Hide a channel from a member or the lock role."""

        channel = channel or ctx.channel
        target = target or await self._lock_role(ctx.guild)

        overwrite = channel.overwrites_for(target)
        if overwrite.read_messages is False:
            await ctx.warn(f"{channel.mention} is already hidden for {target.mention}.")
            return

        overwrite.read_messages = False
        await channel.set_permissions(
            target, overwrite=overwrite, reason=f"{ctx.author} / {reason}"
        )
        await ctx.approve(f"Hidden {channel.mention} for {target.mention}.")

    @commands.command(name="reveal", aliases=["unhide", "public"], usage="[channel] [target]")
    @commands.has_permissions(manage_channels=True)
    @commands.bot_has_permissions(manage_channels=True)
    @in_guild
    async def reveal(
        self,
        ctx: ElinaContext,
        channel: rum.TextChannel = None,
        target: rum.Member = None,
        *,
        reason: str = "No reason provided",
    ) -> None:
        """Reveal a channel to a member or the lock role."""

        channel = channel or ctx.channel
        target = target or await self._lock_role(ctx.guild)

        overwrite = channel.overwrites_for(target)
        if overwrite.read_messages is True:
            await ctx.warn(f"{channel.mention} is already visible for {target.mention}.")
            return

        overwrite.read_messages = True
        await channel.set_permissions(
            target, overwrite=overwrite, reason=f"{ctx.author} / {reason}"
        )
        await ctx.approve(f"Revealed {channel.mention} for {target.mention}.")

    @commands.group(
        name="slowmode", aliases=["slowmo", "slow"], invoke_without_command=True,
        usage="[channel] [delay]",
    )
    @commands.has_permissions(manage_channels=True)
    @commands.bot_has_permissions(manage_channels=True)
    @in_guild
    async def slowmode(
        self,
        ctx: ElinaContext,
        channel: rum.TextChannel = None,
        delay: Duration(maximum=timedelta(hours=6)) = timedelta(seconds=5),
    ) -> None:
        """Set a channel's slowmode."""

        channel = channel or ctx.channel
        if channel.slowmode_delay == int(delay.total_seconds()):
            await ctx.warn(
                f"{channel.mention} already has a slowmode of **{format_timespan(delay)}**."
            )
            return

        await channel.edit(slowmode_delay=int(delay.total_seconds()))
        await ctx.approve(
            f"Set the slowmode for {channel.mention} to **{format_timespan(delay)}**."
        )

    @slowmode.command(name="disable", aliases=["off"])
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def slowmode_disable(
        self, ctx: ElinaContext, channel: rum.TextChannel = None
    ) -> None:
        """Disable slowmode for a channel."""

        channel = channel or ctx.channel
        if channel.slowmode_delay == 0:
            await ctx.warn(f"{channel.mention} already has slowmode disabled.")
            return

        await channel.edit(slowmode_delay=0)
        await ctx.approve(f"Disabled slowmode for {channel.mention}.")

    @commands.command(name="nsfw", aliases=["naughty", "sfw"])
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def nsfw(self, ctx: ElinaContext, channel: rum.TextChannel = None) -> None:
        """Toggle a channel's NSFW status."""

        channel = channel or ctx.channel
        await channel.edit(
            nsfw=not channel.is_nsfw(), reason=f"Changed by {ctx.author}"
        )
        await ctx.approve(
            f"{channel.mention} is now **{'NSFW' if channel.is_nsfw() else 'SFW'}**."
        )

    @commands.group(name="topic", invoke_without_command=True, usage="[channel] [text]")
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def topic(
        self,
        ctx: ElinaContext,
        channel: rum.TextChannel = None,
        *,
        text: str,
    ) -> None:
        """Set a channel's topic."""

        channel = channel or ctx.channel
        try:
            await channel.edit(topic=text, reason=f"Changed by {ctx.author}")
        except rum.HTTPException as error:
            await ctx.warn(f"Failed to set the topic.\n{codeblock(error.text)}")
            return

        await ctx.approve(f"Set the topic of {channel.mention} to `{text}`.")

    @topic.command(name="remove", aliases=["delete", "del", "rm"])
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def topic_remove(
        self, ctx: ElinaContext, channel: rum.TextChannel = None
    ) -> None:
        """Remove a channel's topic."""

        channel = channel or ctx.channel
        if not channel.topic:
            await ctx.warn(f"{channel.mention} doesn't have a topic.")
            return

        await channel.edit(topic="", reason=f"Changed by {ctx.author}")
        await ctx.approve(f"Removed the topic of {channel.mention}.")

    @commands.command(name="nuke")
    @commands.has_permissions(manage_channels=True)
    @commands.bot_has_permissions(manage_channels=True)
    @in_guild
    async def nuke(self, ctx: ElinaContext) -> None:
        """Clone and delete the current channel."""

        channel = ctx.channel
        if not isinstance(channel, rum.TextChannel):
            await ctx.warn("You can only nuke text channels.")
            return

        if not await ctx.yes_no(
            "Are you sure you want to nuke this channel? This is irreversible."
        ):
            return

        new_channel = await channel.clone(reason=f"Nuked by {ctx.author}")
        await asyncio.gather(
            new_channel.edit(position=channel.position),
            channel.delete(reason=f"Nuked by {ctx.author}"),
        )
        await new_channel.send(
            view=card(f"## Channel Nuked\nThis channel was nuked by {ctx.author.mention}.")
        )

    # -------------------------------------------------------------------- roles

    async def _mass_role(
        self,
        ctx: ElinaContext,
        role: rum.Role,
        predicate=lambda _: True,
        *,
        action: str = "add",
    ) -> None:
        if not ctx.guild.chunked:
            with suppress(rum.HTTPException):
                await ctx.guild.chunk(cache=True)

        members = []
        for member in ctx.guild.members:
            if not predicate(member):
                continue
            if (role in member.roles) == (action == "add"):
                continue
            if member.top_role >= ctx.author.top_role and member.id != ctx.author.id:
                continue
            if member.top_role >= ctx.guild.me.top_role:
                continue
            members.append(member)

        if not members:
            await ctx.warn(
                f"No members are eligible to {action} {role.mention}."
            )
            return

        if not await ctx.yes_no(
            f"{action.title()} {role.mention} to/from {plural(members, 'member', markdown='`')}?"
        ):
            return

        failed = 0
        async with ctx.typing():
            for member in members:
                try:
                    if action == "add":
                        await member.add_roles(role, reason=f"Mass role add by {ctx.author}")
                    else:
                        await member.remove_roles(role, reason=f"Mass role remove by {ctx.author}")
                except rum.HTTPException:
                    failed += 1

        word = "to" if action == "add" else "from"
        await ctx.approve(
            f"Successfully {action}ed {role.mention} {word} "
            f"{plural(len(members) - failed, 'member', markdown='`')}."
            + (f"\n> Failed for {plural(failed, 'member', markdown='`')}." if failed else "")
        )

    @commands.group(name="role", aliases=["r"], invoke_without_command=True,
                    usage="@member @role")
    @commands.has_permissions(manage_roles=True)
    @commands.bot_has_permissions(manage_roles=True)
    @in_guild
    async def role(
        self, ctx: ElinaContext, member: TouchableMember, role: GoodRole
    ) -> None:
        """Toggle a role on a member."""

        if role in member.roles:
            await ctx.invoke(self.role_remove, member=member, role=role)
        else:
            await ctx.invoke(self.role_add, member=member, role=role)

    @role.command(name="add", aliases=["grant"])
    @commands.has_permissions(manage_roles=True)
    @in_guild
    async def role_add(
        self, ctx: ElinaContext, member: TouchableMember, role: GoodRole
    ) -> None:
        """Add a role to a member."""

        if role in member.roles:
            await ctx.warn(f"{member.mention} already has {role.mention}.")
            return
        if await self._immune(ctx, member):
            return

        await member.add_roles(role, reason=f"Added by {ctx.author}")
        case_id = await self._case(ctx, "role add", member, "Added role", role=role)
        await ctx.approve(
            f"Added {role.mention} to {member.mention}. (Case `#{case_id}`)"
        )

    @role.command(name="remove", aliases=["rm"])
    @commands.has_permissions(manage_roles=True)
    @in_guild
    async def role_remove(
        self, ctx: ElinaContext, member: TouchableMember, role: GoodRole
    ) -> None:
        """Remove a role from a member."""

        if role not in member.roles:
            await ctx.warn(f"{member.mention} doesn't have {role.mention}.")
            return
        if await self._immune(ctx, member):
            return

        await member.remove_roles(role, reason=f"Removed by {ctx.author}")
        case_id = await self._case(
            ctx, "role remove", member, "Removed role", role=role
        )
        await ctx.approve(
            f"Removed {role.mention} from {member.mention}. (Case `#{case_id}`)"
        )

    @role.command(name="all", aliases=["everyone"])
    @commands.has_permissions(manage_roles=True)
    @in_guild
    async def role_all(self, ctx: ElinaContext, role: GoodRole) -> None:
        """Add a role to everyone."""
        await self._mass_role(ctx, role)

    @role.command(name="humans")
    @commands.has_permissions(manage_roles=True)
    @in_guild
    async def role_humans(self, ctx: ElinaContext, role: GoodRole) -> None:
        """Add a role to every human."""
        await self._mass_role(ctx, role, lambda member: not member.bot)

    @role.command(name="bots")
    @commands.has_permissions(manage_roles=True)
    @in_guild
    async def role_bots(self, ctx: ElinaContext, role: GoodRole) -> None:
        """Add a role to every bot."""
        await self._mass_role(ctx, role, lambda member: member.bot)

    @role.command(name="has", aliases=["with", "in"])
    @commands.has_permissions(manage_roles=True)
    @in_guild
    async def role_has(
        self, ctx: ElinaContext, role: rum.Role, assign_role: GoodRole
    ) -> None:
        """Give a role to everyone who has another role."""
        await self._mass_role(ctx, assign_role, lambda member: role in member.roles)

    @role.command(name="create", aliases=["make"])
    @commands.has_permissions(manage_roles=True)
    @commands.bot_has_permissions(manage_roles=True)
    @in_guild
    async def role_create(
        self,
        ctx: ElinaContext,
        colour: rum.Colour = None,
        hoist: bool = False,
        *,
        name: str,
    ) -> None:
        """Create a role."""

        if len(ctx.guild.roles) >= 250:
            await ctx.warn("This server has too many roles. (`250`)")
            return

        role = await ctx.guild.create_role(
            name=name,
            colour=colour or rum.Colour.default(),
            hoist=hoist,
            reason=f"Created by {ctx.author}",
        )
        await ctx.approve(f"Created {role.mention}.")

    @role.command(name="delete", aliases=["del"])
    @commands.has_permissions(manage_roles=True)
    @commands.bot_has_permissions(manage_roles=True)
    @in_guild
    async def role_delete(self, ctx: ElinaContext, role: GoodRole) -> None:
        """Delete a role."""

        if role.members and not await ctx.yes_no(
            f"{role.mention} has {plural(role.members, 'member', markdown='`')}. "
            "Are you sure you want to delete it?"
        ):
            return

        await role.delete(reason=f"Deleted by {ctx.author}")
        await ctx.approve(f"Deleted **{role.name}**.")

    @role.command(name="colour", aliases=["color"])
    @commands.has_permissions(manage_roles=True)
    @in_guild
    async def role_colour(
        self, ctx: ElinaContext, role: GoodRole, colour: rum.Colour
    ) -> None:
        """Change a role's colour."""

        await role.edit(colour=colour, reason=f"Changed by {ctx.author}")
        await ctx.approve(f"Changed {role.mention}'s colour to `{colour}`.")

    @role.command(name="rename", aliases=["name"])
    @commands.has_permissions(manage_roles=True)
    @in_guild
    async def role_rename(
        self, ctx: ElinaContext, role: GoodRole, *, name: str
    ) -> None:
        """Change a role's name."""

        await role.edit(name=name, reason=f"Changed by {ctx.author}")
        await ctx.approve(f"Renamed the role to **{name}**.")

    @role.command(name="hoist")
    @commands.has_permissions(manage_roles=True)
    @in_guild
    async def role_hoist(self, ctx: ElinaContext, role: GoodRole) -> None:
        """Toggle whether a role is shown separately in the member list."""

        await role.edit(hoist=not role.hoist, reason=f"Changed by {ctx.author}")
        await ctx.approve(
            f"{role.mention} is {'now' if role.hoist else 'no longer'} hoisted."
        )

    @role.command(name="mentionable")
    @commands.has_permissions(manage_roles=True)
    @in_guild
    async def role_mentionable(self, ctx: ElinaContext, role: GoodRole) -> None:
        """Toggle whether a role is mentionable."""

        await role.edit(
            mentionable=not role.mentionable, reason=f"Changed by {ctx.author}"
        )
        await ctx.approve(
            f"{role.mention} is {'now' if role.mentionable else 'no longer'} mentionable."
        )

    @role.command(name="restore")
    @commands.has_permissions(manage_roles=True)
    @in_guild
    async def role_restore(self, ctx: ElinaContext, member: TouchableMember) -> None:
        """Restore a member's previously saved roles."""

        record = await self.bot.database.fetchone(
            "SELECT role_ids FROM mod_saved_roles WHERE guild_id = ? AND user_id = ?",
            (ctx.guild.id, member.id),
        )
        if record is None:
            await ctx.warn(f"No saved roles for {member.mention}.")
            return

        roles = [
            role
            for role_id in (int(value) for value in record["role_ids"].split(","))
            if (role := ctx.guild.get_role(role_id)) is not None
            and role not in member.roles
            and role.is_assignable()
            and role < ctx.guild.me.top_role
        ]
        if not roles:
            await ctx.warn(f"{member.mention} doesn't have any restorable roles.")
            return

        await member.add_roles(*roles, reason=f"Restored by {ctx.author}")
        await self.bot.database.execute(
            "DELETE FROM mod_saved_roles WHERE guild_id = ? AND user_id = ?",
            (ctx.guild.id, member.id),
        )
        await ctx.approve(
            f"Restored {human_join([role.mention for role in roles], final='and')} "
            f"to {member.mention}."
        )

    # --------------------------------------------------------------- nicknames

    @commands.group(name="nickname", aliases=["nick", "n"], invoke_without_command=True,
                    usage="@member [nickname]")
    @commands.has_permissions(manage_nicknames=True)
    @commands.bot_has_permissions(manage_nicknames=True)
    @in_guild
    async def nickname(
        self, ctx: ElinaContext, member: TouchableMember, *, nickname: str
    ) -> None:
        """Change a member's nickname."""

        if await self._immune(ctx, member):
            return

        forced = await self.bot.database.fetchone(
            "SELECT nickname FROM mod_forcenick WHERE guild_id = ? AND user_id = ?",
            (ctx.guild.id, member.id),
        )
        if forced:
            await ctx.warn(
                f"{member.mention} has a forced nickname. "
                f"Use `{ctx.clean_prefix}nickname force cancel {member}` to reset it."
            )
            return

        await member.edit(nick=nickname, reason=f"{ctx.author}")
        await ctx.approve(f"Changed {member.mention}'s nickname to **{nickname}**.")

    @nickname.command(name="remove", aliases=["reset", "rm"])
    @commands.has_permissions(manage_nicknames=True)
    @in_guild
    async def nickname_remove(
        self, ctx: ElinaContext, member: TouchableMember
    ) -> None:
        """Reset a member's nickname."""

        if await self._immune(ctx, member):
            return

        await self.bot.database.execute(
            "DELETE FROM mod_forcenick WHERE guild_id = ? AND user_id = ?",
            (ctx.guild.id, member.id),
        )
        await member.edit(nick=None, reason=f"{ctx.author}")
        await ctx.approve(f"Reset {member.mention}'s nickname.")

    @nickname.group(
        name="force", aliases=["lock"], invoke_without_command=True,
        usage="@member [nickname]",
    )
    @commands.has_permissions(manage_nicknames=True)
    @in_guild
    async def nickname_force(
        self, ctx: ElinaContext, member: TouchableMember, *, nickname: str
    ) -> None:
        """Force a nickname on a member."""

        if await self._immune(ctx, member):
            return

        await self.bot.database.execute(
            """
            INSERT INTO mod_forcenick (guild_id, user_id, nickname)
            VALUES (?, ?, ?)
            ON CONFLICT (guild_id, user_id) DO UPDATE SET nickname = excluded.nickname
            """,
            (ctx.guild.id, member.id, nickname),
        )
        await member.edit(nick=nickname, reason=f"{ctx.author}")
        await ctx.approve(f"Forced {member.mention}'s nickname to **{nickname}**.")

    @nickname_force.command(name="cancel", aliases=["stop", "remove"])
    @commands.has_permissions(manage_nicknames=True)
    @in_guild
    async def nickname_force_cancel(
        self, ctx: ElinaContext, member: TouchableMember
    ) -> None:
        """Cancel a forced nickname."""

        record = await self.bot.database.fetchone(
            "SELECT nickname FROM mod_forcenick WHERE guild_id = ? AND user_id = ?",
            (ctx.guild.id, member.id),
        )
        if record is None:
            await ctx.warn(f"{member.mention} doesn't have a forced nickname.")
            return

        await self.bot.database.execute(
            "DELETE FROM mod_forcenick WHERE guild_id = ? AND user_id = ?",
            (ctx.guild.id, member.id),
        )
        await member.edit(nick=None, reason=f"{ctx.author}")
        await ctx.approve(f"Cancelled {member.mention}'s forced nickname.")

    @commands.command(name="fn")
    @commands.has_permissions(manage_nicknames=True)
    @in_guild
    async def fn(self, ctx: ElinaContext, member: TouchableMember, *, nickname: str) -> None:
        """Force a member's nickname."""
        await ctx.invoke(self.nickname_force, member=member, nickname=nickname)

    # ------------------------------------------------------------------- immune

    @commands.group(name="immune", invoke_without_command=True)
    @commands.has_permissions(administrator=True)
    @in_guild
    async def immune(self, ctx: ElinaContext) -> None:
        """Manage users and roles immune to moderation actions."""
        await ctx.send_group_help(ctx.command)

    @immune.command(name="list", aliases=["ls"])
    @commands.has_permissions(administrator=True)
    @in_guild
    async def immune_list(self, ctx: ElinaContext) -> None:
        """List immune users and roles."""

        records = await self.bot.database.fetchall(
            "SELECT entity_type, entity_id FROM mod_immune WHERE guild_id = ?",
            (ctx.guild.id,),
        )
        entries = []
        for record in records:
            entity = (
                ctx.guild.get_member(record["entity_id"])
                if record["entity_type"] == "user"
                else ctx.guild.get_role(record["entity_id"])
            )
            entries.append(
                f"**{record['entity_type'].title()}**: {entity.mention if entity else record['entity_id']}"
            )
        await self._listing(ctx, "Immune Entities", entries)

    @immune.command(name="add", aliases=["user"])
    @commands.has_permissions(administrator=True)
    @in_guild
    async def immune_add(self, ctx: ElinaContext, user: rum.Member) -> None:
        """Make a user immune to moderation actions."""

        await self.bot.database.execute(
            "INSERT INTO mod_immune (guild_id, entity_type, entity_id) VALUES (?, 'user', ?) ON CONFLICT DO NOTHING",
            (ctx.guild.id, user.id),
        )
        await ctx.approve(f"**{user}** is now immune.")

    @immune.command(name="role")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def immune_role(self, ctx: ElinaContext, role: rum.Role) -> None:
        """Make a role immune to moderation actions."""

        await self.bot.database.execute(
            "INSERT INTO mod_immune (guild_id, entity_type, entity_id) VALUES (?, 'role', ?) ON CONFLICT DO NOTHING",
            (ctx.guild.id, role.id),
        )
        await ctx.approve(f"{role.mention} is now immune.")

    @immune.command(name="remove", aliases=["rm"])
    @commands.has_permissions(administrator=True)
    @in_guild
    async def immune_remove(self, ctx: ElinaContext, entity: str) -> None:
        """Remove an immune user or role by ID or mention."""

        target_id = int(re.sub(r"[^0-9]", "", entity) or 0)
        if not target_id:
            await ctx.warn("Provide a user or role mention or ID.")
            return

        await self.bot.database.execute(
            "DELETE FROM mod_immune WHERE guild_id = ? AND entity_id = ?",
            (ctx.guild.id, target_id),
        )
        await ctx.approve(f"Removed immunity from `{target_id}`.")

    # ---------------------------------------------------------------------- jail

    @commands.command(name="jailset", aliases=["setjail"], usage="@role #channel")
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(manage_roles=True, manage_channels=True)
    @in_guild
    async def jailset(
        self, ctx: ElinaContext, role: GoodRole, channel: rum.TextChannel
    ) -> None:
        """Configure the jail role and channel."""

        await self.bot.settings.set(ctx.guild.id, "jail_role", role.id)
        await self.bot.settings.set(ctx.guild.id, "jail_channel", channel.id)

        for target in ctx.guild.text_channels:
            overwrite = target.overwrites_for(role)
            overwrite.view_channel = target == channel
            with suppress(rum.HTTPException):
                await target.set_permissions(overwrite, reason="Jail configured")

        await ctx.approve(
            f"Jail configured with {role.mention} in {channel.mention}."
        )

    @commands.command(name="jailunset", aliases=["unsetjail"])
    @commands.has_permissions(administrator=True)
    @in_guild
    async def jailunset(self, ctx: ElinaContext) -> None:
        """Disable the jail system."""

        await self.bot.settings.remove(ctx.guild.id, "jail_role")
        await self.bot.settings.remove(ctx.guild.id, "jail_channel")
        await ctx.approve("The jail system has been disabled.")

    @commands.command(name="jail", usage="@member [duration] [reason]")
    @commands.has_permissions(moderate_members=True)
    @commands.bot_has_permissions(manage_roles=True)
    @in_guild
    async def jail(
        self,
        ctx: ElinaContext,
        member: TouchableMember,
        duration: Duration() = None,
        *,
        reason: str = "No reason provided",
    ) -> None:
        """Jail a member."""

        role_id = await self._setting_int(ctx.guild.id, "jail_role")
        role = ctx.guild.get_role(role_id)
        if role is None:
            await ctx.warn(
                "The jail system isn't configured. Use `jailset` first."
            )
            return
        if role >= ctx.guild.me.top_role:
            await ctx.warn("The jail role is higher than my highest role.")
            return
        if await self._immune(ctx, member):
            return
        if role in member.roles:
            await ctx.warn(f"{member.mention} is already jailed.")
            return

        roles = [
            saved.id
            for saved in member.roles
            if saved.is_assignable() and not saved.is_default()
        ]
        await self.bot.database.execute(
            """
            INSERT INTO mod_saved_roles (guild_id, user_id, role_ids, created_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT (guild_id, user_id)
            DO UPDATE SET role_ids = excluded.role_ids, created_at = excluded.created_at
            """,
            (ctx.guild.id, member.id, ",".join(str(value) for value in roles), timestamp()),
        )

        removable = [ctx.guild.get_role(value) for value in roles]
        removable = [
            saved
            for saved in removable
            if saved is not None and saved < ctx.guild.me.top_role
        ]
        with suppress(rum.HTTPException):
            await member.remove_roles(*removable, reason="Jailed")
            await member.add_roles(role, reason=f"{ctx.author} / {reason}")

        case_id = await self._case(ctx, "jail", member, reason, duration=duration)
        note = await self._notify(ctx, member, "jailed", reason, duration)
        await ctx.approve(
            f"**{member}** has been jailed. (Case `#{case_id}`)"
            + (f"\n> {note}" if note else "")
        )

        if duration is not None:
            async def release() -> None:
                await asyncio.sleep(duration.total_seconds())
                fresh = ctx.guild.get_member(member.id)
                if fresh is not None and role in fresh.roles:
                    await self._unjail(ctx.guild, fresh, role, "Jail duration expired")

            asyncio.create_task(release())

    async def _unjail(
        self, guild: rum.Guild, member: rum.Member, role: rum.Role, reason: str
    ) -> None:
        with suppress(rum.HTTPException):
            await member.remove_roles(role, reason=reason)

        record = await self.bot.database.fetchone(
            "SELECT role_ids FROM mod_saved_roles WHERE guild_id = ? AND user_id = ?",
            (guild.id, member.id),
        )
        if record is None:
            return

        roles = [
            saved
            for role_id in (int(value) for value in record["role_ids"].split(","))
            if (saved := guild.get_role(role_id)) is not None
            and saved < guild.me.top_role
            and saved not in member.roles
        ]
        if roles:
            with suppress(rum.HTTPException):
                await member.add_roles(*roles, reason=reason)

        await self.bot.database.execute(
            "DELETE FROM mod_saved_roles WHERE guild_id = ? AND user_id = ?",
            (guild.id, member.id),
        )

    @commands.command(name="unjail")
    @commands.has_permissions(moderate_members=True)
    @commands.bot_has_permissions(manage_roles=True)
    @in_guild
    async def unjail(
        self, ctx: ElinaContext, member: TouchableMember, *,
        reason: str = "No reason provided",
    ) -> None:
        """Release a member from jail."""

        role_id = await self._setting_int(ctx.guild.id, "jail_role")
        role = ctx.guild.get_role(role_id)
        if role is None:
            await ctx.warn("The jail system isn't configured.")
            return
        if role not in member.roles:
            await ctx.warn(f"{member.mention} isn't jailed.")
            return

        await self._unjail(ctx.guild, member, role, f"{ctx.author} / {reason}")
        case_id = await self._case(ctx, "unjail", member, reason)
        await ctx.approve(f"**{member}** has been unjailed. (Case `#{case_id}`)")

    @commands.command(name="jailed")
    @commands.has_permissions(moderate_members=True)
    @in_guild
    async def jailed(self, ctx: ElinaContext) -> None:
        """List every jailed member."""

        role_id = await self._setting_int(ctx.guild.id, "jail_role")
        role = ctx.guild.get_role(role_id)
        if role is None:
            await ctx.warn("The jail system isn't configured.")
            return

        await self._listing(
            ctx, "Jailed Members", [member.mention for member in role.members]
        )

    # --------------------------------------------------------------------- voice

    @commands.command(name="drag")
    @commands.has_permissions(move_members=True)
    @commands.bot_has_permissions(move_members=True)
    @in_guild
    async def drag(
        self, ctx: ElinaContext, member: rum.Member, channel: rum.VoiceChannel = None
    ) -> None:
        """Move a member to a voice channel."""

        if channel is None:
            if not ctx.author.voice or not ctx.author.voice.channel:
                await ctx.warn("You aren't in a voice channel.")
                return
            channel = ctx.author.voice.channel

        if member.voice is None or member.voice.channel is None:
            await ctx.warn(f"{member.mention} isn't in a voice channel.")
            return

        await member.move_to(channel, reason=f"Moved by {ctx.author}")
        await ctx.approve(f"Moved {member.mention} to {channel.mention}.")

    @commands.command(name="dragall", aliases=["moveall", "mvall"])
    @commands.has_permissions(move_members=True)
    @commands.bot_has_permissions(move_members=True)
    @in_guild
    async def dragall(self, ctx: ElinaContext, channel: rum.VoiceChannel) -> None:
        """Move everyone from your voice channel to another one."""

        if not ctx.author.voice or not ctx.author.voice.channel:
            await ctx.warn("You aren't in a voice channel.")
            return
        if ctx.author.voice.channel == channel:
            await ctx.warn(f"You're already connected to {channel.mention}.")
            return

        members = ctx.author.voice.channel.members
        moved = 0
        for member in members:
            with suppress(rum.HTTPException):
                await member.move_to(channel, reason=f"Moved by {ctx.author}")
                moved += 1

        await ctx.approve(
            f"Moved `{moved}`/`{len(members)}` members to {channel.mention}."
        )

    # ---------------------------------------------------------------------- misc

    @commands.command(name="audit", usage="[user] [action]")
    @commands.has_permissions(view_audit_log=True)
    @in_guild
    async def audit(
        self, ctx: ElinaContext, user: MemberOrUser = None, action: str = None
    ) -> None:
        """View recent audit log entries."""

        action = action.lower().replace(" ", "_") if action else None
        entries = []
        async for entry in ctx.guild.audit_logs(limit=100):
            if user is not None and entry.user is not None and entry.user.id != user.id:
                continue
            if action is not None and action not in entry.action.name:
                continue

            target = entry.target
            label = f"**{entry.user}** {entry.action.name.replace('_', ' ')}"
            if target is not None:
                label += f" **{getattr(target, 'name', target)}**"
            entries.append(label)

        await self._listing(ctx, "Audit Log", entries)

    @commands.command(name="newusers", aliases=["newmembers"])
    @in_guild
    async def newusers(self, ctx: ElinaContext, amount: int = 10) -> None:
        """View the newest members of the server."""

        amount = max(5, min(amount, 100))
        if not ctx.guild.chunked:
            with suppress(rum.HTTPException):
                await ctx.guild.chunk(cache=True)

        members = sorted(
            ctx.guild.members,
            key=lambda member: member.joined_at or ctx.guild.created_at,
            reverse=True,
        )[:amount]
        await self._listing(
            ctx,
            "New Members",
            [
                f"{member.mention} joined {format_dt(member.joined_at or ctx.guild.created_at, 'R')}"
                for member in members
            ],
        )

    # ------------------------------------------------------------------ listeners

    @commands.Cog.listener("on_member_join")
    async def hardban_checker(self, member: rum.Member) -> None:
        record = await self.bot.database.fetchone(
            "SELECT user_id FROM mod_hardban WHERE guild_id = ? AND user_id = ?",
            (member.guild.id, member.id),
        )
        if record:
            with suppress(rum.HTTPException):
                await member.ban(reason="User is hard banned")

    @commands.Cog.listener("on_member_unban")
    async def hardban_rebanner(self, guild: rum.Guild, user: rum.User) -> None:
        record = await self.bot.database.fetchone(
            "SELECT user_id FROM mod_hardban WHERE guild_id = ? AND user_id = ?",
            (guild.id, user.id),
        )
        if record:
            with suppress(rum.HTTPException):
                await guild.ban(user, reason="User is hard banned")

    @commands.Cog.listener("on_member_remove")
    async def save_roles(self, member: rum.Member) -> None:
        if member.bot:
            return

        jail_role_id = await self._setting_int(member.guild.id, "jail_role")
        if jail_role_id and any(role.id == jail_role_id for role in member.roles):
            return

        role_ids = [
            role.id
            for role in member.roles
            if role.is_assignable() and not role.is_default()
        ]
        if not role_ids:
            return

        await self.bot.database.execute(
            """
            INSERT INTO mod_saved_roles (guild_id, user_id, role_ids, created_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT (guild_id, user_id)
            DO UPDATE SET role_ids = excluded.role_ids, created_at = excluded.created_at
            """,
            (member.guild.id, member.id, ",".join(str(value) for value in role_ids), timestamp()),
        )

    @commands.Cog.listener("on_member_join")
    async def restore_roles(self, member: rum.Member) -> None:
        enabled = await self._setting(member.guild.id, "reassign_roles")
        if enabled != "1":
            return

        record = await self.bot.database.fetchone(
            "SELECT role_ids FROM mod_saved_roles WHERE guild_id = ? AND user_id = ?",
            (member.guild.id, member.id),
        )
        if record is None:
            return

        roles = [
            role
            for role_id in (int(value) for value in record["role_ids"].split(","))
            if (role := member.guild.get_role(role_id)) is not None
            and role.is_assignable()
            and role < member.guild.me.top_role
            and role not in member.roles
        ]
        if roles:
            with suppress(rum.HTTPException):
                await member.add_roles(*roles, reason="Restored previous roles")
                await self.bot.database.execute(
                    "DELETE FROM mod_saved_roles WHERE guild_id = ? AND user_id = ?",
                    (member.guild.id, member.id),
                )

    @commands.Cog.listener("on_member_update")
    async def enforce_nickname(
        self, before: rum.Member, after: rum.Member
    ) -> None:
        if before.nick == after.nick:
            return

        record = await self.bot.database.fetchone(
            "SELECT nickname FROM mod_forcenick WHERE guild_id = ? AND user_id = ?",
            (after.guild.id, after.id),
        )
        if record is None or record["nickname"] == after.nick:
            return

        with suppress(rum.HTTPException):
            await after.edit(nick=record["nickname"], reason="Forced nickname")


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Moderation(bot))

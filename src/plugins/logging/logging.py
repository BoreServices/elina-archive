from __future__ import annotations

from contextlib import suppress

import rum
from rum.ext import commands
from rum.utils import format_dt, utcnow

from src.core.context import ElinaContext
from src.core.formatting import codeblock, human_join, plural
from src.core.ui.embed import card

EVENTS = (
    "message_delete",
    "message_edit",
    "message_bulk_delete",
    "member_join",
    "member_leave",
    "member_ban",
    "member_unban",
    "member_timeout",
    "member_roles",
    "member_nickname",
    "role_create",
    "role_delete",
    "role_update",
    "channel_create",
    "channel_delete",
    "channel_update",
    "invite_create",
    "invite_delete",
    "voice_join",
    "voice_leave",
    "voice_move",
)


def moment() -> str:
    return format_dt(utcnow(), "f")


class Logging(commands.Cog):
    """Send an audit trail of server events to configured channels."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._cache: dict[tuple[int, str], int] = {}

    # ------------------------------------------------------------------ helpers

    async def _channel_id(self, guild_id: int, event: str) -> int | None:
        key = (guild_id, event)
        if key in self._cache:
            return self._cache[key]

        record = await self.bot.database.fetchone(
            "SELECT channel_id FROM log_config WHERE guild_id = ? AND event = ?",
            (guild_id, event),
        )
        if record is None:
            return None

        self._cache[key] = record["channel_id"]
        return record["channel_id"]

    async def _send(self, guild: rum.Guild, event: str, text: str) -> None:
        channel_id = await self._channel_id(guild.id, event)
        if channel_id is None:
            return

        channel = guild.get_channel(channel_id)
        if channel is None:
            return

        with suppress(rum.HTTPException, rum.Forbidden):
            await channel.send(view=card(text))

    # ------------------------------------------------------------------- config

    @commands.group(name="logging", aliases=["logs", "log"], invoke_without_command=True)
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def logging(self, ctx: ElinaContext) -> None:
        """Configure which events are logged and where."""

        records = await self.bot.database.fetchall(
            "SELECT event, channel_id FROM log_config WHERE guild_id = ? ORDER BY event",
            (ctx.guild.id,),
        )
        if not records:
            await ctx.warn("No log events are configured. Use `logging all #channel`.")
            return

        await ctx.paginate(
            [
                f"## Logging Configuration\n"
                + "\n".join(
                    f"**{record['event'].replace('_', ' ').title()}**: <#{record['channel_id']}>"
                    for record in records[index : index + 10]
                )
                for index in range(0, len(records), 10)
            ]
        )

    @logging.command(name="set", aliases=["add"])
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def logging_set(
        self, ctx: ElinaContext, event: str, channel: rum.TextChannel
    ) -> None:
        """Log one event to a channel. Use `logging events` for the list."""

        event = event.lower().replace(" ", "_")
        if event not in EVENTS:
            await ctx.warn(
                f"`{event}` is not a valid event. Valid events: "
                f"{human_join(EVENTS, final='and')}."
            )
            return

        await self.bot.database.execute(
            """
            INSERT INTO log_config (guild_id, event, channel_id) VALUES (?, ?, ?)
            ON CONFLICT (guild_id, event) DO UPDATE SET channel_id = excluded.channel_id
            """,
            (ctx.guild.id, event, channel.id),
        )
        self._cache[(ctx.guild.id, event)] = channel.id
        await ctx.approve(
            f"Logging **{event.replace('_', ' ')}** to {channel.mention}."
        )

    @logging.command(name="remove", aliases=["rm", "delete", "del"])
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def logging_remove(self, ctx: ElinaContext, event: str) -> None:
        """Stop logging one event."""

        event = event.lower().replace(" ", "_")
        record = await self.bot.database.fetchone(
            "SELECT channel_id FROM log_config WHERE guild_id = ? AND event = ?",
            (ctx.guild.id, event),
        )
        if record is None:
            await ctx.warn(f"`{event}` is not being logged.")
            return

        await self.bot.database.execute(
            "DELETE FROM log_config WHERE guild_id = ? AND event = ?",
            (ctx.guild.id, event),
        )
        self._cache.pop((ctx.guild.id, event), None)
        await ctx.approve(f"Stopped logging **{event.replace('_', ' ')}**.")

    @logging.command(name="all")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def logging_all(
        self, ctx: ElinaContext, channel: rum.TextChannel
    ) -> None:
        """Log every event to one channel."""

        for event in EVENTS:
            await self.bot.database.execute(
                """
                INSERT INTO log_config (guild_id, event, channel_id) VALUES (?, ?, ?)
                ON CONFLICT (guild_id, event) DO UPDATE SET channel_id = excluded.channel_id
                """,
                (ctx.guild.id, event, channel.id),
            )
            self._cache[(ctx.guild.id, event)] = channel.id

        await ctx.approve(
            f"Logging {plural(EVENTS, 'event')} to {channel.mention}."
        )

    @logging.command(name="reset", aliases=["clear"])
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def logging_reset(self, ctx: ElinaContext) -> None:
        """Remove every logging configuration."""

        if not await ctx.yes_no("Remove every logging configuration?"):
            return

        await self.bot.database.execute(
            "DELETE FROM log_config WHERE guild_id = ?", (ctx.guild.id,)
        )
        self._cache = {
            key: value for key, value in self._cache.items() if key[0] != ctx.guild.id
        }
        await ctx.approve("Removed every logging configuration.")

    @logging.command(name="events")
    async def logging_events(self, ctx: ElinaContext) -> None:
        """List the events that can be logged."""
        await ctx.show(
            card(
                "## Loggable Events\n"
                + ", ".join(f"`{event}`" for event in EVENTS)
            )
        )

    # ------------------------------------------------------- message listeners

    @commands.Cog.listener("on_message_delete")
    async def message_delete(self, message: rum.Message) -> None:
        if message.guild is None or message.author.bot:
            return

        await self._send(
            message.guild,
            "message_delete",
            f"## Message Deleted\n"
            f"**Author**: {message.author.mention} (`{message.author.id}`)\n"
            f"**Channel**: {message.channel.mention}\n"
            f"**Content**: {codeblock(message.content[:1500] or 'No content')}",
        )

    @commands.Cog.listener("on_message_edit")
    async def message_edit(
        self, before: rum.Message, after: rum.Message
    ) -> None:
        if (
            before.guild is None
            or before.author.bot
            or before.content == after.content
        ):
            return

        await self._send(
            before.guild,
            "message_edit",
            f"## Message Edited\n"
            f"**Author**: {before.author.mention} (`{before.author.id}`)\n"
            f"**Channel**: {before.channel.mention}\n"
            f"**Before**: {codeblock(before.content[:700] or 'No content')}\n"
            f"**After**: {codeblock(after.content[:700] or 'No content')}",
        )

    @commands.Cog.listener("on_bulk_message_delete")
    async def message_bulk_delete(self, messages: list[rum.Message]) -> None:
        if not messages or messages[0].guild is None:
            return

        await self._send(
            messages[0].guild,
            "message_bulk_delete",
            f"## Messages Bulk Deleted\n"
            f"**Channel**: {messages[0].channel.mention}\n"
            f"**Amount**: `{len(messages)}`",
        )

    # -------------------------------------------------------- member listeners

    @commands.Cog.listener("on_member_join")
    async def member_join(self, member: rum.Member) -> None:
        await self._send(
            member.guild,
            "member_join",
            f"## Member Joined\n"
            f"**Member**: {member.mention} (`{member.id}`)\n"
            f"**Account created**: {format_dt(member.created_at, 'R')}\n"
            f"**Members**: `{member.guild.member_count:,}`",
        )

    @commands.Cog.listener("on_member_remove")
    async def member_leave(self, member: rum.Member) -> None:
        roles = [
            role.mention
            for role in member.roles
            if not role.is_default()
        ]
        await self._send(
            member.guild,
            "member_leave",
            f"## Member Left\n"
            f"**Member**: {member} (`{member.id}`)\n"
            f"**Joined**: {format_dt(member.joined_at, 'R') if member.joined_at else 'Unknown'}\n"
            f"**Roles**: {', '.join(roles[:10]) or 'None'}",
        )

    @commands.Cog.listener("on_member_ban")
    async def member_ban(self, guild: rum.Guild, user: rum.User) -> None:
        await self._send(
            guild,
            "member_ban",
            f"## Member Banned\n**User**: {user} (`{user.id}`)",
        )

    @commands.Cog.listener("on_member_unban")
    async def member_unban(self, guild: rum.Guild, user: rum.User) -> None:
        await self._send(
            guild,
            "member_unban",
            f"## Member Unbanned\n**User**: {user} (`{user.id}`)",
        )

    @commands.Cog.listener("on_member_update")
    async def member_update(
        self, before: rum.Member, after: rum.Member
    ) -> None:
        if before.communication_disabled_until != after.communication_disabled_until:
            if after.timed_out:
                await self._send(
                    after.guild,
                    "member_timeout",
                    f"## Member Timed Out\n"
                    f"**Member**: {after.mention} (`{after.id}`)\n"
                    f"**Expires**: {format_dt(after.communication_disabled_until, 'R')}",
                )
            else:
                await self._send(
                    after.guild,
                    "member_timeout",
                    f"## Timeout Lifted\n**Member**: {after.mention} (`{after.id}`)",
                )

        if before.nick != after.nick:
            await self._send(
                after.guild,
                "member_nickname",
                f"## Nickname Changed\n"
                f"**Member**: {after.mention} (`{after.id}`)\n"
                f"**Before**: {before.nick or before.name}\n"
                f"**After**: {after.nick or after.name}",
            )

        if before.roles != after.roles:
            added = [role.mention for role in after.roles if role not in before.roles]
            removed = [role.mention for role in before.roles if role not in after.roles]
            await self._send(
                after.guild,
                "member_roles",
                f"## Member Roles Updated\n"
                f"**Member**: {after.mention} (`{after.id}`)\n"
                + (f"**Added**: {', '.join(added)}\n" if added else "")
                + (f"**Removed**: {', '.join(removed)}" if removed else ""),
            )

    # ----------------------------------------------------------- role listeners

    @commands.Cog.listener("on_guild_role_create")
    async def role_create(self, role: rum.Role) -> None:
        await self._send(
            role.guild,
            "role_create",
            f"## Role Created\n**Role**: {role.mention} (`{role.id}`)",
        )

    @commands.Cog.listener("on_guild_role_delete")
    async def role_delete(self, role: rum.Role) -> None:
        await self._send(
            role.guild,
            "role_delete",
            f"## Role Deleted\n**Role**: `{role.name}` (`{role.id}`)",
        )

    @commands.Cog.listener("on_guild_role_update")
    async def role_update(self, before: rum.Role, after: rum.Role) -> None:
        changes = []
        if before.name != after.name:
            changes.append(f"**Name**: `{before.name}` -> `{after.name}`")
        if before.colour != after.colour:
            changes.append(f"**Colour**: `{before.colour}` -> `{after.colour}`")
        if before.hoist != after.hoist:
            changes.append(f"**Hoisted**: `{before.hoist}` -> `{after.hoist}`")
        if before.mentionable != after.mentionable:
            changes.append(
                f"**Mentionable**: `{before.mentionable}` -> `{after.mentionable}`"
            )
        if before.permissions != after.permissions:
            changes.append("**Permissions**: updated")

        if not changes:
            return

        await self._send(
            after.guild,
            "role_update",
            f"## Role Updated\n**Role**: {after.mention}\n" + "\n".join(changes),
        )

    # -------------------------------------------------------- channel listeners

    @commands.Cog.listener("on_guild_channel_create")
    async def channel_create(self, channel: rum.abc.GuildChannel) -> None:
        await self._send(
            channel.guild,
            "channel_create",
            f"## Channel Created\n**Channel**: {channel.mention} (`{channel.id}`)",
        )

    @commands.Cog.listener("on_guild_channel_delete")
    async def channel_delete(self, channel: rum.abc.GuildChannel) -> None:
        await self._send(
            channel.guild,
            "channel_delete",
            f"## Channel Deleted\n**Channel**: `{channel.name}` (`{channel.id}`)",
        )

    @commands.Cog.listener("on_guild_channel_update")
    async def channel_update(
        self, before: rum.abc.GuildChannel, after: rum.abc.GuildChannel
    ) -> None:
        changes = []
        if before.name != after.name:
            changes.append(f"**Name**: `{before.name}` -> `{after.name}`")
        if getattr(before, "topic", None) != getattr(after, "topic", None):
            changes.append("**Topic**: updated")
        if getattr(before, "slowmode_delay", None) != getattr(
            after, "slowmode_delay", None
        ):
            changes.append("**Slowmode**: updated")

        if not changes:
            return

        await self._send(
            after.guild,
            "channel_update",
            f"## Channel Updated\n**Channel**: {after.mention}\n"
            + "\n".join(changes),
        )

    # ---------------------------------------------------------- invite listeners

    @commands.Cog.listener("on_invite_create")
    async def invite_create(self, invite: rum.Invite) -> None:
        if invite.guild is None:
            return

        await self._send(
            invite.guild,
            "invite_create",
            f"## Invite Created\n"
            f"**Code**: `{invite.code}`\n"
            f"**Channel**: {invite.channel.mention if invite.channel else 'Unknown'}\n"
            f"**Inviter**: {invite.inviter.mention if invite.inviter else 'Unknown'}",
        )

    @commands.Cog.listener("on_invite_delete")
    async def invite_delete(self, invite: rum.Invite) -> None:
        if invite.guild is None:
            return

        await self._send(
            invite.guild,
            "invite_delete",
            f"## Invite Deleted\n**Code**: `{invite.code}`",
        )

    # ----------------------------------------------------------- voice listeners

    @commands.Cog.listener("on_voice_state_update")
    async def voice_state(
        self,
        member: rum.Member,
        before: rum.VoiceState,
        after: rum.VoiceState,
    ) -> None:
        if before.channel is None and after.channel is not None:
            await self._send(
                member.guild,
                "voice_join",
                f"## Voice Joined\n**Member**: {member.mention}\n**Channel**: {after.channel.mention}",
            )
        elif before.channel is not None and after.channel is None:
            await self._send(
                member.guild,
                "voice_leave",
                f"## Voice Left\n**Member**: {member.mention}\n**Channel**: {before.channel.mention}",
            )
        elif before.channel != after.channel:
            await self._send(
                member.guild,
                "voice_move",
                f"## Voice Moved\n**Member**: {member.mention}\n"
                f"**From**: {before.channel.mention}\n**To**: {after.channel.mention}",
            )


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Logging(bot))

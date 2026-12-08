from __future__ import annotations

import asyncio
from contextlib import suppress

import rum
from rum import ui
from rum.ext import commands
from rum.utils import format_dt

from src.core.context import ElinaContext
from src.core.converters import Duration, GoodRole
from src.core.formatting import format_timespan
from src.core.ui.embed import card

KINDS = ("welcome", "leave", "boost", "joindm")
MAX_PREFIX = 10


class _Values(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def render(template: str, **values) -> str:
    return template.format_map(_Values(values))


class Configure(commands.Cog):
    """Server configuration for prefixes, autoroles and join messages."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    # ------------------------------------------------------------------ helpers

    async def _entries(self, guild_id: int, kind: str) -> list[dict]:
        return await self.bot.database.fetchall(
            "SELECT channel_id, template, delete_after FROM system_message WHERE guild_id = ? AND kind = ? ORDER BY channel_id",
            (guild_id, kind),
        )

    async def _set(self, guild_id: int, kind: str, channel_id: int, template: str) -> None:
        await self.bot.database.execute(
            "DELETE FROM system_message WHERE guild_id = ? AND kind = ? AND channel_id = ?",
            (guild_id, kind, channel_id),
        )
        await self.bot.database.execute(
            "INSERT INTO system_message (guild_id, kind, channel_id, template, delete_after) VALUES (?, ?, ?, ?, 0)",
            (guild_id, kind, channel_id, template),
        )

    async def _dispatch(
        self,
        guild: rum.Guild,
        kind: str,
        member: rum.Member,
        channel: rum.TextChannel = None,
    ) -> int:
        entries = await self._entries(guild.id, kind)
        sent = 0
        for entry in entries:
            if channel is not None and entry["channel_id"] != channel.id:
                continue

            text = render(
                entry["template"],
                user=member,
                member=member,
                guild=guild,
                channel=channel,
                member_count=guild.member_count,
                created_at=member.created_at,
                joined_at=member.joined_at,
            )
            view = card(text)

            if kind == "joindm":
                target = member
            else:
                target = guild.get_channel(entry["channel_id"])
            if target is None:
                continue

            try:
                message = await target.send(view=view)
            except (rum.HTTPException, rum.Forbidden):
                continue

            sent += 1
            if entry["delete_after"]:
                asyncio.create_task(self._delete_later(message, entry["delete_after"]))

        return sent

    @staticmethod
    async def _delete_later(message: rum.Message, seconds: int) -> None:
        await asyncio.sleep(seconds)
        with suppress(rum.HTTPException, rum.NotFound):
            await message.delete()

    async def _listing(self, ctx: ElinaContext, kind: str) -> None:
        entries = await self._entries(ctx.guild.id, kind)
        if not entries:
            await ctx.warn(f"There is no **{kind}** message configured.")
            return

        lines = [
            f"**{'DM' if kind == 'joindm' else f'<#{entry['channel_id']}>'}**"
            + (f" (delete after {format_timespan(__import__('datetime').timedelta(seconds=entry['delete_after']))})" if entry["delete_after"] else "")
            + f"\n```{entry['template']}```"
            for entry in entries
        ]
        await ctx.paginate(
            [
                f"## {kind.title()} Configuration\n"
                + "\n".join(lines[index : index + 5])
                for index in range(0, len(lines), 5)
            ]
        )

    async def _add(
        self, ctx: ElinaContext, kind: str, channel: rum.TextChannel, template: str
    ) -> None:
        await self._set(ctx.guild.id, kind, channel.id, template)
        await ctx.approve(
            f"Added the **{kind}** message for {channel.mention}.\n```{template}```"
        )

    async def _remove(
        self, ctx: ElinaContext, kind: str, channel: rum.TextChannel
    ) -> None:
        record = await self.bot.database.fetchone(
            "SELECT channel_id FROM system_message WHERE guild_id = ? AND kind = ? AND channel_id = ?",
            (ctx.guild.id, kind, channel.id),
        )
        if record is None:
            await ctx.warn(f"There is no **{kind}** message for {channel.mention}.")
            return

        await self.bot.database.execute(
            "DELETE FROM system_message WHERE guild_id = ? AND kind = ? AND channel_id = ?",
            (ctx.guild.id, kind, channel.id),
        )
        await ctx.approve(f"Removed the **{kind}** message for {channel.mention}.")

    async def _test(
        self, ctx: ElinaContext, kind: str, channel: rum.TextChannel
    ) -> None:
        sent = await self._dispatch(ctx.guild, kind, ctx.author, channel)
        if sent == 0:
            await ctx.warn(f"There is no **{kind}** message for {channel.mention}.")
            return
        await ctx.approve(f"Sent the **{kind}** message to {channel.mention}.")

    async def _reset(self, ctx: ElinaContext, kind: str) -> None:
        entries = await self._entries(ctx.guild.id, kind)
        if not entries:
            await ctx.warn(f"There is no **{kind}** message configured.")
            return

        if not await ctx.yes_no(f"Remove every **{kind}** message in this server?"):
            return

        await self.bot.database.execute(
            "DELETE FROM system_message WHERE guild_id = ? AND kind = ?",
            (ctx.guild.id, kind),
        )
        await ctx.approve(f"Removed every **{kind}** message.")

    # ----------------------------------------------------------------- prefixes

    @commands.group(name="prefix", invoke_without_command=True)
    async def prefix(self, ctx: ElinaContext) -> None:
        """View or change the server prefix."""

        current = (
            await self.bot.settings.guild_prefix(ctx.guild.id)
            if ctx.guild
            else None
        )
        await ctx.approve(
            f"The server prefix is **{current or self.bot.prefix}**."
        )

    @prefix.command(name="set", aliases=["change"])
    @commands.has_permissions(manage_guild=True)
    async def prefix_set(self, ctx: ElinaContext, prefix: str) -> None:
        """Change the server prefix."""

        if ctx.guild is None:
            await ctx.warn("This command only works in a server.")
            return
        if len(prefix) > MAX_PREFIX:
            await ctx.warn(f"Prefixes can be at most **{MAX_PREFIX}** characters.")
            return

        await self.bot.settings.set_guild_prefix(ctx.guild.id, prefix)
        await ctx.approve(f"The server prefix is now **{prefix}**.")

    @prefix.command(name="reset", aliases=["remove", "clear"])
    @commands.has_permissions(manage_guild=True)
    async def prefix_reset(self, ctx: ElinaContext) -> None:
        """Reset the server prefix."""

        if ctx.guild is None:
            await ctx.warn("This command only works in a server.")
            return

        await self.bot.settings.clear_guild_prefix(ctx.guild.id)
        await ctx.approve(f"The server prefix is back to **{self.bot.prefix}**.")

    @commands.group(name="userprefix", invoke_without_command=True)
    async def userprefix(self, ctx: ElinaContext) -> None:
        """View or change your personal prefix."""

        current = await self.bot.settings.user_prefix(ctx.author.id)
        await ctx.approve(f"Your prefix is **{current or self.bot.prefix}**.")

    @userprefix.command(name="set", aliases=["change"])
    async def userprefix_set(self, ctx: ElinaContext, prefix: str) -> None:
        """Change your personal prefix."""

        if len(prefix) > MAX_PREFIX:
            await ctx.warn(f"Prefixes can be at most **{MAX_PREFIX}** characters.")
            return

        await self.bot.settings.set_user_prefix(ctx.author.id, prefix)
        await ctx.approve(f"Your prefix is now **{prefix}**.")

    @userprefix.command(name="reset", aliases=["remove", "clear"])
    async def userprefix_reset(self, ctx: ElinaContext) -> None:
        """Reset your personal prefix."""

        await self.bot.settings.clear_user_prefix(ctx.author.id)
        await ctx.approve(f"Your prefix is back to **{self.bot.prefix}**.")

    # ----------------------------------------------------------------- settings

    @commands.command(name="settings", aliases=["config", "configuration"])
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def settings(self, ctx: ElinaContext) -> None:
        """View every setting configured for this server."""

        values = await self.bot.settings.all(ctx.guild.id)
        prefixes = await self.bot.settings.guild_prefix(ctx.guild.id)
        entries = [f"**prefix**: {prefixes or self.bot.prefix}"] + [
            f"**{key}**: {value}" for key, value in sorted(values.items())
        ]
        await ctx.paginate(
            [
                f"## Server Settings\n" + "\n".join(entries[index : index + 15])
                for index in range(0, len(entries), 15)
            ]
        )

    @commands.command(name="reassignroles", aliases=["rolepersist"])
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def reassignroles(self, ctx: ElinaContext) -> None:
        """Toggle restoring a member's roles when they rejoin."""

        current = await self.bot.settings.get(ctx.guild.id, "reassign_roles", "0")
        enabled = current in ("1", "true", "True")

        await self.bot.settings.set(
            ctx.guild.id, "reassign_roles", 0 if enabled else 1
        )
        await ctx.approve(
            f"Role restoration is now **{'disabled' if enabled else 'enabled'}**."
        )

    # ----------------------------------------------------------------- autorole

    @commands.group(name="autorole", invoke_without_command=True)
    @commands.has_permissions(manage_roles=True)
    @commands.guild_only()
    async def autorole(self, ctx: ElinaContext) -> None:
        """View or configure roles given on join."""
        await ctx.send_group_help(ctx.command)

    @autorole.command(name="add")
    @commands.has_permissions(manage_roles=True)
    @commands.bot_has_permissions(manage_roles=True)
    @commands.guild_only()
    async def autorole_add(
        self, ctx: ElinaContext, role: GoodRole, target: str = "all"
    ) -> None:
        """Give a role to members on join. Targets: all, humans, bots."""

        target = target.lower()
        if target not in ("all", "humans", "bots"):
            await ctx.warn("The target must be **all**, **humans** or **bots**.")
            return

        await self.bot.database.execute(
            """
            INSERT INTO autorole (guild_id, role_id, target) VALUES (?, ?, ?)
            ON CONFLICT (guild_id, role_id) DO UPDATE SET target = excluded.target
            """,
            (ctx.guild.id, role.id, target),
        )
        await ctx.approve(f"Will give {role.mention} to **{target}** on join.")

    @autorole.command(name="remove", aliases=["rm", "delete", "del"])
    @commands.has_permissions(manage_roles=True)
    @commands.guild_only()
    async def autorole_remove(self, ctx: ElinaContext, role: rum.Role) -> None:
        """Stop giving a role on join."""

        record = await self.bot.database.fetchone(
            "SELECT role_id FROM autorole WHERE guild_id = ? AND role_id = ?",
            (ctx.guild.id, role.id),
        )
        if record is None:
            await ctx.warn(f"{role.mention} is not an autorole.")
            return

        await self.bot.database.execute(
            "DELETE FROM autorole WHERE guild_id = ? AND role_id = ?",
            (ctx.guild.id, role.id),
        )
        await ctx.approve(f"Removed {role.mention} from autoroles.")

    @autorole.command(name="list", aliases=["ls"])
    @commands.has_permissions(manage_roles=True)
    @commands.guild_only()
    async def autorole_list(self, ctx: ElinaContext) -> None:
        """View every autorole."""

        records = await self.bot.database.fetchall(
            "SELECT role_id, target FROM autorole WHERE guild_id = ?", (ctx.guild.id,)
        )
        await ctx.paginate(
            [
                f"## Autoroles\n"
                + "\n".join(
                    f"<@&{record['role_id']}> - **{record['target']}**"
                    for record in records[index : index + 10]
                )
                for index in range(0, len(records), 10)
            ]
            or ["## Autoroles\nNo autoroles configured."]
        )

    # ------------------------------------------------------- welcome / leave / boost

    @commands.group(name="welcome", aliases=["greet", "wlc", "welc"], invoke_without_command=True)
    @commands.guild_only()
    async def welcome(self, ctx: ElinaContext) -> None:
        """Configure messages sent when a member joins."""
        await ctx.send_group_help(ctx.command)

    @welcome.command(name="add")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def welcome_add(
        self, ctx: ElinaContext, channel: rum.TextChannel, *, template: str
    ) -> None:
        """Add a welcome message.

        Variables: `{user}`, `{user.mention}`, `{user.name}`, `{guild.name}`,
        `{member_count}`, `{created_at:%B %d, %Y}`.
        """
        await self._add(ctx, "welcome", channel, template)

    @welcome.command(name="remove", aliases=["rm", "delete", "del"])
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def welcome_remove(
        self, ctx: ElinaContext, channel: rum.TextChannel
    ) -> None:
        """Remove a channel's welcome message."""
        await self._remove(ctx, "welcome", channel)

    @welcome.command(name="list", aliases=["ls"])
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def welcome_list(self, ctx: ElinaContext) -> None:
        """View every welcome message."""
        await self._listing(ctx, "welcome")

    @welcome.command(name="test")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def welcome_test(
        self, ctx: ElinaContext, channel: rum.TextChannel = None
    ) -> None:
        """Send a welcome message to a channel."""
        await self._test(ctx, "welcome", channel or ctx.channel)

    @welcome.command(name="reset")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def welcome_reset(self, ctx: ElinaContext) -> None:
        """Remove every welcome message."""
        await self._reset(ctx, "welcome")

    @commands.group(name="leave", aliases=["goodbye", "bye"], invoke_without_command=True)
    @commands.guild_only()
    async def leave(self, ctx: ElinaContext) -> None:
        """Configure messages sent when a member leaves."""
        await ctx.send_group_help(ctx.command)

    @leave.command(name="add")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def leave_add(
        self, ctx: ElinaContext, channel: rum.TextChannel, *, template: str
    ) -> None:
        """Add a leave message."""
        await self._add(ctx, "leave", channel, template)

    @leave.command(name="remove", aliases=["rm", "delete", "del"])
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def leave_remove(
        self, ctx: ElinaContext, channel: rum.TextChannel
    ) -> None:
        """Remove a channel's leave message."""
        await self._remove(ctx, "leave", channel)

    @leave.command(name="list", aliases=["ls"])
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def leave_list(self, ctx: ElinaContext) -> None:
        """View every leave message."""
        await self._listing(ctx, "leave")

    @leave.command(name="test")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def leave_test(
        self, ctx: ElinaContext, channel: rum.TextChannel = None
    ) -> None:
        """Send a leave message to a channel."""
        await self._test(ctx, "leave", channel or ctx.channel)

    @leave.command(name="reset")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def leave_reset(self, ctx: ElinaContext) -> None:
        """Remove every leave message."""
        await self._reset(ctx, "leave")

    @commands.group(name="boost", invoke_without_command=True)
    @commands.guild_only()
    async def boost(self, ctx: ElinaContext) -> None:
        """Configure messages sent when someone boosts."""
        await ctx.send_group_help(ctx.command)

    @boost.command(name="add")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def boost_add(
        self, ctx: ElinaContext, channel: rum.TextChannel, *, template: str
    ) -> None:
        """Add a boost message."""
        await self._add(ctx, "boost", channel, template)

    @boost.command(name="remove", aliases=["rm", "delete", "del"])
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def boost_remove(
        self, ctx: ElinaContext, channel: rum.TextChannel
    ) -> None:
        """Remove a channel's boost message."""
        await self._remove(ctx, "boost", channel)

    @boost.command(name="list", aliases=["ls"])
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def boost_list(self, ctx: ElinaContext) -> None:
        """View every boost message."""
        await self._listing(ctx, "boost")

    @boost.command(name="test")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def boost_test(
        self, ctx: ElinaContext, channel: rum.TextChannel = None
    ) -> None:
        """Send a boost message to a channel."""
        await self._test(ctx, "boost", channel or ctx.channel)

    @boost.command(name="reset")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def boost_reset(self, ctx: ElinaContext) -> None:
        """Remove every boost message."""
        await self._reset(ctx, "boost")

    @commands.group(name="joindm", invoke_without_command=True)
    @commands.guild_only()
    async def joindm(self, ctx: ElinaContext) -> None:
        """Configure the direct message sent on join."""
        await ctx.send_group_help(ctx.command)

    @joindm.command(name="add")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def joindm_add(self, ctx: ElinaContext, *, template: str) -> None:
        """Set the join DM message."""
        await self._set(ctx.guild.id, "joindm", 0, template)
        await ctx.approve(f"Set the join DM.\n```{template}```")

    @joindm.command(name="remove", aliases=["rm", "delete", "del"])
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def joindm_remove(self, ctx: ElinaContext) -> None:
        """Remove the join DM."""
        record = await self.bot.database.fetchone(
            "SELECT channel_id FROM system_message WHERE guild_id = ? AND kind = 'joindm'",
            (ctx.guild.id,),
        )
        if record is None:
            await ctx.warn("There is no join DM configured.")
            return

        await self.bot.database.execute(
            "DELETE FROM system_message WHERE guild_id = ? AND kind = 'joindm'",
            (ctx.guild.id,),
        )
        await ctx.approve("Removed the join DM.")

    @joindm.command(name="list", aliases=["ls"])
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def joindm_list(self, ctx: ElinaContext) -> None:
        """View the join DM."""
        await self._listing(ctx, "joindm")

    @joindm.command(name="test")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def joindm_test(self, ctx: ElinaContext) -> None:
        """Send the join DM to yourself."""
        sent = await self._dispatch(ctx.guild, "joindm", ctx.author)
        if sent == 0:
            await ctx.warn("There is no join DM configured.")
            return
        await ctx.approve("Sent the join DM to your inbox.")

    @joindm.command(name="reset")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def joindm_reset(self, ctx: ElinaContext) -> None:
        """Remove the join DM."""
        await self._reset(ctx, "joindm")

    # ----------------------------------------------------------- reaction roles

    @commands.group(
        name="reactionrole", aliases=["rr"], invoke_without_command=True
    )
    @commands.has_permissions(manage_roles=True)
    @commands.guild_only()
    async def reactionrole(self, ctx: ElinaContext) -> None:
        """Configure self-assignable roles with reactions."""
        await ctx.send_group_help(ctx.command)

    @reactionrole.command(name="add")
    @commands.has_permissions(manage_roles=True)
    @commands.bot_has_permissions(manage_roles=True, add_reactions=True)
    @commands.guild_only()
    async def reactionrole_add(
        self,
        ctx: ElinaContext,
        message: rum.Message,
        emoji: rum.PartialEmoji,
        role: GoodRole,
    ) -> None:
        """Bind a reaction on a message to a role."""

        record = await self.bot.database.fetchone(
            "SELECT role_id FROM reaction_role WHERE guild_id = ? AND message_id = ? AND emoji = ?",
            (ctx.guild.id, message.id, str(emoji)),
        )
        if record is not None:
            await ctx.warn("That reaction already assigns a role.")
            return

        await self.bot.database.execute(
            "INSERT INTO reaction_role (guild_id, channel_id, message_id, emoji, role_id) VALUES (?, ?, ?, ?, ?)",
            (ctx.guild.id, message.channel.id, message.id, str(emoji), role.id),
        )

        try:
            await message.add_reaction(emoji)
        except rum.HTTPException:
            await self.bot.database.execute(
                "DELETE FROM reaction_role WHERE guild_id = ? AND message_id = ? AND emoji = ?",
                (ctx.guild.id, message.id, str(emoji)),
            )
            await ctx.warn("Failed to add the reaction to that message.")
            return

        await ctx.approve(
            f"{emoji} on [this message]({message.jump_url}) now assigns {role.mention}."
        )

    @reactionrole.command(name="remove", aliases=["rm", "delete", "del"])
    @commands.has_permissions(manage_roles=True)
    @commands.guild_only()
    async def reactionrole_remove(
        self, ctx: ElinaContext, message: rum.Message, emoji: rum.PartialEmoji
    ) -> None:
        """Remove a reaction role binding."""

        record = await self.bot.database.fetchone(
            "SELECT role_id FROM reaction_role WHERE guild_id = ? AND message_id = ? AND emoji = ?",
            (ctx.guild.id, message.id, str(emoji)),
        )
        if record is None:
            await ctx.warn("No reaction role is bound to that reaction.")
            return

        await self.bot.database.execute(
            "DELETE FROM reaction_role WHERE guild_id = ? AND message_id = ? AND emoji = ?",
            (ctx.guild.id, message.id, str(emoji)),
        )
        with suppress(rum.HTTPException):
            await message.remove_reaction(emoji, ctx.guild.me)

        await ctx.approve(f"{emoji} no longer assigns a role.")

    @reactionrole.command(name="removeall", aliases=["clearall"])
    @commands.has_permissions(manage_roles=True)
    @commands.guild_only()
    async def reactionrole_removeall(
        self, ctx: ElinaContext, message: rum.Message
    ) -> None:
        """Remove every reaction role binding from a message."""

        records = await self.bot.database.fetchall(
            "SELECT emoji FROM reaction_role WHERE guild_id = ? AND message_id = ?",
            (ctx.guild.id, message.id),
        )
        if not records:
            await ctx.warn("That message has no reaction roles.")
            return

        await self.bot.database.execute(
            "DELETE FROM reaction_role WHERE guild_id = ? AND message_id = ?",
            (ctx.guild.id, message.id),
        )
        with suppress(rum.HTTPException):
            await message.clear_reactions()

        await ctx.approve(
            f"Removed {len(records)} reaction role bindings from [that message]({message.jump_url})."
        )

    @reactionrole.command(name="list", aliases=["ls"])
    @commands.has_permissions(manage_roles=True)
    @commands.guild_only()
    async def reactionrole_list(self, ctx: ElinaContext) -> None:
        """View every reaction role binding."""

        records = await self.bot.database.fetchall(
            "SELECT channel_id, message_id, emoji, role_id FROM reaction_role WHERE guild_id = ?",
            (ctx.guild.id,),
        )
        if not records:
            await ctx.warn("There are no reaction roles configured.")
            return

        entries = [
            f"{record['emoji']} [message](https://discord.com/channels/"
            f"{ctx.guild.id}/{record['channel_id']}/{record['message_id']}) "
            f"- <@&{record['role_id']}>"
            for record in records
        ]
        await ctx.paginate(
            [
                f"## Reaction Roles\n" + "\n".join(entries[index : index + 10])
                for index in range(0, len(entries), 10)
            ]
        )

    @reactionrole.command(name="clear")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def reactionrole_clear(self, ctx: ElinaContext) -> None:
        """Remove every reaction role in the server."""

        records = await self.bot.database.fetchall(
            "SELECT message_id FROM reaction_role WHERE guild_id = ?",
            (ctx.guild.id,),
        )
        if not records:
            await ctx.warn("There are no reaction roles configured.")
            return

        if not await ctx.yes_no(
            "Remove every reaction role in this server? The reactions themselves stay."
        ):
            return

        await self.bot.database.execute(
            "DELETE FROM reaction_role WHERE guild_id = ?", (ctx.guild.id,)
        )
        await ctx.approve(f"Cleared {len(records)} reaction role bindings.")

    async def _toggle_reaction_role(
        self,
        guild: rum.Guild,
        member: rum.Member,
        message_id: int,
        emoji: str,
        *,
        add: bool,
    ) -> None:
        record = await self.bot.database.fetchone(
            "SELECT role_id FROM reaction_role WHERE guild_id = ? AND message_id = ? AND emoji = ?",
            (guild.id, message_id, emoji),
        )
        if record is None:
            return

        role = guild.get_role(record["role_id"])
        if role is None or role >= guild.me.top_role:
            return

        with suppress(rum.HTTPException, rum.Forbidden):
            if add:
                await member.add_roles(role, reason="Reaction role")
            else:
                await member.remove_roles(role, reason="Reaction role")

    @commands.Cog.listener("on_raw_reaction_add")
    async def reaction_role_add(self, payload: rum.RawReactionActionEvent) -> None:
        if payload.guild_id is None or payload.user_id == self.bot.user.id:
            return

        guild = self.bot.get_guild(payload.guild_id)
        member = payload.member or (
            guild.get_member(payload.user_id) if guild else None
        )
        if guild is None or member is None or member.bot:
            return

        await self._toggle_reaction_role(
            guild, member, payload.message_id, str(payload.emoji), add=True
        )

    @commands.Cog.listener("on_raw_reaction_remove")
    async def reaction_role_remove(
        self, payload: rum.RawReactionActionEvent
    ) -> None:
        if payload.guild_id is None or payload.user_id == self.bot.user.id:
            return

        guild = self.bot.get_guild(payload.guild_id)
        member = guild.get_member(payload.user_id) if guild else None
        if guild is None or member is None or member.bot:
            return

        await self._toggle_reaction_role(
            guild, member, payload.message_id, str(payload.emoji), add=False
        )

    # ------------------------------------------------------------------ listeners

    @commands.Cog.listener("on_member_join")
    async def member_join(self, member: rum.Member) -> None:
        if member.bot:
            return

        roles = await self.bot.database.fetchall(
            "SELECT role_id, target FROM autorole WHERE guild_id = ?",
            (member.guild.id,),
        )
        assignable = []
        for record in roles:
            if record["target"] not in ("all", "humans"):
                continue
            role = member.guild.get_role(record["role_id"])
            if role is not None and role < member.guild.me.top_role:
                assignable.append(role)

        if assignable:
            with suppress(rum.HTTPException, rum.Forbidden):
                await member.add_roles(*assignable, reason="Autorole")

        await self._dispatch(member.guild, "welcome", member)
        await self._dispatch(member.guild, "joindm", member)

    @commands.Cog.listener("on_member_join")
    async def member_bot_join(self, member: rum.Member) -> None:
        if not member.bot:
            return

        roles = await self.bot.database.fetchall(
            "SELECT role_id FROM autorole WHERE guild_id = ? AND target IN ('all', 'bots')",
            (member.guild.id,),
        )
        assignable = [
            role
            for record in roles
            if (role := member.guild.get_role(record["role_id"])) is not None
            and role < member.guild.me.top_role
        ]
        if assignable:
            with suppress(rum.HTTPException, rum.Forbidden):
                await member.add_roles(*assignable, reason="Autorole")

    @commands.Cog.listener("on_member_remove")
    async def member_leave(self, member: rum.Member) -> None:
        await self._dispatch(member.guild, "leave", member)

    @commands.Cog.listener("on_member_update")
    async def member_boost(
        self, before: rum.Member, after: rum.Member
    ) -> None:
        if before.premium_since is not None or after.premium_since is None:
            return

        await self._dispatch(after.guild, "boost", after)


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Configure(bot))

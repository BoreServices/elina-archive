from __future__ import annotations

import time
from contextlib import suppress
from datetime import timedelta

import rum
from rum.abc import GuildChannel
from rum.ext import commands, tasks

from src.core.context import ElinaContext
from src.core.converters import Duration
from src.core.formatting import format_timespan
from src.core.ui.embed import card

COUNTER_TYPES = (
    "members",
    "humans",
    "bots",
    "online",
    "voice",
    "boosters",
    "boosts",
    "roles",
    "channels",
    "role",
)
CHANNEL_TYPES = ("voice", "stage", "text", "category")
DEFAULT_INTERVAL = 300
MINIMUM_INTERVAL = 60
MAXIMUM_INTERVAL = 7 * 86400
MAXIMUM_NAME = 100
TICK = 30
ENTRIES_PER_PAGE = 10

COUNTER_DESCRIPTIONS = {
    "members": "all members from the server (including bots)",
    "humans": "all members from the server (excluding bots)",
    "bots": "all bots from the server",
    "online": "members that are currently online",
    "voice": "members connected to a voice channel",
    "boosters": "all server boosters",
    "boosts": "all boosts from the server",
    "roles": "every role in the server",
    "channels": "every channel in the server",
    "role": "members that have a certain role",
}
CHANNEL_DESCRIPTIONS = {
    "voice": "creates a voice channel",
    "stage": "creates a stage channel",
    "text": "creates a text channel",
    "category": "creates a category channel",
}


def in_guild(function):
    return commands.guild_only()(function)


def timestamp() -> int:
    return int(time.time())


class ChannelType(commands.Converter):
    """A channel type a counter channel can be created as."""

    async def convert(self, ctx: commands.Context, argument: str) -> str:
        value = argument.lower()
        if value not in CHANNEL_TYPES:
            valid = ", ".join(f"`{entry}`" for entry in CHANNEL_TYPES)
            raise commands.BadArgument(
                f"**{argument}** is not a **valid** channel type\n"
                f"> Valid channel types: {valid}"
            )
        return value


class CounterType(commands.Converter):
    """A counter module that can be added or removed."""

    async def convert(self, ctx: commands.Context, argument: str) -> str:
        value = argument.lower()
        if value not in COUNTER_TYPES:
            valid = ", ".join(f"`{entry}`" for entry in COUNTER_TYPES)
            raise commands.BadArgument(
                f"**{argument}** is not an **available** counter\n"
                f"> Available counters: {valid}"
            )
        return value


class CounterMessage(commands.Converter):
    """The channel name template used by a counter."""

    async def convert(self, ctx: commands.Context, argument: str) -> str:
        if "{target}" not in argument:
            raise commands.BadArgument(
                "Variable `{target}` is **missing** from the channel name\n"
                "> Add `{target}` to the channel name"
            )
        return argument


class Counters(commands.Cog):
    """Keep channel names in sync with live server stats."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._last_update: dict[int, float] = {}
        if bot.is_ready():
            self.updater.start()

    # ------------------------------------------------------------------ helpers

    async def _records(self, guild_id: int) -> list[dict]:
        return await self.bot.database.fetchall(
            "SELECT module, role_id, channel_id, channel_type, template"
            " FROM counter WHERE guild_id = ? ORDER BY module",
            (guild_id,),
        )

    @staticmethod
    def _value(guild: rum.Guild, module: str, role_id: int = 0) -> int | None:
        if module == "members":
            return guild.member_count
        if module == "humans":
            return sum(1 for member in guild.members if not member.bot)
        if module == "bots":
            return sum(1 for member in guild.members if member.bot)
        if module == "online":
            return sum(
                1
                for member in guild.members
                if member.status is not rum.Status.offline
            )
        if module == "voice":
            return sum(len(channel.members) for channel in guild.voice_channels)
        if module == "boosters":
            return len(guild.premium_subscribers)
        if module == "boosts":
            return guild.premium_subscription_count or 0
        if module == "roles":
            return len(guild.roles)
        if module == "channels":
            return len(guild.channels)
        if module == "role":
            role = guild.get_role(role_id)
            return len(role.members) if role is not None else None
        return None

    async def _listing(
        self, ctx: ElinaContext, title: str, entries: list[str]
    ) -> None:
        if not entries:
            await ctx.warn(f"No **{title.lower()}** found.")
            return

        pages = [
            f"## {title}\n" + "\n".join(entries[index : index + ENTRIES_PER_PAGE])
            for index in range(0, len(entries), ENTRIES_PER_PAGE)
        ]
        if len(pages) == 1:
            await ctx.show(card(pages[0]))
        else:
            await ctx.paginate(pages)

    async def _create_channel(
        self, ctx: ElinaContext, channel_type: str, name: str
    ) -> GuildChannel:
        reason = f"Counter created by {ctx.author}"
        overwrites = {
            ctx.guild.default_role: rum.PermissionOverwrite(connect=False)
        }

        if channel_type == "stage":
            return await ctx.guild.create_stage_channel(
                name=name, overwrites=overwrites, reason=reason
            )
        if channel_type == "voice":
            return await ctx.guild.create_voice_channel(
                name=name, overwrites=overwrites, reason=reason
            )
        if channel_type == "category":
            return await ctx.guild.create_category(name=name, reason=reason)
        return await ctx.guild.create_text_channel(
            name=name,
            overwrites={
                ctx.guild.default_role: rum.PermissionOverwrite(
                    send_messages=False
                )
            },
            reason=reason,
        )

    async def _add(
        self,
        ctx: ElinaContext,
        module: str,
        channel_type: str,
        message: str,
        role: rum.Role = None,
    ) -> None:
        role_id = role.id if role is not None else 0
        record = await self.bot.database.fetchone(
            "SELECT channel_id FROM counter"
            " WHERE guild_id = ? AND module = ? AND role_id = ?",
            (ctx.guild.id, module, role_id),
        )
        if record is not None:
            suffix = f" for {role.mention}" if role is not None else ""
            await ctx.warn(
                f"<#{record['channel_id']}> is already a **{module}** counter{suffix}"
            )
            return

        value = self._value(ctx.guild, module, role_id)
        name = message.replace("{target}", str(value if value is not None else 0))
        channel = await self._create_channel(
            ctx, channel_type, name[:MAXIMUM_NAME]
        )
        await self.bot.database.execute(
            """
            INSERT INTO counter
            (guild_id, module, role_id, channel_id, channel_type, template, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ctx.guild.id,
                module,
                role_id,
                channel.id,
                channel_type,
                message,
                timestamp(),
            ),
        )
        suffix = f" for {role.mention}" if role is not None else ""
        await ctx.approve(
            f"Created **{module}** counter{suffix} -> {channel.mention}"
        )

    # ------------------------------------------------------------------- config

    @commands.group(name="counter", invoke_without_command=True)
    @in_guild
    async def counter(self, ctx: ElinaContext) -> None:
        """Create counters for everybody to see"""
        await ctx.send_group_help(ctx.command)

    @counter.command(name="types")
    @in_guild
    async def counter_types(self, ctx: ElinaContext) -> None:
        """Returns the counter types and channel types"""
        await ctx.paginate(
            [
                "## Counter Types\n"
                + "\n".join(
                    f"**{module}** - {description}"
                    for module, description in COUNTER_DESCRIPTIONS.items()
                ),
                "## Channel Types\n"
                + "\n".join(
                    f"**{channel_type}** - {description}"
                    for channel_type, description in CHANNEL_DESCRIPTIONS.items()
                ),
            ]
        )

    @counter.group(name="add", invoke_without_command=True)
    @in_guild
    async def counter_add(self, ctx: ElinaContext) -> None:
        """Create channel counter"""
        await ctx.send_group_help(ctx.command)

    @counter_add.command(
        name="members",
        usage="counter add members voice Members: {target}",
    )
    @commands.has_guild_permissions(manage_guild=True)
    @commands.bot_has_guild_permissions(manage_channels=True)
    @in_guild
    async def counter_add_members(
        self,
        ctx: ElinaContext,
        channeltype: ChannelType,
        *,
        message: CounterMessage = "{target}",
    ) -> None:
        """Add a counter for the member count"""
        await self._add(ctx, "members", channeltype, message)

    @counter_add.command(
        name="humans",
        usage="counter add humans voice Humans: {target}",
    )
    @commands.has_guild_permissions(manage_guild=True)
    @commands.bot_has_guild_permissions(manage_channels=True)
    @in_guild
    async def counter_add_humans(
        self,
        ctx: ElinaContext,
        channeltype: ChannelType,
        *,
        message: CounterMessage = "{target}",
    ) -> None:
        """Add a counter for non bots members"""
        await self._add(ctx, "humans", channeltype, message)

    @counter_add.command(name="bots", usage="counter add bots voice Bots: {target}")
    @commands.has_guild_permissions(manage_guild=True)
    @commands.bot_has_guild_permissions(manage_channels=True)
    @in_guild
    async def counter_add_bots(
        self,
        ctx: ElinaContext,
        channeltype: ChannelType,
        *,
        message: CounterMessage = "{target}",
    ) -> None:
        """Add a counter for bots"""
        await self._add(ctx, "bots", channeltype, message)

    @counter_add.command(
        name="online",
        usage="counter add online voice Online: {target}",
    )
    @commands.has_guild_permissions(manage_guild=True)
    @commands.bot_has_guild_permissions(manage_channels=True)
    @in_guild
    async def counter_add_online(
        self,
        ctx: ElinaContext,
        channeltype: ChannelType,
        *,
        message: CounterMessage = "{target}",
    ) -> None:
        """Add a counter for online members"""
        await self._add(ctx, "online", channeltype, message)

    @counter_add.command(
        name="voice",
        usage="counter add voice voice Voice: {target}",
    )
    @commands.has_guild_permissions(manage_guild=True)
    @commands.bot_has_guild_permissions(manage_channels=True)
    @in_guild
    async def counter_add_voice(
        self,
        ctx: ElinaContext,
        channeltype: ChannelType,
        *,
        message: CounterMessage = "{target}",
    ) -> None:
        """Add a counter for members that are connected to a voice channel"""
        await self._add(ctx, "voice", channeltype, message)

    @counter_add.command(
        name="boosters",
        usage="counter add boosters voice Boosters: {target}",
    )
    @commands.has_guild_permissions(manage_guild=True)
    @commands.bot_has_guild_permissions(manage_channels=True)
    @in_guild
    async def counter_add_boosters(
        self,
        ctx: ElinaContext,
        channeltype: ChannelType,
        *,
        message: CounterMessage = "{target}",
    ) -> None:
        """Add a counter for boosters"""
        await self._add(ctx, "boosters", channeltype, message)

    @counter_add.command(
        name="boosts",
        usage="counter add boosts voice Boosts: {target}",
    )
    @commands.has_guild_permissions(manage_guild=True)
    @commands.bot_has_guild_permissions(manage_channels=True)
    @in_guild
    async def counter_add_boosts(
        self,
        ctx: ElinaContext,
        channeltype: ChannelType,
        *,
        message: CounterMessage = "{target}",
    ) -> None:
        """Add a counter for boosts"""
        await self._add(ctx, "boosts", channeltype, message)

    @counter_add.command(
        name="roles",
        usage="counter add roles voice Roles: {target}",
    )
    @commands.has_guild_permissions(manage_guild=True)
    @commands.bot_has_guild_permissions(manage_channels=True)
    @in_guild
    async def counter_add_roles(
        self,
        ctx: ElinaContext,
        channeltype: ChannelType,
        *,
        message: CounterMessage = "{target}",
    ) -> None:
        """Add a counter for the amount of roles"""
        await self._add(ctx, "roles", channeltype, message)

    @counter_add.command(
        name="channels",
        usage="counter add channels voice Channels: {target}",
    )
    @commands.has_guild_permissions(manage_guild=True)
    @commands.bot_has_guild_permissions(manage_channels=True)
    @in_guild
    async def counter_add_channels(
        self,
        ctx: ElinaContext,
        channeltype: ChannelType,
        *,
        message: CounterMessage = "{target}",
    ) -> None:
        """Add a counter for the amount of channels"""
        await self._add(ctx, "channels", channeltype, message)

    @counter_add.command(
        name="role",
        usage="counter add role voice @verified Members: {target}",
    )
    @commands.has_guild_permissions(manage_guild=True)
    @commands.bot_has_guild_permissions(manage_channels=True)
    @in_guild
    async def counter_add_role(
        self,
        ctx: ElinaContext,
        channeltype: ChannelType,
        role: rum.Role,
        *,
        message: CounterMessage = "{target}",
    ) -> None:
        """Add a counter for a specific role"""
        await self._add(ctx, "role", channeltype, message, role)

    @counter.command(
        name="remove",
        aliases=["delete", "rm"],
        usage="counter remove members",
    )
    @commands.has_guild_permissions(manage_guild=True)
    @commands.bot_has_guild_permissions(manage_channels=True)
    @in_guild
    async def counter_remove(
        self,
        ctx: ElinaContext,
        countertype: CounterType,
        role: rum.Role = None,
    ) -> None:
        """Remove a counter from the server"""
        if countertype == "role":
            if role is None:
                await ctx.warn(
                    "You need to provide a role to remove a **role** counter"
                )
                return
            role_id = role.id
        else:
            role = None
            role_id = 0

        record = await self.bot.database.fetchone(
            "SELECT channel_id FROM counter"
            " WHERE guild_id = ? AND module = ? AND role_id = ?",
            (ctx.guild.id, countertype, role_id),
        )
        if record is None:
            suffix = f" for {role.mention}" if role is not None else ""
            await ctx.warn(
                f"There is no **{countertype}** counter{suffix} in this server"
            )
            return

        channel = ctx.guild.get_channel(record["channel_id"])
        if channel is not None:
            with suppress(rum.HTTPException, rum.Forbidden, rum.NotFound):
                await channel.delete(reason=f"Counter removed by {ctx.author}")

        await self.bot.database.execute(
            "DELETE FROM counter WHERE guild_id = ? AND module = ? AND role_id = ?",
            (ctx.guild.id, countertype, role_id),
        )
        suffix = f" for {role.mention}" if role is not None else ""
        await ctx.approve(f"Removed **{countertype}** counter{suffix}")

    @counter.command(name="list", aliases=["ls"])
    @in_guild
    async def counter_list(self, ctx: ElinaContext) -> None:
        """Returns a list of the active server counters"""
        records = await self._records(ctx.guild.id)
        if not records:
            await ctx.warn("There are no counters")
            return

        entries = []
        for record in records:
            channel = ctx.guild.get_channel(record["channel_id"])
            label = channel.mention if channel else f"`{record['channel_id']}`"
            suffix = (
                f" for <@&{record['role_id']}>"
                if record["module"] == "role"
                else ""
            )
            entries.append(
                f"**{record['module']}**{suffix} -> {label}"
                f" (`{record['channel_type']}`)"
            )
        await self._listing(ctx, "Counters", entries)

    @counter.group(name="config", aliases=["settings"], invoke_without_command=True)
    @commands.has_guild_permissions(manage_guild=True)
    @in_guild
    async def counter_config(self, ctx: ElinaContext) -> None:
        """View or change the counter configuration"""
        interval = await self.bot.settings.get_int(
            ctx.guild.id, "counter_interval", DEFAULT_INTERVAL
        )
        records = await self._records(ctx.guild.id)
        await ctx.show(
            card(
                f"## Counter Configuration\n"
                f"**Update Interval**: `{format_timespan(timedelta(seconds=interval))}`\n"
                f"**Active Counters**: `{len(records)}`\n"
                "{separator.small}\n"
                f"-# Use `{ctx.clean_prefix}counter config interval <duration>`"
                " to change the update interval"
            )
        )

    @counter_config.command(name="interval")
    @commands.has_guild_permissions(manage_guild=True)
    @in_guild
    async def counter_config_interval(
        self,
        ctx: ElinaContext,
        interval: Duration(
            minimum=timedelta(seconds=MINIMUM_INTERVAL),
            maximum=timedelta(seconds=MAXIMUM_INTERVAL),
        ),
    ) -> None:
        """Change how often counters are updated"""
        await self.bot.settings.set(
            ctx.guild.id, "counter_interval", int(interval.total_seconds())
        )
        await ctx.approve(
            f"Counters will now update every **{format_timespan(interval)}**"
        )

    @counter_config.command(name="reset")
    @commands.has_guild_permissions(manage_guild=True)
    @in_guild
    async def counter_config_reset(self, ctx: ElinaContext) -> None:
        """Reset the counter update interval"""
        await self.bot.settings.remove(ctx.guild.id, "counter_interval")
        self._last_update.pop(ctx.guild.id, None)
        await ctx.approve(
            "Counter update interval reset to "
            f"**{format_timespan(timedelta(seconds=DEFAULT_INTERVAL))}**"
        )

    @counter_config.command(name="update", aliases=["refresh"])
    @commands.has_guild_permissions(manage_guild=True)
    @commands.bot_has_guild_permissions(manage_channels=True)
    @in_guild
    async def counter_config_update(self, ctx: ElinaContext) -> None:
        """Force every counter in this server to update now"""
        self._last_update.pop(ctx.guild.id, None)
        await self._update_guild(ctx.guild)
        await ctx.approve("Updated every counter")

    # -------------------------------------------------------------------- task

    @tasks.loop(seconds=TICK)
    async def updater(self) -> None:
        for guild in list(self.bot.guilds):
            try:
                await self._update_guild(guild)
            except Exception:
                continue

    @updater.before_loop
    async def before_updater(self) -> None:
        await self.bot.wait_until_ready()

    @commands.Cog.listener("on_ready")
    async def on_ready(self) -> None:
        if not self.updater.is_running():
            self.updater.start()

    def cog_unload(self) -> None:
        self.updater.cancel()

    async def _update_guild(self, guild: rum.Guild) -> None:
        records = await self._records(guild.id)
        if not records:
            self._last_update.pop(guild.id, None)
            return

        interval = await self.bot.settings.get_int(
            guild.id, "counter_interval", DEFAULT_INTERVAL
        )
        interval = max(interval, MINIMUM_INTERVAL)

        now = time.monotonic()
        if now - self._last_update.get(guild.id, 0.0) < interval:
            return
        self._last_update[guild.id] = now

        for record in records:
            channel = guild.get_channel(record["channel_id"])
            if channel is None:
                continue

            value = self._value(guild, record["module"], record["role_id"])
            if value is None:
                continue

            name = record["template"].replace("{target}", str(value))
            name = name[:MAXIMUM_NAME]
            if channel.name == name:
                continue

            try:
                await channel.edit(name=name, reason="Counter update")
            except rum.NotFound:
                await self.bot.database.execute(
                    "DELETE FROM counter"
                    " WHERE guild_id = ? AND module = ? AND role_id = ?",
                    (guild.id, record["module"], record["role_id"]),
                )
            except (rum.Forbidden, rum.HTTPException):
                continue

    # ----------------------------------------------------------------- listener

    @commands.Cog.listener("on_guild_channel_delete")
    async def channel_deleted(self, channel: GuildChannel) -> None:
        await self.bot.database.execute(
            "DELETE FROM counter WHERE guild_id = ? AND channel_id = ?",
            (channel.guild.id, channel.id),
        )


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Counters(bot))

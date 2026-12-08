from __future__ import annotations

import time
from contextlib import suppress

import rum
from rum.ext import commands, tasks

from src.core.context import ElinaContext
from src.core.converters import GoodRole
from src.core.formatting import plural
from src.core.ui.embed import card

TEXT_SCOPE = "text"
VOICE_SCOPE = "voice"

MESSAGE_COOLDOWN = 60
XP_STEP = 100
MAX_TEXT_RATE = 10
MAX_VOICE_RATE = 100
LEADERBOARD_SIZE = 10
CROWNBOARD_SIZE = 5
ENTRIES_PER_PAGE = 10

TEXT_ENABLED = "leveling_enabled"
TEXT_RATE = "leveling_rate"
TEXT_MESSAGE = "leveling_message"
TEXT_STACK = "leveling_stack_roles"

VOICE_ENABLED = "voice_leveling_enabled"
VOICE_RATE = "voice_leveling_rate"
VOICE_MESSAGE = "voice_leveling_message"
VOICE_STACK = "voice_leveling_stack_roles"
VOICE_CHANNEL = "voice_leveling_channel"
VOICE_CROWN_CHANNEL = "voice_leveling_crown_channel"
VOICE_CROWN_MESSAGE = "voice_leveling_crown_message"


def in_guild(function):
    return commands.guild_only()(function)


def timestamp() -> int:
    return int(time.time())


def truthy(value: str | None) -> bool:
    return value is not None and value.lower() in ("1", "true", "yes", "on")


def xp_for(level: int) -> int:
    return (level + 1) * XP_STEP


def add_xp(level: int, xp: int, amount: int) -> tuple[int, int, int]:
    """Add XP and roll over as many levels as needed.

    Returns the new level, the remaining XP and how many levels were gained.
    """

    xp += amount
    gained = 0
    while xp >= xp_for(level):
        xp -= xp_for(level)
        level += 1
        gained += 1
    return level, xp, gained


def progress_bar(xp: int, needed: int, segments: int = 10) -> str:
    ratio = min(max(xp / needed, 0.0), 1.0) if needed else 0.0
    filled = int(ratio * segments)
    return "▰" * filled + "▱" * (segments - filled)


# ------------------------------------------------------------------ settings


async def enabled(bot: commands.Bot, guild_id: int, scope: str) -> bool:
    if scope == TEXT_SCOPE:
        return truthy(await bot.settings.get(guild_id, TEXT_ENABLED, "1"))
    return truthy(await bot.settings.get(guild_id, VOICE_ENABLED, "0"))


async def rate_for(bot: commands.Bot, guild_id: int, scope: str) -> int:
    if scope == TEXT_SCOPE:
        rate = await bot.settings.get_int(guild_id, TEXT_RATE, 1)
        return max(1, min(rate, MAX_TEXT_RATE))

    rate = await bot.settings.get_int(guild_id, VOICE_RATE, 1)
    return max(1, min(rate, MAX_VOICE_RATE))


async def stacking(bot: commands.Bot, guild_id: int, scope: str) -> bool:
    key = TEXT_STACK if scope == TEXT_SCOPE else VOICE_STACK
    return truthy(await bot.settings.get(guild_id, key, "0"))


# -------------------------------------------------------------------- database


async def member_record(
    bot: commands.Bot, guild_id: int, member_id: int, scope: str
) -> dict | None:
    return await bot.database.fetchone(
        """
        SELECT level, xp, voice_time, sessions, last_xp_at
        FROM level_member
        WHERE guild_id = ? AND member_id = ? AND scope = ?
        """,
        (guild_id, member_id, scope),
    )


async def ignored_ids(
    bot: commands.Bot, guild_id: int, scope: str
) -> tuple[set[int], set[int]]:
    records = await bot.database.fetchall(
        "SELECT entity_type, entity_id FROM level_ignore WHERE guild_id = ? AND scope = ?",
        (guild_id, scope),
    )
    roles = {record["entity_id"] for record in records if record["entity_type"] == "role"}
    channels = {
        record["entity_id"]
        for record in records
        if record["entity_type"] == "channel"
    }
    return roles, channels


async def reward_records(bot: commands.Bot, guild_id: int, scope: str) -> list[dict]:
    return await bot.database.fetchall(
        "SELECT level, role_id FROM level_role WHERE guild_id = ? AND scope = ? ORDER BY level",
        (guild_id, scope),
    )


async def apply_reward_roles(
    bot: commands.Bot, member: rum.Member, level: int, scope: str
) -> None:
    """Give the reward role for a level, replacing older ones unless stacking."""

    guild = member.guild
    me = guild.me
    if me is None:
        return

    records = await reward_records(bot, guild.id, scope)
    if not records:
        return

    earned: list[tuple[dict, rum.Role]] = []
    for record in records:
        if record["level"] > level:
            continue
        role = guild.get_role(record["role_id"])
        if role is None or role.managed or role >= me.top_role:
            continue
        earned.append((record, role))

    stack = await stacking(bot, guild.id, scope)
    if stack:
        targets = [role for _, role in earned]
    elif earned:
        targets = [max(earned, key=lambda pair: pair[0]["level"])[1]]
    else:
        targets = []

    if not stack:
        keep = set(targets)
        for record in records:
            role = guild.get_role(record["role_id"])
            if role is not None and role in member.roles and role not in keep:
                with suppress(rum.HTTPException, rum.Forbidden):
                    await member.remove_roles(role, reason="Level rewards")

    if targets:
        with suppress(rum.HTTPException, rum.Forbidden):
            await member.add_roles(*targets, reason="Level rewards")


# ------------------------------------------------------------------ rendering


def level_values(member: rum.Member, level: int, xp: int) -> dict[str, object]:
    guild = member.guild
    owner = guild.owner
    return {
        "user": member,
        "user.mention": member.mention,
        "user.id": member.id,
        "user.name": member.name,
        "user.display_name": member.display_name,
        "user.avatar": member.display_avatar.url,
        "user.display_avatar": member.display_avatar.url,
        "user.joined_at": member.joined_at,
        "user.created_at": member.created_at,
        "user.bot": member.bot,
        "user.top_role": member.top_role.name,
        "user.roles": ", ".join(
            role.name for role in member.roles if role.name != "@everyone"
        ),
        "guild.name": guild.name,
        "guild.id": guild.id,
        "guild.member_count": guild.member_count,
        "guild.owner": owner,
        "guild.owner.id": owner.id if owner else 0,
        "guild.owner.mention": owner.mention if owner else "",
        "guild.created_at": guild.created_at,
        "guild.boost_level": guild.premium_tier,
        "guild.boost_count": guild.premium_subscription_count,
        "guild.channels_count": len(guild.channels),
        "guild.roles_count": len(guild.roles),
        "guild.text_channels_count": len(guild.text_channels),
        "guild.voice_channels_count": len(guild.voice_channels),
        "guild.categories_count": len(guild.categories),
        "guild.icon": guild.icon.url if guild.icon else "",
        "guild.banner": guild.banner.url if guild.banner else "",
        "level": level,
        "xp": xp,
    }


def render_template(template: str, member: rum.Member, level: int, xp: int) -> str:
    for key, value in level_values(member, level, xp).items():
        template = template.replace("{" + key + "}", str(value))
    return template[:4000]


async def announce(
    bot: commands.Bot,
    member: rum.Member,
    level: int,
    xp: int,
    scope: str,
    channel: rum.abc.Messageable | None = None,
) -> None:
    guild = member.guild
    key = TEXT_MESSAGE if scope == TEXT_SCOPE else VOICE_MESSAGE
    template = await bot.settings.get(guild.id, key)

    if template:
        text = render_template(template, member, level, xp)
    else:
        text = f"🎉 {member.mention} leveled up to **level {level}**!"

    if channel is None:
        channel_id = await bot.settings.get_int(guild.id, VOICE_CHANNEL, 0)
        channel = guild.get_channel(channel_id) if channel_id else None

    if channel is None:
        return

    with suppress(rum.HTTPException, rum.Forbidden):
        await channel.send(view=card(text))


def role_lines(guild: rum.Guild, records: list[dict]) -> list[str]:
    lines = []
    for record in records:
        role = guild.get_role(record["role_id"])
        lines.append(
            f"**Level {record['level']}**: "
            f"{role.mention if role is not None else 'Role not found'}"
        )
    return lines


def mention_list(guild: rum.Guild, kind: str, entries: set[int]) -> str:
    resolved = []
    for entity_id in sorted(entries):
        entity = (
            guild.get_role(entity_id)
            if kind == "role"
            else guild.get_channel(entity_id)
        )
        if entity is not None:
            resolved.append(entity.mention)
    return "\n".join(resolved) if resolved else "None"


# ---------------------------------------------------------------- converters


class RoleOrTextChannel(commands.Converter):
    """Resolve a role or a text channel."""

    async def convert(self, ctx: commands.Context, argument: str):
        try:
            return await commands.RoleConverter().convert(ctx, argument)
        except commands.BadArgument:
            pass

        try:
            return await commands.TextChannelConverter().convert(ctx, argument)
        except commands.BadArgument as error:
            raise commands.BadArgument(
                "That isn't a valid role or text channel."
            ) from error


class RoleOrVoiceChannel(commands.Converter):
    """Resolve a role or a voice channel."""

    async def convert(self, ctx: commands.Context, argument: str):
        try:
            return await commands.RoleConverter().convert(ctx, argument)
        except commands.BadArgument:
            pass

        try:
            return await commands.VoiceChannelConverter().convert(ctx, argument)
        except commands.BadArgument as error:
            raise commands.BadArgument(
                "That isn't a valid role or voice channel."
            ) from error


# -------------------------------------------------------------- text leveling


class Leveling(commands.Cog):
    """Level up by chatting and unlock reward roles."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    # ------------------------------------------------------------------ listener

    @commands.Cog.listener("on_message")
    async def message_xp(self, message: rum.Message) -> None:
        if message.guild is None or message.author.bot:
            return
        if not await enabled(self.bot, message.guild.id, TEXT_SCOPE):
            return

        member = message.guild.get_member(message.author.id) or message.author
        if not isinstance(member, rum.Member):
            return

        ignored_roles, ignored_channels = await ignored_ids(
            self.bot, message.guild.id, TEXT_SCOPE
        )
        if message.channel.id in ignored_channels:
            return
        if any(role.id in ignored_roles for role in member.roles):
            return

        now = timestamp()
        record = await member_record(
            self.bot, message.guild.id, member.id, TEXT_SCOPE
        )
        if record is not None and now - record["last_xp_at"] < MESSAGE_COOLDOWN:
            return

        level = record["level"] if record else 0
        xp = record["xp"] if record else 0
        rate = await rate_for(self.bot, message.guild.id, TEXT_SCOPE)
        new_level, new_xp, gained = add_xp(level, xp, rate)

        await self.bot.database.execute(
            """
            INSERT INTO level_member (guild_id, member_id, scope, level, xp, last_xp_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (guild_id, member_id, scope) DO UPDATE SET
                level = excluded.level,
                xp = excluded.xp,
                last_xp_at = excluded.last_xp_at
            """,
            (message.guild.id, member.id, TEXT_SCOPE, new_level, new_xp, now),
        )

        if gained:
            await announce(
                self.bot, member, new_level, new_xp, TEXT_SCOPE, message.channel
            )
            await apply_reward_roles(self.bot, member, new_level, TEXT_SCOPE)

    # ------------------------------------------------------------------- rank

    @commands.group(
        name="levels",
        aliases=["level", "rank", "lvl"],
        invoke_without_command=True,
        usage="[member]",
    )
    @in_guild
    async def levels(self, ctx: ElinaContext, member: rum.Member = None) -> None:
        """Show a member's level and progress."""

        if not await enabled(self.bot, ctx.guild.id, TEXT_SCOPE):
            await ctx.warn("**Leveling** is not **enabled** in this server.")
            return

        member = member or ctx.author
        record = await member_record(self.bot, ctx.guild.id, member.id, TEXT_SCOPE)
        if record is None:
            await ctx.warn(f"{member.mention} has no level data.")
            return

        needed = xp_for(record["level"])
        await ctx.show(
            card(
                f"## {member.display_name}'s Rank\n"
                f"**Level**: `{record['level']}`\n"
                f"**XP**: `{record['xp']}/{needed}`\n"
                f"**Progress**: {progress_bar(record['xp'], needed)}"
            )
        )

    # ------------------------------------------------------------------- config

    @levels.command(name="enable")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def levels_enable(self, ctx: ElinaContext) -> None:
        """Enable leveling in the server."""

        current = await self.bot.settings.get(ctx.guild.id, TEXT_ENABLED)
        if current is not None and truthy(current):
            await ctx.warn("**Leveling** is already **enabled** in this server.")
            return

        await self.bot.settings.set(ctx.guild.id, TEXT_ENABLED, 1)
        await ctx.approve("**Successfully** enabled **Leveling** in this server.")

    @levels.command(name="disable")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def levels_disable(self, ctx: ElinaContext) -> None:
        """Disable leveling in the server."""

        current = await self.bot.settings.get(ctx.guild.id, TEXT_ENABLED)
        if current is not None and not truthy(current):
            await ctx.warn("**Leveling** is already **disabled** in this server.")
            return

        await self.bot.settings.set(ctx.guild.id, TEXT_ENABLED, 0)
        await ctx.approve("**Successfully** disabled **Leveling** in this server.")

    @levels.command(name="setrate")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def levels_setrate(self, ctx: ElinaContext, rate: int) -> None:
        """Set how much XP members earn per message."""

        if not 1 <= rate <= MAX_TEXT_RATE:
            await ctx.warn(
                f"The rate must be between **1** and **{MAX_TEXT_RATE}**."
            )
            return

        await self.bot.settings.set(ctx.guild.id, TEXT_RATE, rate)
        await ctx.approve(f"**Successfully** set the leveling rate to **{rate}**.")

    @levels.command(name="addrole", usage="[level] [role]")
    @commands.has_permissions(manage_roles=True)
    @in_guild
    async def levels_addrole(
        self, ctx: ElinaContext, level: int, role: GoodRole
    ) -> None:
        """Add a reward role for a specific level."""

        if level < 0:
            await ctx.warn("The level can't be negative.")
            return

        await self.bot.database.execute(
            """
            INSERT INTO level_role (guild_id, scope, level, role_id)
            VALUES (?, ?, ?, ?)
            ON CONFLICT (guild_id, scope, level) DO UPDATE SET
                role_id = excluded.role_id
            """,
            (ctx.guild.id, TEXT_SCOPE, level, role.id),
        )
        await ctx.approve(
            f"**Successfully** added {role.mention} as the reward for "
            f"level **{level}**."
        )

    @levels.command(name="removerole", usage="[role]")
    @commands.has_permissions(manage_roles=True)
    @in_guild
    async def levels_removerole(self, ctx: ElinaContext, role: rum.Role) -> None:
        """Remove a reward role from its level."""

        record = await self.bot.database.fetchone(
            """
            SELECT level FROM level_role
            WHERE guild_id = ? AND scope = ? AND role_id = ?
            ORDER BY level LIMIT 1
            """,
            (ctx.guild.id, TEXT_SCOPE, role.id),
        )
        if record is None:
            await ctx.warn(f"{role.mention} isn't assigned to any level.")
            return

        await self.bot.database.execute(
            "DELETE FROM level_role WHERE guild_id = ? AND scope = ? AND level = ?",
            (ctx.guild.id, TEXT_SCOPE, record["level"]),
        )
        await ctx.approve(
            f"**Successfully** removed {role.mention} from the leveling roles."
        )

    @levels.command(name="roles")
    @commands.has_permissions(manage_roles=True)
    @in_guild
    async def levels_roles(self, ctx: ElinaContext) -> None:
        """Display all leveling reward roles in the server."""

        records = await reward_records(self.bot, ctx.guild.id, TEXT_SCOPE)
        if not records:
            await ctx.warn("No leveling roles have been set in this server.")
            return

        lines = role_lines(ctx.guild, records)
        await ctx.paginate(
            [
                f"## Leveling Roles\n"
                + "\n".join(lines[index : index + ENTRIES_PER_PAGE])
                for index in range(0, len(lines), ENTRIES_PER_PAGE)
            ]
        )

    @levels.command(name="reset", usage="[member]")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def levels_reset(self, ctx: ElinaContext, member: rum.Member) -> None:
        """Reset level data for a specific member."""

        record = await member_record(self.bot, ctx.guild.id, member.id, TEXT_SCOPE)
        if record is None:
            await ctx.warn(f"{member.mention} has no level data to reset.")
            return

        await self.bot.database.execute(
            "DELETE FROM level_member WHERE guild_id = ? AND member_id = ? AND scope = ?",
            (ctx.guild.id, member.id, TEXT_SCOPE),
        )
        await ctx.approve(
            f"**Successfully** reset the level data for {member.mention}."
        )

    @levels.command(name="resetguild")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def levels_resetguild(self, ctx: ElinaContext) -> None:
        """Reset level data for the entire server."""

        await self.bot.database.execute(
            "DELETE FROM level_member WHERE guild_id = ? AND scope = ?",
            (ctx.guild.id, TEXT_SCOPE),
        )
        await ctx.approve(
            "**Successfully** reset the level data for the entire server."
        )

    @levels.command(name="resetconfig")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def levels_resetconfig(self, ctx: ElinaContext) -> None:
        """Reset leveling configuration for the server."""

        for key in (TEXT_ENABLED, TEXT_RATE, TEXT_MESSAGE, TEXT_STACK):
            await self.bot.settings.remove(ctx.guild.id, key)
        await self.bot.database.execute(
            "DELETE FROM level_role WHERE guild_id = ? AND scope = ?",
            (ctx.guild.id, TEXT_SCOPE),
        )
        await self.bot.database.execute(
            "DELETE FROM level_ignore WHERE guild_id = ? AND scope = ?",
            (ctx.guild.id, TEXT_SCOPE),
        )
        await ctx.approve(
            "**Successfully** reset the leveling configuration for the server."
        )

    @levels.command(name="config")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def levels_config(self, ctx: ElinaContext) -> None:
        """Display the current leveling configuration for the server."""

        enabled_value = await enabled(self.bot, ctx.guild.id, TEXT_SCOPE)
        rate = await rate_for(self.bot, ctx.guild.id, TEXT_SCOPE)
        stack = await stacking(self.bot, ctx.guild.id, TEXT_SCOPE)
        message = await self.bot.settings.get(ctx.guild.id, TEXT_MESSAGE)
        records = await reward_records(self.bot, ctx.guild.id, TEXT_SCOPE)
        ignored_roles, ignored_channels = await ignored_ids(
            self.bot, ctx.guild.id, TEXT_SCOPE
        )

        await ctx.paginate(
            [
                f"## Leveling Configuration\n"
                f"**Enabled**: `{enabled_value}`\n"
                f"**Rate**: `{rate}` XP per message\n"
                f"**Stack Roles**: `{stack}`",
                f"## Leveling Roles\n"
                + (
                    "\n".join(role_lines(ctx.guild, records))
                    or "No roles are set."
                ),
                f"## Ignored Roles & Channels\n"
                f"**Ignored Roles**\n"
                f"{mention_list(ctx.guild, 'role', ignored_roles)}\n"
                f"**Ignored Channels**\n"
                f"{mention_list(ctx.guild, 'channel', ignored_channels)}",
                f"## Level-Up Message\n"
                + (f"```{message}```" if message else "No level-up message is set."),
            ]
        )

    @levels.command(name="ignore", usage="[role or channel]")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def levels_ignore(self, ctx: ElinaContext, target: RoleOrTextChannel) -> None:
        """Ignore a role or channel from leveling."""

        entity_type = "role" if isinstance(target, rum.Role) else "channel"
        record = await self.bot.database.fetchone(
            """
            SELECT entity_id FROM level_ignore
            WHERE guild_id = ? AND scope = ? AND entity_type = ? AND entity_id = ?
            """,
            (ctx.guild.id, TEXT_SCOPE, entity_type, target.id),
        )
        if record is not None:
            await ctx.warn(f"{target.mention} is already ignored.")
            return

        await self.bot.database.execute(
            """
            INSERT INTO level_ignore (guild_id, scope, entity_type, entity_id)
            VALUES (?, ?, ?, ?)
            """,
            (ctx.guild.id, TEXT_SCOPE, entity_type, target.id),
        )
        await ctx.approve(
            f"**Successfully** ignored {target.mention} from leveling."
        )

    @levels.command(name="unignore", usage="[role or channel]")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def levels_unignore(
        self, ctx: ElinaContext, target: RoleOrTextChannel
    ) -> None:
        """Unignore a role or channel from leveling."""

        entity_type = "role" if isinstance(target, rum.Role) else "channel"
        record = await self.bot.database.fetchone(
            """
            SELECT entity_id FROM level_ignore
            WHERE guild_id = ? AND scope = ? AND entity_type = ? AND entity_id = ?
            """,
            (ctx.guild.id, TEXT_SCOPE, entity_type, target.id),
        )
        if record is None:
            await ctx.warn(f"{target.mention} is not ignored.")
            return

        await self.bot.database.execute(
            """
            DELETE FROM level_ignore
            WHERE guild_id = ? AND scope = ? AND entity_type = ? AND entity_id = ?
            """,
            (ctx.guild.id, TEXT_SCOPE, entity_type, target.id),
        )
        await ctx.approve(
            f"**Successfully** unignored {target.mention} from leveling."
        )

    @levels.command(name="ignored")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def levels_ignored(self, ctx: ElinaContext) -> None:
        """Display ignored roles and channels from leveling."""

        ignored_roles, ignored_channels = await ignored_ids(
            self.bot, ctx.guild.id, TEXT_SCOPE
        )
        await ctx.show(
            card(
                f"## Ignored Roles and Channels\n"
                f"**Ignored Roles**\n"
                f"{mention_list(ctx.guild, 'role', ignored_roles)}\n"
                f"**Ignored Channels**\n"
                f"{mention_list(ctx.guild, 'channel', ignored_channels)}"
            )
        )

    @levels.command(name="clearignored")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def levels_clearignored(self, ctx: ElinaContext) -> None:
        """Clear all ignored roles and channels from leveling."""

        await self.bot.database.execute(
            "DELETE FROM level_ignore WHERE guild_id = ? AND scope = ?",
            (ctx.guild.id, TEXT_SCOPE),
        )
        await ctx.approve(
            "**Successfully** cleared all ignored roles and channels."
        )

    @levels.command(name="stackroles")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def levels_stackroles(self, ctx: ElinaContext) -> None:
        """Toggle role stacking for leveling."""

        current = await stacking(self.bot, ctx.guild.id, TEXT_SCOPE)
        await self.bot.settings.set(ctx.guild.id, TEXT_STACK, 0 if current else 1)
        await ctx.approve(
            f"**Successfully** {'disabled' if current else 'enabled'} "
            "role stacking for leveling."
        )

    @levels.command(name="setlevel", usage="[member] [level]")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def levels_setlevel(
        self, ctx: ElinaContext, member: rum.Member, level: int
    ) -> None:
        """Set the level of a specific member."""

        if level < 0:
            await ctx.warn("The level can't be negative.")
            return

        await self.bot.database.execute(
            """
            INSERT INTO level_member (guild_id, member_id, scope, level, xp)
            VALUES (?, ?, ?, ?, 0)
            ON CONFLICT (guild_id, member_id, scope) DO UPDATE SET
                level = excluded.level
            """,
            (ctx.guild.id, member.id, TEXT_SCOPE, level),
        )
        await ctx.approve(
            f"**Successfully** set {member.mention}'s level to **{level}**."
        )

    @levels.command(name="message")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def levels_message(self, ctx: ElinaContext, *, message: str) -> None:
        """Set the level-up message."""

        await self.bot.settings.set(ctx.guild.id, TEXT_MESSAGE, message)
        await ctx.approve("**Successfully** set the level-up message.")

    @levels.command(name="messagetest")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def levels_messagetest(self, ctx: ElinaContext) -> None:
        """Test the level-up message."""

        template = await self.bot.settings.get(ctx.guild.id, TEXT_MESSAGE)
        if not template:
            await ctx.warn("No level-up message is set for this server.")
            return

        await ctx.show(card(render_template(template, ctx.author, 1, 0)))

    @levels.command(name="messagereset")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def levels_messagereset(self, ctx: ElinaContext) -> None:
        """Reset the level-up message."""

        await self.bot.settings.remove(ctx.guild.id, TEXT_MESSAGE)
        await ctx.approve("**Successfully** reset the level-up message.")

    @levels.command(name="leaderboard", aliases=["lb"])
    @in_guild
    async def levels_leaderboard(self, ctx: ElinaContext) -> None:
        """Display the leaderboard for the server."""

        records = await self.bot.database.fetchall(
            """
            SELECT member_id, level, xp FROM level_member
            WHERE guild_id = ? AND scope = ?
            ORDER BY level DESC, xp DESC LIMIT ?
            """,
            (ctx.guild.id, TEXT_SCOPE, LEADERBOARD_SIZE),
        )
        if not records:
            await ctx.warn("No level data was found for this server.")
            return

        entries = []
        for rank, record in enumerate(records, 1):
            member = ctx.guild.get_member(record["member_id"])
            name = member.mention if member else f"<@{record['member_id']}>"
            entries.append(
                f"**{rank}.** {name} - Level **{record['level']}** | "
                f"`{record['xp']} XP`"
            )
        await ctx.show(card("## Leveling Leaderboard\n" + "\n".join(entries)))

    @levels.command(name="sync")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def levels_sync(self, ctx: ElinaContext) -> None:
        """Synchronize all level roles with users based on their level."""

        records = await self.bot.database.fetchall(
            "SELECT member_id, level FROM level_member WHERE guild_id = ? AND scope = ?",
            (ctx.guild.id, TEXT_SCOPE),
        )

        synced = 0
        async with ctx.typing():
            for record in records:
                member = ctx.guild.get_member(record["member_id"])
                if member is None:
                    continue
                await apply_reward_roles(
                    self.bot, member, record["level"], TEXT_SCOPE
                )
                synced += 1

        await ctx.approve(
            f"**Successfully** synchronized leveling roles for "
            f"{plural(synced, 'member', markdown='`')}."
        )


# ------------------------------------------------------------- voice leveling


class VoiceLeveling(commands.Cog):
    """Earn XP while hanging out in voice channels."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        if bot.is_ready():
            self.voice_updater.start()

    async def on_ready(self) -> None:
        if not self.voice_updater.is_running():
            self.voice_updater.start()

    def cog_unload(self) -> None:
        self.voice_updater.cancel()

    # ------------------------------------------------------------------ listener

    @commands.Cog.listener("on_voice_state_update")
    async def voice_state(
        self,
        member: rum.Member,
        before: rum.VoiceState,
        after: rum.VoiceState,
    ) -> None:
        if member.bot or after.channel is None:
            return
        if before.channel is not None:
            return

        await self.bot.database.execute(
            """
            INSERT INTO level_member (guild_id, member_id, scope, sessions)
            VALUES (?, ?, ?, 1)
            ON CONFLICT (guild_id, member_id, scope) DO UPDATE SET
                sessions = sessions + 1
            """,
            (member.guild.id, member.id, VOICE_SCOPE),
        )

    # ------------------------------------------------------------------ task

    @tasks.loop(minutes=1)
    async def voice_updater(self) -> None:
        for guild in list(self.bot.guilds):
            try:
                await self._update_guild(guild)
            except Exception:
                continue

    @voice_updater.before_loop
    async def before_voice_updater(self) -> None:
        await self.bot.wait_until_ready()

    async def _update_guild(self, guild: rum.Guild) -> None:
        if not await enabled(self.bot, guild.id, VOICE_SCOPE):
            return

        rate = await rate_for(self.bot, guild.id, VOICE_SCOPE)
        ignored_roles, ignored_channels = await ignored_ids(
            self.bot, guild.id, VOICE_SCOPE
        )

        # Iterating channels instead of the member cache keeps this working
        # without the privileged members intent.
        for channel in guild.voice_channels:
            if channel.id in ignored_channels:
                continue
            for member in list(channel.members):
                if member.bot:
                    continue
                if any(role.id in ignored_roles for role in member.roles):
                    continue
                await self._award(member, rate)

        await self._refresh_crownboard(guild)

    async def _award(self, member: rum.Member, rate: int) -> None:
        record = await member_record(
            self.bot, member.guild.id, member.id, VOICE_SCOPE
        )
        level = record["level"] if record else 0
        xp = record["xp"] if record else 0
        voice_time = (record["voice_time"] if record else 0) + 1
        new_level, new_xp, gained = add_xp(level, xp, rate)

        await self.bot.database.execute(
            """
            INSERT INTO level_member (guild_id, member_id, scope, level, xp, voice_time)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (guild_id, member_id, scope) DO UPDATE SET
                level = excluded.level,
                xp = excluded.xp,
                voice_time = excluded.voice_time
            """,
            (member.guild.id, member.id, VOICE_SCOPE, new_level, new_xp, voice_time),
        )

        if gained:
            await announce(self.bot, member, new_level, new_xp, VOICE_SCOPE)
            await apply_reward_roles(self.bot, member, new_level, VOICE_SCOPE)

    # ------------------------------------------------------------------ crownboard

    async def _crownboard_text(self, guild: rum.Guild) -> str:
        records = await self.bot.database.fetchall(
            """
            SELECT member_id, level, xp FROM level_member
            WHERE guild_id = ? AND scope = ?
            ORDER BY level DESC, xp DESC LIMIT ?
            """,
            (guild.id, VOICE_SCOPE, CROWNBOARD_SIZE),
        )
        if not records:
            return "## Crownboard | Top 5\nNo data available yet."

        lines = ["## Crownboard | Top 5"]
        for rank, record in enumerate(records, 1):
            member = guild.get_member(record["member_id"])
            name = member.mention if member else f"<@{record['member_id']}>"
            lines.append(
                f"**{rank}.** {name}\n"
                f"-# Level `{record['level']}` | `{record['xp']} XP`"
            )
        return "\n".join(lines)

    async def _refresh_crownboard(self, guild: rum.Guild) -> None:
        channel_id = await self.bot.settings.get_int(
            guild.id, VOICE_CROWN_CHANNEL, 0
        )
        if not channel_id:
            return

        channel = guild.get_channel(channel_id)
        if not isinstance(channel, rum.TextChannel):
            return

        text = await self._crownboard_text(guild)
        message_id = await self.bot.settings.get_int(
            guild.id, VOICE_CROWN_MESSAGE, 0
        )

        if message_id:
            message = None
            with suppress(rum.NotFound, rum.HTTPException):
                message = await channel.fetch_message(message_id)
            if message is not None:
                with suppress(rum.HTTPException, rum.Forbidden):
                    await message.edit(view=card(text))
                return

        try:
            message = await channel.send(view=card(text))
        except (rum.HTTPException, rum.Forbidden):
            return

        await self.bot.settings.set(guild.id, VOICE_CROWN_MESSAGE, message.id)

    # ------------------------------------------------------------------- stats

    @commands.group(name="voicelevel", aliases=["vl"], invoke_without_command=True)
    @in_guild
    async def voicelevel(self, ctx: ElinaContext, member: rum.Member = None) -> None:
        """View a member's voice leveling stats."""

        if not await enabled(self.bot, ctx.guild.id, VOICE_SCOPE):
            await ctx.warn("Voice leveling is not **enabled** in this server.")
            return

        member = member or ctx.author
        record = await member_record(self.bot, ctx.guild.id, member.id, VOICE_SCOPE)
        if record is None:
            await ctx.warn(f"No voice leveling data was found for {member.mention}.")
            return

        needed = xp_for(record["level"])
        await ctx.show(
            card(
                f"## {member.display_name}'s Voice Level\n"
                f"**Level**: `{record['level']}`\n"
                f"**XP**: `{record['xp']}/{needed}`\n"
                f"**Voice Time**: `{record['voice_time']} minutes`\n"
                f"**Sessions**: `{record['sessions']}`"
            )
        )

    # ------------------------------------------------------------------- config

    @voicelevel.command(name="channel")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def voicelevel_channel(
        self, ctx: ElinaContext, channel: rum.TextChannel
    ) -> None:
        """Set the channel where voice level-up notifications are sent."""

        await self.bot.settings.set(ctx.guild.id, VOICE_CHANNEL, channel.id)
        await ctx.approve(
            f"**Successfully** set the notification channel to {channel.mention}."
        )

    @voicelevel.command(name="enable")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def voicelevel_enable(self, ctx: ElinaContext) -> None:
        """Enable the voice leveling system in this server."""

        current = await self.bot.settings.get(ctx.guild.id, VOICE_ENABLED)
        if current is not None and truthy(current):
            await ctx.warn("Voice leveling is already **enabled**.")
            return

        await self.bot.settings.set(ctx.guild.id, VOICE_ENABLED, 1)
        await ctx.approve("**Successfully** enabled **voice leveling**.")

    @voicelevel.command(name="disable")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def voicelevel_disable(self, ctx: ElinaContext) -> None:
        """Disable the voice leveling system in this server."""

        current = await self.bot.settings.get(ctx.guild.id, VOICE_ENABLED)
        if current is not None and not truthy(current):
            await ctx.warn("Voice leveling is already **disabled**.")
            return

        await self.bot.settings.set(ctx.guild.id, VOICE_ENABLED, 0)
        await ctx.approve("**Successfully** disabled **voice leveling**.")

    @voicelevel.command(name="role", usage="[level] [role]")
    @commands.has_permissions(manage_roles=True)
    @in_guild
    async def voicelevel_role(
        self, ctx: ElinaContext, level: int, role: GoodRole
    ) -> None:
        """Add a reward role for a specific voice level."""

        if level < 0:
            await ctx.warn("The level can't be negative.")
            return

        await self.bot.database.execute(
            """
            INSERT INTO level_role (guild_id, scope, level, role_id)
            VALUES (?, ?, ?, ?)
            ON CONFLICT (guild_id, scope, level) DO UPDATE SET
                role_id = excluded.role_id
            """,
            (ctx.guild.id, VOICE_SCOPE, level, role.id),
        )
        await ctx.approve(
            f"**Successfully** added {role.mention} as the reward for "
            f"voice level **{level}**."
        )

    @voicelevel.command(name="roleremove", usage="[role]")
    @commands.has_permissions(manage_roles=True)
    @in_guild
    async def voicelevel_roleremove(
        self, ctx: ElinaContext, role: rum.Role
    ) -> None:
        """Remove a reward role from its voice level."""

        record = await self.bot.database.fetchone(
            """
            SELECT level FROM level_role
            WHERE guild_id = ? AND scope = ? AND role_id = ?
            ORDER BY level LIMIT 1
            """,
            (ctx.guild.id, VOICE_SCOPE, role.id),
        )
        if record is None:
            await ctx.warn(f"No reward role was found for {role.mention}.")
            return

        await self.bot.database.execute(
            "DELETE FROM level_role WHERE guild_id = ? AND scope = ? AND level = ?",
            (ctx.guild.id, VOICE_SCOPE, record["level"]),
        )
        await ctx.approve(
            f"**Successfully** removed {role.mention} from the voice reward roles."
        )

    @voicelevel.command(name="roles")
    @commands.has_permissions(manage_roles=True)
    @in_guild
    async def voicelevel_roles(self, ctx: ElinaContext) -> None:
        """View all reward roles for voice levels."""

        records = await reward_records(self.bot, ctx.guild.id, VOICE_SCOPE)
        if not records:
            await ctx.warn("No **reward roles** are set for voice levels.")
            return

        lines = role_lines(ctx.guild, records)
        await ctx.paginate(
            [
                f"## Voice Level Reward Roles\n"
                + "\n".join(lines[index : index + ENTRIES_PER_PAGE])
                for index in range(0, len(lines), ENTRIES_PER_PAGE)
            ]
        )

    @voicelevel.command(name="reset", usage="[member]")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def voicelevel_reset(
        self, ctx: ElinaContext, member: rum.Member
    ) -> None:
        """Reset a member's voice leveling data."""

        record = await member_record(self.bot, ctx.guild.id, member.id, VOICE_SCOPE)
        if record is None:
            await ctx.warn(f"No voice leveling data was found for {member.mention}.")
            return

        await self.bot.database.execute(
            "DELETE FROM level_member WHERE guild_id = ? AND member_id = ? AND scope = ?",
            (ctx.guild.id, member.id, VOICE_SCOPE),
        )
        await ctx.approve(
            f"**Successfully** reset the voice leveling data for {member.mention}."
        )

    @voicelevel.command(name="leaderboard", aliases=["lb"])
    @in_guild
    async def voicelevel_leaderboard(self, ctx: ElinaContext) -> None:
        """View the voice leveling leaderboard."""

        records = await self.bot.database.fetchall(
            """
            SELECT member_id, level, xp FROM level_member
            WHERE guild_id = ? AND scope = ?
            ORDER BY level DESC, xp DESC LIMIT ?
            """,
            (ctx.guild.id, VOICE_SCOPE, LEADERBOARD_SIZE),
        )
        if not records:
            await ctx.warn("No voice level data was found for this server.")
            return

        entries = []
        for rank, record in enumerate(records, 1):
            member = ctx.guild.get_member(record["member_id"])
            name = member.mention if member else f"<@{record['member_id']}>"
            entries.append(
                f"**{rank}.** {name} - Level **{record['level']}** | "
                f"`{record['xp']} XP`"
            )
        await ctx.show(
            card("## Voice Leveling Leaderboard\n" + "\n".join(entries))
        )

    @voicelevel.command(name="setrate")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def voicelevel_setrate(self, ctx: ElinaContext, xp_rate: int) -> None:
        """Set the voice leveling XP rate."""

        if not 1 <= xp_rate <= MAX_VOICE_RATE:
            await ctx.warn(
                f"The XP rate must be between **1** and **{MAX_VOICE_RATE}**."
            )
            return

        await self.bot.settings.set(ctx.guild.id, VOICE_RATE, xp_rate)
        await ctx.approve(
            f"**Successfully** set the XP rate to `{xp_rate} XP` per minute."
        )

    @voicelevel.command(name="config")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def voicelevel_config(self, ctx: ElinaContext) -> None:
        """View the current voice leveling settings."""

        enabled_value = await enabled(self.bot, ctx.guild.id, VOICE_SCOPE)
        rate = await rate_for(self.bot, ctx.guild.id, VOICE_SCOPE)
        stack = await stacking(self.bot, ctx.guild.id, VOICE_SCOPE)
        log_channel_id = await self.bot.settings.get_int(
            ctx.guild.id, VOICE_CHANNEL, 0
        )
        log_channel = ctx.guild.get_channel(log_channel_id) if log_channel_id else None
        records = await reward_records(self.bot, ctx.guild.id, VOICE_SCOPE)
        ignored_roles, ignored_channels = await ignored_ids(
            self.bot, ctx.guild.id, VOICE_SCOPE
        )
        crown_channel_id = await self.bot.settings.get_int(
            ctx.guild.id, VOICE_CROWN_CHANNEL, 0
        )
        crown_channel = (
            ctx.guild.get_channel(crown_channel_id) if crown_channel_id else None
        )
        crown_message = await self.bot.settings.get_int(
            ctx.guild.id, VOICE_CROWN_MESSAGE, 0
        )

        await ctx.paginate(
            [
                f"## Voice Leveling Configuration\n"
                f"**Enabled**: `{enabled_value}`\n"
                f"**XP Rate**: `{rate} XP` per minute\n"
                f"**Stack Roles**: `{stack}`\n"
                f"**Notification Channel**: "
                f"{log_channel.mention if log_channel else 'Not set'}",
                f"## Voice Level Reward Roles\n"
                + (
                    "\n".join(role_lines(ctx.guild, records))
                    or "No reward roles are set."
                ),
                f"## Ignored Roles & Voice Channels\n"
                f"**Ignored Roles**\n"
                f"{mention_list(ctx.guild, 'role', ignored_roles)}\n"
                f"**Ignored Voice Channels**\n"
                f"{mention_list(ctx.guild, 'channel', ignored_channels)}",
                f"## Crownboard & Misc\n"
                f"**Crownboard Channel**: "
                f"{crown_channel.mention if crown_channel else 'Not set'}\n"
                f"**Crownboard Message**: `{crown_message or 'Not set'}`\n"
                f"**Log Channel**: "
                f"{log_channel.mention if log_channel else 'Not set'}",
            ]
        )

    @voicelevel.command(name="stackroles")
    @commands.has_permissions(manage_roles=True)
    @in_guild
    async def voicelevel_stackroles(self, ctx: ElinaContext) -> None:
        """Toggle whether voice level roles stack or replace each other."""

        current = await stacking(self.bot, ctx.guild.id, VOICE_SCOPE)
        await self.bot.settings.set(ctx.guild.id, VOICE_STACK, 0 if current else 1)
        await ctx.approve(
            f"**Successfully** {'disabled' if current else 'enabled'} "
            "voice level role stacking."
        )

    @voicelevel.command(name="ignore", usage="[role or channel]")
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def voicelevel_ignore(
        self, ctx: ElinaContext, target: RoleOrVoiceChannel
    ) -> None:
        """Ignore a role or voice channel from voice leveling."""

        entity_type = "role" if isinstance(target, rum.Role) else "channel"
        record = await self.bot.database.fetchone(
            """
            SELECT entity_id FROM level_ignore
            WHERE guild_id = ? AND scope = ? AND entity_type = ? AND entity_id = ?
            """,
            (ctx.guild.id, VOICE_SCOPE, entity_type, target.id),
        )
        if record is not None:
            await ctx.warn(f"{target.mention} is already ignored.")
            return

        await self.bot.database.execute(
            """
            INSERT INTO level_ignore (guild_id, scope, entity_type, entity_id)
            VALUES (?, ?, ?, ?)
            """,
            (ctx.guild.id, VOICE_SCOPE, entity_type, target.id),
        )
        await ctx.approve(
            f"**Successfully** ignored {target.mention} from voice leveling."
        )

    @voicelevel.command(name="unignore", usage="[role or channel]")
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def voicelevel_unignore(
        self, ctx: ElinaContext, target: RoleOrVoiceChannel
    ) -> None:
        """Unignore a role or voice channel from voice leveling."""

        entity_type = "role" if isinstance(target, rum.Role) else "channel"
        record = await self.bot.database.fetchone(
            """
            SELECT entity_id FROM level_ignore
            WHERE guild_id = ? AND scope = ? AND entity_type = ? AND entity_id = ?
            """,
            (ctx.guild.id, VOICE_SCOPE, entity_type, target.id),
        )
        if record is None:
            await ctx.warn(f"{target.mention} is not ignored.")
            return

        await self.bot.database.execute(
            """
            DELETE FROM level_ignore
            WHERE guild_id = ? AND scope = ? AND entity_type = ? AND entity_id = ?
            """,
            (ctx.guild.id, VOICE_SCOPE, entity_type, target.id),
        )
        await ctx.approve(
            f"**Successfully** unignored {target.mention} from voice leveling."
        )

    @voicelevel.command(name="sync")
    @commands.has_permissions(manage_roles=True)
    @in_guild
    async def voicelevel_sync(self, ctx: ElinaContext) -> None:
        """Synchronize voice level roles with users based on their levels."""

        records = await self.bot.database.fetchall(
            "SELECT member_id, level FROM level_member WHERE guild_id = ? AND scope = ?",
            (ctx.guild.id, VOICE_SCOPE),
        )

        synced = 0
        async with ctx.typing():
            for record in records:
                member = ctx.guild.get_member(record["member_id"])
                if member is None:
                    continue
                await apply_reward_roles(
                    self.bot, member, record["level"], VOICE_SCOPE
                )
                synced += 1

        await ctx.approve(
            f"**Successfully** synchronized voice level roles for "
            f"{plural(synced, 'member', markdown='`')}."
        )

    @voicelevel.command(name="clearall")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def voicelevel_clearall(self, ctx: ElinaContext) -> None:
        """Clear all voice leveling data and configuration in the server."""

        await self.bot.database.execute(
            "DELETE FROM level_member WHERE guild_id = ? AND scope = ?",
            (ctx.guild.id, VOICE_SCOPE),
        )
        await self.bot.database.execute(
            "DELETE FROM level_role WHERE guild_id = ? AND scope = ?",
            (ctx.guild.id, VOICE_SCOPE),
        )
        await self.bot.database.execute(
            "DELETE FROM level_ignore WHERE guild_id = ? AND scope = ?",
            (ctx.guild.id, VOICE_SCOPE),
        )
        for key in (
            VOICE_ENABLED,
            VOICE_RATE,
            VOICE_MESSAGE,
            VOICE_STACK,
            VOICE_CHANNEL,
            VOICE_CROWN_CHANNEL,
            VOICE_CROWN_MESSAGE,
        ):
            await self.bot.settings.remove(ctx.guild.id, key)

        await ctx.approve("**Successfully** cleared **Voice Leveling**.")

    @voicelevel.command(name="message")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def voicelevel_message(self, ctx: ElinaContext, *, message: str) -> None:
        """Set the voice level-up message."""

        await self.bot.settings.set(ctx.guild.id, VOICE_MESSAGE, message)
        await ctx.approve("**Successfully** set the voice level-up message.")

    @voicelevel.command(name="messagereset")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def voicelevel_messagereset(self, ctx: ElinaContext) -> None:
        """Reset the voice level-up message."""

        await self.bot.settings.remove(ctx.guild.id, VOICE_MESSAGE)
        await ctx.approve("**Successfully** reset the voice level-up message.")

    @voicelevel.command(name="crownboard")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def voicelevel_crownboard(
        self, ctx: ElinaContext, channel: rum.TextChannel = None
    ) -> None:
        """Set or move the live voice-level crownboard message to a channel."""

        if channel is None:
            channel_id = await self.bot.settings.get_int(
                ctx.guild.id, VOICE_CROWN_CHANNEL, 0
            )
            current = ctx.guild.get_channel(channel_id) if channel_id else None
            await ctx.show(
                card(
                    await self._crownboard_text(ctx.guild)
                    + "\n{separator.small}\n-# Live crownboard: "
                    + (current.mention if current else "not configured")
                )
            )
            return

        await self.bot.settings.set(ctx.guild.id, VOICE_CROWN_CHANNEL, channel.id)
        await self._refresh_crownboard(ctx.guild)
        await ctx.approve(
            f"The live crownboard will now update in {channel.mention}."
        )


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Leveling(bot))
    bot.add_cog(VoiceLeveling(bot))

from __future__ import annotations

import asyncio
import time
from contextlib import suppress
from dataclasses import dataclass

import rum
from loguru import logger
from rum.ext import commands
from rum.utils import utcnow

from src.core.context import ElinaContext
from src.core.converters import MemberOrUser
from src.core.formatting import human_join, plural
from src.core.ui.embed import card

WINDOW = 9
ATTRIBUTION_WINDOW = 15
AUDIT_CACHE_SECONDS = 2.0
AUDIT_LIMIT = 100
REASON = "antinuke"
PUNISHMENTS = ("strip", "kick", "ban")


def in_guild(function):
    return commands.guild_only()(function)


@dataclass(frozen=True)
class Module:
    name: str
    label: str
    actions: tuple[rum.AuditLogAction, ...] = ()


MODULES = {
    module.name: module
    for module in (
        Module("ban", "Mass member ban", (rum.AuditLogAction.ban,)),
        Module("unban", "Mass member unban", (rum.AuditLogAction.unban,)),
        Module("kick", "Mass member kick", (rum.AuditLogAction.kick,)),
        Module(
            "channel",
            "Channel create, delete and update",
            (
                rum.AuditLogAction.channel_create,
                rum.AuditLogAction.channel_delete,
                rum.AuditLogAction.channel_update,
            ),
        ),
        Module(
            "role",
            "Role create, delete and update",
            (
                rum.AuditLogAction.role_create,
                rum.AuditLogAction.role_delete,
                rum.AuditLogAction.role_update,
                rum.AuditLogAction.member_role_update,
            ),
        ),
        Module("webhook", "Webhook creation", (rum.AuditLogAction.webhook_create,)),
        Module("botadd", "Bot addition", (rum.AuditLogAction.bot_add,)),
        Module("everyone", "Everyone mention"),
        Module("prune", "Member pruning", (rum.AuditLogAction.member_prune,)),
        Module("guild", "Server updates", (rum.AuditLogAction.guild_update,)),
    )
}

DEFAULT_THRESHOLDS = {
    "ban": 3,
    "unban": 3,
    "kick": 3,
    "channel": 3,
    "role": 3,
    "webhook": 2,
    "botadd": 1,
    "everyone": 3,
    "prune": 1,
    "guild": 1,
}


class WhitelistEntity(commands.Converter):
    """Resolve a whitelist target from a member, user or role."""

    async def convert(self, ctx: commands.Context, argument: str):
        for converter in (
            commands.MemberConverter(),
            commands.UserConverter(),
            commands.RoleConverter(),
        ):
            try:
                return await converter.convert(ctx, argument)
            except commands.BadArgument:
                continue

        raise commands.BadArgument(
            "Could not find a **member**, **user** or **role** matching that."
        )


class Antinuke(commands.Cog):
    """Server protection against mass destructive actions."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._buckets: dict[tuple[int, str, int], list[float]] = {}
        self._audit_cache: dict[
            tuple[int, rum.AuditLogAction], tuple[float, list[rum.AuditLogEntry]]
        ] = {}
        self._seen: dict[int, None] = {}

    # ------------------------------------------------------------------ checks

    async def cog_check(self, ctx: ElinaContext) -> bool:
        if ctx.guild is None:
            raise commands.NoPrivateMessage()

        if ctx.command is not None and ctx.command.name in ("admin", "admins"):
            if ctx.author.id == ctx.guild.owner_id or await self.bot.is_owner(
                ctx.author
            ):
                return True
            raise commands.CheckFailure(
                "You must be the **server owner** to run this command."
            )

        if ctx.author.id == ctx.guild.owner_id:
            return True
        if ctx.author.id in await self._admins(ctx.guild.id):
            return True

        raise commands.CheckFailure(
            "You must be an **antinuke admin** to run this command."
        )

    # ----------------------------------------------------------------- helpers

    async def _admins(self, guild_id: int) -> list[int]:
        records = await self.bot.database.fetchall(
            "SELECT user_id FROM antinuke_admin WHERE guild_id = ?", (guild_id,)
        )
        return [record["user_id"] for record in records]

    async def _entities(self, guild_id: int, entity_type: str) -> list[int]:
        records = await self.bot.database.fetchall(
            "SELECT entity_id FROM antinuke_whitelist WHERE guild_id = ? AND entity_type = ?",
            (guild_id, entity_type),
        )
        return [record["entity_id"] for record in records]

    async def _enabled(self, guild_id: int, module: str) -> bool:
        value = await self.bot.settings.get(
            guild_id, f"antinuke_{module}_enabled", "0"
        )
        return value == "1"

    async def _threshold(self, guild_id: int, module: str) -> int:
        return await self.bot.settings.get_int(
            guild_id,
            f"antinuke_{module}_threshold",
            DEFAULT_THRESHOLDS.get(module, 3),
        )

    async def _punishment(self, guild_id: int, module: str) -> str:
        value = await self.bot.settings.get(
            guild_id, f"antinuke_{module}_punishment", "strip"
        )
        return value if value in PUNISHMENTS else "strip"

    async def _exemption(
        self, guild: rum.Guild, user_id: int, target_id: int | None = None
    ) -> str | None:
        """Return why a user is immune, or None when they can be punished."""

        if user_id == guild.owner_id:
            return "the server owner"

        if user_id == self.bot.user.id or (
            guild.me is not None and user_id == guild.me.id
        ):
            return "me"

        if user_id in await self._admins(guild.id):
            return "an antinuke admin"

        if user_id in await self._entities(guild.id, "user"):
            return "whitelisted"

        if user_id in await self._entities(guild.id, "bot"):
            return "a whitelisted bot"

        member = guild.get_member(user_id)
        if member is not None:
            roles = set(await self._entities(guild.id, "role"))
            if any(role.id in roles for role in member.roles):
                return "has a whitelisted role"
            if guild.me is not None and member.top_role >= guild.me.top_role:
                return "above my highest role"

        if target_id is not None and target_id in await self._entities(
            guild.id, "bot"
        ):
            return "the bot is whitelisted"

        return None

    # ------------------------------------------------------------- audit trail

    @staticmethod
    def _target_id(entry: rum.AuditLogEntry) -> int | None:
        target = entry.target
        if target is not None:
            return getattr(target, "id", None)
        # target conversion needs a cached object for some actions
        return getattr(entry, "_target_id", None)

    async def _audit_entries(
        self, guild: rum.Guild, action: rum.AuditLogAction
    ) -> list[rum.AuditLogEntry]:
        key = (guild.id, action)
        cached = self._audit_cache.get(key)
        now = time.monotonic()
        if cached is not None and now - cached[0] < AUDIT_CACHE_SECONDS:
            return cached[1]

        # give Discord a moment to write the entry belonging to the event
        await asyncio.sleep(0.25)
        try:
            entries = await guild.audit_logs(
                limit=AUDIT_LIMIT, action=action
            ).flatten()
        except (rum.Forbidden, rum.HTTPException) as error:
            logger.warning(
                "antinuke: could not read the audit log in %s: %s", guild.id, error
            )
            entries = []

        self._audit_cache[key] = (time.monotonic(), entries)
        if len(self._audit_cache) > 200:
            self._audit_cache = {
                cache_key: value
                for cache_key, value in self._audit_cache.items()
                if time.monotonic() - value[0] < 30
            }
        return entries

    def _pick(
        self,
        entries: list[rum.AuditLogEntry],
        target_id: int | None = None,
        *,
        require_target: bool = True,
        window: int = ATTRIBUTION_WINDOW,
    ) -> rum.AuditLogEntry | None:
        now = utcnow()
        for entry in entries:
            if entry.user is None:
                continue
            if (now - entry.created_at).total_seconds() > window:
                continue
            if (
                require_target
                and target_id is not None
                and self._target_id(entry) != target_id
            ):
                continue
            if entry.id in self._seen:
                continue
            return entry
        return None

    def _claim(self, entry: rum.AuditLogEntry) -> bool:
        if entry.id in self._seen:
            return False

        self._seen[entry.id] = None
        if len(self._seen) > 2000:
            for key in list(self._seen)[:1000]:
                self._seen.pop(key, None)
        return True

    # ------------------------------------------------------------- rate limits

    def _hit(
        self,
        guild_id: int,
        bucket: str,
        user_id: int,
        threshold: int,
        window: int = WINDOW,
    ) -> bool:
        now = time.monotonic()
        key = (guild_id, bucket, user_id)
        hits = [stamp for stamp in self._buckets.get(key, ()) if now - stamp < window]
        hits.append(now)

        if len(hits) >= max(threshold, 1):
            self._buckets.pop(key, None)
            return True

        self._buckets[key] = hits
        if len(self._buckets) > 1000:
            self._buckets = {
                bucket_key: stamps
                for bucket_key, stamps in self._buckets.items()
                if stamps and now - stamps[-1] < window
            }
        return False

    # ---------------------------------------------------------------- reverts

    async def _revert(
        self, entry: rum.AuditLogEntry, *, channel_id: int | None = None
    ) -> None:
        guild = entry.guild
        action = entry.action
        target_id = self._target_id(entry)

        with suppress(rum.HTTPException, rum.Forbidden, AttributeError):
            if action is rum.AuditLogAction.ban and target_id is not None:
                await guild.unban(
                    rum.Object(id=target_id), reason=f"{REASON}: reverting ban"
                )
            elif action is rum.AuditLogAction.channel_create and target_id is not None:
                channel = guild.get_channel(target_id)
                if channel is not None:
                    await channel.delete(reason=f"{REASON}: reverting channel creation")
            elif action is rum.AuditLogAction.role_create and target_id is not None:
                role = guild.get_role(target_id)
                if (
                    role is not None
                    and guild.me is not None
                    and role < guild.me.top_role
                ):
                    await role.delete(reason=f"{REASON}: reverting role creation")
            elif action is rum.AuditLogAction.bot_add and target_id is not None:
                member = guild.get_member(target_id)
                if (
                    member is not None
                    and guild.me is not None
                    and member.top_role < guild.me.top_role
                ):
                    await member.kick(reason=f"{REASON}: reverting bot addition")
            elif action is rum.AuditLogAction.webhook_create and target_id is not None:
                channel = guild.get_channel(channel_id) if channel_id else None
                candidates = [channel] if channel is not None else guild.channels
                for candidate in candidates:
                    if not hasattr(candidate, "webhooks"):
                        continue
                    for webhook in await candidate.webhooks():
                        if webhook.id == target_id:
                            await webhook.delete(
                                reason=f"{REASON}: reverting webhook creation"
                            )
                            return

    # ------------------------------------------------------------- punishment

    async def _punish(
        self, guild: rum.Guild, user_id: int, module: str, action: str
    ) -> None:
        if await self._exemption(guild, user_id) is not None:
            return

        member = guild.get_member(user_id)
        if member is None:
            logger.info(
                "antinuke: cannot punish %s in %s because they are not in the server",
                user_id,
                guild.id,
            )
            return

        if guild.me is None or member.top_role >= guild.me.top_role:
            logger.info(
                "antinuke: cannot punish %s in %s because of role hierarchy",
                user_id,
                guild.id,
            )
            return

        punishment = await self._punishment(guild.id, module)
        reason = f"antinuke: {' '.join(action.split('_'))} ({module})"

        try:
            if punishment == "ban":
                await guild.ban(member, reason=reason)
            elif punishment == "kick":
                await member.kick(reason=reason)
            else:
                roles = [role for role in member.roles if role.is_assignable()]
                if not roles:
                    logger.info(
                        "antinuke: no roles to strip from %s in %s", user_id, guild.id
                    )
                    return
                await member.remove_roles(*roles, reason=reason)
        except (rum.Forbidden, rum.HTTPException) as error:
            logger.warning(
                "antinuke: could not punish %s in %s: %s", user_id, guild.id, error
            )
            return

        await self.bot.database.execute(
            """
            INSERT INTO antinuke_case (guild_id, user_id, module, action, reason, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (guild.id, user_id, module, punishment, reason, int(time.time())),
        )
        logger.info(
            "antinuke: %s %s in %s after %s",
            punishment,
            user_id,
            guild.id,
            action,
        )

    # ------------------------------------------------------------- entry flow

    async def _handle(
        self,
        entry: rum.AuditLogEntry,
        module: str,
        *,
        channel_id: int | None = None,
    ) -> None:
        guild = entry.guild
        executor = entry.user
        if guild is None or executor is None:
            logger.warning(
                "antinuke: ignoring audit entry %s because the executor is unknown",
                entry.id,
            )
            return

        if not self._claim(entry):
            return

        if not await self._enabled(guild.id, module):
            return

        # the target only matters for bot additions: a whitelisted bot may join
        target_id = self._target_id(entry) if module == "botadd" else None
        exemption = await self._exemption(guild, executor.id, target_id)
        if exemption is not None:
            logger.debug(
                "antinuke: not acting on audit entry %s because %s is %s",
                entry.id,
                executor.id,
                exemption,
            )
            return

        await self._revert(entry, channel_id=channel_id)

        bucket = f"{module}:{entry.action.name}" if entry.action else module
        threshold = await self._threshold(guild.id, module)
        if not self._hit(guild.id, bucket, executor.id, threshold):
            return

        await self._punish(guild, executor.id, module, entry.action.name)

    async def _process(
        self,
        guild: rum.Guild,
        module: str,
        action: rum.AuditLogAction,
        target_id: int | None,
        *,
        require_target: bool = True,
    ) -> None:
        if not await self._enabled(guild.id, module):
            return

        entries = await self._audit_entries(guild, action)
        entry = self._pick(entries, target_id, require_target=require_target)
        if entry is None:
            return

        await self._handle(entry, module)

    # ------------------------------------------------------------------ config

    @commands.group(
        name="antinuke",
        usage="(subcommand) <args>",
        aliases=["an"],
        invoke_without_command=True,
    )
    @in_guild
    async def antinuke(self, ctx: ElinaContext) -> None:
        """Antinuke to protect your server"""

        if ctx.invoked_subcommand is None:
            await ctx.send_group_help(ctx.command)

    @antinuke.command(name="config", aliases=["configuration", "settings", "status"])
    @in_guild
    async def antinuke_config(self, ctx: ElinaContext) -> None:
        """View server configuration for Antinuke"""

        lines = []
        enabled = 0
        for name, module in MODULES.items():
            active = await self._enabled(ctx.guild.id, name)
            enabled += active
            punishment = await self._punishment(ctx.guild.id, name)
            threshold = await self._threshold(ctx.guild.id, name)
            lines.append(
                f"**{name}**: {'on' if active else 'off'} "
                f"(do: `{punishment}`, threshold: `{threshold}`)"
            )

        users = await self._entities(ctx.guild.id, "user")
        bots = await self._entities(ctx.guild.id, "bot")
        roles = await self._entities(ctx.guild.id, "role")
        admins = await self._admins(ctx.guild.id)

        await ctx.show(
            card(
                f"## Antinuke\n"
                f"**Protection**: {'enabled' if enabled else 'disabled'} "
                f"(`{enabled}`/`{len(MODULES)}` modules)\n"
                f"{{separator.small}}\n"
                + "\n".join(lines)
                + f"\n{{separator.small}}\n"
                f"**Whitelisted Users**: `{len(users)}`\n"
                f"**Whitelisted Bots**: `{len(bots)}`\n"
                f"**Whitelisted Roles**: `{len(roles)}`\n"
                f"**Antinuke Admins**: `{len(admins)}` (+ server owner)"
            )
        )

    @antinuke.command(name="list")
    @in_guild
    async def antinuke_list(self, ctx: ElinaContext) -> None:
        """View all enabled modules along with whitelisted members & bots"""

        entries = []
        for name in MODULES:
            if not await self._enabled(ctx.guild.id, name):
                continue
            punishment = await self._punishment(ctx.guild.id, name)
            threshold = await self._threshold(ctx.guild.id, name)
            entries.append(
                f"**{name}** (do: `{punishment}`, threshold: `{threshold}`)"
            )

        if not entries:
            await ctx.warn("There are no **antinuke modules** enabled")
            return

        for entity_type, label in (("user", "USER"), ("bot", "BOT"), ("role", "ROLE")):
            for entity_id in await self._entities(ctx.guild.id, entity_type):
                mention = f"<@&{entity_id}>" if entity_type == "role" else f"<@{entity_id}>"
                entries.append(
                    f"**{mention}** whitelisted (`{entity_id}`) [`{label}`]"
                )

        await ctx.paginate(
            [
                f"## Antinuke Modules & Whitelist\n"
                + "\n".join(entries[index : index + 10])
                for index in range(0, len(entries), 10)
            ]
        )

    @antinuke.command(name="whitelist")
    @in_guild
    async def antinuke_whitelist(
        self, ctx: ElinaContext, *, member: WhitelistEntity
    ) -> None:
        """Whitelist a member from triggering antinuke or a bot to join"""

        if isinstance(member, rum.Role):
            entity_type = "role"
        elif getattr(member, "bot", False):
            entity_type = "bot"
        else:
            entity_type = "user"

        record = await self.bot.database.fetchone(
            "SELECT entity_id FROM antinuke_whitelist WHERE guild_id = ? AND entity_type = ? AND entity_id = ?",
            (ctx.guild.id, entity_type, member.id),
        )
        if record is not None:
            await self.bot.database.execute(
                "DELETE FROM antinuke_whitelist WHERE guild_id = ? AND entity_type = ? AND entity_id = ?",
                (ctx.guild.id, entity_type, member.id),
            )
            await ctx.approve(f"**{member}** is no longer whitelisted")
            return

        if member.id == ctx.guild.owner_id:
            await ctx.warn("The **server owner** is already exempt from antinuke.")
            return

        await self.bot.database.execute(
            "INSERT INTO antinuke_whitelist (guild_id, entity_type, entity_id) VALUES (?, ?, ?)",
            (ctx.guild.id, entity_type, member.id),
        )
        if entity_type == "role":
            message = (
                f"{member.mention} is now whitelisted and members with it will "
                "not trigger **antinuke**"
            )
        elif entity_type == "bot":
            message = f"**{member}** is now whitelisted and can join"
        else:
            message = f"**{member}** is now whitelisted and will not trigger **antinuke**"
        await ctx.approve(message)

    @antinuke.command(name="admin")
    @in_guild
    async def antinuke_admin(self, ctx: ElinaContext, *, member: MemberOrUser) -> None:
        """Give a member permissions to edit antinuke settings"""

        if member.bot:
            await ctx.warn("You cannot make a bot an **antinuke admin**")
            return
        if member.id == ctx.guild.owner_id:
            await ctx.warn("The **server owner** is already an antinuke admin.")
            return

        record = await self.bot.database.fetchone(
            "SELECT user_id FROM antinuke_admin WHERE guild_id = ? AND user_id = ?",
            (ctx.guild.id, member.id),
        )
        if record is not None:
            await self.bot.database.execute(
                "DELETE FROM antinuke_admin WHERE guild_id = ? AND user_id = ?",
                (ctx.guild.id, member.id),
            )
            await ctx.approve(
                f"**{member}** is no longer an **antinuke admin** and can no "
                "longer edit **antinuke settings**"
            )
            return

        await self.bot.database.execute(
            "INSERT INTO antinuke_admin (guild_id, user_id) VALUES (?, ?)",
            (ctx.guild.id, member.id),
        )
        await ctx.approve(
            f"**{member}** is now an **antinuke admin** and can edit "
            "**antinuke settings**"
        )

    @antinuke.command(name="admins")
    @in_guild
    async def antinuke_admins(self, ctx: ElinaContext) -> None:
        """View all antinuke admins"""

        admins = await self._admins(ctx.guild.id)
        if not admins:
            await ctx.warn("There are no **antinuke admins**")
            return

        await ctx.paginate(
            [
                f"## Antinuke Admins\n"
                + "\n".join(f"<@{user_id}>" for user_id in admins[index : index + 10])
                for index in range(0, len(admins), 10)
            ]
        )

    # ----------------------------------------------------------------- toggles

    async def _toggle_all(
        self, ctx: ElinaContext, module: str | None, enabled: bool
    ) -> None:
        if module is None:
            names = list(MODULES)
            if enabled and not ctx.guild.me.guild_permissions.view_audit_log:
                await ctx.warn(
                    "I need the **View Audit Log** permission to protect this server."
                )
                return
        else:
            module = module.lower()
            if module not in MODULES:
                await ctx.warn(
                    f"`{module}` is not a module. Valid modules: "
                    f"{human_join(list(MODULES), final='and')}."
                )
                return
            if enabled and not ctx.guild.me.guild_permissions.view_audit_log:
                await ctx.warn(
                    "I need the **View Audit Log** permission to protect this server."
                )
                return
            names = [module]

        for name in names:
            await self.bot.settings.set(
                ctx.guild.id, f"antinuke_{name}_enabled", 1 if enabled else 0
            )

        await ctx.approve(
            f"{'Enabled' if enabled else 'Disabled'} "
            f"{plural(names, 'antinuke module')}."
        )

    @antinuke.command(name="enable", aliases=["on"])
    @in_guild
    async def antinuke_enable(self, ctx: ElinaContext, module: str = None) -> None:
        """Enable antinuke protection for every module or one module."""

        await self._toggle_all(ctx, module, True)

    @antinuke.command(name="disable", aliases=["off"])
    @in_guild
    async def antinuke_disable(self, ctx: ElinaContext, module: str = None) -> None:
        """Disable antinuke protection for every module or one module."""

        await self._toggle_all(ctx, module, False)

    # ------------------------------------------------------------ module config

    def _parse_flags(self, flags: str | None) -> dict[str, str]:
        values: dict[str, str] = {}
        parts = (flags or "").split()
        index = 0
        while index < len(parts):
            token = parts[index]
            if not token.startswith("--"):
                index += 1
                continue

            key, separator, inline = token[2:].partition("=")
            key = key.lower()
            if not separator:
                if index + 1 >= len(parts):
                    break
                value = parts[index + 1]
                index += 2
            else:
                value = inline
                index += 1

            if key in ("do", "punishment"):
                values["do"] = value.lower()
            elif key in ("threshold", "limit"):
                values["threshold"] = value

        return values

    def _normalize_punishment(self, value: str) -> str | None:
        value = value.lower()
        if value in ("strip", "stripstaff", "roles", "remove"):
            return "strip"
        if value in ("kick", "boot"):
            return "kick"
        if value == "ban":
            return "ban"
        return None

    async def _module_config(
        self,
        ctx: ElinaContext,
        name: str,
        status: str | None = None,
        flags: str | None = None,
    ) -> None:
        module = MODULES[name]
        values = self._parse_flags(flags)
        changed = False

        if status is not None:
            state = status.lower()
            if state in ("on", "enable", "enabled", "true", "yes", "1"):
                enabled = True
            elif state in ("off", "disable", "disabled", "false", "no", "0"):
                enabled = False
            else:
                await ctx.warn(f"`{status}` is not valid. Use **on** or **off**.")
                return

            if enabled and not ctx.guild.me.guild_permissions.view_audit_log:
                await ctx.warn(
                    "I need the **View Audit Log** permission to protect this server."
                )
                return

            await self.bot.settings.set(
                ctx.guild.id, f"antinuke_{name}_enabled", 1 if enabled else 0
            )
            changed = True

        if "do" in values:
            punishment = self._normalize_punishment(values["do"])
            if punishment is None:
                await ctx.warn(
                    "The punishment must be **strip**, **kick** or **ban**."
                )
                return
            await self.bot.settings.set(
                ctx.guild.id, f"antinuke_{name}_punishment", punishment
            )
            changed = True

        if "threshold" in values:
            try:
                threshold = int(values["threshold"])
            except ValueError:
                threshold = 0
            if not 1 <= threshold <= 50:
                await ctx.warn("The threshold must be between **1** and **50**.")
                return
            await self.bot.settings.set(
                ctx.guild.id, f"antinuke_{name}_threshold", threshold
            )
            changed = True

        enabled = await self._enabled(ctx.guild.id, name)
        punishment = await self._punishment(ctx.guild.id, name)
        threshold = await self._threshold(ctx.guild.id, name)

        if not changed:
            await ctx.show(
                card(
                    f"## {module.label}\n"
                    f"**Module**: `{name}`\n"
                    f"**Status**: {'enabled' if enabled else 'disabled'}\n"
                    f"**Punishment**: `{punishment}`\n"
                    f"**Threshold**: `{threshold}` actions in `{WINDOW}` seconds\n"
                    f"{{separator.small}}\n"
                    f"Use `{ctx.clean_prefix}antinuke {name} on --do kick "
                    f"--threshold 3` to configure it."
                )
            )
            return

        await ctx.approve(
            f"Updated the **{name}** module.\n"
            f"**Status**: {'enabled' if enabled else 'disabled'}\n"
            f"**Punishment**: `{punishment}`\n"
            f"**Threshold**: `{threshold}`"
        )

    @antinuke.command(name="ban")
    @in_guild
    async def antinuke_ban(
        self, ctx: ElinaContext, status: str = None, *, flags: str = None
    ) -> None:
        """Prevent mass member ban"""
        await self._module_config(ctx, "ban", status, flags)

    @antinuke.command(name="unban")
    @in_guild
    async def antinuke_unban(
        self, ctx: ElinaContext, status: str = None, *, flags: str = None
    ) -> None:
        """Prevent mass member unban"""
        await self._module_config(ctx, "unban", status, flags)

    @antinuke.command(name="kick")
    @in_guild
    async def antinuke_kick(
        self, ctx: ElinaContext, status: str = None, *, flags: str = None
    ) -> None:
        """Prevent mass member kick"""
        await self._module_config(ctx, "kick", status, flags)

    @antinuke.command(name="channel")
    @in_guild
    async def antinuke_channel(
        self, ctx: ElinaContext, status: str = None, *, flags: str = None
    ) -> None:
        """Prevent mass channel create and delete"""
        await self._module_config(ctx, "channel", status, flags)

    @antinuke.command(name="role")
    @in_guild
    async def antinuke_role(
        self, ctx: ElinaContext, status: str = None, *, flags: str = None
    ) -> None:
        """Prevent mass role delete"""
        await self._module_config(ctx, "role", status, flags)

    @antinuke.command(name="webhook")
    @in_guild
    async def antinuke_webhook(
        self, ctx: ElinaContext, status: str = None, *, flags: str = None
    ) -> None:
        """Prevent mass webhook creation"""
        await self._module_config(ctx, "webhook", status, flags)

    @antinuke.command(name="botadd")
    @in_guild
    async def antinuke_botadd(
        self, ctx: ElinaContext, status: str = None, *, flags: str = None
    ) -> None:
        """Prevent new bot additions"""
        await self._module_config(ctx, "botadd", status, flags)

    @antinuke.command(name="everyone")
    @in_guild
    async def antinuke_everyone(
        self, ctx: ElinaContext, status: str = None, *, flags: str = None
    ) -> None:
        """Prevent everyone mentions"""
        await self._module_config(ctx, "everyone", status, flags)

    @antinuke.command(name="prune")
    @in_guild
    async def antinuke_prune(
        self, ctx: ElinaContext, status: str = None, *, flags: str = None
    ) -> None:
        """Prevent member pruning"""
        await self._module_config(ctx, "prune", status, flags)

    @antinuke.command(name="guild")
    @in_guild
    async def antinuke_guild(
        self, ctx: ElinaContext, status: str = None, *, flags: str = None
    ) -> None:
        """Prevent server updates"""
        await self._module_config(ctx, "guild", status, flags)

    @antinuke.command(name="punishment", aliases=["punish", "do"])
    @in_guild
    async def antinuke_punishment(
        self, ctx: ElinaContext, module: str, punishment: str
    ) -> None:
        """Set the punishment for a module: strip, kick or ban."""

        module = module.lower()
        if module not in MODULES:
            await ctx.warn(f"`{module}` is not a module.")
            return

        normalized = self._normalize_punishment(punishment)
        if normalized is None:
            await ctx.warn("The punishment must be **strip**, **kick** or **ban**.")
            return

        await self.bot.settings.set(
            ctx.guild.id, f"antinuke_{module}_punishment", normalized
        )
        await ctx.approve(
            f"The punishment for **{module}** is now `{normalized}`."
        )

    @antinuke.command(name="threshold")
    @in_guild
    async def antinuke_threshold(
        self, ctx: ElinaContext, module: str, threshold: int
    ) -> None:
        """Set how many actions within the window trigger a module."""

        module = module.lower()
        if module not in MODULES:
            await ctx.warn(f"`{module}` is not a module.")
            return
        if not 1 <= threshold <= 50:
            await ctx.warn("The threshold must be between **1** and **50**.")
            return

        await self.bot.settings.set(
            ctx.guild.id, f"antinuke_{module}_threshold", threshold
        )
        await ctx.approve(
            f"The threshold for **{module}** is now `{threshold}`."
        )

    # ---------------------------------------------------------------- listeners

    @commands.Cog.listener("on_member_ban")
    async def antinuke_member_ban(
        self, guild: rum.Guild, user: rum.Member | rum.User
    ) -> None:
        await self._process(guild, "ban", rum.AuditLogAction.ban, user.id)

    @commands.Cog.listener("on_member_unban")
    async def antinuke_member_unban(
        self, guild: rum.Guild, user: rum.User
    ) -> None:
        await self._process(guild, "unban", rum.AuditLogAction.unban, user.id)

    @commands.Cog.listener("on_member_join")
    async def antinuke_bot_add(self, member: rum.Member) -> None:
        if not member.bot:
            return
        await self._process(
            member.guild, "botadd", rum.AuditLogAction.bot_add, member.id
        )

    @commands.Cog.listener("on_member_remove")
    async def antinuke_member_remove(self, member: rum.Member) -> None:
        guild = member.guild

        if await self._enabled(guild.id, "kick"):
            entries = await self._audit_entries(guild, rum.AuditLogAction.kick)
            entry = self._pick(entries, member.id)
            if entry is not None:
                await self._handle(entry, "kick")
                return

        if await self._enabled(guild.id, "prune"):
            entries = await self._audit_entries(guild, rum.AuditLogAction.member_prune)
            entry = self._pick(entries, None, require_target=False, window=5)
            if entry is not None:
                await self._handle(entry, "prune")

    @commands.Cog.listener("on_guild_channel_create")
    async def antinuke_channel_create(self, channel: rum.abc.GuildChannel) -> None:
        await self._process(
            channel.guild,
            "channel",
            rum.AuditLogAction.channel_create,
            channel.id,
        )

    @commands.Cog.listener("on_guild_channel_delete")
    async def antinuke_channel_delete(self, channel: rum.abc.GuildChannel) -> None:
        await self._process(
            channel.guild,
            "channel",
            rum.AuditLogAction.channel_delete,
            channel.id,
        )

    @commands.Cog.listener("on_guild_channel_update")
    async def antinuke_channel_update(
        self, before: rum.abc.GuildChannel, after: rum.abc.GuildChannel
    ) -> None:
        await self._process(
            after.guild,
            "channel",
            rum.AuditLogAction.channel_update,
            after.id,
        )

    @commands.Cog.listener("on_guild_role_create")
    async def antinuke_role_create(self, role: rum.Role) -> None:
        await self._process(
            role.guild, "role", rum.AuditLogAction.role_create, role.id
        )

    @commands.Cog.listener("on_guild_role_delete")
    async def antinuke_role_delete(self, role: rum.Role) -> None:
        await self._process(
            role.guild, "role", rum.AuditLogAction.role_delete, role.id
        )

    @commands.Cog.listener("on_guild_role_update")
    async def antinuke_role_update(
        self, before: rum.Role, after: rum.Role
    ) -> None:
        await self._process(
            after.guild, "role", rum.AuditLogAction.role_update, after.id
        )

    @commands.Cog.listener("on_member_update")
    async def antinuke_member_role_update(
        self, before: rum.Member, after: rum.Member
    ) -> None:
        if before.roles == after.roles:
            return
        await self._process(
            after.guild,
            "role",
            rum.AuditLogAction.member_role_update,
            after.id,
        )

    @commands.Cog.listener("on_webhooks_update")
    async def antinuke_webhook_create(self, channel: rum.abc.GuildChannel) -> None:
        guild = channel.guild
        if not await self._enabled(guild.id, "webhook"):
            return

        entries = await self._audit_entries(guild, rum.AuditLogAction.webhook_create)
        now = utcnow()
        for entry in entries:
            if entry.user is None or entry.id in self._seen:
                continue
            if (now - entry.created_at).total_seconds() > ATTRIBUTION_WINDOW:
                continue

            after = getattr(entry, "after", None)
            changed = getattr(after, "channel", None) if after is not None else None
            if changed is not None and getattr(changed, "id", None) != channel.id:
                continue

            await self._handle(entry, "webhook", channel_id=channel.id)
            return

    @commands.Cog.listener("on_guild_update")
    async def antinuke_guild_update(
        self, before: rum.Guild, after: rum.Guild
    ) -> None:
        await self._process(
            after, "guild", rum.AuditLogAction.guild_update, after.id
        )

    @commands.Cog.listener("on_message")
    async def antinuke_everyone_mention(self, message: rum.Message) -> None:
        if message.guild is None or not message.mention_everyone:
            return

        author = message.author
        if not isinstance(author, rum.Member):
            return

        guild = message.guild
        if not await self._enabled(guild.id, "everyone"):
            return
        if await self._exemption(guild, author.id) is not None:
            return

        threshold = await self._threshold(guild.id, "everyone")
        if not self._hit(guild.id, "everyone", author.id, threshold):
            return

        with suppress(rum.HTTPException, rum.Forbidden):
            await message.delete()

        await self._punish(guild, author.id, "everyone", "everyone_mention")


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Antinuke(bot))

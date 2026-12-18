from __future__ import annotations

import asyncio
import re
import time
from contextlib import suppress
from dataclasses import dataclass
from datetime import timedelta
from typing import Union

import rum
from rum.ext import commands

from src.core.context import ElinaContext
from src.core.converters import Duration
from src.core.formatting import codeblock, format_timespan, human_join, plural
from src.core.ui.embed import card

MESSAGE_WINDOW = 10  # seconds
MAX_TIMEOUT = timedelta(days=28)
MAX_WORD_LENGTH = 60
SWEEP_EVERY = 5000
PUNISHMENTS = ("delete", "warn", "timeout", "kick", "ban")

INVITE_PATTERN = re.compile(
    r"(?:https?://)?(?:www\.)?(?:discord\.gg|discord(?:app)?\.com/invite)/[a-zA-Z0-9-]+",
    re.IGNORECASE,
)
LINK_PATTERN = re.compile(r"(?:https?://|www\.)[^\s<]+", re.IGNORECASE)
CUSTOM_EMOJI_PATTERN = re.compile(r"<a?:[a-zA-Z0-9_]+:[0-9]+>")
EMOJI_PATTERN = re.compile(
    r"<a?:[a-zA-Z0-9_]+:[0-9]+>"
    r"|[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF]"
)
ZALGO_PATTERN = re.compile(
    r"[\u0300-\u036f\u0483-\u0489\u0610-\u061a\u064b-\u065f\u0670"
    r"\u06d6-\u06ed\u1ab0-\u1aff\u1dc0-\u1dff\u20d0-\u20ff\ufe20-\ufe2f]"
)
REPEATED_CHARACTER = re.compile(r"(.)\1{19,}", re.DOTALL)


def in_guild(function):
    return commands.guild_only()(function)


@dataclass(frozen=True, slots=True)
class FilterInfo:
    description: str
    aliases: tuple[str, ...] = ()
    threshold: int = 0
    threshold_label: str = ""
    duration: int = 0
    punishment: str = "delete"

    @property
    def uses_threshold(self) -> bool:
        return self.threshold > 0


FILTERS: dict[str, FilterInfo] = {
    "spam": FilterInfo(
        "Prevent members from sending messages too quickly.",
        ("antispam",),
        threshold=8,
        threshold_label="messages",
        duration=120,
        punishment="timeout",
    ),
    "caps": FilterInfo(
        "Prevent members from shouting in all caps.",
        ("capitalisation", "capitalization", "anticaps"),
        threshold=70,
        threshold_label="% uppercase",
    ),
    "invites": FilterInfo(
        "Prevent members from sending invite links.",
        ("invite", "antiinvite"),
    ),
    "links": FilterInfo(
        "Prevent members from sending links.",
        ("link", "antilink"),
    ),
    "mentions": FilterInfo(
        "Prevent members from mentioning too many people.",
        ("mention", "massmention"),
        threshold=5,
        threshold_label="mentions",
    ),
    "emojis": FilterInfo(
        "Prevent members from flooding emojis.",
        ("emoji", "emote", "emotes"),
        threshold=10,
        threshold_label="emojis",
    ),
    "stickers": FilterInfo(
        "Prevent members from sending stickers.",
        ("sticker",),
        threshold=1,
        threshold_label="stickers",
    ),
    "attachments": FilterInfo(
        "Prevent members from sending attachments.",
        ("attachment", "files", "file"),
        threshold=1,
        threshold_label="attachments",
    ),
    "words": FilterInfo(
        "Prevent members from using blacklisted words.",
        ("word", "badwords"),
    ),
    "zalgo": FilterInfo(
        "Prevent members from sending zalgo text.",
        ("glitch",),
        threshold=10,
        threshold_label="combining characters",
    ),
    "repeat": FilterInfo(
        "Prevent members from repeating the same message.",
        ("repeated", "antirepeat"),
        threshold=5,
        threshold_label="repeats",
        duration=120,
        punishment="timeout",
    ),
}

FILTER_ORDER = tuple(FILTERS)


@dataclass(slots=True)
class FilterConfig:
    enabled: bool = False
    punishment: str = "delete"
    duration: int = 0
    threshold: int = 0
    reason: str = ""


@dataclass(slots=True)
class GuildConfig:
    filters: dict[str, FilterConfig]
    exemptions: list[tuple[str, str, int]]


def resolve_filter(argument: str) -> str:
    name = argument.lower().strip()
    if name in FILTERS:
        return name
    for key, info in FILTERS.items():
        if name in info.aliases:
            return key
    raise commands.BadArgument(
        f"`{argument}` isn't a valid filter. Valid filters: "
        f"{human_join([f'`{key}`' for key in FILTERS], final='and')}."
    )


class Filter(commands.Converter):
    async def convert(self, ctx: commands.Context, argument: str) -> str:
        return resolve_filter(argument)


class Punishment(commands.Converter):
    async def convert(self, ctx: commands.Context, argument: str) -> str:
        value = argument.lower().strip()
        if value not in PUNISHMENTS:
            raise commands.BadArgument(
                f"`{argument}` isn't a valid punishment. Valid punishments: "
                f"{human_join([f'`{name}`' for name in PUNISHMENTS], final='and')}."
            )
        return value


class Automod(commands.Cog):
    """Automatic moderation for spam, invites, links and more."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._configs: dict[int, GuildConfig] = {}
        self._words_cache: dict[int, set[str]] = {}
        self._spam: dict[tuple[int, int], list[float]] = {}
        self._repeat: dict[tuple[int, int], list[tuple[float, str]]] = {}
        self._seen = 0

    # ------------------------------------------------------------------ config

    async def _load(self, guild_id: int) -> GuildConfig:
        cached = self._configs.get(guild_id)
        if cached is not None:
            return cached

        records = await self.bot.database.fetchall(
            "SELECT filter, enabled, punishment, duration, threshold, reason"
            " FROM automod_filter WHERE guild_id = ?",
            (guild_id,),
        )
        filters = {
            name: FilterConfig(
                punishment=info.punishment,
                duration=info.duration,
                threshold=info.threshold,
            )
            for name, info in FILTERS.items()
        }
        for record in records:
            if record["filter"] not in FILTERS:
                continue
            filters[record["filter"]] = FilterConfig(
                enabled=bool(record["enabled"]),
                punishment=record["punishment"],
                duration=record["duration"],
                threshold=record["threshold"],
                reason=record["reason"] or "",
            )

        exemptions = await self.bot.database.fetchall(
            "SELECT filter, entity_type, entity_id FROM automod_exempt"
            " WHERE guild_id = ?",
            (guild_id,),
        )
        config = GuildConfig(
            filters=filters,
            exemptions=[
                (record["filter"], record["entity_type"], record["entity_id"])
                for record in exemptions
            ],
        )
        self._configs[guild_id] = config
        return config

    async def _words(self, guild_id: int) -> set[str]:
        cached = self._words_cache.get(guild_id)
        if cached is not None:
            return cached

        records = await self.bot.database.fetchall(
            "SELECT word FROM automod_word WHERE guild_id = ?", (guild_id,)
        )
        words = {record["word"] for record in records}
        self._words_cache[guild_id] = words
        return words

    async def _save_filter(
        self, guild_id: int, name: str, config: FilterConfig
    ) -> None:
        await self.bot.database.execute(
            """
            INSERT INTO automod_filter
            (guild_id, filter, enabled, punishment, duration, threshold, reason)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (guild_id, filter) DO UPDATE SET
                enabled = excluded.enabled,
                punishment = excluded.punishment,
                duration = excluded.duration,
                threshold = excluded.threshold,
                reason = excluded.reason
            """,
            (
                guild_id,
                name,
                int(config.enabled),
                config.punishment,
                config.duration,
                config.threshold,
                config.reason,
            ),
        )
        self._configs.pop(guild_id, None)

    async def _current(self, guild_id: int, name: str) -> FilterConfig:
        return (await self._load(guild_id)).filters[name]

    async def _status_pages(self, guild: rum.Guild) -> list[str]:
        config = await self._load(guild.id)
        words = await self._words(guild.id)

        entries = []
        for name, info in FILTERS.items():
            current = config.filters[name]
            detail = f"`{current.punishment}`"
            if current.punishment == "timeout":
                detail += (
                    f" for `{format_timespan(timedelta(seconds=current.duration or 120))}`"
                )
            if info.uses_threshold:
                detail += f" at `{current.threshold}` {info.threshold_label}"
            entries.append(
                f"**{name.title()}**: "
                f"{'Enabled' if current.enabled else 'Disabled'} - {detail}"
            )

        log_channel = await self.bot.settings.get_int(
            guild.id, "automod_log_channel", 0
        )
        notify = (
            await self.bot.settings.get(guild.id, "automod_notify", "1") == "1"
        )
        entries.extend(
            (
                f"**Words**: `{len(words)}` blacklisted",
                f"**Exemptions**: `{len(config.exemptions)}`",
                f"**Log Channel**: {f'<#{log_channel}>' if log_channel else 'None'}",
                f"**Notifications**: {'Enabled' if notify else 'Disabled'}",
            )
        )

        per_page = 10
        return [
            "## Automod Configuration\n" + "\n".join(entries[index : index + per_page])
            for index in range(0, len(entries), per_page)
        ]

    # ------------------------------------------------------------------ checks

    def _exempt(
        self,
        config: GuildConfig,
        name: str,
        member: rum.Member,
        channel: rum.abc.GuildChannel,
    ) -> bool:
        if not config.exemptions:
            return False

        channel_ids = {channel.id}
        for attribute in ("category_id", "parent_id"):
            value = getattr(channel, attribute, None)
            if value:
                channel_ids.add(value)

        for target_filter, entity_type, entity_id in config.exemptions:
            if target_filter not in ("all", name):
                continue
            if entity_type == "member" and entity_id == member.id:
                return True
            if entity_type == "role" and any(
                role.id == entity_id for role in member.roles
            ):
                return True
            if entity_type == "channel" and entity_id in channel_ids:
                return True
        return False

    @staticmethod
    def _contains_word(content: str, word: str) -> bool:
        if not content:
            return False
        if re.fullmatch(r"[\w']+", word):
            return (
                re.search(
                    rf"(?<!\w){re.escape(word)}(?!\w)", content, re.IGNORECASE
                )
                is not None
            )
        return word in content.lower()

    def _record(
        self, guild_id: int, user_id: int, content: str, now: float
    ) -> None:
        key = (guild_id, user_id)

        history = self._spam.setdefault(key, [])
        history[:] = [stamp for stamp in history if now - stamp <= MESSAGE_WINDOW]
        history.append(now)

        normalized = " ".join(content.casefold().split())
        repeats = self._repeat.setdefault(key, [])
        repeats[:] = [
            (stamp, text)
            for stamp, text in repeats
            if now - stamp <= MESSAGE_WINDOW
        ]
        repeats.append((now, normalized))

        self._seen += 1
        if self._seen % SWEEP_EVERY == 0:
            self._sweep(now)

    def _sweep(self, now: float) -> None:
        for storage in (self._spam, self._repeat):
            for key in list(storage):
                entries = [
                    entry
                    for entry in storage[key]
                    if now - (entry[0] if isinstance(entry, tuple) else entry)
                    <= MESSAGE_WINDOW
                ]
                if entries:
                    storage[key] = entries
                else:
                    del storage[key]

    def _matches(
        self,
        message: rum.Message,
        name: str,
        config: FilterConfig,
        words: set[str],
    ) -> bool:
        content = message.content or ""
        threshold = config.threshold

        if name == "words":
            return any(self._contains_word(content, word) for word in words)
        if name == "invites":
            return bool(INVITE_PATTERN.search(content))
        if name == "links":
            return bool(LINK_PATTERN.search(content))
        if name == "mentions":
            count = (
                len(message.mentions)
                + len(message.role_mentions)
                + int(message.mention_everyone)
            )
            return count >= max(threshold, 1)
        if name == "emojis":
            return (
                len(EMOJI_PATTERN.findall(content)) >= max(threshold, 1)
            )
        if name == "stickers":
            return len(message.stickers) >= max(threshold, 1)
        if name == "attachments":
            return len(message.attachments) >= max(threshold, 1)
        if name == "caps":
            letters = [character for character in content if character.isalpha()]
            if len(letters) < 10:
                return False
            percent = sum(character.isupper() for character in letters) * 100
            return percent / len(letters) >= min(max(threshold, 1), 100)
        if name == "zalgo":
            return len(ZALGO_PATTERN.findall(content)) >= max(threshold, 1)
        if name == "spam":
            history = self._spam.get(
                (message.guild.id, message.author.id), []
            )
            return len(history) >= max(threshold, 2)
        if name == "repeat":
            if REPEATED_CHARACTER.search(content):
                return True
            history = self._repeat.get(
                (message.guild.id, message.author.id), []
            )
            normalized = " ".join(content.casefold().split())
            if not normalized:
                return False
            count = sum(1 for _, text in history if text == normalized)
            return count >= max(threshold, 2)
        return False

    # -------------------------------------------------------------- punishment

    @staticmethod
    async def _delete_later(message: rum.Message, seconds: int) -> None:
        await asyncio.sleep(seconds)
        with suppress(rum.HTTPException, rum.NotFound):
            await message.delete()

    async def _notice(self, channel: rum.abc.Messageable, text: str) -> None:
        try:
            message = await channel.send(view=card(text))
        except (rum.HTTPException, rum.Forbidden):
            return
        asyncio.create_task(self._delete_later(message, 10))

    async def _action(
        self,
        message: rum.Message,
        member: rum.Member,
        config: FilterConfig,
        reason: str,
    ) -> str | None:
        guild = message.guild
        action = config.punishment

        if action == "warn":
            await self._notice(
                message.channel, f"## Warning\n{member.mention}, {reason}"
            )
            return None

        if action == "timeout":
            if member.top_role >= guild.me.top_role:
                return "I can't timeout that member because of role hierarchy."
            duration = min(
                timedelta(seconds=config.duration or 120), MAX_TIMEOUT
            )
            try:
                await member.timeout_for(duration, reason=reason)
            except (rum.HTTPException, rum.Forbidden):
                return "I couldn't timeout that member."
            return None

        if action in ("kick", "ban"):
            if member.top_role >= guild.me.top_role:
                return f"I can't {action} that member because of role hierarchy."
            try:
                if action == "kick":
                    await member.kick(reason=reason)
                else:
                    await member.ban(reason=reason)
            except (rum.HTTPException, rum.Forbidden):
                return f"I couldn't {action} that member."
        return None

    async def _log(
        self,
        message: rum.Message,
        member: rum.Member,
        name: str,
        config: FilterConfig,
        note: str | None,
    ) -> None:
        channel_id = await self.bot.settings.get_int(
            message.guild.id, "automod_log_channel", 0
        )
        if not channel_id:
            return
        channel = message.guild.get_channel(channel_id)
        if channel is None:
            return

        content = (message.content or "").replace("```", "'''")
        if len(content) > 400:
            content = content[:400] + "..."
        if not content:
            content = "[no text content]"

        punishment = f"`{config.punishment}`"
        if config.punishment == "timeout":
            punishment += (
                f" for `{format_timespan(timedelta(seconds=config.duration or 120))}`"
            )
        reason = config.reason or f"Automod: {name}"

        text = (
            f"## Automod | {name.title()}\n"
            f"**Member**: {member} (`{member.id}`)\n"
            f"**Channel**: {message.channel.mention}\n"
            f"**Punishment**: {punishment}\n"
            f"**Reason**: {reason}\n"
            f"**Content**:\n{codeblock(content)}"
        )
        if note:
            text += f"\n**Note**: {note}"

        with suppress(rum.HTTPException, rum.Forbidden):
            await channel.send(view=card(text))

    async def _notify(
        self,
        guild: rum.Guild,
        member: rum.Member,
        name: str,
        config: FilterConfig,
        reason: str,
    ) -> None:
        lines = [
            "## Automod",
            f"**Server**: {guild.name}",
            f"**Filter**: {name.title()}",
            f"**Punishment**: {config.punishment.title()}",
            f"**Reason**: {reason}",
        ]
        if config.punishment == "timeout":
            lines.append(
                f"**Duration**: {format_timespan(timedelta(seconds=config.duration or 120))}"
            )

        with suppress(rum.HTTPException, rum.Forbidden):
            await member.send(view=card("\n".join(lines)))

    async def _punish(
        self,
        message: rum.Message,
        member: rum.Member,
        name: str,
        config: FilterConfig,
    ) -> None:
        reason = config.reason or f"Automod: {name}"

        with suppress(rum.HTTPException, rum.Forbidden, rum.NotFound):
            await message.delete()

        note = await self._action(message, member, config, reason)

        await self._log(message, member, name, config, note)

        notify = (
            await self.bot.settings.get(message.guild.id, "automod_notify", "1")
            == "1"
        )
        if notify and config.punishment != "delete":
            await self._notify(message.guild, member, name, config, reason)

        if name in ("spam", "repeat"):
            self._spam.pop((message.guild.id, member.id), None)
            self._repeat.pop((message.guild.id, member.id), None)

    # ------------------------------------------------------------------ events

    @commands.Cog.listener("on_message")
    async def automod_listener(self, message: rum.Message) -> None:
        if message.guild is None or message.author.bot:
            return
        if self.bot.user is not None and message.author.id == self.bot.user.id:
            return
        if not message.content and not message.stickers and not message.attachments:
            return

        member = message.author
        if not isinstance(member, rum.Member):
            member = message.guild.get_member(member.id)
            if member is None:
                return

        if member.id == message.guild.owner_id:
            return

        config = await self._load(message.guild.id)
        active = [name for name in FILTER_ORDER if config.filters[name].enabled]
        if not active:
            return

        content = message.content or ""
        if content:
            prefixes = await self.bot.get_prefix(message)
            for prefix in prefixes:
                if not prefix or not content.startswith(prefix):
                    continue
                invoker = content[len(prefix) :].split(maxsplit=1)
                if invoker and self.bot.get_command(invoker[0]) is not None:
                    return

        if "spam" in active or "repeat" in active:
            self._record(
                message.guild.id, member.id, content, time.monotonic()
            )

        words = await self._words(message.guild.id) if "words" in active else set()

        for name in FILTER_ORDER:
            current = config.filters[name]
            if not current.enabled:
                continue
            if self._exempt(config, name, member, message.channel):
                continue
            if self._matches(message, name, current, words):
                await self._punish(message, member, name, current)
                return

    # ----------------------------------------------------------------- commands

    @commands.group(name="automod", aliases=["am"], invoke_without_command=True)
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def automod(self, ctx: ElinaContext) -> None:
        """Manage automod settings for your server."""
        await ctx.paginate(await self._status_pages(ctx.guild))

    @automod.command(name="status", aliases=["view", "show", "settings"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def automod_status(self, ctx: ElinaContext) -> None:
        """View the automod configuration for this server."""
        await ctx.paginate(await self._status_pages(ctx.guild))

    @automod.command(name="filters", aliases=["features"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def automod_filters(self, ctx: ElinaContext) -> None:
        """View every available filter."""

        entries = [
            f"**{name}**: {info.description}"
            + (f" Aliases: {', '.join(f'`{alias}`' for alias in info.aliases)}." if info.aliases else "")
            for name, info in FILTERS.items()
        ]
        await ctx.paginate(
            [
                "## Automod Filters\n"
                + "\n".join(entries[index : index + 6])
                for index in range(0, len(entries), 6)
            ]
        )

    @automod.command(name="enable", aliases=["on"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def automod_enable(self, ctx: ElinaContext, name: Filter) -> None:
        """Enable protection against a filter."""

        config = await self._current(ctx.guild.id, name)
        if config.enabled:
            await ctx.warn(f"Automod **{name}** is already enabled.")
            return

        config.enabled = True
        await self._save_filter(ctx.guild.id, name, config)
        await ctx.approve(f"Automod **{name}** has been enabled.")

    @automod.command(name="disable", aliases=["off"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def automod_disable(self, ctx: ElinaContext, name: Filter) -> None:
        """Disable protection against a filter."""

        config = await self._current(ctx.guild.id, name)
        if not config.enabled:
            await ctx.warn(f"Automod **{name}** is not enabled.")
            return

        config.enabled = False
        await self._save_filter(ctx.guild.id, name, config)
        await ctx.approve(f"Automod **{name}** has been disabled.")

    @automod.command(name="punishment", aliases=["punish", "action"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def automod_punishment(
        self,
        ctx: ElinaContext,
        name: Filter,
        punishment: Punishment,
        duration: Duration() = None,
    ) -> None:
        """Set what happens to members who trigger a filter."""

        config = await self._current(ctx.guild.id, name)
        config.punishment = punishment
        if duration is not None:
            config.duration = int(duration.total_seconds())
        elif punishment == "timeout" and not config.duration:
            config.duration = 120

        await self._save_filter(ctx.guild.id, name, config)

        text = f"Punishment for **{name}** is now `{punishment}`"
        if punishment == "timeout":
            text += (
                f" for **{format_timespan(timedelta(seconds=config.duration))}**"
            )
        await ctx.approve(text + ".")

    @automod.command(name="threshold", aliases=["limit", "rate"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def automod_threshold(
        self, ctx: ElinaContext, name: Filter, threshold: int
    ) -> None:
        """Set the limit a filter triggers at."""

        info = FILTERS[name]
        if threshold < 0:
            await ctx.warn("The threshold can't be negative.")
            return
        if name == "caps" and threshold > 100:
            await ctx.warn("The caps threshold is a percentage, so it can't exceed **100**.")
            return

        config = await self._current(ctx.guild.id, name)
        config.threshold = threshold
        await self._save_filter(ctx.guild.id, name, config)

        label = info.threshold_label or "trigger"
        await ctx.approve(
            f"The **{name}** threshold is now **{threshold}** {label}."
        )

    @automod.command(name="reason", aliases=["message", "msg"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def automod_reason(
        self, ctx: ElinaContext, name: Filter, *, reason: str = None
    ) -> None:
        """Set the reason shown when a filter triggers. Use `remove` to clear it."""

        config = await self._current(ctx.guild.id, name)
        if reason is None:
            await ctx.approve(
                f"The **{name}** reason is "
                + (f"`{config.reason}`." if config.reason else "not set.")
            )
            return

        if reason.lower() in ("remove", "reset", "clear", "none"):
            config.reason = ""
            message = f"The **{name}** reason has been cleared."
        else:
            config.reason = reason
            message = f"The **{name}** reason is now `{reason}`."

        await self._save_filter(ctx.guild.id, name, config)
        await ctx.approve(message)

    @automod.command(name="notify", aliases=["dm", "notifications"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def automod_notify(self, ctx: ElinaContext, state: str = None) -> None:
        """Toggle whether punished members are notified."""

        current = (
            await self.bot.settings.get(ctx.guild.id, "automod_notify", "1")
            == "1"
        )
        if state is None:
            await ctx.approve(
                f"Punishment notifications are **{'enabled' if current else 'disabled'}**."
            )
            return

        option = state.lower()
        if option in ("on", "enable", "enabled", "yes", "true", "1"):
            await self.bot.settings.set(ctx.guild.id, "automod_notify", 1)
            await ctx.approve(
                "Enabled punishment messages for the automod system."
            )
        elif option in ("off", "disable", "disabled", "no", "false", "0"):
            await self.bot.settings.set(ctx.guild.id, "automod_notify", 0)
            await ctx.approve(
                "Disabled punishment messages for the automod system."
            )
        else:
            await ctx.warn("Invalid option. Valid options are: `on` & `off`.")

    @automod.group(
        name="logs", aliases=["log", "logging"], invoke_without_command=True
    )
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def automod_logs(
        self, ctx: ElinaContext, channel: rum.TextChannel = None
    ) -> None:
        """Set the channel automod actions are logged to."""

        if channel is None:
            current = await self.bot.settings.get_int(
                ctx.guild.id, "automod_log_channel", 0
            )
            if not current:
                await ctx.warn("No **automod log channel** is configured.")
                return
            await ctx.approve(f"Automod actions are logged to <#{current}>.")
            return

        await self.bot.settings.set(
            ctx.guild.id, "automod_log_channel", channel.id
        )
        await ctx.approve(
            f"Automod actions will now be logged to {channel.mention}."
        )

    @automod_logs.command(name="remove", aliases=["off", "reset"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def automod_logs_remove(self, ctx: ElinaContext) -> None:
        """Stop logging automod actions."""

        await self.bot.settings.remove(ctx.guild.id, "automod_log_channel")
        await ctx.approve("Automod logging has been disabled.")

    @automod.command(name="reset", aliases=["clear"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def automod_reset(self, ctx: ElinaContext) -> None:
        """Reset every automod setting in this server."""

        if not await ctx.yes_no(
            "Are you sure you want to reset **every** automod setting?"
        ):
            return

        for table in ("automod_filter", "automod_exempt", "automod_word"):
            await self.bot.database.execute(
                f"DELETE FROM {table} WHERE guild_id = ?", (ctx.guild.id,)
            )
        await self.bot.settings.remove(ctx.guild.id, "automod_log_channel")
        await self.bot.settings.remove(ctx.guild.id, "automod_notify")

        self._configs.pop(ctx.guild.id, None)
        self._words_cache.pop(ctx.guild.id, None)
        await ctx.approve("Automod has been reset.")

    # ------------------------------------------------------------------ ignore

    @automod.group(
        name="ignore",
        aliases=["exempt", "whitelist"],
        invoke_without_command=True,
    )
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def automod_ignore(self, ctx: ElinaContext) -> None:
        """Manage ignored channels, roles and members."""
        await ctx.send_group_help(ctx.command)

    @automod_ignore.command(name="add")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def automod_ignore_add(
        self,
        ctx: ElinaContext,
        target: Union[
            rum.TextChannel, rum.CategoryChannel, rum.Role, rum.Member
        ],
        name: Filter = None,
    ) -> None:
        """Add a member, role or channel to a filter's whitelist."""

        name = name or "all"
        entity_type, entity_id = self._entity(target)
        record = await self.bot.database.fetchone(
            "SELECT entity_id FROM automod_exempt"
            " WHERE guild_id = ? AND filter = ? AND entity_type = ? AND entity_id = ?",
            (ctx.guild.id, name, entity_type, entity_id),
        )
        if record is not None:
            await ctx.warn(
                f"{target.mention} is **already** ignored by **{name}**."
            )
            return

        await self.bot.database.execute(
            "INSERT INTO automod_exempt (guild_id, filter, entity_type, entity_id)"
            " VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
            (ctx.guild.id, name, entity_type, entity_id),
        )
        self._configs.pop(ctx.guild.id, None)
        await ctx.approve(f"{target.mention} is now ignored by **{name}**.")

    @automod_ignore.command(name="remove", aliases=["rm", "delete", "del"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def automod_ignore_remove(
        self,
        ctx: ElinaContext,
        target: Union[
            rum.TextChannel, rum.CategoryChannel, rum.Role, rum.Member
        ],
        name: Filter = None,
    ) -> None:
        """Remove a member, role or channel from a filter's whitelist."""

        name = name or "all"
        entity_type, entity_id = self._entity(target)
        record = await self.bot.database.fetchone(
            "SELECT entity_id FROM automod_exempt"
            " WHERE guild_id = ? AND filter = ? AND entity_type = ? AND entity_id = ?",
            (ctx.guild.id, name, entity_type, entity_id),
        )
        if record is None:
            await ctx.warn(f"{target.mention} is **not** ignored by **{name}**.")
            return

        await self.bot.database.execute(
            "DELETE FROM automod_exempt"
            " WHERE guild_id = ? AND filter = ? AND entity_type = ? AND entity_id = ?",
            (ctx.guild.id, name, entity_type, entity_id),
        )
        self._configs.pop(ctx.guild.id, None)
        await ctx.approve(f"{target.mention} is no longer ignored by **{name}**.")

    @automod_ignore.command(name="list", aliases=["ls"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def automod_ignore_list(
        self, ctx: ElinaContext, name: Filter = None
    ) -> None:
        """List ignored members, channels and roles."""

        if name is None:
            records = await self.bot.database.fetchall(
                "SELECT filter, entity_type, entity_id FROM automod_exempt"
                " WHERE guild_id = ? ORDER BY filter, entity_type, entity_id",
                (ctx.guild.id,),
            )
        else:
            records = await self.bot.database.fetchall(
                "SELECT filter, entity_type, entity_id FROM automod_exempt"
                " WHERE guild_id = ? AND filter = ? ORDER BY entity_type, entity_id",
                (ctx.guild.id, name),
            )

        if not records:
            await ctx.warn("No ignored members, channels or roles found.")
            return

        entries = [
            f"{self._mention(ctx.guild, record['entity_type'], record['entity_id'])}"
            f" (`{record['entity_id']}`) - `{record['filter']}`"
            for record in records
        ]
        await ctx.paginate(
            [
                "## Automod Exemptions\n"
                + "\n".join(entries[index : index + 10])
                for index in range(0, len(entries), 10)
            ]
        )

    @automod_ignore.command(name="clear", aliases=["reset"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def automod_ignore_clear(
        self, ctx: ElinaContext, name: Filter = None
    ) -> None:
        """Remove every exemption for a filter."""

        scope = f"**{name}**" if name else "**every filter**"
        if not await ctx.yes_no(f"Remove every exemption for {scope}?"):
            return

        if name is None:
            await self.bot.database.execute(
                "DELETE FROM automod_exempt WHERE guild_id = ?",
                (ctx.guild.id,),
            )
        else:
            await self.bot.database.execute(
                "DELETE FROM automod_exempt WHERE guild_id = ? AND filter = ?",
                (ctx.guild.id, name),
            )
        self._configs.pop(ctx.guild.id, None)
        await ctx.approve(f"Removed every exemption for {scope}.")

    @staticmethod
    def _entity(target) -> tuple[str, int]:
        if isinstance(target, rum.Role):
            return "role", target.id
        if isinstance(target, (rum.TextChannel, rum.CategoryChannel)):
            return "channel", target.id
        return "member", target.id

    @staticmethod
    def _mention(guild: rum.Guild, entity_type: str, entity_id: int) -> str:
        if entity_type == "member":
            entity = guild.get_member(entity_id)
            return entity.mention if entity else f"<@{entity_id}>"
        if entity_type == "role":
            entity = guild.get_role(entity_id)
            return entity.mention if entity else f"<@&{entity_id}>"
        entity = guild.get_channel(entity_id)
        return entity.mention if entity else f"<#{entity_id}>"

    # ------------------------------------------------------------------- words

    @automod.group(
        name="words", aliases=["word"], invoke_without_command=True
    )
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def automod_words(self, ctx: ElinaContext) -> None:
        """Prevent members from using blacklisted words."""
        await ctx.send_group_help(ctx.command)

    @automod_words.command(name="add", aliases=["create"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def automod_words_add(
        self, ctx: ElinaContext, *, word: str
    ) -> None:
        """Add a blacklisted word."""

        word = word.strip().lower()
        if not word:
            await ctx.warn("You need to provide a word.")
            return
        if len(word) > MAX_WORD_LENGTH:
            await ctx.warn(
                f"Words must be at most **{MAX_WORD_LENGTH}** characters."
            )
            return

        record = await self.bot.database.fetchone(
            "SELECT word FROM automod_word WHERE guild_id = ? AND word = ?",
            (ctx.guild.id, word),
        )
        if record is not None:
            await ctx.warn(f"Word `{word}` is already blacklisted.")
            return

        await self.bot.database.execute(
            "INSERT INTO automod_word (guild_id, word) VALUES (?, ?)",
            (ctx.guild.id, word),
        )
        self._words_cache.pop(ctx.guild.id, None)
        await ctx.approve(f"Word `{word}` has been blacklisted.")

    @automod_words.command(name="remove", aliases=["rm", "delete", "del"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def automod_words_remove(
        self, ctx: ElinaContext, *, word: str
    ) -> None:
        """Remove a blacklisted word."""

        word = word.strip().lower()
        record = await self.bot.database.fetchone(
            "SELECT word FROM automod_word WHERE guild_id = ? AND word = ?",
            (ctx.guild.id, word),
        )
        if record is None:
            await ctx.warn(f"Word `{word}` is not blacklisted.")
            return

        await self.bot.database.execute(
            "DELETE FROM automod_word WHERE guild_id = ? AND word = ?",
            (ctx.guild.id, word),
        )
        self._words_cache.pop(ctx.guild.id, None)
        await ctx.approve(f"Word `{word}` has been removed from blacklist.")

    @automod_words.command(name="list", aliases=["ls"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def automod_words_list(self, ctx: ElinaContext) -> None:
        """List blacklisted words."""

        words = sorted(await self._words(ctx.guild.id))
        if not words:
            await ctx.warn("No blacklisted words found.")
            return

        entries = [f"`{word}`" for word in words]
        await ctx.paginate(
            [
                "## Blacklisted Words\n"
                + "\n".join(entries[index : index + 15])
                for index in range(0, len(entries), 15)
            ]
        )

    @automod_words.command(name="clear", aliases=["reset"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def automod_words_clear(self, ctx: ElinaContext) -> None:
        """Clear all blacklisted words."""

        words = await self._words(ctx.guild.id)
        if not words:
            await ctx.warn("No blacklisted words found.")
            return

        await self.bot.database.execute(
            "DELETE FROM automod_word WHERE guild_id = ?", (ctx.guild.id,)
        )
        self._words_cache.pop(ctx.guild.id, None)
        await ctx.approve(
            f"Cleared {plural(len(words), 'blacklisted word')}."
        )


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Automod(bot))

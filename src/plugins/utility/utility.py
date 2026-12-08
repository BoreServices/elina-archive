from __future__ import annotations

import asyncio
import calendar
import random
import re
import time
import unicodedata
import zlib
from collections import defaultdict, deque
from contextlib import suppress
from datetime import date, datetime, time as dt_time, timedelta, timezone
from zoneinfo import ZoneInfo, available_timezones

import rum
from loguru import logger
from rum import ui
from rum.ext import commands
from rum.utils import format_dt, utcnow

from src.core.context import ElinaContext
from src.core.converters import Duration, MemberOrUser
from src.core.formatting import plural
from src.core.ui.embed import card, container

SNIPE_CACHE_SIZE = 50
ENTRIES_PER_PAGE = 10
HIGHLIGHT_COOLDOWN = 30
MAX_REMINDERS = 3
MAX_NOTIFICATIONS = 25
REMINDER_INTERVAL = 30
GIVEAWAY_INTERVAL = 15
INVITE_PATTERN = re.compile(
    r"(?:(?:https?://)?(?:www)?discord(?:app)?\.(?:(?:com|gg)/invite/[a-z0-9-_]+)|(?:https?://)?(?:www)?discord\.gg/[a-z0-9-_]+)",
    re.IGNORECASE,
)

MONTH_NAMES: dict[int, str] = {
    index: name for index, name in enumerate(calendar.month_name) if index
}
MONTH_LOOKUP: dict[str, int] = {}
for _index, _name in MONTH_NAMES.items():
    MONTH_LOOKUP[_name.lower()] = _index
    MONTH_LOOKUP[_name.lower()[:3]] = _index


def in_guild(function):
    return commands.guild_only()(function)


def timestamp() -> int:
    return int(time.time())


def relative(value: int | datetime) -> str:
    moment = (
        datetime.fromtimestamp(value, timezone.utc)
        if isinstance(value, int)
        else value
    )
    return format_dt(moment, "R")


def shorten(text: str, width: int = 200) -> str:
    text = " ".join(text.split())
    return text if len(text) <= width else f"{text[: width - 2]}.."


def ordinal(value: int) -> str:
    if 11 <= value % 100 <= 13:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(value % 10, "th")
    return f"{value}{suffix}"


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


def pages(
    title: str, entries: list[str], per_page: int = ENTRIES_PER_PAGE
) -> list[str]:
    if not entries:
        return [f"## {title}\nNothing to show."]
    return [
        f"## {title}\n" + "\n".join(entries[index : index + per_page])
        for index in range(0, len(entries), per_page)
    ]


async def listing(ctx: ElinaContext, title: str, entries: list[str]) -> None:
    if not entries:
        await ctx.warn(f"No **{title.lower()}** found.")
        return

    built = pages(title, entries)
    if len(built) == 1:
        await ctx.show(card(built[0]))
    else:
        await ctx.paginate(built)


def _birthday_date(year: int, month: int, day: int) -> date:
    try:
        return date(year, month, day)
    except ValueError:
        # February 29th on a non-leap year.
        return date(year, month, 28)


def next_birthday(today: date, month: int, day: int) -> date:
    for year in (today.year, today.year + 1):
        candidate = _birthday_date(year, month, day)
        if candidate >= today:
            return candidate
    return _birthday_date(today.year + 2, month, day)


def parse_birthday(text: str) -> tuple[int, int] | None:
    cleaned = " ".join(text.lower().replace(",", " ").split())

    month: int | None = None
    day: int | None = None

    match = re.fullmatch(r"([a-z]+)\.?\s+(\d{1,2})(?:\s+\d{2,4})?", cleaned)
    if match and match.group(1) in MONTH_LOOKUP:
        month, day = MONTH_LOOKUP[match.group(1)], int(match.group(2))
    else:
        match = re.fullmatch(r"(\d{1,2})\s+([a-z]+)\.?(?:\s+\d{2,4})?", cleaned)
        if match and match.group(2) in MONTH_LOOKUP:
            month, day = MONTH_LOOKUP[match.group(2)], int(match.group(1))
        else:
            match = re.fullmatch(r"\d{4}[-/](\d{1,2})[-/](\d{1,2})", cleaned)
            if match:
                month, day = int(match.group(1)), int(match.group(2))
            else:
                match = re.fullmatch(
                    r"(\d{1,2})[-/ ](\d{1,2})(?:[-/ ]\d{2,4})?", cleaned
                )
                if match:
                    first, second = int(match.group(1)), int(match.group(2))
                    if first > 12 >= second:
                        day, month = first, second
                    elif second > 12 >= first:
                        month, day = first, second
                    elif first <= 12 and second <= 12:
                        month, day = first, second

    if month is None or day is None:
        return None

    try:
        last_day = calendar.monthrange(2000, month)[1]
    except ValueError:
        return None

    if not 1 <= day <= last_day:
        return None

    return month, day


def _rank_timezone(name: str) -> tuple[int, int, str]:
    return name.count("/"), len(name), name


def resolve_timezone(text: str) -> tuple[str | None, list[str]]:
    text = text.strip()
    if not text:
        return None, []

    names = available_timezones()
    lowered = {name.lower(): name for name in names}

    direct = text.lower().replace(" ", "_")
    if direct in lowered:
        return lowered[direct], []

    needle = text.lower().replace(" ", "_").replace("-", "_")

    city = sorted(
        (name for name in names if name.lower().split("/")[-1] == needle),
        key=_rank_timezone,
    )
    if city:
        return city[0], city[1:6]

    partial = sorted(
        (name for name in names if needle in name.lower().replace("_", " ")),
        key=_rank_timezone,
    )
    if partial:
        return partial[0], partial[1:6]

    return None, []


def _decode_png(data: bytes) -> list[tuple[int, int, int, int]]:
    """Decode a non-interlaced, 8-bit PNG into RGBA pixels using the stdlib."""

    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("That isn't a PNG image.")

    position = 8
    width = height = depth = color_type = interlace = None
    palette: list[tuple[int, int, int]] = []
    compressed = bytearray()

    while position < len(data):
        length = int.from_bytes(data[position : position + 4], "big")
        position += 4
        kind = data[position : position + 4]
        position += 4
        chunk = data[position : position + length]
        position += length + 4

        if kind == b"IHDR":
            width = int.from_bytes(chunk[0:4], "big")
            height = int.from_bytes(chunk[4:8], "big")
            depth = chunk[8]
            color_type = chunk[9]
            interlace = chunk[12]
        elif kind == b"PLTE":
            palette = [
                (chunk[index], chunk[index + 1], chunk[index + 2])
                for index in range(0, len(chunk), 3)
            ]
        elif kind == b"IDAT":
            compressed.extend(chunk)
        elif kind == b"IEND":
            break

    if width is None or height is None or depth != 8:
        raise ValueError("Only 8-bit PNG images are supported.")
    if interlace:
        raise ValueError("Interlaced PNG images are not supported.")
    if color_type not in (0, 2, 3, 4, 6):
        raise ValueError("Unsupported PNG colour type.")

    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color_type]
    stride = width * channels
    raw = zlib.decompress(bytes(compressed))

    pixels: list[tuple[int, int, int, int]] = []
    previous = bytearray(stride)
    offset = 0

    for _ in range(height):
        filter_type = raw[offset]
        offset += 1
        line = bytearray(raw[offset : offset + stride])
        offset += stride

        if filter_type == 1:
            for index in range(channels, stride):
                line[index] = (line[index] + line[index - channels]) & 0xFF
        elif filter_type == 2:
            for index in range(stride):
                line[index] = (line[index] + previous[index]) & 0xFF
        elif filter_type == 3:
            for index in range(stride):
                left = line[index - channels] if index >= channels else 0
                line[index] = (line[index] + ((left + previous[index]) >> 1)) & 0xFF
        elif filter_type == 4:
            for index in range(stride):
                left = line[index - channels] if index >= channels else 0
                above = previous[index]
                corner = previous[index - channels] if index >= channels else 0
                guess = left + above - corner
                pa, pb, pc = (
                    abs(guess - left),
                    abs(guess - above),
                    abs(guess - corner),
                )
                predictor = (
                    left if (pa <= pb and pa <= pc) else (above if pb <= pc else corner)
                )
                line[index] = (line[index] + predictor) & 0xFF
        elif filter_type != 0:
            raise ValueError("Corrupt PNG image.")

        for column in range(width):
            index = column * channels
            if color_type == 0:
                value = line[index]
                pixels.append((value, value, value, 255))
            elif color_type == 2:
                pixels.append((line[index], line[index + 1], line[index + 2], 255))
            elif color_type == 3:
                red, green, blue = palette[line[index]]
                pixels.append((red, green, blue, 255))
            elif color_type == 4:
                value, alpha = line[index], line[index + 1]
                pixels.append((value, value, value, alpha))
            else:
                pixels.append(
                    (line[index], line[index + 1], line[index + 2], line[index + 3])
                )

        previous = line

    return pixels


def _dominant_colour(pixels: list[tuple[int, int, int, int]]) -> rum.Colour:
    counts: dict[tuple[int, int, int], int] = {}
    totals: dict[tuple[int, int, int], list[int]] = {}

    for red, green, blue, alpha in pixels:
        if alpha < 128:
            continue

        key = (red // 16, green // 16, blue // 16)
        counts[key] = counts.get(key, 0) + 1
        total = totals.setdefault(key, [0, 0, 0])
        total[0] += red
        total[1] += green
        total[2] += blue

    if not counts:
        return rum.Colour(0)

    key = max(counts, key=counts.get)
    red, green, blue = (value // counts[key] for value in totals[key])
    return rum.Colour.from_rgb(red, green, blue)


class Background:
    """Small helper that runs a coroutine on an interval while the bot is up."""

    interval: int = REMINDER_INTERVAL
    _task: asyncio.Task | None = None

    async def run_once(self) -> None:
        raise NotImplementedError

    def start_tasks(self) -> None:
        if self._task is not None:
            return

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        self._task = loop.create_task(self._run())

    def cog_unload(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None

    async def _run(self) -> None:
        await self.bot.wait_until_ready()
        while not self.bot.is_closed():
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001 - keep the loop alive
                logger.opt(exception=error).error(
                    f"{type(self).__name__} background task failed"
                )
            await asyncio.sleep(self.interval)


class Utility(commands.Cog):
    """Utility commands to enhance functionality."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._afk_mentions: dict[tuple[int, int], float] = {}
        self._highlight_cooldowns: dict[tuple[int, int], float] = {}

    # -------------------------------------------------------------------- afk

    @commands.command(name="afk", aliases=["away"], usage="[status]")
    async def afk(self, ctx: ElinaContext, *, status: str = "AFK") -> None:
        """Set an AFK status."""

        await self.bot.database.execute(
            """
            INSERT INTO utility_afk (user_id, status, left_at)
            VALUES (?, ?, ?)
            ON CONFLICT (user_id)
            DO UPDATE SET status = excluded.status, left_at = excluded.left_at
            """,
            (ctx.author.id, status, timestamp()),
        )
        await ctx.approve(f"You're now **AFK** with the status **{status}**.")

    @commands.Cog.listener("on_message")
    async def afk_listener(self, message: rum.Message) -> None:
        if message.guild is None or message.author.bot:
            return

        context = await self.bot.get_context(message)
        if context.valid:
            return

        record = await self.bot.database.fetchone(
            "SELECT status, left_at FROM utility_afk WHERE user_id = ?",
            (message.author.id,),
        )
        if record is not None:
            await self.bot.database.execute(
                "DELETE FROM utility_afk WHERE user_id = ?", (message.author.id,)
            )
            with suppress(rum.HTTPException, rum.Forbidden):
                await message.reply(
                    view=card(
                        f"## Welcome back\nYou left {relative(record['left_at'])}."
                    ),
                    mention_author=False,
                )

        if len(message.mentions) != 1:
            return

        user = message.mentions[0]
        key = (message.channel.id, user.id)
        now = time.monotonic()
        if now - self._afk_mentions.get(key, 0.0) < 60:
            return

        record = await self.bot.database.fetchone(
            "SELECT status, left_at FROM utility_afk WHERE user_id = ?", (user.id,)
        )
        if record is None:
            return

        self._afk_mentions[key] = now
        with suppress(rum.HTTPException, rum.Forbidden):
            await message.reply(
                view=card(
                    f"## {user.display_name} is AFK\n"
                    f"**Status**: {record['status']}\n"
                    f"**Since**: {relative(record['left_at'])}"
                ),
                mention_author=False,
            )

    # --------------------------------------------------------------- charinfo

    @commands.command(name="charinfo", aliases=["char"], usage="<characters>")
    async def charinfo(self, ctx: ElinaContext, *, characters: str) -> None:
        """View unicode characters."""

        def to_string(char: str) -> str:
            digit = f"{ord(char):x}"
            name = unicodedata.name(char, "Unknown")
            return (
                f"[`\\U{digit:>08}`]"
                f"(http://www.fileformat.info/info/unicode/char/{digit}): {name}"
            )

        entries = [to_string(char) for char in characters[:100]]
        await ctx.paginate(pages("Character Information", entries, 5))

    # --------------------------------------------------------------- dominant

    @commands.command(name="dominant", aliases=["dom", "hex"], usage="[attachment]")
    async def dominant(
        self, ctx: ElinaContext, attachment: rum.Attachment = None
    ) -> None:
        """Extract the dominant color from a PNG image."""

        attachment = attachment or (
            ctx.message.attachments[0] if ctx.message.attachments else None
        )
        if attachment is None:
            await ctx.warn("You must provide a PNG image attachment!")
            return

        if attachment.content_type and not attachment.content_type.startswith(
            "image/"
        ):
            await ctx.warn("The attachment must be an image!")
            return

        try:
            pixels = _decode_png(await attachment.read())
        except (ValueError, zlib.error, IndexError) as error:
            await ctx.warn(str(error) or "Failed to decode that image.")
            return

        colour = _dominant_colour(pixels)
        red, green, blue = colour.to_rgb()
        await ctx.approve(
            f"The dominant color is **{str(colour).upper()}** "
            f"(`{red}, {green}, {blue}`)"
        )

    # --------------------------------------------------------------- birthday

    @commands.group(
        name="birthday",
        aliases=["bday", "bd"],
        invoke_without_command=True,
        usage="[member]",
    )
    async def birthday(
        self, ctx: ElinaContext, member: MemberOrUser = None
    ) -> None:
        """View your birthday."""

        member = member or ctx.author
        record = await self.bot.database.fetchone(
            "SELECT month, day FROM utility_birthday WHERE user_id = ?",
            (member.id,),
        )
        if record is None:
            if member.id == ctx.author.id:
                await ctx.warn(
                    "You haven't set your birthday yet!"
                    f"\n> Use `{ctx.clean_prefix}birthday set <date>` to set it."
                )
            else:
                await ctx.warn(f"**{member}** hasn't set their birthday yet!")
            return

        today = utcnow().date()
        upcoming = next_birthday(today, record["month"], record["day"])
        days = (upcoming - today).days

        if days == 0:
            phrase = "**today**, happy birthday! 🎊"
        elif days == 1:
            phrase = "**tomorrow**, happy early birthday! 🎊"
        else:
            moment = datetime.combine(
                upcoming, dt_time.min, tzinfo=timezone.utc
            )
            phrase = (
                f"**{MONTH_NAMES[record['month']]} {ordinal(record['day'])}**, "
                f"that's {format_dt(moment, 'R')}"
            )

        if member.id == ctx.author.id:
            await ctx.approve(f"Your birthday is {phrase}")
        else:
            await ctx.approve(f"**{member}**'s birthday is {phrase}")

    @birthday.command(name="set", usage="<date>")
    async def birthday_set(self, ctx: ElinaContext, *, value: str) -> None:
        """Set your birthday. Dates look like `jan 13` or `01/13`."""

        parsed = parse_birthday(value)
        if parsed is None:
            await ctx.warn(f"Date not found for **{value}**.")
            return

        month, day = parsed
        await self.bot.database.execute(
            """
            INSERT INTO utility_birthday (user_id, month, day)
            VALUES (?, ?, ?)
            ON CONFLICT (user_id)
            DO UPDATE SET month = excluded.month, day = excluded.day
            """,
            (ctx.author.id, month, day),
        )
        await ctx.approve(
            f"Your birthday has been set to **{MONTH_NAMES[month]} {ordinal(day)}**."
        )

    # --------------------------------------------------------------- timezone

    @commands.group(
        name="timezone",
        aliases=["time", "tz"],
        invoke_without_command=True,
        usage="[member]",
    )
    async def timezone(
        self, ctx: ElinaContext, member: MemberOrUser = None
    ) -> None:
        """View your local time."""

        target = member or ctx.author
        record = await self.bot.database.fetchone(
            "SELECT timezone FROM utility_timezone WHERE user_id = ?",
            (target.id,),
        )
        if record is None:
            if target.id == ctx.author.id:
                await ctx.warn(
                    "You haven't set your timezone yet!"
                    f"\n> Use `{ctx.clean_prefix}timezone set <location>` to set it."
                )
            else:
                await ctx.warn(f"**{target}** hasn't set their timezone yet!")
            return

        try:
            zone = ZoneInfo(record["timezone"])
        except Exception:  # noqa: BLE001 - invalid stored value
            await ctx.warn(f"**{target}** has an invalid timezone stored.")
            return

        moment = utcnow().astimezone(zone)
        target_text = "for you" if target.id == ctx.author.id else f"for {target.mention}"
        await ctx.approve(
            f"It's currently **{moment.strftime('%B %d, %I:%M %p')}** {target_text}."
        )

    @timezone.command(name="set", usage="<location>")
    async def timezone_set(self, ctx: ElinaContext, *, location: str) -> None:
        """Set your local timezone.

        Locations can be a city like `indianapolis` or an IANA name
        like `America/New_York`.
        """

        name, alternatives = resolve_timezone(location)
        if name is None:
            if alternatives:
                await ctx.warn(
                    f"**{location}** matches multiple timezones, be more specific:"
                    "\n"
                    + "\n".join(f"> `{zone}`" for zone in alternatives)
                )
            else:
                await ctx.warn(f"I couldn't find a timezone for **{location}**.")
            return

        await self.bot.database.execute(
            """
            INSERT INTO utility_timezone (user_id, timezone)
            VALUES (?, ?)
            ON CONFLICT (user_id)
            DO UPDATE SET timezone = excluded.timezone
            """,
            (ctx.author.id, name),
        )
        note = (
            "\n> Other matches: " + ", ".join(f"`{zone}`" for zone in alternatives)
            if alternatives
            else ""
        )
        await ctx.approve(f"Your timezone has been set to `{name}`.{note}")

    # ---------------------------------------------------------- avatar history

    async def _store_avatar(self, user_id: int, avatar_url: str) -> None:
        await self.bot.database.execute(
            """
            INSERT INTO utility_avatar_history (user_id, avatar_url, changed_at)
            VALUES (?, ?, ?)
            ON CONFLICT (user_id, avatar_url) DO NOTHING
            """,
            (user_id, avatar_url, timestamp()),
        )

    @commands.Cog.listener("on_user_update")
    async def avatar_listener(self, before: rum.User, after: rum.User) -> None:
        if before.display_avatar.url == after.display_avatar.url:
            return

        record = await self.bot.database.fetchone(
            "SELECT enabled FROM utility_avatar_setting WHERE user_id = ?",
            (after.id,),
        )
        if record is None or not record["enabled"]:
            return

        await self._store_avatar(after.id, after.display_avatar.url)

    @commands.group(
        name="avatarhistory",
        aliases=["avh"],
        invoke_without_command=True,
        usage="[member]",
    )
    async def avatarhistory(
        self, ctx: ElinaContext, member: MemberOrUser = None
    ) -> None:
        """View a user's avatar history."""

        member = member or ctx.author
        records = await self.bot.database.fetchall(
            """
            SELECT avatar_url, changed_at
            FROM utility_avatar_history
            WHERE user_id = ?
            ORDER BY changed_at DESC
            """,
            (member.id,),
        )
        if not records:
            await ctx.warn(f"No avatar history found for {member.mention}.")
            return

        entries = [
            f"**{relative(record['changed_at'])}** - "
            f"[view avatar]({record['avatar_url']})"
            for record in records
        ]
        await ctx.paginate(pages(f"{member}'s Avatar History", entries))

    @avatarhistory.command(name="on", aliases=["true"])
    async def avatarhistory_on(self, ctx: ElinaContext) -> None:
        """Enable avatar history tracking for yourself."""

        await self.bot.database.execute(
            """
            INSERT INTO utility_avatar_setting (user_id, enabled)
            VALUES (?, 1)
            ON CONFLICT (user_id) DO UPDATE SET enabled = 1
            """,
            (ctx.author.id,),
        )
        await self._store_avatar(ctx.author.id, ctx.author.display_avatar.url)
        await ctx.approve("Enabled avatar history tracking.")

    @avatarhistory.command(name="off", aliases=["false"])
    async def avatarhistory_off(self, ctx: ElinaContext) -> None:
        """Disable avatar history tracking for yourself."""

        await self.bot.database.execute(
            """
            INSERT INTO utility_avatar_setting (user_id, enabled)
            VALUES (?, 0)
            ON CONFLICT (user_id) DO UPDATE SET enabled = 0
            """,
            (ctx.author.id,),
        )
        await ctx.approve("Disabled avatar history tracking.")

    @avatarhistory.command(name="clear")
    async def avatarhistory_clear(self, ctx: ElinaContext) -> None:
        """Delete your avatar history."""

        if not await ctx.yes_no(
            "Are you sure you want to delete your avatar history? This cannot be undone."
        ):
            await ctx.approve("Cancelled avatar history deletion.")
            return

        await self.bot.database.execute(
            "DELETE FROM utility_avatar_history WHERE user_id = ?",
            (ctx.author.id,),
        )
        await ctx.approve("Your avatar history has been deleted.")

    # ------------------------------------------------------------------ quote

    async def _quote_config(self, guild_id: int) -> dict | None:
        return await self.bot.database.fetchone(
            "SELECT channel_id, emoji, embeds FROM utility_quote WHERE guild_id = ?",
            (guild_id,),
        )

    def _quote_view(self, message: rum.Message, include_media: bool) -> ui.DesignerView:
        lines = [
            "## Quote",
            f"**Author**: {message.author} (`{message.author.id}`)",
        ]
        if message.content:
            lines.append(shorten(message.content, 1500))
        if message.attachments:
            lines.append(
                "\n".join(
                    f"[{attachment.filename}]({attachment.url})"
                    for attachment in message.attachments
                )
            )
        if message.stickers:
            lines.append(
                "\n".join(
                    f"[sticker]({sticker.url})" for sticker in message.stickers
                )
            )
        lines.append(f"[Jump to message]({message.jump_url})")

        block = container("\n".join(lines))
        if include_media:
            for attachment in message.attachments:
                if attachment.content_type and attachment.content_type.startswith(
                    "image/"
                ):
                    block.add_gallery(rum.MediaGalleryItem(attachment.proxy_url))

        return ui.DesignerView(block, timeout=None, store=False)

    @commands.group(
        name="quote", aliases=["quoter"], invoke_without_command=True, usage="[message]"
    )
    @in_guild
    async def quote(self, ctx: ElinaContext, message: rum.Message = None) -> None:
        """Repost a message."""

        message = message or await replied(ctx)
        if message is None:
            await ctx.send_group_help(ctx.command)
            return

        config = await self._quote_config(ctx.guild.id)
        if config is None or config["channel_id"] is None:
            await ctx.warn("Quoting channel not set for this server.")
            return

        channel = ctx.guild.get_channel(int(config["channel_id"]))
        if channel is None:
            await ctx.warn("The quoting channel does not exist.")
            return

        if not channel.permissions_for(ctx.author).view_channel:
            await ctx.warn("You don't have access to that channel!")
            return

        with suppress(rum.HTTPException, rum.Forbidden):
            await channel.send(view=self._quote_view(message, bool(config["embeds"])))
        await ctx.approve(f"Quoted that message in {channel.mention}.")

    @quote.command(name="channel", usage="<channel>")
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def quote_channel(
        self, ctx: ElinaContext, *, channel: rum.TextChannel
    ) -> None:
        """Set the quote relay channel."""

        await self.bot.database.execute(
            """
            INSERT INTO utility_quote (guild_id, channel_id)
            VALUES (?, ?)
            ON CONFLICT (guild_id)
            DO UPDATE SET channel_id = excluded.channel_id
            """,
            (ctx.guild.id, channel.id),
        )
        await ctx.approve(f"Now relaying quoted messages to {channel.mention}.")

    @quote.command(name="emoji", aliases=["set"], usage="<emoji>")
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def quote_emoji(
        self, ctx: ElinaContext, emoji: commands.PartialEmojiConverter
    ) -> None:
        """Set the quote emoji to detect."""

        try:
            await ctx.message.add_reaction(emoji)
        except (rum.HTTPException, TypeError):
            await ctx.warn(
                f"I'm not able to use **{emoji}**."
                "\n> Try using an emoji from this server."
            )
            return

        await self.bot.database.execute(
            """
            INSERT INTO utility_quote (guild_id, emoji)
            VALUES (?, ?)
            ON CONFLICT (guild_id)
            DO UPDATE SET emoji = excluded.emoji
            """,
            (ctx.guild.id, str(emoji)),
        )
        await ctx.approve(f"Now watching for {emoji} on messages.")

    @quote.command(name="embeds", aliases=["embed"])
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def quote_embeds(self, ctx: ElinaContext) -> None:
        """Toggle if quoted messages will have media."""

        record = await self._quote_config(ctx.guild.id)
        if record is None:
            await self.bot.database.execute(
                "INSERT INTO utility_quote (guild_id, embeds) VALUES (?, 0)",
                (ctx.guild.id,),
            )
            status = 0
        else:
            status = 0 if record["embeds"] else 1
            await self.bot.database.execute(
                "UPDATE utility_quote SET embeds = ? WHERE guild_id = ?",
                (status, ctx.guild.id),
            )

        await ctx.approve(
            f"{'Now' if status else 'No longer'} displaying **media** for relayed messages."
        )

    @commands.Cog.listener("on_raw_reaction_add")
    async def quote_listener(self, payload: rum.RawReactionActionEvent) -> None:
        if (
            payload.guild_id is None
            or self.bot.user is None
            or payload.user_id == self.bot.user.id
        ):
            return

        config = await self._quote_config(payload.guild_id)
        if (
            config is None
            or config["channel_id"] is None
            or config["emoji"] is None
        ):
            return
        if str(payload.emoji) != config["emoji"]:
            return

        guild = self.bot.get_guild(payload.guild_id)
        if guild is None:
            return

        channel = guild.get_channel_or_thread(payload.channel_id)
        destination = guild.get_channel(int(config["channel_id"]))
        if channel is None or destination is None:
            return

        try:
            message = await channel.fetch_message(payload.message_id)
        except (rum.NotFound, rum.Forbidden, rum.HTTPException):
            return

        with suppress(rum.HTTPException, rum.Forbidden):
            await destination.send(
                view=self._quote_view(message, bool(config["embeds"]))
            )

    # -------------------------------------------------------------- highlight

    @commands.group(
        name="highlight",
        aliases=["hl", "snitch"],
        invoke_without_command=True,
    )
    async def highlight(self, ctx: ElinaContext) -> None:
        """Receive keyword notifications."""
        await ctx.send_group_help(ctx.command)

    @highlight.command(name="add", aliases=["create"], usage="<word>")
    @in_guild
    async def highlight_add(self, ctx: ElinaContext, *, word: str) -> None:
        """Add a keyword to highlight."""

        word = word.lower().strip()
        if not 2 <= len(word) <= 32:
            await ctx.warn("Keywords must be between **2 and 32** characters.")
            return
        if re.search(r"<@[!&]?\d+>", word):
            await ctx.warn("You cannot use mentions in your keyword!")
            return

        record = await self.bot.database.fetchone(
            "SELECT word FROM utility_highlight WHERE guild_id = ? AND user_id = ? AND word = ?",
            (ctx.guild.id, ctx.author.id, word),
        )
        if record is not None:
            await ctx.warn(f"You're already receiving notifications for `{word}`!")
            return

        await self.bot.database.execute(
            "INSERT INTO utility_highlight (guild_id, user_id, word) VALUES (?, ?, ?)",
            (ctx.guild.id, ctx.author.id, word),
        )
        await ctx.approve(f"You will now receive notifications for `{word}`.")

    @highlight.command(
        name="remove", aliases=["delete", "del", "rm"], usage="<word>"
    )
    @in_guild
    async def highlight_remove(self, ctx: ElinaContext, *, word: str) -> None:
        """Remove a keyword from your highlights."""

        word = word.lower().strip()
        record = await self.bot.database.fetchone(
            "SELECT word FROM utility_highlight WHERE guild_id = ? AND user_id = ? AND word = ?",
            (ctx.guild.id, ctx.author.id, word),
        )
        if record is None:
            await ctx.warn(f"You're not receiving notifications for `{word}`!")
            return

        await self.bot.database.execute(
            "DELETE FROM utility_highlight WHERE guild_id = ? AND user_id = ? AND word = ?",
            (ctx.guild.id, ctx.author.id, word),
        )
        await ctx.approve(f"You will no longer receive notifications for `{word}`.")

    @highlight.command(name="clear", aliases=["clean", "reset"])
    @in_guild
    async def highlight_clear(self, ctx: ElinaContext) -> None:
        """Remove all your keyword highlights."""

        records = await self.bot.database.fetchall(
            "SELECT word FROM utility_highlight WHERE guild_id = ? AND user_id = ?",
            (ctx.guild.id, ctx.author.id),
        )
        if not records:
            await ctx.warn("You don't have any highlights!")
            return

        if not await ctx.yes_no(
            f"Are you sure you want to remove {plural(records, 'keyword')}?"
        ):
            return

        await self.bot.database.execute(
            "DELETE FROM utility_highlight WHERE guild_id = ? AND user_id = ?",
            (ctx.guild.id, ctx.author.id),
        )
        await ctx.approve(
            f"Removed {plural(records, 'keyword highlight')}."
        )

    @highlight.command(name="list", aliases=["ls"])
    @in_guild
    async def highlight_list(self, ctx: ElinaContext) -> None:
        """View all your keyword highlights."""

        records = await self.bot.database.fetchall(
            "SELECT word FROM utility_highlight WHERE guild_id = ? AND user_id = ? ORDER BY word",
            (ctx.guild.id, ctx.author.id),
        )
        await listing(
            ctx,
            "Keyword Highlights",
            [f"**{record['word']}**" for record in records],
        )

    @commands.Cog.listener("on_message")
    async def highlight_listener(self, message: rum.Message) -> None:
        if message.guild is None or message.author.bot or not message.content:
            return

        content = message.content.lower()
        records = await self.bot.database.fetchall(
            "SELECT user_id, word FROM utility_highlight WHERE guild_id = ?",
            (message.guild.id,),
        )

        matched: dict[int, list[str]] = {}
        for record in records:
            if record["user_id"] == message.author.id:
                continue
            if record["word"] in content:
                matched.setdefault(record["user_id"], []).append(record["word"])

        for user_id, words in matched.items():
            member = message.guild.get_member(user_id)
            if member is None or member.bot:
                continue
            if member in message.mentions:
                continue
            if not message.channel.permissions_for(member).view_channel:
                continue

            key = (message.channel.id, user_id)
            now = time.monotonic()
            if now - self._highlight_cooldowns.get(key, 0.0) < HIGHLIGHT_COOLDOWN:
                continue
            self._highlight_cooldowns[key] = now

            with suppress(rum.Forbidden, rum.HTTPException):
                await member.send(
                    view=card(
                        f"## Highlight in {message.guild.name}\n"
                        f"**Keywords**: {', '.join(f'`{word}`' for word in words)}\n"
                        f"**Author**: {message.author}\n"
                        f"**Message**: {shorten(message.content)}\n"
                        f"{message.jump_url}"
                    )
                )

    # ----------------------------------------------------------------- notify

    @commands.group(name="notify", invoke_without_command=True)
    async def notify(self, ctx: ElinaContext) -> None:
        """Manage notifications for vanities and usernames."""
        await ctx.send_group_help(ctx.command)

    @notify.command(name="add", usage="<vanity|username> <name>")
    async def notify_add(
        self, ctx: ElinaContext, kind: str, *, desired: str
    ) -> None:
        """Add a notification for a vanity or username."""

        kind = kind.lower()
        if kind not in ("vanity", "username"):
            await ctx.warn("The type must be **vanity** or **username**.")
            return

        desired = desired.lower().strip()
        count = await self.bot.database.fetchone(
            "SELECT COUNT(*) AS count FROM utility_notify WHERE user_id = ?",
            (ctx.author.id,),
        )
        if count["count"] >= MAX_NOTIFICATIONS:
            await ctx.warn(
                f"You can only track up to **{MAX_NOTIFICATIONS}** notifications."
            )
            return

        record = await self.bot.database.fetchone(
            "SELECT name FROM utility_notify WHERE kind = ? AND name = ? AND user_id = ?",
            (kind, desired, ctx.author.id),
        )
        if record is not None:
            await ctx.warn(f"You're already tracking the {kind} `{desired}`.")
            return

        if not await ctx.yes_no(
            f"Would you like me to notify you if the {kind} `{desired}` is available?"
            f"\n> By agreeing, you allow me to send you a direct message if the set {kind} is available."
        ):
            await ctx.approve("Notification setup cancelled.")
            return

        await self.bot.database.execute(
            "INSERT INTO utility_notify (kind, name, user_id) VALUES (?, ?, ?)",
            (kind, desired, ctx.author.id),
        )
        await ctx.approve(
            f"You will be notified if the {kind} `{desired}` becomes available."
        )

    @notify.command(name="list")
    async def notify_list(self, ctx: ElinaContext) -> None:
        """List your active notifications."""

        records = await self.bot.database.fetchall(
            "SELECT kind, name FROM utility_notify WHERE user_id = ? ORDER BY kind, name",
            (ctx.author.id,),
        )
        if not records:
            await ctx.warn("You don't have any active notifications.")
            return

        vanities = [f"`{record['name']}`" for record in records if record["kind"] == "vanity"]
        usernames = [f"`{record['name']}`" for record in records if record["kind"] == "username"]

        lines = ["## Your Active Notifications"]
        if vanities:
            lines.append("**Vanities**: " + ", ".join(vanities))
        if usernames:
            lines.append("**Usernames**: " + ", ".join(usernames))

        await ctx.show(card("\n".join(lines)))

    @notify.command(name="remove", usage="<vanity|username> <name>")
    async def notify_remove(
        self, ctx: ElinaContext, kind: str, *, desired: str
    ) -> None:
        """Remove a notification for a vanity or username."""

        kind = kind.lower()
        if kind not in ("vanity", "username"):
            await ctx.warn("The type must be **vanity** or **username**.")
            return

        desired = desired.lower().strip()
        record = await self.bot.database.fetchone(
            "SELECT name FROM utility_notify WHERE kind = ? AND name = ? AND user_id = ?",
            (kind, desired, ctx.author.id),
        )
        if record is None:
            await ctx.warn(f"You weren't tracking the {kind} `{desired}`.")
            return

        await self.bot.database.execute(
            "DELETE FROM utility_notify WHERE kind = ? AND name = ? AND user_id = ?",
            (kind, desired, ctx.author.id),
        )
        await ctx.approve(f"Removed notification for {kind} `{desired}`.")

    async def _notify_users(self, kind: str, name: str) -> None:
        records = await self.bot.database.fetchall(
            "SELECT user_id FROM utility_notify WHERE kind = ? AND name = ?",
            (kind, name.lower()),
        )
        for record in records:
            user = self.bot.get_user(record["user_id"])
            if user is None:
                continue
            with suppress(rum.Forbidden, rum.HTTPException):
                await user.send(
                    view=card(
                        f"## {kind.title()} Available\n"
                        f"The {kind} `{name}` you are tracking is now available."
                    )
                )

    @commands.Cog.listener("on_guild_update")
    async def vanity_tracker(
        self, before: rum.Guild, after: rum.Guild
    ) -> None:
        if not before.vanity_url_code:
            return
        if before.vanity_url_code == after.vanity_url_code:
            return
        await self._notify_users("vanity", before.vanity_url_code)

    @commands.Cog.listener("on_user_update")
    async def username_tracker(
        self, before: rum.User, after: rum.User
    ) -> None:
        if before.name == after.name:
            return
        await self._notify_users("username", before.name)


class Snipes(commands.Cog):
    """Snipe recently deleted, edited and removed messages."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.messages: defaultdict[int, deque[dict]] = defaultdict(
            lambda: deque(maxlen=SNIPE_CACHE_SIZE)
        )
        self.edits: defaultdict[int, deque[dict]] = defaultdict(
            lambda: deque(maxlen=SNIPE_CACHE_SIZE)
        )
        self.reactions: defaultdict[int, deque[dict]] = defaultdict(
            lambda: deque(maxlen=SNIPE_CACHE_SIZE)
        )

    # --------------------------------------------------------------- listeners

    @commands.Cog.listener("on_message_delete")
    async def push_snipe(self, message: rum.Message) -> None:
        if message.guild is None:
            return
        if message.author.bot and not message.attachments:
            return
        if not message.content and not message.attachments and not message.stickers:
            return

        self.messages[message.channel.id].append(
            {
                "user_id": message.author.id,
                "user_name": str(message.author),
                "content": message.content,
                "deleted_at": utcnow(),
                "attachments": [
                    {
                        "url": attachment.url,
                        "filename": attachment.filename,
                        "size": attachment.size,
                    }
                    for attachment in message.attachments
                ],
                "stickers": [sticker.url for sticker in message.stickers],
            }
        )

    @commands.Cog.listener("on_message_edit")
    async def push_edit_snipe(
        self, before: rum.Message, after: rum.Message
    ) -> None:
        if before.guild is None or before.content == after.content:
            return

        self.edits[before.channel.id].append(
            {
                "user_id": before.author.id,
                "user_name": str(before.author),
                "before": before.content,
                "after": after.content,
                "edited_at": utcnow(),
            }
        )

    @commands.Cog.listener("on_reaction_remove")
    async def push_reaction_snipe(
        self, reaction: rum.Reaction, user: rum.User
    ) -> None:
        self.reactions[reaction.message.channel.id].append(
            {
                "user_id": user.id,
                "user_name": str(user),
                "emoji": str(reaction.emoji),
                "message_url": reaction.message.jump_url,
                "removed_at": utcnow(),
            }
        )

    # ------------------------------------------------------------------ snipe

    @commands.group(
        name="snipe",
        aliases=["sn", "s"],
        invoke_without_command=True,
        usage="[index]",
    )
    @commands.cooldown(2, 5, commands.BucketType.member)
    async def snipe(self, ctx: ElinaContext, index: int = 1) -> None:
        """Snipe the last deleted message."""

        cache = self.messages[ctx.channel.id]
        if not cache:
            await ctx.warn("No **messages** have been deleted recently!")
            return
        if not 1 <= index <= len(cache):
            await ctx.warn(f"No **sniped message** available at index `{index}`!")
            return

        message = list(cache)[-index]
        lines = [
            "## Sniped Message",
            f"**Author**: {message['user_name']} (`{message['user_id']}`)",
            f"**Deleted**: {relative(message['deleted_at'])}",
            "{separator.small}",
            shorten(message["content"], 1500) if message["content"] else "*No text content*",
        ]
        if message["attachments"]:
            lines.append("**Attachments**")
            lines.extend(
                f"> [{attachment['filename']}]({attachment['url']})"
                for attachment in message["attachments"]
            )
        if message["stickers"]:
            lines.append("**Stickers**")
            lines.extend(f"> [sticker]({sticker})" for sticker in message["stickers"])
        lines.append(f"**Index**: `{index}/{len(cache)}`")

        await ctx.show(card("\n".join(lines)))

    @snipe.command(name="clear", aliases=["wipe"])
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def snipe_clear(self, ctx: ElinaContext) -> None:
        """Remove all sniped messages from the cache."""

        self.messages.pop(ctx.channel.id, None)
        await ctx.approve("Cleared the snipe cache.")

    # -------------------------------------------------------------- editsnipe

    @commands.group(
        name="editsnipe",
        aliases=["es"],
        invoke_without_command=True,
        usage="[index]",
    )
    @commands.cooldown(1, 3, commands.BucketType.channel)
    async def editsnipe(self, ctx: ElinaContext, index: int = 1) -> None:
        """Snipe the last edited message."""

        cache = self.edits[ctx.channel.id]
        if not cache:
            await ctx.warn("No **messages** have been edited recently!")
            return
        if not 1 <= index <= len(cache):
            await ctx.warn(f"No **sniped message** available at index `{index}`!")
            return

        message = list(cache)[-index]
        await ctx.show(
            card(
                f"## Edited Message\n"
                f"**Author**: {message['user_name']} (`{message['user_id']}`)\n"
                f"**Edited**: {relative(message['edited_at'])}\n"
                "{separator.small}\n"
                f"**Before**\n```\n{shorten(message['before'], 800)}\n```\n"
                f"**After**\n```\n{shorten(message['after'], 800)}\n```\n"
                f"**Index**: `{index}/{len(cache)}`"
            )
        )

    @editsnipe.command(name="clear")
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def editsnipe_clear(self, ctx: ElinaContext) -> None:
        """Remove all sniped edits from the cache."""

        self.edits.pop(ctx.channel.id, None)
        await ctx.approve("Cleared the edit snipe cache.")

    # ----------------------------------------------------------- reactionsnipe

    @commands.command(
        name="reactionsnipe", aliases=["rsnipe", "rs"], usage="[index]"
    )
    @commands.cooldown(1, 3, commands.BucketType.channel)
    async def reactionsnipe(self, ctx: ElinaContext, index: int = 1) -> None:
        """Snipe the last removed reaction."""

        cache = self.reactions[ctx.channel.id]
        if not cache:
            await ctx.warn("No **reactions** have been removed recently!")
            return
        if not 1 <= index <= len(cache):
            await ctx.warn(f"No **sniped reaction** available at index `{index}`!")
            return

        reaction = list(cache)[-index]
        await ctx.show(
            card(
                f"## Removed Reaction\n"
                f"**{reaction['user_name']}** removed **{reaction['emoji']}** "
                f"[{relative(reaction['removed_at'])}]({reaction['message_url']})\n"
                f"**Index**: `{index}/{len(cache)}`"
            )
        )

    @commands.command(name="clearsnipe", aliases=["cs"])
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def clearsnipe(self, ctx: ElinaContext) -> None:
        """Remove all sniped messages from the cache."""

        self.messages.pop(ctx.channel.id, None)
        self.edits.pop(ctx.channel.id, None)
        self.reactions.pop(ctx.channel.id, None)
        await ctx.approve("Cleared the snipe cache.")


class Reminders(Background, commands.Cog):
    """Set and manage reminders."""

    interval = REMINDER_INTERVAL

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    # ------------------------------------------------------------- background

    async def run_once(self) -> None:
        records = await self.bot.database.fetchall(
            "SELECT * FROM utility_reminder WHERE remind_at <= ? ORDER BY remind_at",
            (timestamp(),),
        )
        for record in records:
            user = self.bot.get_user(record["user_id"])
            if user is not None:
                text = (
                    f"## Reminder\n"
                    f"{record['reminder']}\n"
                    f"**Set**: {relative(record['invoked_at'])}"
                )
                if record["message_url"]:
                    text += f"\n[Original message]({record['message_url']})"

                with suppress(rum.Forbidden, rum.HTTPException):
                    await user.send(view=card(text))

            await self.bot.database.execute(
                "DELETE FROM utility_reminder WHERE id = ?", (record["id"],)
            )

    # -------------------------------------------------------------- commands

    @commands.group(
        name="reminder", aliases=["remind"], invoke_without_command=True
    )
    async def reminder(self, ctx: ElinaContext) -> None:
        """Manage your reminders."""
        await ctx.send_group_help(ctx.command)

    @reminder.command(
        name="add",
        aliases=["create", "set"],
        usage="<duration> <text>",
    )
    async def reminder_add(
        self,
        ctx: ElinaContext,
        duration: Duration(
            minimum=timedelta(minutes=1), maximum=timedelta(days=30)
        ),
        *,
        reminder: str,
    ) -> None:
        """Add a reminder.

        Durations look like `1h`, `30m` or `1d12h`.
        """

        record = await self.bot.database.fetchone(
            "SELECT COUNT(*) AS count FROM utility_reminder WHERE user_id = ?",
            (ctx.author.id,),
        )
        if record["count"] >= MAX_REMINDERS:
            await ctx.warn(
                f"You can only have **{MAX_REMINDERS}** active reminders at once!"
            )
            return

        remind_at = timestamp() + int(duration.total_seconds())
        await self.bot.database.execute(
            """
            INSERT INTO utility_reminder
            (user_id, reminder, remind_at, invoked_at, message_url)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                ctx.author.id,
                reminder,
                remind_at,
                timestamp(),
                ctx.message.jump_url,
            ),
        )
        await ctx.approve(
            f"I'll remind you about `{reminder}` {relative(remind_at)}."
        )

    @reminder.command(name="list", aliases=["show"])
    async def reminder_list(self, ctx: ElinaContext) -> None:
        """List your active reminders."""

        records = await self.bot.database.fetchall(
            "SELECT * FROM utility_reminder WHERE user_id = ? ORDER BY remind_at",
            (ctx.author.id,),
        )
        if not records:
            await ctx.warn("You don't have any active reminders!")
            return

        entries = [
            f"**#{index}** {record['reminder']}\n"
            f"> **When**: {relative(record['remind_at'])}"
            f"\n> **Set**: {relative(record['invoked_at'])}"
            for index, record in enumerate(records, 1)
        ]
        await listing(ctx, "Your Reminders", entries)

    @reminder.command(
        name="remove", aliases=["delete", "del"], usage="<number>"
    )
    async def reminder_remove(self, ctx: ElinaContext, index: int) -> None:
        """Remove a reminder by its number (see `reminder list`)."""

        records = await self.bot.database.fetchall(
            "SELECT * FROM utility_reminder WHERE user_id = ? ORDER BY remind_at",
            (ctx.author.id,),
        )
        if not records:
            await ctx.warn("You don't have any active reminders!")
            return
        if not 1 <= index <= len(records):
            await ctx.warn(f"Invalid reminder number! Use 1-{len(records)}.")
            return

        record = records[index - 1]
        await self.bot.database.execute(
            "DELETE FROM utility_reminder WHERE id = ?", (record["id"],)
        )
        await ctx.approve(f"Removed reminder: `{record['reminder']}`.")

    @reminder.command(name="clear", aliases=["removeall"])
    async def reminder_clear(self, ctx: ElinaContext) -> None:
        """Remove all your active reminders."""

        record = await self.bot.database.fetchone(
            "SELECT COUNT(*) AS count FROM utility_reminder WHERE user_id = ?",
            (ctx.author.id,),
        )
        if not record["count"]:
            await ctx.warn("You don't have any active reminders!")
            return

        if not await ctx.yes_no(
            f"Are you sure you want to remove all {record['count']} reminders?"
        ):
            await ctx.approve("Cancelled reminder removal.")
            return

        await self.bot.database.execute(
            "DELETE FROM utility_reminder WHERE user_id = ?", (ctx.author.id,)
        )
        await ctx.approve(f"Removed all {record['count']} reminders!")


class GiveawayFlags(commands.FlagConverter, prefix="--", delimiter=" "):
    prize: str = commands.flag(max_args=-1)
    winners: int = commands.flag(default=1)
    channel: rum.TextChannel = commands.flag(default=None)
    required: rum.Role = commands.flag(default=None)
    emoji: str = commands.flag(default="🎉")


class Giveaways(Background, commands.Cog):
    """Various giveaway utilities."""

    interval = GIVEAWAY_INTERVAL

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    # ------------------------------------------------------------- background

    async def run_once(self) -> None:
        records = await self.bot.database.fetchall(
            "SELECT * FROM utility_giveaway WHERE ended = 0 AND ends_at <= ?",
            (timestamp(),),
        )
        for record in records:
            try:
                await self._finish(record)
            except Exception as error:  # noqa: BLE001 - one bad giveaway
                logger.opt(exception=error).error("failed to end a giveaway")

    # ---------------------------------------------------------------- helpers

    def _text(self, record: dict, winners: list[rum.Member], ended: bool) -> str:
        lines = [
            f"## {'🎉 Giveaway Ended' if ended else '🎉 Giveaway'}: {record['prize']}"
        ]
        if ended:
            if winners:
                lines.append("**Winners**: " + ", ".join(w.mention for w in winners))
            else:
                lines.append("No winner was drawn! 🥺")
        else:
            lines.append(f"React with {record['emoji']} to enter!")
            lines.append(f"**Winners**: `{record['winners']}`")
            lines.append(f"**Ends**: {relative(record['ends_at'])}")
            if record["required_role"]:
                lines.append(f"**Required**: <@&{record['required_role']}>")
        return "\n".join(lines)

    async def _message(self, record: dict) -> rum.Message | None:
        channel = self.bot.get_channel(record["channel_id"])
        if channel is None:
            return None
        with suppress(rum.NotFound, rum.Forbidden, rum.HTTPException):
            return await channel.fetch_message(record["message_id"])
        return None

    async def _entrants(
        self, message: rum.Message, record: dict
    ) -> list[rum.Member]:
        reaction = next(
            (
                reaction
                for reaction in message.reactions
                if str(reaction.emoji) == record["emoji"]
            ),
            None,
        )
        if reaction is None:
            return []

        members: list[rum.Member] = []
        async for user in reaction.users():
            if user.bot:
                continue
            member = message.guild.get_member(user.id)
            if member is None:
                continue
            if record["required_role"] and int(
                record["required_role"]
            ) not in {role.id for role in member.roles}:
                continue
            members.append(member)

        return members

    async def _finish(
        self, record: dict, *, reroll: bool = False
    ) -> list[rum.Member] | None:
        message = await self._message(record)
        if message is None:
            await self.bot.database.execute(
                "UPDATE utility_giveaway SET ended = 1 WHERE guild_id = ? AND channel_id = ? AND message_id = ?",
                (record["guild_id"], record["channel_id"], record["message_id"]),
            )
            return None

        entrants = await self._entrants(message, record)
        winners = (
            random.sample(entrants, min(record["winners"], len(entrants)))
            if entrants
            else []
        )

        if not reroll:
            await self.bot.database.execute(
                "UPDATE utility_giveaway SET ended = 1 WHERE guild_id = ? AND channel_id = ? AND message_id = ?",
                (record["guild_id"], record["channel_id"], record["message_id"]),
            )

        with suppress(rum.HTTPException, rum.Forbidden):
            await message.edit(view=card(self._text(record, winners, True)))

        if winners:
            with suppress(rum.HTTPException, rum.Forbidden):
                await message.reply(
                    "Congratulations "
                    + " ".join(winner.mention for winner in winners)
                    + f"! You won **{record['prize']}**!"
                )

        return winners

    async def _record(
        self, ctx: ElinaContext, message: rum.Message = None
    ) -> dict | None:
        message = message or await replied(ctx)
        if message is not None:
            return await self.bot.database.fetchone(
                "SELECT * FROM utility_giveaway WHERE guild_id = ? AND channel_id = ? AND message_id = ?",
                (ctx.guild.id, message.channel.id, message.id),
            )

        return await self.bot.database.fetchone(
            "SELECT * FROM utility_giveaway WHERE guild_id = ? ORDER BY created_at DESC",
            (ctx.guild.id,),
        )

    # --------------------------------------------------------------- commands

    @commands.group(
        name="giveaway",
        aliases=["gw"],
        invoke_without_command=True,
    )
    @in_guild
    async def giveaway(self, ctx: ElinaContext) -> None:
        """Manage giveaways."""
        await ctx.send_group_help(ctx.command)

    @giveaway.command(
        name="start",
        aliases=["create"],
        usage="<duration> --prize <prize> [--winners <n>] [--channel <#channel>] [--required <@role>] [--emoji <emoji>]",
    )
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def giveaway_start(
        self,
        ctx: ElinaContext,
        duration: Duration(
            minimum=timedelta(minutes=1), maximum=timedelta(weeks=4)
        ),
        *,
        flags: GiveawayFlags,
    ) -> None:
        """Start a giveaway.

        The duration must be between 1 minute and 4 weeks.
        Example: `giveaway start 1h --prize nitro --winners 2`
        """

        channel = flags.channel or ctx.channel
        if not isinstance(channel, rum.TextChannel):
            await ctx.warn("You can only start giveaways in text channels!")
            return
        if not 1 <= flags.winners <= 25:
            await ctx.warn("The number of winners must be between **1 and 25**.")
            return

        prize = (
            " ".join(flags.prize)
            if isinstance(flags.prize, list)
            else flags.prize
        )
        record = {
            "guild_id": ctx.guild.id,
            "channel_id": channel.id,
            "message_id": 0,
            "user_id": ctx.author.id,
            "prize": prize,
            "emoji": flags.emoji,
            "winners": flags.winners,
            "required_role": flags.required.id if flags.required else None,
            "ends_at": timestamp() + int(duration.total_seconds()),
            "ended": 0,
            "created_at": timestamp(),
        }

        message = await channel.send(view=card(self._text(record, [], False)))
        try:
            await message.add_reaction(flags.emoji)
        except (rum.HTTPException, TypeError):
            with suppress(rum.HTTPException):
                await message.delete()
            await ctx.warn("I couldn't react with that emoji.")
            return

        record["message_id"] = message.id
        await self.bot.database.execute(
            """
            INSERT INTO utility_giveaway
            (guild_id, channel_id, message_id, user_id, prize, emoji,
             winners, required_role, ends_at, ended, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (
                record["guild_id"],
                record["channel_id"],
                record["message_id"],
                record["user_id"],
                record["prize"],
                record["emoji"],
                record["winners"],
                record["required_role"],
                record["ends_at"],
                record["created_at"],
            ),
        )
        await ctx.approve(
            f"Started a giveaway for **{prize}** in {channel.mention} "
            f"([message]({message.jump_url}))."
        )

    @giveaway.command(name="end", aliases=["stop"], usage="[message]")
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def giveaway_end(
        self, ctx: ElinaContext, message: rum.Message = None
    ) -> None:
        """End a giveaway."""

        record = await self._record(ctx, message)
        if record is None:
            await ctx.warn("No giveaways exist for this server!")
            return
        if record["ended"]:
            await ctx.warn("That giveaway has already ended!")
            return

        await self._finish(record)
        await ctx.approve(f"Ended the giveaway for **{record['prize']}**.")

    @giveaway.command(name="reroll", aliases=["redraw"], usage="[message]")
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def giveaway_reroll(
        self, ctx: ElinaContext, message: rum.Message = None
    ) -> None:
        """Reroll a giveaway."""

        record = await self._record(ctx, message)
        if record is None:
            await ctx.warn("No giveaways exist for this server!")
            return
        if not record["ended"]:
            await ctx.warn("That giveaway hasn't ended yet!")
            return

        await self._finish(record, reroll=True)
        await ctx.approve(f"Rerolled the giveaway for **{record['prize']}**.")

    @giveaway.command(name="entrants", aliases=["entries"], usage="[message]")
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def giveaway_entrants(
        self, ctx: ElinaContext, message: rum.Message = None
    ) -> None:
        """View all giveaway entrants."""

        record = await self._record(ctx, message)
        if record is None:
            await ctx.warn("No giveaways exist for this server!")
            return

        target = await self._message(record)
        if target is None:
            await ctx.warn("That giveaway no longer exists!")
            return

        entrants = await self._entrants(target, record)
        if not entrants:
            await ctx.warn("No one has entered that giveaway!")
            return

        entries = [
            f"**{member}** (`{member.id}`)" for member in entrants
        ]
        await ctx.paginate(
            pages(f"Giveaway Entrants ({plural(entrants, 'entrant')})", entries)
        )

    @giveaway.command(name="list", aliases=["ls"])
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def giveaway_list(self, ctx: ElinaContext) -> None:
        """View all giveaways."""

        records = await self.bot.database.fetchall(
            "SELECT * FROM utility_giveaway WHERE guild_id = ? ORDER BY created_at DESC",
            (ctx.guild.id,),
        )
        if not records:
            await ctx.warn("No giveaways exist for this server!")
            return

        entries = [
            f"**{record['prize']}** - "
            f"[`{record['message_id']}`](https://discord.com/channels/"
            f"{record['guild_id']}/{record['channel_id']}/{record['message_id']})"
            + (" [ENDED]" if record["ended"] else f" (ends {relative(record['ends_at'])})")
            for record in records
        ]
        await ctx.paginate(pages("Giveaways", entries))

    @commands.Cog.listener("on_raw_reaction_add")
    async def giveaway_reaction(
        self, payload: rum.RawReactionActionEvent
    ) -> None:
        if (
            payload.guild_id is None
            or self.bot.user is None
            or payload.user_id == self.bot.user.id
        ):
            return

        record = await self.bot.database.fetchone(
            "SELECT required_role FROM utility_giveaway WHERE message_id = ? AND ended = 0",
            (payload.message_id,),
        )
        if record is None or record["required_role"] is None:
            return

        guild = self.bot.get_guild(payload.guild_id)
        member = payload.member or (
            guild.get_member(payload.user_id) if guild else None
        )
        if guild is None or member is None or member.bot:
            return

        if int(record["required_role"]) in {role.id for role in member.roles}:
            return

        channel = guild.get_channel(payload.channel_id)
        if channel is None:
            return

        with suppress(rum.NotFound, rum.Forbidden, rum.HTTPException):
            message = await channel.fetch_message(payload.message_id)
            await message.remove_reaction(payload.emoji, member)


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Utility(bot))
    bot.add_cog(Snipes(bot))

    reminders = Reminders(bot)
    bot.add_cog(reminders)
    reminders.start_tasks()

    giveaways = Giveaways(bot)
    bot.add_cog(giveaways)
    giveaways.start_tasks()

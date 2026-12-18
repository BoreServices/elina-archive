from __future__ import annotations

import re
import struct
import unicodedata
import zlib
from contextlib import suppress
from io import BytesIO
from zipfile import BadZipFile, ZipFile

import rum
from rum.ext import commands
from rum.utils import format_dt

from src.core.context import ElinaContext
from src.core.formatting import codeblock, plural
from src.core.ui.embed import card, media_card

MIN_NAME = 2
MAX_NAME = 32
MAX_STICKER_NAME = 30
MAX_EMOJIS = 50
ENLARGE_TARGET = 512
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
IMAGE_SUFFIXES = (".png", ".gif", ".webp", ".jpg", ".jpeg")


def in_guild(function):
    return commands.guild_only()(function)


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


async def first_attachment(ctx: ElinaContext) -> rum.Attachment | None:
    for message in (await replied(ctx), ctx.message):
        if message is not None and message.attachments:
            return message.attachments[0]
    return None


def image_suffix(data: bytes, fallback: str = "png") -> str:
    if data.startswith(PNG_SIGNATURE):
        return "png"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data.startswith(b"\xff\xd8"):
        return "jpg"
    return fallback


def clean_name(value: str, fallback: str = "emoji") -> str:
    value = re.sub(r"[^A-Za-z0-9_]", "_", (value or "").strip())
    return (value or fallback)[:MAX_NAME]


def attachment_name(attachment: rum.Attachment) -> str:
    return clean_name(attachment.filename.rsplit(".", 1)[0])


def _upscale_png(data: bytes, target: int = ENLARGE_TARGET) -> bytes | None:
    """Upscale a non-interlaced 8-bit PNG with nearest-neighbour sampling."""

    if not data.startswith(PNG_SIGNATURE):
        return None

    position = len(PNG_SIGNATURE)
    header: bytes | None = None
    preserved: list[tuple[bytes, bytes]] = []
    compressed = bytearray()

    while position < len(data):
        length = int.from_bytes(data[position : position + 4], "big")
        kind = data[position + 4 : position + 8]
        chunk = data[position + 8 : position + 8 + length]
        position += 12 + length

        if kind == b"IHDR":
            header = chunk
        elif kind == b"IDAT":
            compressed.extend(chunk)
        elif kind == b"IEND":
            break
        else:
            preserved.append((kind, chunk))

    if header is None:
        return None

    (
        width,
        height,
        depth,
        color_type,
        compression,
        filtering,
        interlace,
    ) = struct.unpack(">IIBBBBB", header)
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color_type)
    factor = target // width if width else 0
    if depth != 8 or channels is None or interlace or factor < 2:
        return None

    stride = width * channels
    raw = zlib.decompress(bytes(compressed))
    rows: list[bytes] = []
    previous = bytearray(stride)
    offset = 0

    for _ in range(height):
        filter_type = raw[offset]
        offset += 1
        row = bytearray(raw[offset : offset + stride])
        offset += stride

        if filter_type == 1:
            for index in range(channels, stride):
                row[index] = (row[index] + row[index - channels]) & 0xFF
        elif filter_type == 2:
            for index in range(stride):
                row[index] = (row[index] + previous[index]) & 0xFF
        elif filter_type == 3:
            for index in range(stride):
                left = row[index - channels] if index >= channels else 0
                row[index] = (row[index] + ((left + previous[index]) >> 1)) & 0xFF
        elif filter_type == 4:
            for index in range(stride):
                left = row[index - channels] if index >= channels else 0
                up = previous[index]
                up_left = previous[index - channels] if index >= channels else 0
                estimate = left + up - up_left
                distances = (
                    abs(estimate - left),
                    abs(estimate - up),
                    abs(estimate - up_left),
                )
                predictor = (left, up, up_left)[distances.index(min(distances))]
                row[index] = (row[index] + predictor) & 0xFF

        rows.append(bytes(row))
        previous = row

    scaled = bytearray()
    for row in rows:
        line = bytearray()
        for index in range(width):
            pixel = row[index * channels : (index + 1) * channels]
            line.extend(pixel * factor)
        for _ in range(factor):
            scaled.append(0)
            scaled.extend(line)

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return (
            len(payload).to_bytes(4, "big")
            + kind
            + payload
            + (zlib.crc32(kind + payload) & 0xFFFFFFFF).to_bytes(4, "big")
        )

    output = bytearray(PNG_SIGNATURE)
    output.extend(
        chunk(
            b"IHDR",
            struct.pack(
                ">IIBBBBB",
                width * factor,
                height * factor,
                depth,
                color_type,
                compression,
                filtering,
                0,
            ),
        )
    )
    for kind, payload in preserved:
        output.extend(chunk(kind, payload))
    output.extend(chunk(b"IDAT", zlib.compress(bytes(scaled), 9)))
    output.extend(chunk(b"IEND", b""))
    return bytes(output)


class Attachment(commands.Converter):
    """Resolve an attachment from the message or the one it replies to."""

    async def convert(self, ctx: ElinaContext, argument: str) -> rum.Attachment:
        for message in (await replied(ctx), ctx.message):
            if message is None:
                continue
            for index, attachment in enumerate(message.attachments):
                if argument in (str(index), attachment.filename, str(attachment.url)):
                    return attachment

        raise commands.BadArgument("I couldn't find that attachment.")


class EmojiOrAttachment(commands.Converter):
    """Resolve a custom emoji or an attachment."""

    async def convert(self, ctx: ElinaContext, argument: str):
        try:
            return await commands.PartialEmojiConverter().convert(ctx, argument)
        except commands.BadArgument:
            pass

        return await Attachment().convert(ctx, argument)


class Expressions(commands.Cog):
    """Emoji and sticker management commands."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    # ------------------------------------------------------------------ helpers

    async def _emoji_bytes(self, ctx: ElinaContext, emoji) -> bytes | None:
        if emoji.id is None:
            await ctx.warn("I can only use **custom** emojis.")
            return None

        try:
            return await emoji.read()
        except (rum.HTTPException, rum.InvalidArgument):
            await ctx.warn("There was an issue downloading that emoji!")
            return None

    async def _send_image(
        self, ctx: ElinaContext, name: str, data: bytes, suffix: str | None = None
    ) -> None:
        suffix = suffix or image_suffix(data)
        enlarged = _upscale_png(data)
        if enlarged is not None:
            data, suffix = enlarged, "png"

        try:
            await ctx.reply(
                file=rum.File(BytesIO(data), filename=f"{clean_name(name)}.{suffix}"),
                mention_author=False,
                allowed_mentions=rum.AllowedMentions.none(),
            )
        except rum.HTTPException:
            await ctx.warn("The enlarged image was too large to send!")

    async def _enlarge_emoji(self, ctx: ElinaContext, emoji: rum.PartialEmoji) -> None:
        data = await self._emoji_bytes(ctx, emoji)
        if data is None:
            return
        await self._send_image(ctx, emoji.name or "emoji", data, emoji.extension)

    async def _enlarge_sticker(
        self, ctx: ElinaContext, sticker: rum.GuildSticker
    ) -> None:
        if sticker.format is rum.StickerFormatType.lottie:
            await ctx.warn("Lottie stickers can't be enlarged.")
            return

        try:
            data = await sticker.read()
        except (rum.HTTPException, TypeError):
            await ctx.warn("There was an issue downloading that sticker!")
            return

        await self._send_image(
            ctx, sticker.name, data, sticker.format.file_extension
        )

    async def _add_emoji(
        self, ctx: ElinaContext, name: str, data: bytes
    ) -> rum.GuildEmoji | None:
        if len(ctx.guild.emojis) >= ctx.guild.emoji_limit:
            await ctx.warn("The server is at the **maximum** amount of emojis!")
            return None

        try:
            return await ctx.guild.create_custom_emoji(
                name=name, image=data, reason=f"Created by {ctx.author}"
            )
        except rum.HTTPException as error:
            if error.status == 429:
                await ctx.warn(
                    "The server is currently ratelimited, try again in a moment!"
                )
            else:
                await ctx.warn(
                    "Failed to create the emoji!"
                    f"\n{codeblock(error.text or str(error))}"
                )
            return None

    async def _create_sticker(
        self, ctx: ElinaContext, item: rum.StickerItem, name: str | None
    ) -> None:
        if len(ctx.guild.stickers) >= ctx.guild.sticker_limit:
            await ctx.warn("The server is at the **maximum** amount of stickers!")
            return

        try:
            sticker = await item.fetch()
        except rum.HTTPException:
            await ctx.warn("Failed to fetch that sticker!")
            return

        if not isinstance(sticker, rum.GuildSticker):
            await ctx.warn("Stickers cannot be default stickers!")
            return

        name = (name or sticker.name)[:MAX_STICKER_NAME]
        if len(name) < MIN_NAME:
            await ctx.warn("The sticker name must be at least **2 characters** long!")
            return

        try:
            data = await sticker.read()
        except (rum.HTTPException, TypeError):
            await ctx.warn("I couldn't download that sticker!")
            return

        tag = sticker.emoji or "😀"
        try:
            unicodedata.name(tag)
        except (TypeError, ValueError):
            tag = "😀"

        try:
            created = await ctx.guild.create_sticker(
                name=name,
                description=sticker.description or "Stolen sticker",
                emoji=tag,
                file=rum.File(BytesIO(data), filename=f"{name}.{sticker.format.file_extension}"),
                reason=f"Created by {ctx.author}",
            )
        except rum.HTTPException as error:
            if error.status == 429:
                await ctx.warn(
                    "The server is currently ratelimited, try again in a moment!"
                )
            else:
                await ctx.warn(
                    "Failed to create the sticker!"
                    f"\n{codeblock(error.text or str(error))}"
                )
            return

        await ctx.approve(f"Added the sticker **{created.name}**.")

    async def _message_sticker(
        self, ctx: ElinaContext
    ) -> rum.StickerItem | None:
        if ctx.message.stickers:
            return ctx.message.stickers[0]

        message = await replied(ctx)
        if message is not None and message.stickers:
            return message.stickers[0]

        return None

    # ------------------------------------------------------------------- emoji

    @commands.group(
        name="jumbo",
        aliases=["e"],
        invoke_without_command=True,
        usage="[emoji]",
    )
    @commands.has_permissions(manage_emojis=True)
    @in_guild
    async def emoji(
        self, ctx: ElinaContext, emoji: rum.PartialEmoji = None
    ) -> None:
        """Various emoji management commands."""

        if emoji is None:
            await ctx.send_group_help(self.emoji)
            return

        await self._enlarge_emoji(ctx, emoji)

    @emoji.command(name="information", aliases=["i", "info", "details"], usage="<emoji>")
    @in_guild
    async def emoji_information(
        self, ctx: ElinaContext, emoji: rum.PartialEmoji
    ) -> None:
        """View detailed information about an emoji."""

        if emoji.id is None:
            await ctx.warn("I can only show information about **custom** emojis.")
            return

        created = emoji.created_at
        if callable(created):
            created = created()

        await ctx.show(
            media_card(
                f"{emoji.name}\n"
                f"**ID**: `{emoji.id}`\n"
                f"**Animated**: `{emoji.animated}`\n"
                f"**Code**: `{emoji}`\n"
                f"**Created**: {format_dt(created, 'R') if created else 'Unknown'}\n"
                f"[Emoji URL]({emoji.url})",
                emoji.url,
            )
        )

    @emoji.command(name="sticker", usage="<emoji> [name]")
    @commands.has_permissions(manage_emojis=True)
    @in_guild
    async def emoji_sticker(
        self, ctx: ElinaContext, emoji: rum.PartialEmoji, *, name: str = None
    ) -> None:
        """Convert a custom emoji to a sticker."""

        if len(ctx.guild.stickers) >= ctx.guild.sticker_limit:
            await ctx.warn("The server is at the **maximum** amount of stickers!")
            return

        data = await self._emoji_bytes(ctx, emoji)
        if data is None:
            return

        sticker_name = (name or emoji.name or "sticker")[:MAX_STICKER_NAME]
        if len(sticker_name) < MIN_NAME:
            await ctx.warn("The sticker name must be at least **2 characters** long!")
            return

        try:
            sticker = await ctx.guild.create_sticker(
                name=sticker_name,
                description=f"Created from the {emoji.name or 'custom'} emoji",
                emoji="😀",
                file=rum.File(
                    BytesIO(data),
                    filename=f"{clean_name(sticker_name)}.{image_suffix(data)}",
                ),
                reason=f"Created by {ctx.author}",
            )
        except rum.HTTPException as error:
            await ctx.warn(
                "Failed to create the sticker!"
                f"\n{codeblock(error.text or str(error))}"
            )
            return

        await ctx.approve(f"Created sticker **{sticker.name}**.")

    @emoji.group(
        name="add",
        aliases=["create", "upload", "steal"],
        invoke_without_command=True,
        usage="[emoji or attachment] [name]",
    )
    @commands.has_permissions(manage_emojis=True)
    @in_guild
    async def emoji_add(
        self,
        ctx: ElinaContext,
        image: EmojiOrAttachment = None,
        *,
        name: str = None,
    ) -> None:
        """Add an emoji to the server."""

        image = image or await first_attachment(ctx)
        if image is None:
            await ctx.send_command_help(self.emoji_add)
            return

        if isinstance(image, rum.PartialEmoji):
            data = await self._emoji_bytes(ctx, image)
            default = image.name or "emoji"
        else:
            try:
                data = await image.read()
            except rum.HTTPException:
                await ctx.warn("There was an issue downloading that attachment!")
                return
            default = attachment_name(image)

        if data is None:
            return

        name = clean_name(name or default)
        if len(name) < MIN_NAME:
            await ctx.warn("The emoji name must be at least **2 characters** long!")
            return

        created = await self._add_emoji(ctx, name, data)
        if created is not None:
            await ctx.approve(f"Added {created} as **{created.name}**.")

    @emoji_add.command(
        name="reactions",
        aliases=["reaction", "reacts", "react"],
        usage="[message]",
    )
    @commands.has_permissions(manage_emojis=True)
    @in_guild
    async def emoji_add_reactions(
        self, ctx: ElinaContext, message: rum.Message = None
    ) -> None:
        """Add emojis from the reactions on a message."""

        message = message or await replied(ctx)
        if message is None:
            async for candidate in ctx.channel.history(limit=25, before=ctx.message):
                if candidate.reactions:
                    message = candidate
                    break

        if message is None:
            await ctx.send_command_help(self.emoji_add_reactions)
            return

        if not message.reactions:
            await ctx.warn("That message doesn't have any reactions!")
            return

        added: list[rum.GuildEmoji] = []
        async with ctx.typing():
            for reaction in message.reactions:
                if not reaction.is_custom_emoji():
                    continue

                emoji = reaction.emoji
                if isinstance(emoji, str):
                    continue

                if len(ctx.guild.emojis) >= ctx.guild.emoji_limit:
                    await ctx.warn("The maximum amount of emojis has been reached!")
                    return

                try:
                    created = await ctx.guild.create_custom_emoji(
                        name=clean_name(emoji.name or "emoji"),
                        image=await emoji.read(),
                        reason=f"Created by {ctx.author}",
                    )
                except (rum.HTTPException, rum.InvalidArgument):
                    break

                added.append(created)

        failed = len(message.reactions) - len(added)
        await ctx.approve(
            f"Added {plural(added, 'emoji', markdown='`')} to the server"
            + (f" (`{failed}` failed)" if failed else "")
        )

    @emoji_add.command(name="many", aliases=["bulk", "batch"], usage="<emojis...>")
    @commands.has_permissions(manage_emojis=True)
    @in_guild
    async def emoji_add_many(
        self, ctx: ElinaContext, *emojis: rum.PartialEmoji
    ) -> None:
        """Add multiple emojis to the server."""

        if not emojis:
            await ctx.send_command_help(self.emoji_add_many)
            return

        if len(emojis) > MAX_EMOJIS:
            await ctx.warn(
                f"You can only add up to **{MAX_EMOJIS} emojis** at a time!"
            )
            return

        if len(ctx.guild.emojis) + len(emojis) > ctx.guild.emoji_limit:
            await ctx.warn(
                "The server doesn't have enough space for all the emojis!"
            )
            return

        added: list[rum.GuildEmoji] = []
        async with ctx.typing():
            for emoji in emojis:
                if emoji.id is None:
                    continue

                try:
                    created = await ctx.guild.create_custom_emoji(
                        name=clean_name(emoji.name or "emoji"),
                        image=await emoji.read(),
                        reason=f"Created by {ctx.author}",
                    )
                except (rum.HTTPException, rum.InvalidArgument):
                    break

                added.append(created)

        failed = len(emojis) - len(added)
        await ctx.approve(
            f"Added {plural(added, 'emoji', markdown='`')} to the server"
            + (f" (`{failed}` failed)" if failed else "")
        )

    @emoji.command(name="rename", aliases=["name"], usage="<emoji> <name>")
    @commands.has_permissions(manage_emojis=True)
    @in_guild
    async def emoji_rename(
        self, ctx: ElinaContext, emoji: rum.Emoji, *, name: str
    ) -> None:
        """Rename an existing emoji."""

        if emoji.guild_id != ctx.guild.id:
            await ctx.warn("That emoji is not in this server!")
            return

        if len(name) < MIN_NAME:
            await ctx.warn("The emoji name must be at least **2 characters** long!")
            return

        name = name[:MAX_NAME].replace(" ", "_")
        try:
            await emoji.edit(name=name, reason=f"Updated by {ctx.author}")
        except rum.HTTPException as error:
            await ctx.warn(
                "Failed to rename the emoji!"
                f"\n{codeblock(error.text or str(error))}"
            )
            return

        await ctx.approve(f"Renamed the emoji to **{name}**")

    @emoji.command(name="delete", aliases=["remove", "del"], usage="<emoji>")
    @commands.has_permissions(manage_emojis=True)
    @in_guild
    async def emoji_delete(self, ctx: ElinaContext, emoji: rum.Emoji) -> None:
        """Delete an existing emoji."""

        if emoji.guild_id != ctx.guild.id:
            await ctx.warn("That emoji is not in this server!")
            return

        try:
            await emoji.delete(reason=f"Deleted by {ctx.author}")
        except rum.HTTPException as error:
            await ctx.warn(
                "Failed to delete the emoji!"
                f"\n{codeblock(error.text or str(error))}"
            )
            return

        await ctx.approve(f"Deleted the emoji **{emoji.name}**.")

    @emoji.group(
        name="archive", aliases=["zip"], invoke_without_command=True
    )
    @commands.has_permissions(manage_emojis=True)
    @commands.cooldown(1, 30, commands.BucketType.guild)
    @in_guild
    async def emoji_archive(self, ctx: ElinaContext) -> None:
        """Archive all emojis into a zip file."""

        if ctx.guild.premium_tier < 2:
            await ctx.warn(
                "The server must have at least Level 2 to use this command!"
            )
            return

        if not ctx.guild.emojis:
            await ctx.warn("There are no emojis to archive.")
            return

        buffer = BytesIO()
        async with ctx.typing():
            with ZipFile(buffer, "w") as archive:
                for index, emoji in enumerate(ctx.guild.emojis):
                    try:
                        data = await emoji.read()
                    except rum.HTTPException:
                        continue

                    suffix = image_suffix(data, emoji.extension)
                    name = f"{emoji.name}.{suffix}"
                    if name in archive.namelist():
                        name = f"{emoji.name}_{index}.{suffix}"

                    archive.writestr(name, data)

            buffer.seek(0)

        await ctx.reply(
            file=rum.File(
                buffer, filename=f"{ctx.guild.name.replace('/', '-')}_emojis.zip"
            ),
            mention_author=False,
            allowed_mentions=rum.AllowedMentions.none(),
        )

    @emoji_archive.command(name="restore", aliases=["load"], usage="[attachment]")
    @commands.has_permissions(manage_emojis=True)
    @commands.max_concurrency(1, commands.BucketType.guild)
    @in_guild
    async def emoji_archive_restore(
        self, ctx: ElinaContext, attachment: Attachment = None
    ) -> None:
        """Restore emojis from an archive."""

        attachment = attachment or await first_attachment(ctx)
        if attachment is None:
            await ctx.send_command_help(self.emoji_archive_restore)
            return

        if not attachment.filename.lower().endswith(".zip"):
            await ctx.warn("The attachment must be a zip archive!")
            return

        added: list[rum.GuildEmoji] = []
        try:
            buffer = BytesIO(await attachment.read())
            with ZipFile(buffer, "r") as archive:
                entries = [
                    entry
                    for entry in archive.namelist()
                    if entry.lower().endswith(IMAGE_SUFFIXES)
                ]
                if len(entries) > (
                    ctx.guild.emoji_limit - len(ctx.guild.emojis)
                ):
                    await ctx.warn(
                        "The server doesn't have enough space for all the emojis in the archive!"
                    )
                    return

                async with ctx.typing():
                    for entry in entries:
                        stem = entry.rsplit("/", 1)[-1].rsplit(".", 1)[0]
                        name = clean_name(stem)
                        if len(name) < MIN_NAME or any(
                            emoji.name == name for emoji in ctx.guild.emojis
                        ):
                            continue

                        if len(ctx.guild.emojis) >= ctx.guild.emoji_limit:
                            await ctx.warn(
                                "The maximum amount of emojis has been reached!"
                            )
                            break

                        try:
                            created = await ctx.guild.create_custom_emoji(
                                name=name,
                                image=archive.read(entry),
                                reason=f"Archive loaded by {ctx.author}",
                            )
                        except rum.HTTPException:
                            continue

                        added.append(created)
        except BadZipFile:
            await ctx.warn("That isn't a valid zip archive!")
            return

        await ctx.approve(
            f"Restored {plural(added, 'emoji', markdown='`')} "
            f"from [`{attachment.filename}`]({attachment.url})"
        )

    # ----------------------------------------------------------------- sticker

    @commands.group(name="sticker", invoke_without_command=True, usage="[sticker]")
    @commands.has_permissions(manage_emojis=True)
    @in_guild
    async def sticker(
        self, ctx: ElinaContext, sticker: rum.GuildSticker = None
    ) -> None:
        """Various sticker related commands."""

        if sticker is None:
            await ctx.send_group_help(self.sticker)
            return

        await self._enlarge_sticker(ctx, sticker)

    @sticker.command(name="information", aliases=["i", "info", "details"], usage="<sticker>")
    @in_guild
    async def sticker_information(
        self, ctx: ElinaContext, sticker: rum.GuildSticker
    ) -> None:
        """View detailed information about a sticker."""

        details = (
            f"{sticker.name}\n"
            f"**ID**: `{sticker.id}`\n"
            f"**Format**: `{sticker.format.name}`\n"
            f"**Emoji**: `{sticker.emoji}`\n"
            f"**Description**: {sticker.description or 'None'}\n"
            f"**Created**: {format_dt(sticker.created_at, 'R')}\n"
            f"[Sticker URL]({sticker.url})"
        )
        if sticker.format is rum.StickerFormatType.lottie:
            await ctx.show(card(details))
        else:
            await ctx.show(media_card(details, sticker.url))

    @sticker.command(name="add", aliases=["create", "upload"], usage="[name]")
    @commands.has_permissions(manage_emojis=True)
    @in_guild
    async def sticker_add(self, ctx: ElinaContext, *, name: str = None) -> None:
        """Add a sticker to the server."""

        item = await self._message_sticker(ctx)
        if item is None:
            await ctx.send_command_help(self.sticker_add)
            return

        await self._create_sticker(ctx, item, name)

    @sticker.command(name="tag")
    @commands.has_permissions(manage_emojis=True)
    @in_guild
    async def sticker_tag(self, ctx: ElinaContext) -> None:
        """Rename all stickers to the server vanity."""

        if not ctx.guild.vanity_url_code:
            await ctx.warn("The server doesn't have a vanity URL!")
            return

        renamed = 0
        async with ctx.typing():
            for sticker in ctx.guild.stickers:
                if ctx.guild.vanity_url_code in sticker.name:
                    continue

                try:
                    await sticker.edit(
                        name=f"{sticker.name} /{ctx.guild.vanity_url_code}"[
                            :MAX_STICKER_NAME
                        ],
                        reason=f"Updated by {ctx.author}",
                    )
                except rum.HTTPException as error:
                    await ctx.warn(
                        "Failed to rename all stickers!"
                        f"\n{codeblock(error.text or str(error))}"
                    )
                    return

                renamed += 1

        await ctx.approve(
            f"Tagged {plural(renamed, 'sticker', markdown='`')} "
            f"with **/{ctx.guild.vanity_url_code}**."
        )

    @sticker.command(name="steal", aliases=["grab"], usage="[name]")
    @commands.has_permissions(manage_emojis=True)
    @in_guild
    async def sticker_steal(self, ctx: ElinaContext, *, name: str = None) -> None:
        """Steal a sticker from a message."""

        message = await replied(ctx)
        if message is None:
            async for candidate in ctx.channel.history(limit=25, before=ctx.message):
                if candidate.stickers:
                    message = candidate
                    break

        if message is None:
            await ctx.warn(
                "I couldn't find a message with a sticker in the past 25 messages!"
            )
            return

        if not message.stickers:
            await ctx.warn("That message doesn't have any stickers!")
            return

        item = message.stickers[0]
        if any(sticker.id == item.id for sticker in ctx.guild.stickers):
            await ctx.warn("That sticker is already in this server!")
            return

        await self._create_sticker(ctx, item, name)

    @sticker.command(name="rename", aliases=["name"], usage="<name>")
    @commands.has_permissions(manage_emojis=True)
    @in_guild
    async def sticker_rename(self, ctx: ElinaContext, *, name: str) -> None:
        """Rename an existing sticker."""

        item = await self._message_sticker(ctx)
        if item is None:
            await ctx.send_command_help(self.sticker_rename)
            return

        try:
            sticker = await item.fetch()
        except rum.HTTPException:
            await ctx.warn("Failed to fetch that sticker!")
            return

        if not isinstance(sticker, rum.GuildSticker):
            await ctx.warn("Stickers cannot be default stickers!")
            return

        if sticker.guild_id != ctx.guild.id:
            await ctx.warn("That sticker is not in this server!")
            return

        if len(name) < MIN_NAME:
            await ctx.warn("The sticker name must be at least **2 characters** long!")
            return

        name = name[:MAX_STICKER_NAME]
        try:
            await sticker.edit(name=name, reason=f"Updated by {ctx.author}")
        except rum.HTTPException as error:
            await ctx.warn(
                "Failed to rename the sticker!"
                f"\n{codeblock(error.text or str(error))}"
            )
            return

        await ctx.approve(f"Renamed the sticker to **{name}**")

    @sticker.command(name="delete", aliases=["remove", "del"])
    @commands.has_permissions(manage_emojis=True)
    @in_guild
    async def sticker_delete(self, ctx: ElinaContext) -> None:
        """Delete an existing sticker."""

        item = await self._message_sticker(ctx)
        if item is None:
            await ctx.send_command_help(self.sticker_delete)
            return

        try:
            sticker = await item.fetch()
        except rum.HTTPException:
            await ctx.warn("Failed to fetch that sticker!")
            return

        if not isinstance(sticker, rum.GuildSticker):
            await ctx.warn("Stickers cannot be default stickers!")
            return

        if sticker.guild_id != ctx.guild.id:
            await ctx.warn("That sticker is not in this server!")
            return

        try:
            await sticker.delete(reason=f"Deleted by {ctx.author}")
        except rum.HTTPException as error:
            await ctx.warn(
                "Failed to delete the sticker!"
                f"\n{codeblock(error.text or str(error))}"
            )
            return

        await ctx.approve(f"Deleted the sticker **{sticker.name}**.")

    @sticker.command(name="archive", aliases=["zip"])
    @commands.has_permissions(manage_emojis=True)
    @commands.cooldown(1, 30, commands.BucketType.guild)
    @in_guild
    async def sticker_archive(self, ctx: ElinaContext) -> None:
        """Archive all stickers into a zip file."""

        if ctx.guild.premium_tier < 2:
            await ctx.warn(
                "The server must have at least Level 2 to use this command!"
            )
            return

        if not ctx.guild.stickers:
            await ctx.warn("There are no stickers to archive.")
            return

        buffer = BytesIO()
        async with ctx.typing():
            with ZipFile(buffer, "w") as archive:
                for index, sticker in enumerate(ctx.guild.stickers):
                    try:
                        data = await sticker.read()
                    except (rum.HTTPException, TypeError):
                        continue

                    suffix = image_suffix(data, sticker.format.file_extension)
                    name = f"{sticker.name}.{suffix}"
                    if name in archive.namelist():
                        name = f"{sticker.name}_{index}.{suffix}"

                    archive.writestr(name, data)

            buffer.seek(0)

        await ctx.reply(
            file=rum.File(
                buffer, filename=f"{ctx.guild.name.replace('/', '-')}_stickers.zip"
            ),
            mention_author=False,
            allowed_mentions=rum.AllowedMentions.none(),
        )


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Expressions(bot))

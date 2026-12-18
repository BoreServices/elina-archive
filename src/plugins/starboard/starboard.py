from __future__ import annotations

import json
import time
from contextlib import suppress

import rum
from rum import ui
from rum.ext import commands
from rum.utils import format_dt

from src.core.context import ElinaContext
from src.core.ui.embed import card, container

DEFAULT_COUNT = 1
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp")


def in_guild(function):
    return commands.guild_only()(function)


def _ids(raw: str | None) -> list[int]:
    if not raw:
        return []
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(value, list):
        return []

    ids: list[int] = []
    for entry in value:
        with suppress(TypeError, ValueError):
            ids.append(int(entry))
    return ids


def _is_image(attachment: rum.Attachment) -> bool:
    content_type = attachment.content_type or ""
    return content_type.startswith("image/") or attachment.filename.lower().endswith(
        IMAGE_EXTENSIONS
    )


def _message_text(message: rum.Message) -> str:
    lines: list[str] = []
    if message.content:
        lines.append(message.content)

    for embed in message.embeds:
        if embed.title:
            lines.append(f"**{embed.title}**")
        if embed.description:
            lines.append(embed.description)
        for field in embed.fields:
            lines.append(f"**{field.name}**\n{field.value}")
        if embed.footer and embed.footer.text:
            lines.append(f"-# {embed.footer.text}")

    for attachment in message.attachments:
        if not _is_image(attachment):
            lines.append(f"📎 [{attachment.filename}]({attachment.url})")

    if message.stickers:
        lines.append(" ".join(sticker.name for sticker in message.stickers))

    reference = message.reference
    if reference is not None:
        resolved = reference.resolved
        if isinstance(resolved, rum.Message):
            lines.append(f"↩️ Replying to [{resolved.author}]({resolved.jump_url})")
        else:
            lines.append("↩️ Replying to a deleted message")

    return "\n".join(line for line in lines if line) or "No content"


def entry_view(
    message: rum.Message, emoji: str, count: int
) -> ui.DesignerView:
    header = f"## {emoji} {count}"
    if message.channel is not None:
        header += f" · {message.channel.mention}"

    block = container(
        "\n".join(
            [
                header,
                f"**{message.author}** · {format_dt(message.created_at, 'R')}",
                "{separator.small}",
                _message_text(message),
            ]
        )
    )

    images = [att.url for att in message.attachments if _is_image(att)][:4]
    if images:
        block.add_gallery(*(rum.MediaGalleryItem(url) for url in images))

    block.add_row(ui.Button(label="Jump to message", url=message.jump_url))
    return ui.DesignerView(block, timeout=None, store=False)


class ValidEmoji(commands.EmojiConverter):
    """A custom emoji, or a unicode emoji left as-is."""

    async def convert(self, ctx: commands.Context, argument: str) -> str:
        try:
            return str(await super().convert(ctx, argument))
        except commands.BadArgument:
            if not argument or argument.isalnum():
                raise commands.BadArgument("This is not an emoji")
            return argument


class Starboard(commands.Cog):
    """Showcase the best messages in your server."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._cooldowns: dict[int, float] = {}

    # ------------------------------------------------------------------ helpers

    async def _enabled(self, guild_id: int) -> bool:
        value = await self.bot.settings.get(guild_id, "starboard_enabled", "0")
        return value in ("1", "true", "True")

    async def _config(self, guild_id: int) -> dict:
        settings = self.bot.settings
        return {
            "enabled": await self._enabled(guild_id),
            "channel_id": await settings.get_int(guild_id, "starboard_channel", 0),
            "emoji": await settings.get(guild_id, "starboard_emoji"),
            "count": await settings.get_int(
                guild_id, "starboard_count", DEFAULT_COUNT
            ),
            "ignored": _ids(await settings.get(guild_id, "starboard_ignored")),
        }

    async def _require_enabled(self, ctx: ElinaContext) -> bool:
        if await self._enabled(ctx.guild.id):
            return True
        await ctx.warn(
            "Starboard module is **not** enabled\n"
            f"> Use `{ctx.clean_prefix}starboard enable` to enable it"
        )
        return False

    async def _ignored(self, guild_id: int) -> list[int]:
        return _ids(await self.bot.settings.get(guild_id, "starboard_ignored"))

    async def _listing(
        self, ctx: ElinaContext, title: str, entries: list[str], per_page: int = 10
    ) -> None:
        if not entries:
            await ctx.warn(f"No **{title.lower()}** found.")
            return

        pages = [
            f"## {title}\n" + "\n".join(entries[index : index + per_page])
            for index in range(0, len(entries), per_page)
        ]
        if len(pages) == 1:
            await ctx.show(card(pages[0]))
        else:
            await ctx.paginate(pages)

    # ------------------------------------------------------------------- config

    @commands.group(name="starboard", invoke_without_command=True)
    @in_guild
    async def starboard(self, ctx: ElinaContext) -> None:
        """Showcase the best messages in your server"""
        await ctx.send_group_help(ctx.command)

    @starboard.command(name="enable", aliases=["on"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def starboard_enable(self, ctx: ElinaContext) -> None:
        """Enable the starboard module"""

        if await self._enabled(ctx.guild.id):
            await ctx.warn(
                "Starboard module is **already** enabled\n"
                f"> Use `{ctx.clean_prefix}starboard disable` to disable it"
            )
            return

        await self.bot.settings.set(ctx.guild.id, "starboard_enabled", 1)
        await ctx.approve("Starboard module has been **enabled** in this server")

    @starboard.command(name="disable", aliases=["off"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def starboard_disable(self, ctx: ElinaContext) -> None:
        """Disable the starboard module"""

        if not await self._enabled(ctx.guild.id):
            await ctx.warn("Starboard module is **not** enabled")
            return

        if not await ctx.yes_no(
            "Are you sure you want to **disable** starboard?"
        ):
            return

        await self.bot.settings.set(ctx.guild.id, "starboard_enabled", 0)
        await ctx.approve("Starboard module has been **disabled** in this server")

    @starboard.command(name="emoji", usage="[emoji]")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def starboard_emoji(self, ctx: ElinaContext, emoji: ValidEmoji) -> None:
        """Sets the emoji that triggers the starboard messages"""

        if not await self._require_enabled(ctx):
            return

        await self.bot.settings.set(ctx.guild.id, "starboard_emoji", emoji)
        await ctx.approve(f"Set starboard emoji to {emoji}")

    @starboard.command(name="count", usage="[count]")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def starboard_count(self, ctx: ElinaContext, count: int) -> None:
        """Sets the default amount stars needed to post"""

        if not await self._require_enabled(ctx):
            return
        if count < 1:
            await ctx.warn("Number can't be **lower** than **1**")
            return

        await self.bot.settings.set(ctx.guild.id, "starboard_count", count)
        await ctx.approve(f"Set starboard count to **{count}**")

    @starboard.command(name="channel", usage="[channel]")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def starboard_channel(
        self, ctx: ElinaContext, channel: rum.TextChannel
    ) -> None:
        """Sets the channel where starboard messages will be sent to"""

        if not await self._require_enabled(ctx):
            return

        await self.bot.settings.set(ctx.guild.id, "starboard_channel", channel.id)
        await ctx.approve(f"Set starboard channel to **{channel.mention}**")

    @starboard.command(name="config")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def starboard_config(self, ctx: ElinaContext) -> None:
        """View the settings for starboard in guild"""

        if not await self._require_enabled(ctx):
            return

        config = await self._config(ctx.guild.id)
        if not config["channel_id"] and not config["emoji"]:
            await ctx.warn("Starboard is **not** configured")
            return

        channel = (
            f"<#{config['channel_id']}>" if config["channel_id"] else "Not set"
        )
        emoji = config["emoji"] or "Not set"
        ignored = ", ".join(f"<#{channel_id}>" for channel_id in config["ignored"])
        await ctx.show(
            card(
                f"## Starboard Settings\n"
                f"**Channel**: {channel}\n"
                f"**Emoji**: {emoji}\n"
                f"**Count**: `{config['count']}`\n"
                f"**Ignored Channels**: {ignored or 'None'}"
            )
        )

    @starboard.command(name="reset")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def starboard_reset(self, ctx: ElinaContext) -> None:
        """Resets guild's configuration for starboard"""

        if not await self._require_enabled(ctx):
            return
        if not await ctx.yes_no(
            "Are you sure you want to **reset** the starboard configuration?"
        ):
            return

        for key in (
            "starboard_channel",
            "starboard_emoji",
            "starboard_count",
            "starboard_ignored",
        ):
            await self.bot.settings.remove(ctx.guild.id, key)

        await ctx.approve("Resetted the starboard configuration")

    # ------------------------------------------------------------------- ignore

    @starboard.group(name="ignore", invoke_without_command=True)
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def starboard_ignore(self, ctx: ElinaContext) -> None:
        """Ignore channels from starboard"""
        await ctx.send_group_help(ctx.command)

    @starboard_ignore.command(name="add", usage="[channel]")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def starboard_ignore_add(
        self, ctx: ElinaContext, channel: rum.TextChannel
    ) -> None:
        """Add a channel to the ignore list"""

        if not await self._require_enabled(ctx):
            return

        ignored = await self._ignored(ctx.guild.id)
        if channel.id in ignored:
            await ctx.warn("This channel is already ignored")
            return

        ignored.append(channel.id)
        await self.bot.settings.set(
            ctx.guild.id, "starboard_ignored", json.dumps(ignored)
        )
        await ctx.approve(f"Added {channel.mention} to the ignore list")

    @starboard_ignore.command(name="remove", usage="[channel]")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def starboard_ignore_remove(
        self, ctx: ElinaContext, channel: rum.TextChannel
    ) -> None:
        """Remove a channel from the ignore list"""

        if not await self._require_enabled(ctx):
            return

        ignored = await self._ignored(ctx.guild.id)
        if channel.id not in ignored:
            await ctx.warn("This channel is not ignored")
            return

        ignored.remove(channel.id)
        await self.bot.settings.set(
            ctx.guild.id, "starboard_ignored", json.dumps(ignored)
        )
        await ctx.approve(f"Removed {channel.mention} from the ignore list")

    @starboard_ignore.command(name="list", aliases=["ls"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def starboard_ignore_list(self, ctx: ElinaContext) -> None:
        """View every ignored channel"""

        if not await self._require_enabled(ctx):
            return

        ignored = await self._ignored(ctx.guild.id)
        await self._listing(
            ctx,
            "Ignored Channels",
            [f"<#{channel_id}> (`{channel_id}`)" for channel_id in ignored],
        )

    # ---------------------------------------------------------------- listeners

    async def _starboard_message(
        self, payload: rum.RawReactionActionEvent
    ) -> tuple[rum.Message, dict] | None:
        if payload.guild_id is None:
            return None

        guild = self.bot.get_guild(payload.guild_id)
        if guild is None:
            return None

        config = await self._config(guild.id)
        if (
            not config["enabled"]
            or not config["channel_id"]
            or not config["emoji"]
        ):
            return None
        if payload.channel_id in config["ignored"]:
            return None
        if payload.channel_id == config["channel_id"]:
            return None
        if str(payload.emoji) != config["emoji"]:
            return None

        channel = guild.get_channel_or_thread(payload.channel_id)
        if channel is None:
            return None

        try:
            message = await channel.fetch_message(payload.message_id)
        except (rum.NotFound, rum.Forbidden, rum.HTTPException):
            return None

        return message, config

    def _count(self, message: rum.Message, emoji: str) -> int:
        for reaction in message.reactions:
            if str(reaction.emoji) == emoji:
                return reaction.count
        return 0

    async def _publish(
        self,
        message: rum.Message,
        config: dict,
        count: int,
        record: dict | None,
    ) -> None:
        channel = message.guild.get_channel(config["channel_id"])
        if not isinstance(channel, rum.TextChannel):
            return

        view = entry_view(message, config["emoji"], count)
        if record is not None:
            target = channel.get_partial_message(record["starboard_message_id"])
            try:
                await target.edit(
                    view=view, allowed_mentions=rum.AllowedMentions.none()
                )
                return
            except rum.NotFound:
                await self.bot.database.execute(
                    "DELETE FROM starboard_entry WHERE guild_id = ? AND message_id = ?",
                    (message.guild.id, message.id),
                )
            except rum.HTTPException:
                return

        try:
            posted = await channel.send(
                view=view, allowed_mentions=rum.AllowedMentions.none()
            )
        except (rum.HTTPException, rum.Forbidden):
            return

        await self.bot.database.execute(
            """
            INSERT INTO starboard_entry
            (guild_id, channel_id, message_id, starboard_message_id)
            VALUES (?, ?, ?, ?)
            ON CONFLICT (guild_id, message_id) DO UPDATE SET
                channel_id = excluded.channel_id,
                starboard_message_id = excluded.starboard_message_id
            """,
            (message.guild.id, message.channel.id, message.id, posted.id),
        )

    async def _remove_entry(self, guild: rum.Guild, record: dict) -> None:
        config = await self._config(guild.id)
        channel = guild.get_channel(config["channel_id"])
        if isinstance(channel, rum.TextChannel):
            with suppress(rum.NotFound, rum.Forbidden, rum.HTTPException):
                await channel.get_partial_message(
                    record["starboard_message_id"]
                ).delete()

        await self.bot.database.execute(
            "DELETE FROM starboard_entry WHERE guild_id = ? AND message_id = ?",
            (guild.id, record["message_id"]),
        )

    async def _handle(self, payload: rum.RawReactionActionEvent) -> None:
        if payload.guild_id is None:
            return

        now = time.monotonic()
        if now - self._cooldowns.get(payload.message_id, 0) < 2:
            return
        self._cooldowns[payload.message_id] = now
        if len(self._cooldowns) > 1000:
            self._cooldowns.clear()

        result = await self._starboard_message(payload)
        if result is None:
            return

        message, config = result
        count = self._count(message, config["emoji"])
        record = await self.bot.database.fetchone(
            "SELECT * FROM starboard_entry WHERE guild_id = ? AND message_id = ?",
            (message.guild.id, message.id),
        )

        if count >= config["count"]:
            await self._publish(message, config, count, record)
        elif record is not None:
            await self._remove_entry(message.guild, record)

    @commands.Cog.listener("on_raw_reaction_add")
    async def starboard_add(self, payload: rum.RawReactionActionEvent) -> None:
        await self._handle(payload)

    @commands.Cog.listener("on_raw_reaction_remove")
    async def starboard_remove(self, payload: rum.RawReactionActionEvent) -> None:
        await self._handle(payload)

    @commands.Cog.listener("on_raw_message_delete")
    async def starboard_deleted(
        self, payload: rum.RawMessageDeleteEvent
    ) -> None:
        record = await self.bot.database.fetchone(
            "SELECT * FROM starboard_entry WHERE starboard_message_id = ? OR message_id = ?",
            (payload.message_id, payload.message_id),
        )
        if record is None:
            return

        if record["starboard_message_id"] == payload.message_id:
            await self.bot.database.execute(
                "DELETE FROM starboard_entry WHERE guild_id = ? AND message_id = ?",
                (record["guild_id"], record["message_id"]),
            )
            return

        guild = self.bot.get_guild(payload.guild_id) if payload.guild_id else None
        if guild is not None:
            await self._remove_entry(guild, record)


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Starboard(bot))

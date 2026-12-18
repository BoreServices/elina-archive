from __future__ import annotations

import re
from contextlib import suppress

import rum
from rum import ui
from rum.ext import commands

from src.core.context import ElinaContext
from src.core.ui.embed import ACCENT_COLOUR, card, container

SUBMIT_BUTTON = "confession:submit"
REPLY_BUTTON = "confession:reply"
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp")
LINK_PATTERN = re.compile(
    r"[(http(s)?):\/\/(www\.)?a-zA-Z0-9@:%._\+~#=]{2,256}\.[a-z]{2,6}\b"
    r"([-a-zA-Z0-9@:%_\+.~#?&//=]*)"
)
ENTRIES_PER_PAGE = 10


def in_guild(function):
    return commands.guild_only()(function)


def _has_link(content: str) -> bool:
    return bool(LINK_PATTERN.search(content))


def _valid_attachment(value: str) -> bool:
    return not value or value.lower().endswith(IMAGE_EXTENSIONS)


def confession_text(title: str, content: str) -> str:
    return f"## {title}\n```{content}```"


def confession_block(
    title: str, content: str, attachment: str = "", button: ui.Button | None = None
) -> ui.Container:
    block = ui.Container(
        ui.TextDisplay(confession_text(title, content)),
        colour=ACCENT_COLOUR,
    )
    if attachment:
        block.add_item(ui.MediaGallery(rum.MediaGalleryItem(attachment)))
    if button is not None:
        block.add_row(button)
    return block


# ------------------------------------------------------------------ persistent ui


class ConfessionSubmitView(ui.DesignerView):
    """The persistent button that opens the confession modal."""

    def __init__(self, cog: "Confessions", *, store: bool = True) -> None:
        self.cog = cog
        button = ui.Button(
            label="Submit a confession",
            emoji="💬",
            style=rum.ButtonStyle.primary,
            custom_id=SUBMIT_BUTTON,
        )
        button.callback = self.submit
        block = container(
            "## Confessions\n"
            "Press the button below to submit a confession anonymously."
        )
        block.add_row(button)
        super().__init__(block, timeout=None, store=store)

    async def submit(self, interaction: rum.Interaction) -> None:
        await self.cog.open_submit(interaction)


class ConfessionReplyView(ui.DesignerView):
    """The persistent reply button attached to a confession or reply."""

    def __init__(
        self,
        cog: "Confessions",
        title: str = "Confessions",
        content: str = "Press the button below to reply anonymously.",
        attachment: str = "",
        *,
        store: bool = True,
    ) -> None:
        self.cog = cog
        button = ui.Button(
            label="Reply",
            emoji="↩️",
            style=rum.ButtonStyle.secondary,
            custom_id=REPLY_BUTTON,
        )
        button.callback = self.reply
        super().__init__(
            confession_block(title, content, attachment, button),
            timeout=None,
            store=store,
        )

    async def reply(self, interaction: rum.Interaction) -> None:
        await self.cog.open_reply(interaction)


class ConfessionModal(ui.Modal):
    """Submit a new anonymous confession."""

    def __init__(self, cog: "Confessions") -> None:
        self.cog = cog
        self.content = ui.InputText(
            label="Confession Content",
            style=rum.InputTextStyle.long,
            required=True,
            max_length=2000,
        )
        self.attachment = ui.InputText(
            label="Attachment (Optional)",
            style=rum.InputTextStyle.short,
            required=False,
            placeholder="https://example.com/image.png",
        )
        super().__init__(self.content, self.attachment, title="Submit a Confession")

    async def callback(self, interaction: rum.Interaction) -> None:
        await self.cog.submit_confession(
            interaction, self.content.value or "", self.attachment.value or ""
        )


class ConfessionReplyModal(ui.Modal):
    """Reply anonymously to a confession."""

    def __init__(self, cog: "Confessions", message_id: int) -> None:
        self.cog = cog
        self.message_id = message_id
        self.content = ui.InputText(
            label="Reply Content",
            style=rum.InputTextStyle.long,
            required=True,
            max_length=2000,
        )
        self.attachment = ui.InputText(
            label="Attachment (Optional)",
            style=rum.InputTextStyle.short,
            required=False,
            placeholder="https://example.com/image.png",
        )
        super().__init__(self.content, self.attachment, title="Submit a Reply")

    async def callback(self, interaction: rum.Interaction) -> None:
        await self.cog.submit_reply(
            interaction,
            self.message_id,
            self.content.value or "",
            self.attachment.value or "",
        )


# ------------------------------------------------------------------------- cog


class Confessions(commands.Cog):
    """Confess anonymously and reply to other confessions."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._webhooks: dict[int, rum.Webhook] = {}

    # ------------------------------------------------------------------ helpers

    async def _config(self, guild_id: int) -> dict | None:
        return await self.bot.database.fetchone(
            "SELECT * FROM confess WHERE guild_id = ?", (guild_id,)
        )

    async def _require_config(self, ctx: ElinaContext) -> dict | None:
        config = await self._config(ctx.guild.id)
        if config is None:
            await ctx.warn("Confessions aren't **enabled** in this server")
        return config

    async def _record(self, message_id: int) -> dict | None:
        return await self.bot.database.fetchone(
            "SELECT * FROM confess_messages WHERE message_id = ?", (message_id,)
        )

    async def _muted(self, guild_id: int, user_id: int) -> bool:
        record = await self.bot.database.fetchone(
            "SELECT confession FROM confess_mute WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        return record is not None

    async def _threads(self, guild_id: int) -> bool:
        value = await self.bot.settings.get(guild_id, "confessions_threads", "1")
        return value in ("1", "true", "True")

    async def _respond(
        self, interaction: rum.Interaction, message: str, *, ephemeral: bool = True
    ) -> None:
        view = card(message)
        if interaction.response.is_done():
            await interaction.followup.send(view=view, ephemeral=ephemeral)
        else:
            await interaction.response.send_message(view=view, ephemeral=ephemeral)

    async def _listing(
        self, ctx: ElinaContext, title: str, entries: list[str]
    ) -> None:
        if not entries:
            await ctx.warn(f"No **{title.lower()}** found.")
            return

        pages = [
            f"## {title}\n"
            + "\n".join(entries[index : index + ENTRIES_PER_PAGE])
            for index in range(0, len(entries), ENTRIES_PER_PAGE)
        ]
        if len(pages) == 1:
            await ctx.show(card(pages[0]))
        else:
            await ctx.paginate(pages)

    def _webhook(self, channel: rum.TextChannel) -> rum.Webhook | None:
        return self._webhooks.get(channel.id)

    async def _fetch_webhook(
        self, channel: rum.TextChannel
    ) -> rum.Webhook | None:
        cached = self._webhook(channel)
        if cached is not None:
            return cached

        if not channel.permissions_for(channel.guild.me).manage_webhooks:
            return None

        try:
            hooks = await channel.webhooks()
        except (rum.HTTPException, rum.Forbidden):
            return None

        webhook = next(
            (
                hook
                for hook in hooks
                if hook.name == "Confessions" and hook.token is not None
            ),
            None,
        )
        if webhook is None:
            try:
                webhook = await channel.create_webhook(name="Confessions")
            except (rum.HTTPException, rum.Forbidden):
                return None

        self._webhooks[channel.id] = webhook
        return webhook

    async def _post(
        self, channel: rum.TextChannel, view: ui.DesignerView
    ) -> rum.Message:
        webhook = await self._fetch_webhook(channel)
        if webhook is not None:
            try:
                return await webhook.send(
                    view=view, username="Anonymous", wait=True
                )
            except (rum.HTTPException, rum.Forbidden):
                self._webhooks.pop(channel.id, None)

        return await channel.send(view=view)

    async def _next(self, guild_id: int) -> int:
        config = await self._config(guild_id)
        count = (config["confession"] or 0) + 1 if config else 1
        await self.bot.database.execute(
            "UPDATE confess SET confession = ? WHERE guild_id = ?", (count, guild_id)
        )
        return count

    # ------------------------------------------------------------ persistent ui

    @commands.Cog.listener("on_ready")
    async def register_persistent_views(self) -> None:
        self.bot.add_view(ConfessionSubmitView(self))
        self.bot.add_view(ConfessionReplyView(self))

    # ------------------------------------------------------------- interaction

    async def open_submit(self, interaction: rum.Interaction) -> None:
        if interaction.guild is None:
            return await self._respond(
                interaction, "You can't use this in DMs"
            )

        if await self._muted(interaction.guild.id, interaction.user.id):
            return await self._respond(
                interaction,
                "You are **muted** from sending confessions in this server",
            )

        config = await self._config(interaction.guild.id)
        if config is None:
            return await self._respond(
                interaction, "Confessions aren't enabled in this server"
            )

        await interaction.response.send_modal(ConfessionModal(self))

    async def open_reply(self, interaction: rum.Interaction) -> None:
        if interaction.guild is None:
            return await self._respond(
                interaction, "You can't use this in DMs"
            )
        if interaction.message is None:
            return await self._respond(
                interaction, "This confession is no longer available"
            )

        record = await self._record(interaction.message.id)
        if record is None:
            return await self._respond(
                interaction,
                "This confession is no longer available for replies",
            )

        if await self._muted(interaction.guild.id, interaction.user.id):
            return await self._respond(
                interaction,
                "You are **muted** from sending confessions in this server",
            )

        await interaction.response.send_modal(
            ConfessionReplyModal(self, interaction.message.id)
        )

    async def submit_confession(
        self, interaction: rum.Interaction, content: str, attachment: str
    ) -> None:
        await interaction.response.defer()
        if interaction.guild is None:
            return

        if _has_link(content):
            return await self._respond(
                interaction, "You cannot use links in a confession"
            )
        if not _valid_attachment(attachment):
            return await self._respond(
                interaction,
                "Your attachment is not valid. The file must end in "
                "`.png`, `.jpg`, `.jpeg`, `.gif` or `.webp`.",
            )

        config = await self._config(interaction.guild.id)
        if config is None:
            return await self._respond(
                interaction, "Confessions aren't enabled in this server"
            )

        channel = interaction.guild.get_channel(config["channel_id"])
        if not isinstance(channel, rum.TextChannel):
            return await self._respond(
                interaction, "Confession channel is **invalid**"
            )

        count = await self._next(interaction.guild.id)
        view = ConfessionReplyView(
            self,
            f"Anonymous Confession (#{count})",
            content,
            attachment,
            store=False,
        )
        try:
            message = await self._post(channel, view)
        except (rum.HTTPException, rum.Forbidden):
            return await self._respond(
                interaction,
                f"I couldn't send a confession to {channel.mention}",
            )

        await self.bot.database.execute(
            "INSERT INTO confess_members (guild_id, user_id, confession) VALUES (?, ?, ?)",
            (interaction.guild.id, interaction.user.id, count),
        )
        thread_id = None
        if await self._threads(interaction.guild.id):
            with suppress(rum.HTTPException, rum.Forbidden):
                thread = await channel.create_thread(
                    name=f"Confession #{count} Replies"[:100],
                    message=message,
                    auto_archive_duration=10080,
                )
                thread_id = thread.id

        await self.bot.database.execute(
            "INSERT INTO confess_messages (guild_id, message_id, confession, root_confession, thread_id) VALUES (?, ?, ?, ?, ?)",
            (interaction.guild.id, message.id, count, count, thread_id),
        )

        await self._respond(
            interaction, f"Sent your confession in [this message]({message.jump_url})"
        )

    async def submit_reply(
        self,
        interaction: rum.Interaction,
        message_id: int,
        content: str,
        attachment: str,
    ) -> None:
        await interaction.response.defer()
        if interaction.guild is None:
            return

        record = await self._record(message_id)
        if record is None:
            return await self._respond(
                interaction, "This confession is no longer available"
            )

        if _has_link(content):
            return await self._respond(
                interaction, "You cannot use links in a confession"
            )
        if not _valid_attachment(attachment):
            return await self._respond(
                interaction,
                "Your attachment is not valid. The file must end in "
                "`.png`, `.jpg`, `.jpeg`, `.gif` or `.webp`.",
            )

        target = interaction.channel
        if target is None:
            return await self._respond(
                interaction, "This confession is no longer available"
            )
        thread = None
        if (
            await self._threads(interaction.guild.id)
            and not isinstance(target, rum.Thread)
            and interaction.message is not None
        ):
            thread = interaction.message.thread
            if thread is None:
                with suppress(rum.HTTPException, rum.Forbidden):
                    thread = await interaction.message.create_thread(
                        name=f"Confession #{record['root_confession']} Replies"[:100],
                        auto_archive_duration=10080,
                    )
            if thread is not None:
                target = thread

        count = await self._next(interaction.guild.id)
        view = ConfessionReplyView(
            self,
            f"Anonymous Reply (#{count})",
            content,
            attachment,
            store=False,
        )
        try:
            message = await target.send(view=view)
        except (rum.HTTPException, rum.Forbidden):
            return await self._respond(
                interaction, "I couldn't send your reply"
            )

        await self.bot.database.execute(
            "INSERT INTO confess_members (guild_id, user_id, confession) VALUES (?, ?, ?)",
            (interaction.guild.id, interaction.user.id, count),
        )
        await self.bot.database.execute(
            "INSERT INTO confess_messages (guild_id, message_id, confession, root_confession, thread_id) VALUES (?, ?, ?, ?, ?)",
            (
                interaction.guild.id,
                message.id,
                count,
                record["root_confession"],
                thread.id if thread is not None else record["thread_id"],
            ),
        )
        if thread is not None:
            await self.bot.database.execute(
                "UPDATE confess_messages SET thread_id = ? WHERE guild_id = ? AND root_confession = ?",
                (thread.id, interaction.guild.id, record["root_confession"]),
            )

        author = await self.bot.database.fetchone(
            "SELECT user_id FROM confess_members WHERE guild_id = ? AND confession = ?",
            (interaction.guild.id, record["root_confession"]),
        )
        owner = (
            interaction.guild.get_member(author["user_id"]) if author else None
        )
        if owner is not None and owner.id != interaction.user.id:
            with suppress(rum.HTTPException, rum.Forbidden):
                await owner.send(
                    view=card(
                        "## New reply\n"
                        f"Someone replied to your confession: {message.jump_url}"
                    )
                )

        await self._respond(
            interaction, f"Sent your reply in [this message]({message.jump_url})"
        )

    # ----------------------------------------------------------------- commands

    @commands.command(name="confess")
    @in_guild
    async def confess(self, ctx: ElinaContext) -> None:
        """Anonymously confess your thoughts"""

        if await self._require_config(ctx) is None:
            return
        if await self._muted(ctx.guild.id, ctx.author.id):
            await ctx.warn(
                "You are **muted** from sending confessions in this server"
            )
            return

        await ctx.show(ConfessionSubmitView(self, store=False))
        with suppress(rum.HTTPException, rum.NotFound, rum.Forbidden):
            await ctx.message.delete()

    @commands.group(
        name="confessions", aliases=["conf"], invoke_without_command=True
    )
    @in_guild
    async def confessions(self, ctx: ElinaContext) -> None:
        """Setup the confessions module"""
        await ctx.send_group_help(ctx.command)

    @confessions.command(name="enable")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def confessions_enable(
        self, ctx: ElinaContext, *, channel: rum.TextChannel
    ) -> None:
        """Enable the confessions module"""

        config = await self._config(ctx.guild.id)
        if config is None:
            await self.bot.database.execute(
                "INSERT INTO confess (guild_id, channel_id, confession) VALUES (?, ?, 0)",
                (ctx.guild.id, channel.id),
            )
        else:
            await self.bot.database.execute(
                "UPDATE confess SET channel_id = ? WHERE guild_id = ?",
                (channel.id, ctx.guild.id),
            )
        await ctx.approve(f"Confession channel set to {channel.mention}")

    @confessions.command(name="disable")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def confessions_disable(self, ctx: ElinaContext) -> None:
        """Disable the confessions module"""

        if await self._require_config(ctx) is None:
            return

        for table in (
            "confess",
            "confess_members",
            "confess_mute",
            "confess_messages",
        ):
            await self.bot.database.execute(
                f"DELETE FROM {table} WHERE guild_id = ?", (ctx.guild.id,)
            )
        await self.bot.settings.remove(ctx.guild.id, "confessions_threads")
        await ctx.approve("Confessions disabled")

    @confessions.command(name="channel", usage="[channel]")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def confessions_channel(
        self, ctx: ElinaContext, *, channel: rum.TextChannel
    ) -> None:
        """Set the confession channel"""

        if await self._require_config(ctx) is None:
            return

        await self.bot.database.execute(
            "UPDATE confess SET channel_id = ? WHERE guild_id = ?",
            (channel.id, ctx.guild.id),
        )
        await ctx.approve(f"Confession channel set to {channel.mention}")

    @confessions.command(name="panel", usage="[channel]")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def confessions_panel(
        self, ctx: ElinaContext, channel: rum.TextChannel = None
    ) -> None:
        """Send the confession panel to a channel"""

        if await self._require_config(ctx) is None:
            return

        channel = channel or ctx.channel
        try:
            await channel.send(view=ConfessionSubmitView(self, store=False))
        except (rum.HTTPException, rum.Forbidden):
            await ctx.warn(f"I couldn't send the panel to {channel.mention}")
            return
        await ctx.approve(f"Sent the confession panel to {channel.mention}")

    @confessions.command(name="threads", aliases=["thread"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def confessions_threads(self, ctx: ElinaContext) -> None:
        """Enable or disable reply threads"""

        if await self._require_config(ctx) is None:
            return

        enabled = await self._threads(ctx.guild.id)
        await self.bot.settings.set(
            ctx.guild.id, "confessions_threads", 0 if enabled else 1
        )
        await ctx.approve(
            f"Reply threads are now **{'disabled' if enabled else 'enabled'}**"
        )

    @confessions.command(name="mute", usage="[confession]")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def confessions_mute(self, ctx: ElinaContext, id: int) -> None:
        """Mute a user from sending confessions"""

        if await self._require_config(ctx) is None:
            return

        confession = await self.bot.database.fetchone(
            "SELECT user_id FROM confess_members WHERE guild_id = ? AND confession = ?",
            (ctx.guild.id, id),
        )
        if confession is None:
            await ctx.warn(f"Confession **{id}** doesn't exist")
            return

        muted = await self.bot.database.fetchone(
            "SELECT user_id FROM confess_mute WHERE guild_id = ? AND confession = ?",
            (ctx.guild.id, id),
        )
        if muted is not None:
            await ctx.warn(f"Confession author **#{id}** is already **muted**")
            return

        await self.bot.database.execute(
            "INSERT INTO confess_mute (guild_id, user_id, confession) VALUES (?, ?, ?)",
            (ctx.guild.id, confession["user_id"], id),
        )
        await ctx.approve(f"Author of confession **#{id}** has been **muted**")

    @confessions.command(name="unmute", usage="[confession]")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def confessions_unmute(self, ctx: ElinaContext, id: int) -> None:
        """Unmute a user from sending confessions"""

        if await self._require_config(ctx) is None:
            return

        confession = await self.bot.database.fetchone(
            "SELECT user_id FROM confess_members WHERE guild_id = ? AND confession = ?",
            (ctx.guild.id, id),
        )
        if confession is None:
            await ctx.warn(f"Confession **{id}** doesn't exist")
            return

        muted = await self.bot.database.fetchone(
            "SELECT user_id FROM confess_mute WHERE guild_id = ? AND confession = ?",
            (ctx.guild.id, id),
        )
        if muted is None:
            await ctx.warn(f"Confession author **#{id}** isn't **muted**")
            return

        await self.bot.database.execute(
            "DELETE FROM confess_mute WHERE guild_id = ? AND user_id = ? AND confession = ?",
            (ctx.guild.id, confession["user_id"], id),
        )
        await ctx.approve(f"Author of confession **#{id}** has been **unmuted**")

    @confessions.command(name="muted")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def confessions_muted(self, ctx: ElinaContext) -> None:
        """List all confessions muted users"""

        if await self._require_config(ctx) is None:
            return

        muted = await self.bot.database.fetchall(
            "SELECT user_id, confession FROM confess_mute WHERE guild_id = ? ORDER BY confession",
            (ctx.guild.id,),
        )
        await self._listing(
            ctx,
            "Confessions Muted",
            [
                f"**#{record['confession']}** - <@{record['user_id']}>"
                for record in muted
            ],
        )


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Confessions(bot))

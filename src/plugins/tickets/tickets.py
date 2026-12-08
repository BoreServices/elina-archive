from __future__ import annotations

import io
import json
import re
import secrets
import time
from contextlib import suppress
from datetime import datetime, timezone

import rum
from rum import ui
from rum.ext import commands
from rum.utils import format_dt

from src.core.context import APPROVE_EMOJI, WARN_EMOJI, ElinaContext
from src.core.ui.embed import card, container

DEFAULT_PANEL = (
    "## Create a ticket\n"
    "Please press the button below to open a ticket.\n"
    "Do **not** create a ticket and suddenly go offline.\n"
    "> Refer to [nohello.net](https://nohello.net)"
)
DEFAULT_INTRO = (
    "## Ticket opened\n"
    "{user.mention} | {support.role}\n"
    "Support will be with you shortly. Use the buttons below to manage this ticket."
)
MAX_TOPICS = 25
MAX_MODALS = 3
PANEL_BUTTON = "ticket_open:persistent"
CLAIM_BUTTON = "ticket_claim:persistent"
CLOSE_BUTTON = "ticket_close:persistent"
REOPEN_BUTTON = "ticket_reopen:persistent"
TRANSCRIPT_BUTTON = "ticket_transcript:persistent"
DELETE_BUTTON = "ticket_delete:persistent"


def in_guild(function):
    return commands.guild_only()(function)


def _as_list(raw) -> list:
    if not raw:
        return []
    if isinstance(raw, list):
        return raw
    try:
        value = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return []
    return value if isinstance(value, list) else []


def _role_ids(raw) -> list[int]:
    ids: list[int] = []
    for entry in _as_list(raw):
        with suppress(TypeError, ValueError):
            ids.append(int(entry))
    return ids


def _flag(raw) -> bool:
    return bool(int(raw or 0))


def _channel_name(value: str) -> str:
    value = value.lower().strip()
    value = re.sub(r"[^a-z0-9\-_ ]+", "", value)
    value = re.sub(r"\s+", "-", value).strip("-")
    return value[:100] or "ticket"


def _fill(template: str, values: dict[str, str]) -> str:
    for key, value in values.items():
        template = template.replace("{" + key + "}", str(value))
    return template


def _partial_emoji(raw: str | None):
    if not raw:
        return None
    try:
        return rum.PartialEmoji.from_str(raw)
    except Exception:
        return None


def _transcript_file(text: str, transcript_id: str) -> rum.File:
    return rum.File(
        io.BytesIO(text.encode("utf-8", "replace")),
        filename=f"transcript-{transcript_id}.txt",
    )


def _relative(timestamp: int | None) -> str:
    if not timestamp:
        return "Unknown"
    return format_dt(datetime.fromtimestamp(timestamp, tz=timezone.utc), "R")


class TicketError(Exception):
    """Raised when a ticket cannot be created or updated."""


class MemberOrRole(commands.Converter):
    async def convert(self, ctx: commands.Context, argument: str):
        try:
            return await commands.MemberConverter().convert(ctx, argument)
        except commands.BadArgument:
            return await commands.RoleConverter().convert(ctx, argument)


# ----------------------------------------------------------------- persistent ui


class TicketPanelView(ui.DesignerView):
    """The persistent ticket panel with an open-ticket button."""

    def __init__(
        self, cog: "Tickets", text: str = DEFAULT_PANEL, *, store: bool = True
    ) -> None:
        self.cog = cog
        self.open_button = ui.Button(
            label="Open Ticket",
            emoji="🎫",
            style=rum.ButtonStyle.success,
            custom_id=PANEL_BUTTON,
        )
        self.open_button.callback = self.open_ticket
        block = container(text)
        block.add_row(self.open_button)
        super().__init__(block, timeout=None, store=store)

    async def open_ticket(self, interaction: rum.Interaction) -> None:
        await self.cog.open_ticket(interaction)


class TicketActionsView(ui.DesignerView):
    """The persistent controls shown inside a ticket channel."""

    def __init__(
        self,
        cog: "Tickets",
        text: str,
        *,
        closed: bool = False,
        claimed: bool = False,
        full: bool = False,
        store: bool = True,
    ) -> None:
        self.cog = cog
        buttons: list[ui.Button] = []

        if full or not closed:
            buttons.append(
                self._button(
                    label="Claim",
                    emoji="🙋",
                    style=rum.ButtonStyle.success,
                    custom_id=CLAIM_BUTTON,
                    callback=self.claim,
                    disabled=claimed and not full,
                )
            )
        if full or not closed:
            buttons.append(
                self._button(
                    label="Close",
                    emoji="🔒",
                    style=rum.ButtonStyle.danger,
                    custom_id=CLOSE_BUTTON,
                    callback=self.close,
                )
            )
        if full or closed:
            buttons.append(
                self._button(
                    label="Reopen",
                    emoji="🔓",
                    style=rum.ButtonStyle.success,
                    custom_id=REOPEN_BUTTON,
                    callback=self.reopen,
                )
            )
        buttons.append(
            self._button(
                label="Transcript",
                emoji="📄",
                style=rum.ButtonStyle.primary,
                custom_id=TRANSCRIPT_BUTTON,
                callback=self.transcript,
            )
        )
        buttons.append(
            self._button(
                label="Delete",
                emoji="🗑️",
                style=rum.ButtonStyle.danger,
                custom_id=DELETE_BUTTON,
                callback=self.delete,
            )
        )

        block = container(text)
        block.add_row(*buttons)
        super().__init__(block, timeout=None, store=store)

    @staticmethod
    def _button(**kwargs) -> ui.Button:
        callback = kwargs.pop("callback")
        button = ui.Button(**kwargs)
        button.callback = callback
        return button

    async def claim(self, interaction: rum.Interaction) -> None:
        await self.cog.claim_ticket(interaction)

    async def close(self, interaction: rum.Interaction) -> None:
        await self.cog.close_ticket(interaction)

    async def reopen(self, interaction: rum.Interaction) -> None:
        await self.cog.reopen_ticket(interaction)

    async def transcript(self, interaction: rum.Interaction) -> None:
        await self.cog.send_transcript(interaction)

    async def delete(self, interaction: rum.Interaction) -> None:
        await self.cog.delete_ticket(interaction)


class TicketModal(ui.Modal):
    """A modal built from the questions configured for a ticket topic."""

    def __init__(self, cog: "Tickets", topic: str, fields: list[dict]) -> None:
        self.cog = cog
        self.topic = topic
        self.fields = fields

        children = [
            ui.InputText(
                label=(field["name"] or "Question")[:45],
                placeholder=(field["description"] or "")[:100] or None,
                required=bool(field["required"]),
                style=(
                    rum.InputTextStyle.long
                    if field["style"]
                    else rum.InputTextStyle.short
                ),
            )
            for field in fields
        ]
        super().__init__(*children, title=f"Ticket: {topic}"[:45], timeout=900)

    async def callback(self, interaction: rum.Interaction) -> None:
        answers: dict[str, str] = {}
        for child, field in zip(self.children, self.fields):
            value = child.value or ""
            answers[field["name"]] = value
            if field["code"]:
                answers[field["code"]] = value

        try:
            channel = await self.cog._create_ticket(
                interaction.guild, interaction.user, self.topic, answers
            )
        except TicketError as error:
            await self.cog._respond(interaction, f"{WARN_EMOJI} {error}")
            return

        await self.cog._respond(
            interaction, f"{APPROVE_EMOJI} Opened your ticket in {channel.mention}."
        )


# ------------------------------------------------------------------------- cog


class Tickets(commands.Cog):
    """Support tickets with panels, topics, claiming and transcripts."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    # ------------------------------------------------------------------ helpers

    async def _config(self, guild_id: int) -> dict | None:
        return await self.bot.database.fetchone(
            "SELECT * FROM ticket WHERE guild_id = ?", (guild_id,)
        )

    async def _require_config(self, ctx: ElinaContext) -> dict | None:
        config = await self._config(ctx.guild.id)
        if config is None:
            await ctx.warn("The ticket system is **not** enabled in this server.")
        return config

    async def _ticket_record(self, channel) -> dict | None:
        return await self.bot.database.fetchone(
            "SELECT * FROM ticket_opened WHERE channel_id = ?", (channel.id,)
        )

    async def _require_ticket(self, ctx: ElinaContext) -> dict | None:
        record = await self._ticket_record(ctx.channel)
        if record is None:
            await ctx.warn("This isn't a ticket channel.")
        return record

    async def _topic_exists(self, guild_id: int, name: str) -> bool:
        record = await self.bot.database.fetchone(
            "SELECT name FROM ticket_topics WHERE guild_id = ? AND name = ?",
            (guild_id, name),
        )
        return record is not None

    async def _support_roles(self, guild_id: int, topic: str | None = None) -> list[int]:
        if topic and topic != "default":
            record = await self.bot.database.fetchone(
                "SELECT support_roles FROM ticket_topics WHERE guild_id = ? AND name = ?",
                (guild_id, topic),
            )
            roles = _role_ids(record["support_roles"]) if record else []
            if roles:
                return roles

        record = await self.bot.database.fetchone(
            "SELECT support_roles FROM ticket WHERE guild_id = ?", (guild_id,)
        )
        return _role_ids(record["support_roles"]) if record else []

    async def _is_support(self, member: rum.Member, topic: str | None = None) -> bool:
        if member.guild_permissions.manage_channels:
            return True
        roles = await self._support_roles(member.guild.id, topic)
        return any(member.get_role(role_id) is not None for role_id in roles)

    async def _ensure_support(self, ctx: ElinaContext, topic: str | None) -> bool:
        if await self._is_support(ctx.author, topic):
            return True
        await ctx.warn(
            "Only members with a support role or **Manage Channels** can do that."
        )
        return False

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

    async def _respond(
        self, interaction: rum.Interaction, message: str, *, ephemeral: bool = True
    ) -> None:
        view = card(message)
        if interaction.response.is_done():
            await interaction.followup.send(view=view, ephemeral=ephemeral)
        else:
            await interaction.response.send_message(view=view, ephemeral=ephemeral)

    # ------------------------------------------------------------------- views

    def _register_views(self) -> None:
        self.bot.add_view(TicketPanelView(self))
        self.bot.add_view(TicketActionsView(self, "Ticket controls", full=True))

    @commands.Cog.listener("on_ready")
    async def register_persistent_views(self) -> None:
        # Re-add the persistent views for every guild that still has a ticket config.
        configs = await self.bot.database.fetchall("SELECT guild_id FROM ticket")
        if not configs:
            return
        self._register_views()

    # ---------------------------------------------------------- creating tickets

    async def open_ticket(self, interaction: rum.Interaction) -> None:
        if interaction.guild is None:
            return

        config = await self._config(interaction.guild.id)
        if config is None:
            await self._respond(
                interaction,
                f"{WARN_EMOJI} The ticket system is **not** enabled in this server.",
            )
            return

        blacklist = await self.bot.database.fetchone(
            "SELECT reason FROM ticket_blacklist WHERE guild_id = ? AND user_id = ?",
            (interaction.guild.id, interaction.user.id),
        )
        if blacklist is not None:
            await self._respond(
                interaction,
                f"{WARN_EMOJI} You are blacklisted from creating tickets."
                f"\n> **Reason:** {blacklist['reason'] or 'No reason provided'}",
            )
            return

        topics = await self.bot.database.fetchall(
            "SELECT * FROM ticket_topics WHERE guild_id = ? AND status = 1 ORDER BY weight ASC",
            (interaction.guild.id,),
        )
        if topics:
            await self._topic_select(interaction, topics)
            return

        await self._open_topic(interaction, "default")

    async def _topic_select(
        self, interaction: rum.Interaction, topics: list[dict]
    ) -> None:
        options = []
        for topic in topics:
            options.append(
                rum.SelectOption(
                    label=topic["name"][:100],
                    value=topic["name"],
                    description=(topic["description"] or "")[:100] or None,
                    emoji=_partial_emoji(topic["emoji"]),
                )
            )

        select = ui.Select(placeholder="Choose a topic", options=options)

        async def selected(select_interaction: rum.Interaction) -> None:
            await self._open_topic(
                select_interaction, select.values[0], edit=True
            )

        select.callback = selected
        block = container(
            "## Open a ticket\nPlease choose the topic of your ticket."
        )
        block.add_row(select)
        view = ui.DesignerView(block, timeout=180)
        await interaction.response.send_message(view=view, ephemeral=True)

    async def _open_topic(
        self, interaction: rum.Interaction, topic: str, *, edit: bool = False
    ) -> None:
        fields = await self.bot.database.fetchall(
            "SELECT * FROM ticket_modals WHERE guild_id = ? AND topic = ? ORDER BY name",
            (interaction.guild.id, topic),
        )
        if fields:
            await interaction.response.send_modal(
                TicketModal(self, topic, fields)
            )
            return

        try:
            channel = await self._create_ticket(
                interaction.guild, interaction.user, topic, {}
            )
        except TicketError as error:
            if edit:
                await interaction.response.edit_message(
                    view=card(f"{WARN_EMOJI} {error}")
                )
            else:
                await self._respond(interaction, f"{WARN_EMOJI} {error}")
            return

        message = f"{APPROVE_EMOJI} Opened your ticket in {channel.mention}."
        if edit:
            await interaction.response.edit_message(view=card(message))
        else:
            await self._respond(interaction, message)

    async def _create_ticket(
        self, guild: rum.Guild, user: rum.Member, topic: str, answers: dict[str, str]
    ) -> rum.TextChannel:
        config = await self._config(guild.id)
        if config is None:
            raise TicketError("The ticket system is not enabled in this server.")

        opened = await self.bot.database.fetchone(
            "SELECT COUNT(*) AS count FROM ticket_opened WHERE guild_id = ? AND user_id = ? AND topic = ? AND closed = 0",
            (guild.id, user.id, topic),
        )
        limit = config["limit"] or 1
        if opened["count"] >= limit:
            raise TicketError(
                f"You have reached the maximum number of open tickets (**{limit}**)."
            )

        topic_record = None
        if topic != "default":
            topic_record = await self.bot.database.fetchone(
                "SELECT * FROM ticket_topics WHERE guild_id = ? AND name = ?",
                (guild.id, topic),
            )
            if topic_record is None:
                raise TicketError(f"The topic `{topic}` no longer exists.")

        support_ids = await self._support_roles(guild.id, topic)

        category_id = (
            topic_record["category_id"]
            if topic_record and topic_record["category_id"]
            else config["category_id"]
        )
        category = guild.get_channel(category_id) if category_id else None
        if not isinstance(category, rum.CategoryChannel) or len(category.channels) >= 50:
            category = None

        values = {
            "user.id": str(user.id),
            "user.name": user.name,
            "user.mention": user.mention,
            "topic": topic,
            **answers,
        }

        if _flag(config["counter_status"]):
            counter = config["counter"] or 1
            name = f"ticket-{counter:04d}"
            await self.bot.database.execute(
                "UPDATE ticket SET counter = counter + 1 WHERE guild_id = ?",
                (guild.id,),
            )
        elif topic_record and topic_record["channel_name"]:
            name = _fill(topic_record["channel_name"], values)
        else:
            name = f"{topic}-{user.name}".replace("default", "ticket")
        name = _channel_name(name)

        if topic_record and topic_record["channel_topic"]:
            channel_topic = _fill(topic_record["channel_topic"], values)
        else:
            channel_topic = f"A ticket opened by {user.name} ({user.id})"
        channel_topic = channel_topic[:1024]

        overwrites = {
            guild.default_role: rum.PermissionOverwrite(view_channel=False),
            user: rum.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                attach_files=True,
                embed_links=True,
            ),
            guild.me: rum.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                manage_channels=True,
                manage_messages=True,
            ),
        }
        for role_id in support_ids:
            role = guild.get_role(role_id)
            if role is not None:
                overwrites[role] = rum.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    attach_files=True,
                    embed_links=True,
                    manage_messages=True,
                )

        try:
            channel = await guild.create_text_channel(
                name=name,
                category=category,
                topic=channel_topic,
                overwrites=overwrites,
                reason=f"Ticket opened by {user}",
            )
        except rum.HTTPException as error:
            raise TicketError(
                f"I couldn't create the ticket channel: {error}"
            ) from error

        await self.bot.database.execute(
            "INSERT INTO ticket_opened (guild_id, channel_id, user_id, topic) VALUES (?, ?, ?, ?)",
            (guild.id, channel.id, user.id, topic),
        )

        if config["owner_role"]:
            owner_role = guild.get_role(config["owner_role"])
            if owner_role is not None:
                with suppress(rum.HTTPException, rum.Forbidden):
                    await user.add_roles(owner_role, reason="Ticket opened")

        intro = None
        if topic_record:
            intro = topic_record["embed"]
        intro = intro or config["open_embed"] or DEFAULT_INTRO
        support_mentions = (
            " ".join(f"<@&{role_id}>" for role_id in support_ids)
            or "No support roles configured"
        )
        intro = _fill(intro, {**values, "support.role": support_mentions})

        view = TicketActionsView(self, intro, store=False)
        try:
            message = await channel.send(
                view=view, allowed_mentions=rum.AllowedMentions.all()
            )
            await message.pin(reason="Pinned the ticket message")
        except rum.HTTPException:
            pass

        return channel

    # -------------------------------------------------------- managing tickets

    async def _claim(
        self,
        channel: rum.TextChannel,
        member: rum.Member,
        config: dict | None,
        ticket: dict,
    ) -> tuple[bool, str]:
        if config is None:
            return False, "The ticket system is **not** enabled in this server."
        if not _flag(config["claiming"]):
            return False, "The ticket claiming system is **disabled**."
        if ticket["claimed_by"]:
            return False, f"This ticket is already claimed by <@{ticket['claimed_by']}>."

        for role_id in await self._support_roles(channel.guild.id, ticket["topic"]):
            role = channel.guild.get_role(role_id)
            if role is None:
                continue
            overwrite = channel.overwrites_for(role)
            overwrite.send_messages = False
            if _flag(config["claiming_private"]):
                overwrite.view_channel = False
            with suppress(rum.HTTPException):
                await channel.set_permissions(
                    role, overwrite=overwrite, reason="Ticket claimed"
                )

        overwrite = channel.overwrites_for(member)
        overwrite.view_channel = True
        overwrite.send_messages = True
        with suppress(rum.HTTPException):
            await channel.set_permissions(
                member, overwrite=overwrite, reason="Ticket claimed"
            )

        await self.bot.database.execute(
            "UPDATE ticket_opened SET claimed_by = ? WHERE channel_id = ?",
            (member.id, channel.id),
        )
        await self.bot.database.execute(
            "DELETE FROM ticket_claims WHERE guild_id = ? AND channel_id = ?",
            (channel.guild.id, channel.id),
        )
        await self.bot.database.execute(
            "INSERT INTO ticket_claims (guild_id, user_id, channel_id) VALUES (?, ?, ?)",
            (channel.guild.id, member.id, channel.id),
        )
        return True, f"Claimed the ticket for {member.mention}."

    async def _unclaim(
        self, channel: rum.TextChannel, member: rum.Member, ticket: dict
    ) -> tuple[bool, str]:
        if not ticket["claimed_by"]:
            return False, "This ticket isn't claimed."

        for role_id in await self._support_roles(channel.guild.id, ticket["topic"]):
            role = channel.guild.get_role(role_id)
            if role is None:
                continue
            overwrite = channel.overwrites_for(role)
            overwrite.send_messages = True
            overwrite.view_channel = True
            with suppress(rum.HTTPException):
                await channel.set_permissions(
                    role, overwrite=overwrite, reason="Ticket unclaimed"
                )

        overwrite = channel.overwrites_for(member)
        overwrite.send_messages = None
        with suppress(rum.HTTPException):
            await channel.set_permissions(
                member, overwrite=overwrite, reason="Ticket unclaimed"
            )

        await self.bot.database.execute(
            "UPDATE ticket_opened SET claimed_by = NULL WHERE channel_id = ?",
            (channel.id,),
        )
        await self.bot.database.execute(
            "DELETE FROM ticket_claims WHERE guild_id = ? AND channel_id = ?",
            (channel.guild.id, channel.id),
        )
        return True, "Unclaimed the ticket."

    async def _build_transcript(self, channel: rum.TextChannel) -> str:
        lines = [f"Transcript of #{channel.name} ({channel.id})", ""]
        try:
            async for message in channel.history(limit=1000, oldest_first=True):
                stamp = message.created_at.strftime("%Y-%m-%d %H:%M:%S")
                content = message.content or ""
                if message.attachments:
                    content += " " + " ".join(
                        attachment.url for attachment in message.attachments
                    )
                if not content and message.components:
                    content = "[components]"
                lines.append(
                    f"[{stamp}] {message.author} ({message.author.id}): {content}"
                )
        except rum.HTTPException as error:
            lines.append(f"Failed to read the channel history: {error}")
        return "\n".join(lines)[:1_000_000]

    async def _save_transcript(
        self,
        channel: rum.TextChannel,
        ticket: dict,
        config: dict | None,
        moderator: rum.Member | None,
    ) -> str:
        text = await self._build_transcript(channel)
        transcript_id = secrets.token_hex(8)
        topic = "ticket" if (ticket["topic"] or "default") == "default" else ticket["topic"]
        await self.bot.database.execute(
            """
            INSERT INTO ticket_transcripts
            (guild_id, user_id, moderator_id, id, topic, "timestamp", content)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                channel.guild.id,
                ticket["user_id"],
                moderator.id if moderator else None,
                transcript_id,
                str(topic).capitalize(),
                int(time.time()),
                text,
            ),
        )

        summary = (
            f"## Ticket Transcript\n"
            f"**Ticket ID**: `{transcript_id}`\n"
            f"**Member**: <@{ticket['user_id']}>\n"
            f"**Moderator**: {moderator.mention if moderator else 'Unknown'}\n"
            f"**Category**: {str(topic).capitalize()}"
        )

        if config and config["logs"]:
            logs = channel.guild.get_channel(config["logs"])
            if logs is not None:
                with suppress(rum.HTTPException, rum.Forbidden):
                    await logs.send(
                        view=card(summary),
                        file=_transcript_file(text, transcript_id),
                    )

        owner = channel.guild.get_member(ticket["user_id"])
        if owner is not None:
            with suppress(rum.HTTPException, rum.Forbidden):
                await owner.send(
                    view=card(summary),
                    file=_transcript_file(text, transcript_id),
                )

        return transcript_id

    async def _close(
        self, channel: rum.TextChannel, member: rum.Member
    ) -> tuple[bool, str]:
        ticket = await self._ticket_record(channel)
        if ticket is None:
            return False, "This isn't a ticket channel."
        if ticket["closed"]:
            return False, "This ticket is already closed."

        config = await self._config(channel.guild.id)
        transcript_id = await self._save_transcript(channel, ticket, config, member)
        owner = channel.guild.get_member(ticket["user_id"])

        await self.bot.database.execute(
            "UPDATE ticket_opened SET closed = 1 WHERE channel_id = ?",
            (channel.id,),
        )

        if owner is not None:
            overwrite = channel.overwrites_for(owner)
            overwrite.view_channel = False
            overwrite.send_messages = False
            overwrite.attach_files = False
            overwrite.embed_links = False
            with suppress(rum.HTTPException):
                await channel.set_permissions(
                    owner, overwrite=overwrite, reason="Ticket closed"
                )

        if config and config["owner_role"] and owner is not None:
            owner_role = channel.guild.get_role(config["owner_role"])
            if owner_role is not None:
                with suppress(rum.HTTPException, rum.Forbidden):
                    await owner.remove_roles(owner_role, reason="Ticket closed")

        closed_category = (
            channel.guild.get_channel(config["closed"])
            if config and config["closed"]
            else None
        )
        edit_args = {
            "name": _channel_name(f"closed-{owner.name if owner else 'user'}"),
            "reason": "Ticket closed",
        }
        if isinstance(closed_category, rum.CategoryChannel):
            edit_args["category"] = closed_category
        with suppress(rum.HTTPException):
            await channel.edit(**edit_args)

        with suppress(rum.HTTPException):
            await channel.send(
                view=TicketActionsView(
                    self,
                    f"## Ticket closed\nClosed by {member.mention}."
                    "\n> Press **Reopen** to open it again or **Delete** to remove it.",
                    closed=True,
                    store=False,
                )
            )
        return True, f"Closed the ticket. (Transcript `{transcript_id}`)"

    async def _reopen(
        self, channel: rum.TextChannel, member: rum.Member
    ) -> tuple[bool, str]:
        ticket = await self._ticket_record(channel)
        if ticket is None:
            return False, "This isn't a ticket channel."
        if not ticket["closed"]:
            return False, "This ticket is already open."

        config = await self._config(channel.guild.id)
        owner = channel.guild.get_member(ticket["user_id"])

        if owner is not None:
            overwrite = channel.overwrites_for(owner)
            overwrite.view_channel = True
            overwrite.send_messages = True
            overwrite.attach_files = True
            overwrite.embed_links = True
            with suppress(rum.HTTPException):
                await channel.set_permissions(
                    owner, overwrite=overwrite, reason="Ticket reopened"
                )

        if config and config["owner_role"] and owner is not None:
            owner_role = channel.guild.get_role(config["owner_role"])
            if owner_role is not None:
                with suppress(rum.HTTPException, rum.Forbidden):
                    await owner.add_roles(owner_role, reason="Ticket reopened")

        topic_record = (
            await self.bot.database.fetchone(
                "SELECT category_id FROM ticket_topics WHERE guild_id = ? AND name = ?",
                (channel.guild.id, ticket["topic"]),
            )
            if ticket["topic"] != "default"
            else None
        )
        category_id = (
            topic_record["category_id"]
            if topic_record and topic_record["category_id"]
            else (config["category_id"] if config else None)
        )
        category = channel.guild.get_channel(category_id) if category_id else None

        edit_args = {
            "name": _channel_name(
                f"{ticket['topic']}-{owner.name if owner else 'user'}".replace(
                    "default", "ticket"
                )
            ),
            "reason": "Ticket reopened",
        }
        if isinstance(category, rum.CategoryChannel):
            edit_args["category"] = category
        with suppress(rum.HTTPException):
            await channel.edit(**edit_args)

        await self.bot.database.execute(
            "UPDATE ticket_opened SET closed = 0 WHERE channel_id = ?",
            (channel.id,),
        )

        with suppress(rum.HTTPException):
            await channel.send(
                view=TicketActionsView(
                    self,
                    f"## Ticket reopened\nReopened by {member.mention}.",
                    store=False,
                )
            )
        return True, "Reopened the ticket."

    async def _delete(
        self, channel: rum.TextChannel, member: rum.Member
    ) -> tuple[bool, str]:
        ticket = await self._ticket_record(channel)
        if ticket is None:
            return False, "This isn't a ticket channel."

        config = await self._config(channel.guild.id)
        transcript_id = await self._save_transcript(channel, ticket, config, member)

        await self.bot.database.execute(
            "DELETE FROM ticket_opened WHERE channel_id = ?", (channel.id,)
        )
        await self.bot.database.execute(
            "DELETE FROM ticket_claims WHERE channel_id = ?", (channel.id,)
        )

        owner = channel.guild.get_member(ticket["user_id"])
        if config and config["owner_role"] and owner is not None:
            owner_role = channel.guild.get_role(config["owner_role"])
            if owner_role is not None:
                with suppress(rum.HTTPException, rum.Forbidden):
                    await owner.remove_roles(owner_role, reason="Ticket deleted")

        try:
            await channel.delete(reason="Ticket deleted")
        except rum.HTTPException:
            return False, "I couldn't delete the ticket channel."
        return True, f"Deleted the ticket. (Transcript `{transcript_id}`)"

    # --------------------------------------------------------- interaction entry

    async def claim_ticket(self, interaction: rum.Interaction) -> None:
        ticket = await self._ticket_record(interaction.channel)
        if ticket is None:
            return await self._respond(
                interaction, f"{WARN_EMOJI} This isn't a ticket channel."
            )
        if not await self._is_support(interaction.user, ticket["topic"]):
            return await self._respond(
                interaction,
                f"{WARN_EMOJI} Only ticket support can claim tickets.",
            )

        config = await self._config(interaction.guild.id)
        ok, message = await self._claim(
            interaction.channel, interaction.user, config, ticket
        )
        await self._respond(
            interaction, f"{APPROVE_EMOJI if ok else WARN_EMOJI} {message}"
        )

    async def close_ticket(self, interaction: rum.Interaction) -> None:
        ticket = await self._ticket_record(interaction.channel)
        if ticket is None:
            return await self._respond(
                interaction, f"{WARN_EMOJI} This isn't a ticket channel."
            )
        if not await self._is_support(interaction.user, ticket["topic"]):
            return await self._respond(
                interaction,
                f"{WARN_EMOJI} Only ticket support can close tickets.",
            )

        ok, message = await self._close(interaction.channel, interaction.user)
        await self._respond(
            interaction, f"{APPROVE_EMOJI if ok else WARN_EMOJI} {message}"
        )

    async def reopen_ticket(self, interaction: rum.Interaction) -> None:
        ticket = await self._ticket_record(interaction.channel)
        if ticket is None:
            return await self._respond(
                interaction, f"{WARN_EMOJI} This isn't a ticket channel."
            )
        if not await self._is_support(interaction.user, ticket["topic"]):
            return await self._respond(
                interaction,
                f"{WARN_EMOJI} Only ticket support can reopen tickets.",
            )

        ok, message = await self._reopen(interaction.channel, interaction.user)
        await self._respond(
            interaction, f"{APPROVE_EMOJI if ok else WARN_EMOJI} {message}"
        )

    async def delete_ticket(self, interaction: rum.Interaction) -> None:
        ticket = await self._ticket_record(interaction.channel)
        if ticket is None:
            return await self._respond(
                interaction, f"{WARN_EMOJI} This isn't a ticket channel."
            )
        if not await self._is_support(interaction.user, ticket["topic"]):
            return await self._respond(
                interaction,
                f"{WARN_EMOJI} Only ticket support can delete tickets.",
            )

        await interaction.response.send_message(
            view=card("Deleting this ticket..."), ephemeral=True
        )
        ok, message = await self._delete(interaction.channel, interaction.user)
        if not ok:
            with suppress(rum.HTTPException):
                await interaction.followup.send(view=card(message), ephemeral=True)

    async def send_transcript(self, interaction: rum.Interaction) -> None:
        ticket = await self._ticket_record(interaction.channel)
        if ticket is None:
            return await self._respond(
                interaction, f"{WARN_EMOJI} This isn't a ticket channel."
            )
        if not await self._is_support(interaction.user, ticket["topic"]):
            return await self._respond(
                interaction,
                f"{WARN_EMOJI} Only ticket support can create transcripts.",
            )

        await interaction.response.defer(ephemeral=True)
        config = await self._config(interaction.guild.id)
        transcript_id = await self._save_transcript(
            interaction.channel, ticket, config, interaction.user
        )
        await interaction.followup.send(
            view=card(
                f"{APPROVE_EMOJI} Saved transcript `{transcript_id}`."
            ),
            ephemeral=True,
        )

    # ------------------------------------------------------------------- config

    @commands.group(
        name="ticket", aliases=["t", "tickets"], invoke_without_command=True
    )
    @in_guild
    async def ticket(self, ctx: ElinaContext) -> None:
        """Ticket commands"""
        await ctx.send_group_help(ctx.command)

    @ticket.command(name="setup", usage="[channel]")
    @commands.has_permissions(manage_guild=True)
    @commands.bot_has_permissions(manage_channels=True)
    @in_guild
    async def ticket_setup(
        self, ctx: ElinaContext, channel: rum.TextChannel = None
    ) -> None:
        """Setup the ticket system"""

        channel = channel or ctx.channel
        if await self._config(ctx.guild.id) is not None:
            await ctx.warn("Ticket system is already setup")
            return

        await self.bot.database.execute(
            "INSERT INTO ticket (guild_id, support_roles) VALUES (?, '[]')",
            (ctx.guild.id,),
        )
        message = await self._send_panel(ctx.guild.id, channel)
        if message is None:
            await self.bot.database.execute(
                "DELETE FROM ticket WHERE guild_id = ?", (ctx.guild.id,)
            )
            await ctx.warn(f"I couldn't send the ticket panel to {channel.mention}.")
            return

        self._register_views()
        await ctx.approve(
            f"Enabled the ticket system and sent the panel to {channel.mention}."
        )

    async def _send_panel(
        self,
        guild_id: int,
        channel: rum.TextChannel,
        text: str | None = None,
    ) -> rum.Message | None:
        config = await self._config(guild_id)
        text = text or (config["open_embed"] if config else None) or DEFAULT_PANEL
        try:
            message = await channel.send(
                view=TicketPanelView(self, text, store=False)
            )
        except rum.HTTPException:
            return None

        await self.bot.database.execute(
            "UPDATE ticket SET panel_channel_id = ?, panel_message_id = ? WHERE guild_id = ?",
            (channel.id, message.id, guild_id),
        )
        return message

    @ticket.command(name="send", usage="[channel] [text]")
    @commands.has_permissions(manage_guild=True)
    @commands.bot_has_permissions(manage_channels=True)
    @in_guild
    async def ticket_send(
        self,
        ctx: ElinaContext,
        channel: rum.TextChannel = None,
        *,
        text: str = None,
    ) -> None:
        """Send the ticket panel to a channel"""

        if await self._require_config(ctx) is None:
            return

        channel = channel or ctx.channel
        message = await self._send_panel(ctx.guild.id, channel, text)
        if message is None:
            await ctx.warn(f"I couldn't send the ticket panel to {channel.mention}.")
            return
        await ctx.approve(f"Sent the ticket panel to {channel.mention}.")

    @ticket.command(name="config")
    @in_guild
    async def ticket_config(self, ctx: ElinaContext) -> None:
        """Check the server's ticket settings"""

        config = await self._require_config(ctx)
        if config is None:
            return

        support = ", ".join(
            f"<@&{role_id}>" for role_id in _role_ids(config["support_roles"])
        ) or "N/A"
        topics = await self.bot.database.fetchall(
            "SELECT name FROM ticket_topics WHERE guild_id = ? ORDER BY weight",
            (ctx.guild.id,),
        )
        opened = await self.bot.database.fetchone(
            "SELECT COUNT(*) AS count FROM ticket_opened WHERE guild_id = ? AND closed = 0",
            (ctx.guild.id,),
        )
        category = f"<#{config['category_id']}>" if config["category_id"] else "N/A"
        closed = f"<#{config['closed']}>" if config["closed"] else "N/A"
        logs = f"<#{config['logs']}>" if config["logs"] else "N/A"
        topics_text = ", ".join(f"`{topic['name']}`" for topic in topics) or "None"
        await ctx.show(
            card(
                f"## Ticket Configuration\n"
                f"**Category**: {category}\n"
                f"**Closed Category**: {closed}\n"
                f"**Logs**: {logs}\n"
                f"**Support**: {support}\n"
                f"**Limit**: `{config['limit'] or 1}`\n"
                f"**Claiming**: `{'enabled' if _flag(config['claiming']) else 'disabled'}`\n"
                f"**Open Tickets**: `{opened['count']}`\n"
                f"**Topics**: {topics_text}"
            )
        )

    @ticket.command(name="limit")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def ticket_limit(self, ctx: ElinaContext, limit: int) -> None:
        """Set the maximum amount of tickets a user can have open"""

        if await self._require_config(ctx) is None:
            return
        if not 1 <= limit <= 10:
            await ctx.warn("Ticket limit must between **1** and **10**")
            return

        await self.bot.database.execute(
            'UPDATE ticket SET "limit" = ? WHERE guild_id = ?',
            (limit, ctx.guild.id),
        )
        await ctx.approve(f"Updated ticket limit to **{limit}**.")

    # ----------------------------------------------------------------- settings

    @ticket.group(name="settings", invoke_without_command=True)
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def ticket_settings(self, ctx: ElinaContext) -> None:
        """Configure the ticket system"""
        await ctx.send_group_help(ctx.command)

    @ticket_settings.command(name="category", usage="[topic] [#category]")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def ticket_settings_category(
        self,
        ctx: ElinaContext,
        topic: str,
        category: rum.CategoryChannel = None,
    ) -> None:
        """Configure the category where the tickets should open"""

        if await self._require_config(ctx) is None:
            return

        if topic == "default":
            await self.bot.database.execute(
                "UPDATE ticket SET category_id = ? WHERE guild_id = ?",
                (category.id if category else None, ctx.guild.id),
            )
            if category:
                await ctx.approve(f"Updated ticket category to {category.mention}.")
            else:
                await ctx.approve("Removed the default category channel.")
            return

        if not await self._topic_exists(ctx.guild.id, topic):
            await ctx.warn(f"Topic `{topic}` does not exist")
            return

        await self.bot.database.execute(
            "UPDATE ticket_topics SET category_id = ? WHERE guild_id = ? AND name = ?",
            (category.id if category else None, ctx.guild.id, topic),
        )
        if category:
            await ctx.approve(
                f"Updated category for topic `{topic}` to {category.mention}."
            )
        else:
            await ctx.approve(f"Removed the category for topic `{topic}`.")

    @ticket_settings.command(name="logs")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def ticket_settings_logs(
        self, ctx: ElinaContext, channel: rum.TextChannel = None
    ) -> None:
        """Configure a channel for logging ticket transcripts"""

        if await self._require_config(ctx) is None:
            return

        await self.bot.database.execute(
            "UPDATE ticket SET logs = ? WHERE guild_id = ?",
            (channel.id if channel else None, ctx.guild.id),
        )
        if channel:
            await ctx.approve(f"Updated logs channel to {channel.mention}.")
        else:
            await ctx.approve("Removed the logs channel.")

    @ticket_settings.command(name="closed")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def ticket_settings_closed(
        self, ctx: ElinaContext, category: rum.CategoryChannel = None
    ) -> None:
        """Configure a category for closed tickets"""

        if await self._require_config(ctx) is None:
            return

        await self.bot.database.execute(
            "UPDATE ticket SET closed = ? WHERE guild_id = ?",
            (category.id if category else None, ctx.guild.id),
        )
        if category:
            await ctx.approve(f"Updated closed category to {category.mention}.")
        else:
            await ctx.approve("Removed the closed category.")

    @ticket_settings.command(name="embed")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def ticket_settings_embed(
        self, ctx: ElinaContext, topic: str, *, code: str = None
    ) -> None:
        """Set a message to be sent when a member opens a ticket"""

        if await self._require_config(ctx) is None:
            return

        if topic == "default":
            await self.bot.database.execute(
                "UPDATE ticket SET open_embed = ? WHERE guild_id = ?",
                (code, ctx.guild.id),
            )
            if code:
                await ctx.approve(
                    f"Updated the default ticket opening message to\n```{code}```"
                )
            else:
                await ctx.approve("Removed the default ticket opening message.")
            return

        if not await self._topic_exists(ctx.guild.id, topic):
            await ctx.warn(f"Topic `{topic}` does not exist")
            return

        await self.bot.database.execute(
            "UPDATE ticket_topics SET embed = ? WHERE guild_id = ? AND name = ?",
            (code, ctx.guild.id, topic),
        )
        if code:
            await ctx.approve(
                f"Updated the ticket opening message for topic `{topic}` to\n```{code}```"
            )
        else:
            await ctx.approve(
                f"Removed the custom ticket opening message for topic `{topic}`."
            )

    @ticket_settings.command(name="counting")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def ticket_settings_counting(
        self, ctx: ElinaContext, option: str
    ) -> None:
        """Enable or disable the ticket counting system"""

        if await self._require_config(ctx) is None:
            return

        option = option.lower()
        if option not in ("on", "off"):
            await ctx.warn("Invalid option. Valid options are: `on` & `off`")
            return

        await self.bot.database.execute(
            "UPDATE ticket SET counter_status = ? WHERE guild_id = ?",
            (1 if option == "on" else 0, ctx.guild.id),
        )
        await ctx.approve(
            f"{'Enabled' if option == 'on' else 'Disabled'} the ticket counting system."
        )

    @ticket_settings.command(name="reset", aliases=["disable"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def ticket_settings_reset(self, ctx: ElinaContext) -> None:
        """Disable the ticket module in the server"""

        config = await self._require_config(ctx)
        if config is None:
            return

        if config["panel_channel_id"] and config["panel_message_id"]:
            channel = ctx.guild.get_channel(config["panel_channel_id"])
            if channel is not None:
                with suppress(rum.HTTPException, rum.NotFound):
                    message = await channel.fetch_message(
                        config["panel_message_id"]
                    )
                    await message.delete()

        for table in (
            "ticket",
            "ticket_topics",
            "ticket_modals",
            "ticket_opened",
            "ticket_statuses",
            "ticket_blacklist",
            "ticket_claims",
        ):
            await self.bot.database.execute(
                f"DELETE FROM {table} WHERE guild_id = ?", (ctx.guild.id,)
            )
        await ctx.approve("Reseted all ticket settings in this server.")

    # ------------------------------------------------------------------ support

    @ticket.group(name="support", invoke_without_command=True)
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def ticket_support(self, ctx: ElinaContext) -> None:
        """Manage the support roles for the ticket system"""
        await ctx.send_group_help(ctx.command)

    @ticket_support.command(name="add", usage="[topic] [role]")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def ticket_support_add(
        self, ctx: ElinaContext, topic: str, *, role: rum.Role
    ) -> None:
        """Add a support role to the ticket system"""

        if await self._require_config(ctx) is None:
            return

        if topic == "default":
            config = await self._config(ctx.guild.id)
            roles = _role_ids(config["support_roles"])
            if role.id in roles:
                await ctx.warn(
                    f"{role.mention} is already a **default** supporter role for the ticket system"
                )
                return
            roles.append(role.id)
            await self.bot.database.execute(
                "UPDATE ticket SET support_roles = ? WHERE guild_id = ?",
                (json.dumps(roles), ctx.guild.id),
            )
            await ctx.approve(
                f"Added {role.mention} as a **default** supporter role for the ticket system."
            )
            return

        record = await self.bot.database.fetchone(
            "SELECT support_roles FROM ticket_topics WHERE guild_id = ? AND name = ?",
            (ctx.guild.id, topic),
        )
        if record is None:
            await ctx.warn(f"Topic `{topic}` does not exist")
            return

        roles = _role_ids(record["support_roles"])
        if role.id in roles:
            await ctx.warn(
                f"{role.mention} is already a support role for the topic `{topic}`"
            )
            return
        roles.append(role.id)
        await self.bot.database.execute(
            "UPDATE ticket_topics SET support_roles = ? WHERE guild_id = ? AND name = ?",
            (json.dumps(roles), ctx.guild.id, topic),
        )
        await ctx.approve(
            f"Added {role.mention} as a support role for the topic `{topic}`."
        )

    @ticket_support.command(name="remove", usage="[topic] [role]")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def ticket_support_remove(
        self, ctx: ElinaContext, topic: str, *, role: rum.Role
    ) -> None:
        """Remove a support role from the ticket system"""

        if await self._require_config(ctx) is None:
            return

        if topic == "default":
            config = await self._config(ctx.guild.id)
            roles = _role_ids(config["support_roles"])
            if role.id not in roles:
                await ctx.warn(
                    f"{role.mention} is not a **default** support role for the ticket system"
                )
                return
            roles.remove(role.id)
            await self.bot.database.execute(
                "UPDATE ticket SET support_roles = ? WHERE guild_id = ?",
                (json.dumps(roles), ctx.guild.id),
            )
            await ctx.approve(
                f"Removed {role.mention} from the **default** support roles."
            )
            return

        record = await self.bot.database.fetchone(
            "SELECT support_roles FROM ticket_topics WHERE guild_id = ? AND name = ?",
            (ctx.guild.id, topic),
        )
        if record is None:
            await ctx.warn(f"Topic `{topic}` does not exist")
            return

        roles = _role_ids(record["support_roles"])
        if role.id not in roles:
            await ctx.warn(
                f"{role.mention} is not a support role for the topic `{topic}`"
            )
            return
        roles.remove(role.id)
        await self.bot.database.execute(
            "UPDATE ticket_topics SET support_roles = ? WHERE guild_id = ? AND name = ?",
            (json.dumps(roles), ctx.guild.id, topic),
        )
        await ctx.approve(
            f"Removed {role.mention} from the support roles for the topic `{topic}`."
        )

    @ticket_support.command(name="list")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def ticket_support_list(self, ctx: ElinaContext) -> None:
        """List all support roles for the ticket system"""

        config = await self._require_config(ctx)
        if config is None:
            return

        entries = [
            f"**Default**: "
            + (
                ", ".join(
                    f"<@&{role_id}>"
                    for role_id in _role_ids(config["support_roles"])
                )
                or "N/A"
            )
        ]
        topics = await self.bot.database.fetchall(
            "SELECT name, support_roles FROM ticket_topics WHERE guild_id = ? ORDER BY name",
            (ctx.guild.id,),
        )
        entries.extend(
            f"**{topic['name']}**: "
            + (
                ", ".join(
                    f"<@&{role_id}>" for role_id in _role_ids(topic["support_roles"])
                )
                or "N/A"
            )
            for topic in topics
        )
        await ctx.show(card("## Support Roles\n" + "\n".join(entries)))

    # ------------------------------------------------------------------ claiming

    @ticket.group(name="claiming", invoke_without_command=True)
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def ticket_claiming(self, ctx: ElinaContext) -> None:
        """Configure the ticket claiming system"""
        await ctx.send_group_help(ctx.command)

    async def _set_claiming(self, ctx: ElinaContext, key: str, value: int, label: str) -> None:
        if await self._require_config(ctx) is None:
            return
        await self.bot.database.execute(
            f"UPDATE ticket SET {key} = ? WHERE guild_id = ?",
            (value, ctx.guild.id),
        )
        await ctx.approve(f"{label}")

    @ticket_claiming.command(name="enable")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def ticket_claiming_enable(self, ctx: ElinaContext) -> None:
        """Enable the ticket claiming system"""

        config = await self._require_config(ctx)
        if config is None:
            return
        if _flag(config["claiming"]):
            await ctx.warn("Ticket claiming system is **already** enabled")
            return
        await self._set_claiming(ctx, "claiming", 1, "Enabled the ticket claiming system.")

    @ticket_claiming.command(name="disable")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def ticket_claiming_disable(self, ctx: ElinaContext) -> None:
        """Disable the ticket claiming system"""

        config = await self._require_config(ctx)
        if config is None:
            return
        if not _flag(config["claiming"]):
            await ctx.warn("Ticket claiming system is **already** disabled")
            return
        await self._set_claiming(ctx, "claiming", 0, "Disabled the ticket claiming system.")

    @ticket_claiming.command(name="private", aliases=["privat"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def ticket_claiming_private(self, ctx: ElinaContext) -> None:
        """Set the ticket claiming system to private"""

        config = await self._require_config(ctx)
        if config is None:
            return
        if _flag(config["claiming_private"]):
            await ctx.warn("Ticket claiming system is **already** private")
            return
        await self._set_claiming(
            ctx, "claiming_private", 1, "Set the ticket claiming system to private."
        )

    @ticket_claiming.command(name="public")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def ticket_claiming_public(self, ctx: ElinaContext) -> None:
        """Set the ticket claiming system to public"""

        config = await self._require_config(ctx)
        if config is None:
            return
        if not _flag(config["claiming_private"]):
            await ctx.warn("Ticket claiming system is **already** public")
            return
        await self._set_claiming(
            ctx, "claiming_private", 0, "Set the ticket claiming system to public."
        )

    # ---------------------------------------------------------------- owner role

    @ticket.group(name="role", invoke_without_command=True)
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def ticket_role(self, ctx: ElinaContext) -> None:
        """Manage the ticket roles"""
        await ctx.send_group_help(ctx.command)

    @ticket_role.command(name="set")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def ticket_role_set(self, ctx: ElinaContext, role: rum.Role) -> None:
        """Set a role as ticket owner role"""

        config = await self._require_config(ctx)
        if config is None:
            return
        if config["owner_role"] == role.id:
            await ctx.warn(f"{role.mention} is already the ticket owner role")
            return
        await self.bot.database.execute(
            "UPDATE ticket SET owner_role = ? WHERE guild_id = ?",
            (role.id, ctx.guild.id),
        )
        await ctx.approve(f"Updated the ticket owner role to {role.mention}.")

    @ticket_role.command(name="remove")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def ticket_role_remove(self, ctx: ElinaContext) -> None:
        """Remove the ticket owner role"""

        config = await self._require_config(ctx)
        if config is None:
            return
        if config["owner_role"] is None:
            await ctx.warn("No ticket owner role is set")
            return
        await self.bot.database.execute(
            "UPDATE ticket SET owner_role = NULL WHERE guild_id = ?",
            (ctx.guild.id,),
        )
        await ctx.approve("Removed the ticket owner role.")

    # -------------------------------------------------------------------- topics

    @ticket.group(name="topic", invoke_without_command=True)
    @commands.has_permissions(administrator=True)
    @in_guild
    async def ticket_topic(self, ctx: ElinaContext) -> None:
        """Manage the ticket topics"""
        await ctx.send_group_help(ctx.command)

    @ticket_topic.command(name="add", usage="[name] [description]")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def ticket_topic_add(
        self, ctx: ElinaContext, name: str, *, description: str = None
    ) -> None:
        """Create a ticket topic"""

        if await self._require_config(ctx) is None:
            return
        if await self._topic_exists(ctx.guild.id, name):
            await ctx.warn(f"Topic `{name}` already exists")
            return

        count = await self.bot.database.fetchone(
            "SELECT COUNT(*) AS count FROM ticket_topics WHERE guild_id = ?",
            (ctx.guild.id,),
        )
        if count["count"] >= MAX_TOPICS:
            await ctx.warn(f"Cannot add more than {MAX_TOPICS} topics")
            return

        await self.bot.database.execute(
            "INSERT INTO ticket_topics (guild_id, name, description) VALUES (?, ?, ?)",
            (ctx.guild.id, name, description),
        )
        await ctx.approve(f"Added **{name}** topic.")

    @ticket_topic.command(name="remove")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def ticket_topic_remove(self, ctx: ElinaContext, name: str) -> None:
        """Delete a ticket topic"""

        if await self._require_config(ctx) is None:
            return
        if not await self._topic_exists(ctx.guild.id, name):
            await ctx.warn(f"Topic `{name}` does not exist")
            return

        await self.bot.database.execute(
            "DELETE FROM ticket_topics WHERE guild_id = ? AND name = ?",
            (ctx.guild.id, name),
        )
        await self.bot.database.execute(
            "DELETE FROM ticket_modals WHERE guild_id = ? AND topic = ?",
            (ctx.guild.id, name),
        )
        await ctx.approve(f"Removed **{name}** topic.")

    @ticket_topic.command(name="list")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def ticket_topic_list(self, ctx: ElinaContext) -> None:
        """List every ticket topic"""

        if await self._require_config(ctx) is None:
            return
        topics = await self.bot.database.fetchall(
            "SELECT * FROM ticket_topics WHERE guild_id = ? ORDER BY weight, name",
            (ctx.guild.id,),
        )
        entries = []
        for topic in topics:
            description = f" - {topic['description']}" if topic["description"] else ""
            entries.append(
                f"**{topic['name']}**{description}"
                f" ({'enabled' if topic['status'] else 'disabled'})"
            )
        await self._listing(ctx, "Ticket Topics", entries)

    # -------------------------------------------------------------------- modals

    @ticket.group(name="modal", invoke_without_command=True)
    @commands.has_permissions(administrator=True)
    @in_guild
    async def ticket_modal(self, ctx: ElinaContext) -> None:
        """Modify modal for ticket topics"""
        await ctx.send_group_help(ctx.command)

    async def _validate_modal_topic(self, ctx: ElinaContext, topic: str) -> bool:
        if topic.lower() == "default":
            return True
        if not await self._topic_exists(ctx.guild.id, topic):
            await ctx.warn(f"Topic `{topic}` does not exist")
            return False
        return True

    @ticket_modal.command(name="add", usage="[topic] [name] [description]")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def ticket_modal_add(
        self, ctx: ElinaContext, topic: str, name: str, *, description: str
    ) -> None:
        """Add modal to a ticket topic"""

        if await self._require_config(ctx) is None:
            return
        if len(name) > 45:
            await ctx.warn("Modal name must be less than 45 characters")
            return
        if len(description) > 200:
            await ctx.warn("Modal description must be less than 200 characters")
            return
        if not await self._validate_modal_topic(ctx, topic):
            return

        record = await self.bot.database.fetchone(
            "SELECT name FROM ticket_modals WHERE guild_id = ? AND topic = ? AND name = ?",
            (ctx.guild.id, topic, name),
        )
        if record is not None:
            await ctx.warn(f"Modal `{name}` already exists for topic `{topic}`")
            return

        count = await self.bot.database.fetchone(
            "SELECT COUNT(*) AS count FROM ticket_modals WHERE guild_id = ? AND topic = ?",
            (ctx.guild.id, topic),
        )
        if count["count"] >= MAX_MODALS:
            await ctx.warn(f"Cannot add more than {MAX_MODALS} modals to topic `{topic}`")
            return

        code = "".join(
            secrets.choice("abcdefghijklmnopqrstuvwxyz0123456789") for _ in range(8)
        )
        await self.bot.database.execute(
            "INSERT INTO ticket_modals (guild_id, topic, name, description, code) VALUES (?, ?, ?, ?, ?)",
            (ctx.guild.id, topic, name, description, code),
        )
        await ctx.approve(
            f"Added **{name}** modal to **{topic}** topic as **{code}**."
        )

    @ticket_modal.command(name="remove")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def ticket_modal_remove(
        self, ctx: ElinaContext, topic: str, name: str
    ) -> None:
        """Remove modal from a ticket topic"""

        if await self._require_config(ctx) is None:
            return
        if not await self._validate_modal_topic(ctx, topic):
            return

        record = await self.bot.database.fetchone(
            "SELECT name FROM ticket_modals WHERE guild_id = ? AND topic = ? AND name = ?",
            (ctx.guild.id, topic, name),
        )
        if record is None:
            await ctx.warn(f"Modal `{name}` does not exist")
            return

        await self.bot.database.execute(
            "DELETE FROM ticket_modals WHERE guild_id = ? AND topic = ? AND name = ?",
            (ctx.guild.id, topic, name),
        )
        await ctx.approve(f"Removed **{name}** modal from **{topic}** topic.")

    @ticket_modal.command(name="toggle")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def ticket_modal_toggle(
        self, ctx: ElinaContext, topic: str, name: str
    ) -> None:
        """Toggle a modal for a ticket topic"""

        if await self._require_config(ctx) is None:
            return
        if not await self._validate_modal_topic(ctx, topic):
            return

        record = await self.bot.database.fetchone(
            "SELECT required FROM ticket_modals WHERE guild_id = ? AND topic = ? AND name = ?",
            (ctx.guild.id, topic, name),
        )
        if record is None:
            await ctx.warn(f"Modal `{name}` does not exist")
            return

        required = 0 if record["required"] else 1
        await self.bot.database.execute(
            "UPDATE ticket_modals SET required = ? WHERE guild_id = ? AND topic = ? AND name = ?",
            (required, ctx.guild.id, topic, name),
        )
        await ctx.approve(
            f"Modal **{name}** is now **{'required' if required else 'optional'}** for **{topic}** topic."
        )

    @ticket_modal.command(name="style")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def ticket_modal_style(
        self, ctx: ElinaContext, topic: str, name: str, style: str
    ) -> None:
        """Change the style of a modal for a ticket topic"""

        if await self._require_config(ctx) is None:
            return
        if not await self._validate_modal_topic(ctx, topic):
            return
        if style.lower() not in ("short", "long"):
            await ctx.warn("Invalid style. Valid styles are: `short` & `long`")
            return

        record = await self.bot.database.fetchone(
            "SELECT name FROM ticket_modals WHERE guild_id = ? AND topic = ? AND name = ?",
            (ctx.guild.id, topic, name),
        )
        if record is None:
            await ctx.warn(f"Modal `{name}` does not exist")
            return

        await self.bot.database.execute(
            "UPDATE ticket_modals SET style = ? WHERE guild_id = ? AND topic = ? AND name = ?",
            (1 if style.lower() == "long" else 0, ctx.guild.id, topic, name),
        )
        await ctx.approve(
            f"Updated **{name}** modal style to **{style}** for **{topic}** topic."
        )

    @ticket_modal.command(name="list")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def ticket_modal_list(self, ctx: ElinaContext) -> None:
        """List all modals for all ticket topics"""

        if await self._require_config(ctx) is None:
            return
        records = await self.bot.database.fetchall(
            "SELECT * FROM ticket_modals WHERE guild_id = ? ORDER BY topic, name",
            (ctx.guild.id,),
        )
        if not records:
            await ctx.warn("No modals found for this server")
            return

        grouped: dict[str, list[dict]] = {}
        for record in records:
            grouped.setdefault(record["topic"], []).append(record)

        await ctx.paginate(
            [
                f"## Modals for {topic}\n"
                + "\n".join(
                    f"**{modal['name']}** (`{modal['code']}`) - "
                    f"{'required' if modal['required'] else 'optional'}, "
                    f"{'long' if modal['style'] else 'short'}\n"
                    f"```{modal['description']}```"
                    for modal in modals
                )
                for topic, modals in grouped.items()
            ]
        )

    # ----------------------------------------------------------------- actions

    @ticket.command(name="allow", aliases=["add"], usage="[member/role]")
    @in_guild
    async def ticket_allow(
        self, ctx: ElinaContext, *, target: MemberOrRole
    ) -> None:
        """Add a user or role to the ticket"""

        ticket = await self._require_ticket(ctx)
        if ticket is None:
            return
        if not await self._ensure_support(ctx, ticket["topic"]):
            return

        overwrite = ctx.channel.overwrites_for(target)
        overwrite.view_channel = True
        overwrite.send_messages = True
        overwrite.attach_files = True
        overwrite.embed_links = True
        await ctx.channel.set_permissions(
            target, overwrite=overwrite, reason="Added to the ticket"
        )

        if isinstance(target, rum.Member):
            with suppress(rum.HTTPException, rum.Forbidden):
                await target.send(
                    view=card(
                        f"## Added to a ticket\n"
                        f"You were added to {ctx.channel.mention} in **{ctx.guild.name}**."
                    )
                )
        await ctx.approve(f"Added {target.mention} to the ticket.")

    @ticket.command(name="unallow", aliases=["remove"], usage="[member/role]")
    @in_guild
    async def ticket_unallow(
        self, ctx: ElinaContext, *, target: MemberOrRole
    ) -> None:
        """Remove a user or role from the ticket"""

        ticket = await self._require_ticket(ctx)
        if ticket is None:
            return
        if not await self._ensure_support(ctx, ticket["topic"]):
            return

        overwrite = ctx.channel.overwrites_for(target)
        overwrite.view_channel = False
        overwrite.send_messages = False
        overwrite.attach_files = False
        overwrite.embed_links = False
        await ctx.channel.set_permissions(
            target, overwrite=overwrite, reason="Removed from the ticket"
        )
        await ctx.approve(f"Removed {target.mention} from the ticket.")

    @ticket.command(name="claim")
    @in_guild
    async def ticket_claim(self, ctx: ElinaContext) -> None:
        """Claim the current ticket"""

        ticket = await self._require_ticket(ctx)
        if ticket is None:
            return
        if not await self._ensure_support(ctx, ticket["topic"]):
            return

        config = await self._config(ctx.guild.id)
        ok, message = await self._claim(ctx.channel, ctx.author, config, ticket)
        if ok:
            await ctx.approve(message)
        else:
            await ctx.warn(message)

    @ticket.command(name="unclaim")
    @in_guild
    async def ticket_unclaim(self, ctx: ElinaContext) -> None:
        """Unclaim the current ticket"""

        ticket = await self._require_ticket(ctx)
        if ticket is None:
            return
        if not await self._ensure_support(ctx, ticket["topic"]):
            return

        ok, message = await self._unclaim(ctx.channel, ctx.author, ticket)
        if ok:
            await ctx.approve(message)
        else:
            await ctx.warn(message)

    @ticket.command(name="close")
    @in_guild
    async def ticket_close(self, ctx: ElinaContext) -> None:
        """Close the current ticket"""
        await self._close_command(ctx)

    async def _close_command(self, ctx: ElinaContext) -> None:
        ticket = await self._require_ticket(ctx)
        if ticket is None:
            return
        if not await self._ensure_support(ctx, ticket["topic"]):
            return

        ok, message = await self._close(ctx.channel, ctx.author)
        if ok:
            await ctx.approve(message)
        else:
            await ctx.warn(message)

    @ticket.command(name="reopen")
    @in_guild
    async def ticket_reopen(self, ctx: ElinaContext) -> None:
        """Reopen a closed ticket"""

        ticket = await self._require_ticket(ctx)
        if ticket is None:
            return
        if not await self._ensure_support(ctx, ticket["topic"]):
            return

        ok, message = await self._reopen(ctx.channel, ctx.author)
        if ok:
            await ctx.approve(message)
        else:
            await ctx.warn(message)

    @ticket.command(name="delete", aliases=["del"])
    @in_guild
    async def ticket_delete(self, ctx: ElinaContext) -> None:
        """Delete the current ticket"""

        ticket = await self._require_ticket(ctx)
        if ticket is None:
            return
        if not await self._ensure_support(ctx, ticket["topic"]):
            return
        if not await ctx.yes_no(
            "Are you sure you want to **delete** this ticket? This cannot be undone."
        ):
            return

        await self._delete(ctx.channel, ctx.author)

    @ticket.command(name="rename", usage="[name]")
    @commands.bot_has_permissions(manage_channels=True)
    @in_guild
    async def ticket_rename(self, ctx: ElinaContext, *, name: str) -> None:
        """Rename a ticket channel"""
        await self._rename_command(ctx, name)

    async def _rename_command(self, ctx: ElinaContext, name: str) -> None:
        ticket = await self._require_ticket(ctx)
        if ticket is None:
            return
        if not await self._ensure_support(ctx, ticket["topic"]):
            return

        owner = ctx.guild.get_member(ticket["user_id"])
        if owner is None:
            await ctx.warn("User left the server")
            return

        new_name = _channel_name(f"{name}-{owner.name}")
        await ctx.channel.edit(
            name=new_name, reason=f"Ticket channel renamed by {ctx.author}"
        )
        await ctx.approve(f"Renamed ticket channel to **{new_name}**.")

    @ticket.command(name="remind", aliases=["r"])
    @in_guild
    @commands.cooldown(1, 300, commands.BucketType.channel)
    async def ticket_remind(self, ctx: ElinaContext, *, reason: str = None) -> None:
        """Remind the ticket owner"""

        ticket = await self._require_ticket(ctx)
        if ticket is None:
            return
        if not await self._ensure_support(ctx, ticket["topic"]):
            return

        owner = ctx.guild.get_member(ticket["user_id"])
        if owner is None:
            await ctx.warn("Ticket owner left the server")
            return

        note = (
            f"\n**Reason**: {reason}" if reason else ""
        )
        try:
            await owner.send(
                view=card(
                    f"## Friendly Reminder\n"
                    f"Hi, if you see this message it probably means you forgot about your open ticket.\n"
                    f"Make sure to check it out: {ctx.channel.mention} in **{ctx.guild.name}**.{note}"
                )
            )
        except (rum.HTTPException, rum.Forbidden):
            await ctx.warn(
                f"{owner.mention} has disabled their Direct Messages for this server."
            )
            return
        await ctx.approve(f"Reminder was successfully sent to {owner.mention}.")

    @ticket.command(name="list", aliases=["ls", "opened"])
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def ticket_list(self, ctx: ElinaContext) -> None:
        """List every open ticket"""

        records = await self.bot.database.fetchall(
            "SELECT * FROM ticket_opened WHERE guild_id = ? AND closed = 0 ORDER BY channel_id",
            (ctx.guild.id,),
        )
        await self._listing(
            ctx,
            "Open Tickets",
            [
                f"<#{record['channel_id']}> - <@{record['user_id']}>"
                f" - `{record['topic']}`"
                + (
                    f" - claimed by <@{record['claimed_by']}>"
                    if record["claimed_by"]
                    else ""
                )
                for record in records
            ],
        )

    @ticket.command(name="leaderboard", aliases=["lb"])
    @in_guild
    async def ticket_leaderboard(self, ctx: ElinaContext) -> None:
        """View the ticket leaderboard"""

        records = await self.bot.database.fetchall(
            "SELECT user_id, COUNT(*) AS count FROM ticket_claims WHERE guild_id = ? GROUP BY user_id ORDER BY count DESC",
            (ctx.guild.id,),
        )
        if not records:
            await ctx.warn("There are no claims saved")
            return

        entries = []
        for record in records:
            member = ctx.guild.get_member(record["user_id"])
            if member is not None:
                entries.append(f"{member.mention}: `{record['count']}`")
        await self._listing(ctx, "Ticket Leaderboard", entries)

    @ticket.command(name="info")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def ticket_info(self, ctx: ElinaContext, user: rum.User) -> None:
        """View all tickets from a given user"""

        records = await self.bot.database.fetchall(
            'SELECT * FROM ticket_transcripts WHERE guild_id = ? AND user_id = ? ORDER BY "timestamp" DESC',
            (ctx.guild.id, user.id),
        )
        await self._listing(
            ctx,
            f"Tickets from {user}",
            [
                f"**Topic**: {record['topic']}\n"
                f"**Transcript**: `{record['id']}`\n"
                f"**Closed**: {_relative(record['timestamp'])}"
                for record in records
            ],
        )

    @ticket.command(name="transcript")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def ticket_transcript(self, ctx: ElinaContext, transcript_id: str) -> None:
        """View a saved ticket transcript"""

        record = await self.bot.database.fetchone(
            "SELECT * FROM ticket_transcripts WHERE guild_id = ? AND id = ?",
            (ctx.guild.id, transcript_id),
        )
        if record is None:
            await ctx.warn(f"No transcript with ID `{transcript_id}` exists.")
            return

        moderator = (
            f"<@{record['moderator_id']}>" if record["moderator_id"] else "Unknown"
        )
        await ctx.reply(
            view=card(
                f"## Ticket Transcript\n"
                f"**Ticket ID**: `{record['id']}`\n"
                f"**Member**: <@{record['user_id']}>\n"
                f"**Moderator**: {moderator}"
            ),
            file=_transcript_file(record["content"] or "", record["id"]),
            mention_author=False,
        )

    # --------------------------------------------------------------- blacklist

    @ticket.command(name="blacklist")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def ticket_blacklist(
        self, ctx: ElinaContext, user: rum.User, *, reason: str
    ) -> None:
        """Blacklist a member from creating tickets"""

        if await self._require_config(ctx) is None:
            return
        if user.id in self.bot.owner_ids:
            await ctx.warn("Don't blacklist a bot owner, are you sure?")
            return

        record = await self.bot.database.fetchone(
            "SELECT user_id FROM ticket_blacklist WHERE guild_id = ? AND user_id = ?",
            (ctx.guild.id, user.id),
        )
        if record is not None:
            await ctx.warn(
                f"User {user.mention} is **already** blacklisted from creating tickets"
            )
            return

        await self.bot.database.execute(
            "INSERT INTO ticket_blacklist (guild_id, user_id, reason) VALUES (?, ?, ?)",
            (ctx.guild.id, user.id, reason),
        )
        await ctx.approve(
            f"Blacklisted {user.mention} from creating tickets for reason: **{reason}**"
        )

    @ticket.command(name="unblacklist")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def ticket_unblacklist(self, ctx: ElinaContext, user: rum.User) -> None:
        """Unblacklist a member from creating tickets"""

        if await self._require_config(ctx) is None:
            return
        if user.id in self.bot.owner_ids:
            await ctx.warn("Don't unblacklist a bot owner, are you sure?")
            return

        record = await self.bot.database.fetchone(
            "SELECT user_id FROM ticket_blacklist WHERE guild_id = ? AND user_id = ?",
            (ctx.guild.id, user.id),
        )
        if record is None:
            await ctx.warn(
                f"{user.mention} isn't blacklisted from creating tickets"
            )
            return

        await self.bot.database.execute(
            "DELETE FROM ticket_blacklist WHERE guild_id = ? AND user_id = ?",
            (ctx.guild.id, user.id),
        )
        await ctx.approve(f"Unblacklisted {user.mention} from creating tickets.")

    @ticket.command(name="blacklisted")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def ticket_blacklisted(self, ctx: ElinaContext) -> None:
        """List all blacklisted users from creating tickets"""

        if await self._require_config(ctx) is None:
            return
        records = await self.bot.database.fetchall(
            "SELECT user_id, reason FROM ticket_blacklist WHERE guild_id = ?",
            (ctx.guild.id,),
        )
        await self._listing(
            ctx,
            "Ticket Blacklisted",
            [
                f"<@{record['user_id']}> (`{record['user_id']}`)\n"
                f"> **Reason:** {record['reason'] or 'No reason provided'}"
                for record in records
            ],
        )

    # ------------------------------------------------------------ short aliases

    @commands.command(name="tc")
    @in_guild
    async def tc(self, ctx: ElinaContext) -> None:
        """Close the current ticket"""
        await self._close_command(ctx)

    @commands.command(name="trn", usage="[name]")
    @commands.bot_has_permissions(manage_channels=True)
    @in_guild
    async def trn(self, ctx: ElinaContext, *, name: str) -> None:
        """Rename a ticket channel"""
        await self._rename_command(ctx, name)


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Tickets(bot))

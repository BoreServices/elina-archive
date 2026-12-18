from __future__ import annotations

import json
import time
from contextlib import suppress

import rum
from rum import ui
from rum.ext import commands

from src.core.context import ElinaContext
from src.core.ui.embed import card, container

UPVOTE_BUTTON = "suggestion:upvote"
DOWNVOTE_BUTTON = "suggestion:downvote"
CREATE_BUTTON = "suggestion:create"
APPROVE_BUTTON = "suggestion:approve"
DENY_BUTTON = "suggestion:deny"

ENTRIES_PER_PAGE = 10


def in_guild(function):
    return commands.guild_only()(function)


def _votes(raw: str | None) -> set[int]:
    if not raw:
        return set()
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return set()
    if not isinstance(value, list):
        return set()

    votes: set[int] = set()
    for entry in value:
        with suppress(TypeError, ValueError):
            votes.add(int(entry))
    return votes


def _content(text: str) -> str:
    return "```\n" + text.replace("```", "'''") + "\n```"


def suggestion_text(suggestion: dict) -> str:
    status = (suggestion["status"] or "pending").title()
    lines = [
        "## 💡 Suggestion",
        f"**Submitted by**: <@{suggestion['author_id']}>",
        "{separator.small}",
        _content(suggestion["content"]),
        "{separator.small}",
        f"**Upvotes**: `{len(_votes(suggestion['upvotes']))}` · "
        f"**Downvotes**: `{len(_votes(suggestion['downvotes']))}`",
        f"**Status**: `{status}`",
    ]

    if suggestion["moderator_id"]:
        lines.append(f"**Moderator**: <@{suggestion['moderator_id']}>")
    if suggestion["reason"]:
        lines.append(f"**Reason**: {suggestion['reason']}")

    return "\n".join(lines)


class SuggestionView(ui.DesignerView):
    """The persistent voting and moderation controls for a suggestion."""

    def __init__(
        self,
        cog: "Suggestions",
        suggestion: dict | None = None,
        *,
        store: bool = True,
    ) -> None:
        self.cog = cog
        self.suggestion = suggestion

        decided = bool(
            suggestion and (suggestion["status"] or "pending") != "pending"
        )
        block = container(
            suggestion_text(suggestion)
            if suggestion
            else "## 💡 Suggestions\nUse the buttons below."
        )

        upvote = ui.Button(
            label="Upvote",
            emoji="👍",
            style=rum.ButtonStyle.success,
            custom_id=UPVOTE_BUTTON,
            disabled=decided,
        )
        downvote = ui.Button(
            label="Downvote",
            emoji="👎",
            style=rum.ButtonStyle.danger,
            custom_id=DOWNVOTE_BUTTON,
            disabled=decided,
        )
        create = ui.Button(
            label="Create Suggestion",
            emoji="💡",
            style=rum.ButtonStyle.primary,
            custom_id=CREATE_BUTTON,
        )

        upvote.callback = self.upvote
        downvote.callback = self.downvote
        create.callback = self.create

        block.add_row(upvote, downvote, create)

        if not decided:
            approve = ui.Button(
                label="Approve",
                emoji="✅",
                style=rum.ButtonStyle.success,
                custom_id=APPROVE_BUTTON,
            )
            deny = ui.Button(
                label="Deny",
                emoji="❌",
                style=rum.ButtonStyle.danger,
                custom_id=DENY_BUTTON,
            )
            approve.callback = self.approve
            deny.callback = self.deny
            block.add_row(approve, deny)

        super().__init__(block, timeout=None, store=store)

    async def upvote(self, interaction: rum.Interaction) -> None:
        await self.cog.vote(interaction, "upvote")

    async def downvote(self, interaction: rum.Interaction) -> None:
        await self.cog.vote(interaction, "downvote")

    async def create(self, interaction: rum.Interaction) -> None:
        await interaction.response.send_modal(SuggestionModal(self.cog))

    async def approve(self, interaction: rum.Interaction) -> None:
        await self.cog.request_decision(interaction, "approve")

    async def deny(self, interaction: rum.Interaction) -> None:
        await self.cog.request_decision(interaction, "deny")


class SuggestionModal(ui.Modal):
    def __init__(self, cog: "Suggestions") -> None:
        self.cog = cog
        self.suggestion = ui.InputText(
            label="Suggestion",
            placeholder="Enter your suggestion here...",
            style=rum.InputTextStyle.long,
            min_length=3,
            max_length=2000,
        )
        super().__init__(self.suggestion, title="Create a New Suggestion")

    async def callback(self, interaction: rum.Interaction) -> None:
        await self.cog.submit(interaction, self.suggestion.value or "")


class DecisionModal(ui.Modal):
    def __init__(
        self, cog: "Suggestions", message_id: int, decision: str
    ) -> None:
        self.cog = cog
        self.message_id = message_id
        self.decision = decision
        self.reason = ui.InputText(
            label="Reason",
            placeholder="Enter the reason for your decision...",
            style=rum.InputTextStyle.long,
            required=False,
            max_length=1000,
        )
        super().__init__(
            self.reason, title=f"{decision.capitalize()} Suggestion"
        )

    async def callback(self, interaction: rum.Interaction) -> None:
        await self.cog.decide(
            interaction,
            self.message_id,
            self.decision,
            self.reason.value or "No reason provided",
        )


class Suggestions(commands.Cog):
    """Suggest ideas for your server and vote on them."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    # ------------------------------------------------------------------ helpers

    async def _enabled(self, guild_id: int) -> bool:
        value = await self.bot.settings.get(guild_id, "suggestions_enabled", "0")
        return value in ("1", "true", "True")

    async def _require_enabled(self, ctx: ElinaContext) -> bool:
        if await self._enabled(ctx.guild.id):
            return True
        await ctx.warn(
            "Suggestion module is **not** enabled\n"
            f"> Use `{ctx.clean_prefix}suggestion enable` to enable it"
        )
        return False

    async def _record(self, message_id: int) -> dict | None:
        return await self.bot.database.fetchone(
            "SELECT * FROM suggestion WHERE message_id = ?", (message_id,)
        )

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

    async def _can_decide(self, interaction: rum.Interaction) -> bool:
        if interaction.guild is None:
            return False
        if interaction.user.guild_permissions.manage_guild:
            return True

        role_id = await self.bot.settings.get_int(
            interaction.guild.id, "suggestions_role", 0
        )
        return bool(
            role_id
            and isinstance(interaction.user, rum.Member)
            and interaction.user.get_role(role_id) is not None
        )

    # ------------------------------------------------------------ persistent ui

    @commands.Cog.listener("on_ready")
    async def register_persistent_views(self) -> None:
        self.bot.add_view(SuggestionView(self))

    # ---------------------------------------------------------------- submitting

    async def _create(
        self, guild: rum.Guild, user: rum.Member, content: str
    ) -> tuple[rum.Message | None, str | None]:
        if not await self._enabled(guild.id):
            return None, "Suggestion module is **not** enabled"

        blacklist = await self.bot.database.fetchone(
            "SELECT reason FROM suggestion_blacklist WHERE guild_id = ? AND user_id = ?",
            (guild.id, user.id),
        )
        if blacklist is not None:
            return (
                None,
                "You got blacklisted from creating suggestion.\n"
                f"> **Reason:** {blacklist['reason'] or 'No reason provided'}",
            )

        channel_id = await self.bot.settings.get_int(
            guild.id, "suggestions_channel", 0
        )
        channel = guild.get_channel(channel_id) if channel_id else None
        if not isinstance(channel, rum.TextChannel):
            return (
                None,
                "Suggestion channel is not set up correctly.\n"
                f"> Use `{self.bot.prefix}suggestion channel` to set it",
            )

        suggestion = {
            "guild_id": guild.id,
            "channel_id": channel.id,
            "message_id": 0,
            "author_id": user.id,
            "content": content,
            "upvotes": "[]",
            "downvotes": "[]",
            "status": "pending",
            "moderator_id": None,
            "reason": None,
            "created_at": int(time.time()),
        }

        message = await channel.send(
            view=SuggestionView(self, suggestion),
            allowed_mentions=rum.AllowedMentions.none(),
        )

        await self.bot.database.execute(
            """
            INSERT INTO suggestion
            (guild_id, channel_id, message_id, author_id, content, upvotes,
             downvotes, status, moderator_id, reason, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                guild.id,
                message.channel.id,
                message.id,
                user.id,
                content,
                "[]",
                "[]",
                "pending",
                None,
                None,
                suggestion["created_at"],
            ),
        )

        threads = await self.bot.settings.get(
            guild.id, "suggestions_threads", "0"
        )
        if threads in ("1", "true", "True"):
            with suppress(rum.HTTPException, rum.Forbidden):
                await message.create_thread(
                    name=f"Discussion for Suggestion from {user.name}"[:100],
                    auto_archive_duration=10080,
                )

        return message, None

    async def submit(self, interaction: rum.Interaction, content: str) -> None:
        if interaction.guild is None:
            return
        message, error = await self._create(
            interaction.guild, interaction.user, content
        )
        if error:
            await self._respond(interaction, error)
            return
        await self._respond(
            interaction, f"Your [**suggestion**]({message.jump_url}) has been submitted!"
        )

    @commands.command(name="suggest", usage="[content]")
    @in_guild
    async def suggest(self, ctx: ElinaContext, *, content: str) -> None:
        """Submit a suggestion"""

        message, error = await self._create(ctx.guild, ctx.author, content)
        if error:
            await ctx.warn(error)
            return

        await ctx.approve(
            f"Your [**suggestion**]({message.jump_url}) has been submitted!"
        )
        with suppress(rum.HTTPException, rum.NotFound):
            await ctx.message.delete()

    # -------------------------------------------------------------------- votes

    async def vote(self, interaction: rum.Interaction, kind: str) -> None:
        if interaction.guild is None or interaction.message is None:
            return

        suggestion = await self._record(interaction.message.id)
        if suggestion is None:
            await self._respond(
                interaction, "This suggestion is no longer available"
            )
            return
        if (suggestion["status"] or "pending") != "pending":
            await self._respond(
                interaction, "This suggestion has already been decided"
            )
            return

        upvotes = _votes(suggestion["upvotes"])
        downvotes = _votes(suggestion["downvotes"])
        user_id = interaction.user.id

        if kind == "upvote":
            if user_id in upvotes:
                await self._respond(
                    interaction, "You have already **upvoted** this suggestion."
                )
                return
            downvotes.discard(user_id)
            upvotes.add(user_id)
        else:
            if user_id in downvotes:
                await self._respond(
                    interaction, "You have already **downvoted** this suggestion."
                )
                return
            upvotes.discard(user_id)
            downvotes.add(user_id)

        await self.bot.database.execute(
            "UPDATE suggestion SET upvotes = ?, downvotes = ? WHERE message_id = ?",
            (
                json.dumps(sorted(upvotes)),
                json.dumps(sorted(downvotes)),
                interaction.message.id,
            ),
        )

        suggestion = await self._record(interaction.message.id)
        with suppress(rum.HTTPException):
            await interaction.message.edit(
                view=SuggestionView(self, suggestion),
                allowed_mentions=rum.AllowedMentions.none(),
            )

        await self._respond(
            interaction, f"Your **{kind}** has been recorded."
        )

    # ----------------------------------------------------------------- decisions

    async def request_decision(
        self, interaction: rum.Interaction, decision: str
    ) -> None:
        if interaction.guild is None or interaction.message is None:
            return

        if not await self._can_decide(interaction):
            await self._respond(
                interaction,
                "You do not have the required role to manage this suggestion.",
            )
            return

        suggestion = await self._record(interaction.message.id)
        if suggestion is None:
            await self._respond(
                interaction, "Couldn't find the suggestion in the database"
            )
            return
        if (suggestion["status"] or "pending") != "pending":
            await self._respond(
                interaction, "This suggestion has already been decided"
            )
            return

        await interaction.response.send_modal(
            DecisionModal(self, suggestion["message_id"], decision)
        )

    async def decide(
        self,
        interaction: rum.Interaction,
        message_id: int,
        decision: str,
        reason: str,
    ) -> None:
        suggestion = await self._record(message_id)
        if suggestion is None:
            await self._respond(
                interaction, "Couldn't find the suggestion in the database"
            )
            return

        status = "approved" if decision == "approve" else "denied"
        await self.bot.database.execute(
            "UPDATE suggestion SET status = ?, moderator_id = ?, reason = ? WHERE message_id = ?",
            (status, interaction.user.id, reason, message_id),
        )
        suggestion = await self._record(message_id)

        message = None
        channel = self.bot.get_channel(suggestion["channel_id"])
        if channel is None and interaction.guild is not None:
            channel = interaction.guild.get_channel(suggestion["channel_id"])
        if channel is not None:
            with suppress(rum.NotFound, rum.Forbidden, rum.HTTPException):
                message = await channel.fetch_message(message_id)

        if message is not None:
            with suppress(rum.HTTPException):
                await message.edit(
                    view=SuggestionView(self, suggestion),
                    allowed_mentions=rum.AllowedMentions.none(),
                )

        await self._respond(
            interaction, f"Suggestion has been **{status}**"
        )

        jump_url = (
            message.jump_url
            if message is not None
            else f"https://discord.com/channels/{suggestion['guild_id']}/"
            f"{suggestion['channel_id']}/{message_id}"
        )
        author = self.bot.get_user(suggestion["author_id"])
        if author is None:
            with suppress(rum.HTTPException, rum.NotFound):
                author = await self.bot.fetch_user(suggestion["author_id"])
        if author is not None:
            with suppress(rum.HTTPException, rum.Forbidden):
                await author.send(
                    view=card(
                        f"## 💡 Suggestion {status.title()}\n"
                        f"**Reason**: {reason}\n"
                        f"[View suggestion]({jump_url})"
                    )
                )

    @commands.Cog.listener("on_raw_message_delete")
    async def suggestion_deleted(
        self, payload: rum.RawMessageDeleteEvent
    ) -> None:
        record = await self._record(payload.message_id)
        if record is None:
            return
        await self.bot.database.execute(
            "DELETE FROM suggestion WHERE message_id = ?", (payload.message_id,)
        )

    # ------------------------------------------------------------------- config

    @commands.group(name="suggestion", invoke_without_command=True)
    @in_guild
    async def suggestion(self, ctx: ElinaContext) -> None:
        """Suggestion commands"""
        await ctx.send_group_help(ctx.command)

    @suggestion.command(name="enable")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def suggestion_enable(self, ctx: ElinaContext) -> None:
        """Enable the suggestion module"""

        if await self._enabled(ctx.guild.id):
            await ctx.warn(
                "Suggestion module is **already** enabled\n"
                f"> Use `{ctx.clean_prefix}suggestion disable` to disable it"
            )
            return

        await self.bot.settings.set(ctx.guild.id, "suggestions_enabled", 1)
        await ctx.approve("Suggestion module has been **enabled** for this server")

    @suggestion.command(name="disable")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def suggestion_disable(self, ctx: ElinaContext) -> None:
        """Disable the suggestion module"""

        if not await self._enabled(ctx.guild.id):
            await ctx.warn("Suggestion module is **not** enabled")
            return

        if not await ctx.yes_no(
            "Are you sure you want to **disable** suggestion?"
        ):
            return

        await self.bot.settings.set(ctx.guild.id, "suggestions_enabled", 0)
        await ctx.approve("Suggestion module has been **disabled** in this server")

    @suggestion.command(name="channel", usage="[channel]")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def suggestion_channel(
        self, ctx: ElinaContext, channel: rum.TextChannel
    ) -> None:
        """Set the suggestion channel"""

        if not await self._require_enabled(ctx):
            return

        await self.bot.settings.set(ctx.guild.id, "suggestions_channel", channel.id)
        await ctx.approve(f"Suggestion channel has been set to {channel.mention}")

    @suggestion.command(name="role", usage="[role]")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def suggestion_role(self, ctx: ElinaContext, role: rum.Role) -> None:
        """Set the suggestion role"""

        if not await self._require_enabled(ctx):
            return

        await self.bot.settings.set(ctx.guild.id, "suggestions_role", role.id)
        await ctx.approve(f"Suggestion role has been set to {role.mention}")

    @suggestion.command(name="thread")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def suggestion_thread(self, ctx: ElinaContext) -> None:
        """Enable/Disable thread creation for suggestions"""

        if not await self._require_enabled(ctx):
            return

        current = await self.bot.settings.get(
            ctx.guild.id, "suggestions_threads", "0"
        )
        enabled = current in ("1", "true", "True")
        await self.bot.settings.set(
            ctx.guild.id, "suggestions_threads", 0 if enabled else 1
        )
        await ctx.approve(
            "Thread creation for suggestions has been "
            f"**{'disabled' if enabled else 'enabled'}**"
        )

    @suggestion.command(name="blacklist", usage="[user] [reason]")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def suggestion_blacklist(
        self, ctx: ElinaContext, user: rum.User, *, reason: str = "No reason provided"
    ) -> None:
        """Blacklist a member from creating suggestions"""

        if user.id in getattr(self.bot, "owner_ids", set()):
            await ctx.warn("Don't blacklist a bot owner, are you sure?")
            return

        record = await self.bot.database.fetchone(
            "SELECT reason FROM suggestion_blacklist WHERE guild_id = ? AND user_id = ?",
            (ctx.guild.id, user.id),
        )
        if record is not None:
            await ctx.warn(
                f"User {user.mention} is **already** blacklisted from creating suggestions"
            )
            return

        await self.bot.database.execute(
            "INSERT INTO suggestion_blacklist (guild_id, user_id, reason) VALUES (?, ?, ?)",
            (ctx.guild.id, user.id, reason),
        )
        await ctx.approve(
            f"Blacklisted {user.mention} from creating suggestions for reason: **{reason}**"
        )

    @suggestion.command(name="unblacklist", usage="[user]")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def suggestion_unblacklist(
        self, ctx: ElinaContext, user: rum.User
    ) -> None:
        """Unblacklist a member from creating suggestions"""

        if user.id in getattr(self.bot, "owner_ids", set()):
            await ctx.warn("Don't unblacklist a bot owner, are you sure?")
            return

        record = await self.bot.database.fetchone(
            "SELECT reason FROM suggestion_blacklist WHERE guild_id = ? AND user_id = ?",
            (ctx.guild.id, user.id),
        )
        if record is None:
            await ctx.warn(
                f"{user.mention} isn't blacklisted from creating suggestions"
            )
            return

        await self.bot.database.execute(
            "DELETE FROM suggestion_blacklist WHERE guild_id = ? AND user_id = ?",
            (ctx.guild.id, user.id),
        )
        await ctx.approve(
            f"Unblacklisted {user.mention} from creating suggestions"
        )

    @suggestion.command(name="blacklisted")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def suggestion_blacklisted(self, ctx: ElinaContext) -> None:
        """List all blacklisted users from creating suggestions"""

        records = await self.bot.database.fetchall(
            "SELECT user_id, reason FROM suggestion_blacklist WHERE guild_id = ?",
            (ctx.guild.id,),
        )
        await self._listing(
            ctx,
            "Suggestion Blacklisted",
            [
                f"**{self.bot.get_user(record['user_id']) or 'Unknown User'}** "
                f"(`{record['user_id']}`)\n"
                f"> **Reason:** {record['reason'] or 'No reason provided'}"
                for record in records
            ],
        )


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Suggestions(bot))

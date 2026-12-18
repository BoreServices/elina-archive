from __future__ import annotations

import json
import time
from contextlib import suppress

import rum
from rum import ui
from rum.ext import commands

from src.core.context import ElinaContext
from src.core.converters import GoodRole
from src.core.ui.embed import card, container

ACCEPT_BUTTON = "application:accept"
REJECT_BUTTON = "application:reject"
UPVOTE_BUTTON = "application:upvote"
DOWNVOTE_BUTTON = "application:downvote"

MAX_APPLICATIONS = 25
MAX_QUESTIONS = 5
MAX_QUESTION_LENGTH = 45
ENTRIES_PER_PAGE = 10


def in_guild(function):
    return commands.guild_only()(function)


def _as_list(raw) -> list:
    if not raw:
        return []
    if isinstance(raw, list):
        return raw
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []


def _questions(raw) -> list[str]:
    return [str(question) for question in _as_list(raw)]


def _role_ids(raw) -> list[int]:
    ids: list[int] = []
    for entry in _as_list(raw):
        with suppress(TypeError, ValueError):
            ids.append(int(entry))
    return ids


def _answers(raw) -> dict[str, str]:
    if not raw:
        return {}
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return {}
    if not isinstance(value, dict):
        return {}
    return {str(question): str(answer) for question, answer in value.items()}


def _fence(text: str) -> str:
    return str(text).replace("```", "'''")


def response_text(response: dict | None) -> str:
    if response is None:
        return "## 📋 Applications\nUse the buttons below to review applications."

    status = (response["status"] or "pending").title()
    lines = [
        f"## 📩 Application: {response['application_name']}",
        f"**User**: <@{response['user_id']}> (`{response['user_id']}`)",
        f"**Status**: `{status}`",
    ]
    if response["created_at"]:
        lines.append(f"**Created**: <t:{response['created_at']}:f>")
    lines.append("{separator.small}")

    for question, answer in _answers(response["responses"]).items():
        lines.append(f"**{question}**\n```{_fence(answer)}```")

    if response["reason"]:
        lines.append("{separator.small}")
        lines.append(f"**Reason**: {response['reason']}")

    return "\n".join(lines)[:4000]


# ------------------------------------------------------------------ persistent ui


class ApplicationReviewView(ui.DesignerView):
    """The persistent review controls for an application."""

    def __init__(
        self,
        cog: "Applications",
        response: dict | None = None,
        *,
        store: bool = True,
    ) -> None:
        self.cog = cog
        self.response = response
        decided = bool(
            response and (response["status"] or "pending") != "pending"
        )

        accept = ui.Button(
            label="Accept",
            emoji="✅",
            style=rum.ButtonStyle.success,
            custom_id=ACCEPT_BUTTON,
            disabled=decided,
        )
        reject = ui.Button(
            label="Reject",
            emoji="❌",
            style=rum.ButtonStyle.danger,
            custom_id=REJECT_BUTTON,
            disabled=decided,
        )
        upvote = ui.Button(
            label=f"👍 {response['upvotes'] if response else 0}",
            style=rum.ButtonStyle.secondary,
            custom_id=UPVOTE_BUTTON,
            disabled=decided,
        )
        downvote = ui.Button(
            label=f"👎 {response['downvotes'] if response else 0}",
            style=rum.ButtonStyle.secondary,
            custom_id=DOWNVOTE_BUTTON,
            disabled=decided,
        )

        accept.callback = self.accept
        reject.callback = self.reject
        upvote.callback = self.upvote
        downvote.callback = self.downvote

        block = container(response_text(response))
        block.add_row(accept, reject)
        block.add_row(upvote, downvote)
        super().__init__(block, timeout=None, store=store)

    async def accept(self, interaction: rum.Interaction) -> None:
        await self.cog.request_decision(interaction, "accept")

    async def reject(self, interaction: rum.Interaction) -> None:
        await self.cog.request_decision(interaction, "reject")

    async def upvote(self, interaction: rum.Interaction) -> None:
        await self.cog.vote(interaction, 1)

    async def downvote(self, interaction: rum.Interaction) -> None:
        await self.cog.vote(interaction, -1)


class ReasonModal(ui.Modal):
    """Ask the reviewer for a reason before accepting or rejecting."""

    def __init__(
        self, cog: "Applications", action: str, message_id: int
    ) -> None:
        self.cog = cog
        self.action = action
        self.message_id = message_id
        self.reason = ui.InputText(
            label="Reason",
            style=rum.InputTextStyle.long,
            required=True,
            max_length=1024,
        )
        super().__init__(self.reason, title=f"{action.title()} Application")

    async def callback(self, interaction: rum.Interaction) -> None:
        await self.cog.decide(
            interaction, self.action, self.message_id, self.reason.value or ""
        )


class ApplicationModal(ui.Modal):
    """The form built from an application's questions."""

    def __init__(self, cog: "Applications", application: dict) -> None:
        self.cog = cog
        self.application = application
        self.questions = _questions(application["questions"])

        children = [
            ui.InputText(
                label=question[:MAX_QUESTION_LENGTH],
                style=rum.InputTextStyle.long,
                required=True,
                max_length=1000,
            )
            for question in self.questions
        ]
        super().__init__(
            *children, title=f"Application: {application['name']}"[:45]
        )

    async def callback(self, interaction: rum.Interaction) -> None:
        answers = {
            question: (child.value or "")
            for question, child in zip(self.questions, self.children)
        }
        await self.cog.submit_application(
            interaction, self.application["name"], answers
        )


class ApplicationSelectView(ui.DesignerView):
    """The panel that lets a member pick which application to fill in."""

    def __init__(
        self,
        cog: "Applications",
        applications: list[dict],
        author_id: int,
    ) -> None:
        self.cog = cog
        self.applications = applications
        self.author_id = author_id

        select = ui.Select(
            placeholder="Choose an application",
            options=[
                rum.SelectOption(
                    label=application["name"][:100],
                    value=str(index),
                )
                for index, application in enumerate(applications[:25])
            ],
        )
        select.callback = self.pick
        self.select = select

        block = container(
            "## 📋 Applications\nSelect an application to apply for:"
        )
        block.add_row(select)
        super().__init__(block, timeout=60)

    async def pick(self, interaction: rum.Interaction) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                view=card("You are not the **author** of this panel."),
                ephemeral=True,
            )
            return

        application = self.applications[int(self.select.values[0])]
        if not _questions(application["questions"]):
            await self.cog.submit_application(
                interaction, application["name"], {}
            )
            return

        await interaction.response.send_modal(
            ApplicationModal(self.cog, application)
        )


# ------------------------------------------------------------------------- cog


class Applications(commands.Cog):
    """Application forms with reviews, votes and role rewards."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    # ------------------------------------------------------------------ helpers

    async def _application(self, guild_id: int, name: str) -> dict | None:
        return await self.bot.database.fetchone(
            "SELECT * FROM applications WHERE guild_id = ? AND name = ?",
            (guild_id, name),
        )

    async def _require_application(
        self, ctx: ElinaContext, name: str
    ) -> dict | None:
        application = await self._application(ctx.guild.id, name)
        if application is None:
            await ctx.warn("Application with that name does not exist.")
        return application

    async def _response(self, message_id: int) -> dict | None:
        return await self.bot.database.fetchone(
            "SELECT * FROM application_responses WHERE id = ?", (message_id,)
        )

    async def _respond(
        self, interaction: rum.Interaction, message: str, *, ephemeral: bool = True
    ) -> None:
        view = card(message)
        if interaction.response.is_done():
            await interaction.followup.send(view=view, ephemeral=ephemeral)
        else:
            await interaction.response.send_message(view=view, ephemeral=ephemeral)

    async def _set_questions(
        self, guild_id: int, name: str, questions: list[str]
    ) -> None:
        await self.bot.database.execute(
            "UPDATE applications SET questions = ? WHERE guild_id = ? AND name = ?",
            (json.dumps(questions), guild_id, name),
        )

    async def _set_roles(
        self, guild_id: int, name: str, roles: list[int]
    ) -> None:
        await self.bot.database.execute(
            "UPDATE applications SET roles = ? WHERE guild_id = ? AND name = ?",
            (json.dumps([str(role) for role in roles]), guild_id, name),
        )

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

    # ------------------------------------------------------------ persistent ui

    @commands.Cog.listener("on_ready")
    async def register_persistent_views(self) -> None:
        self.bot.add_view(ApplicationReviewView(self))

    # ---------------------------------------------------------------- submission

    async def submit_application(
        self,
        interaction: rum.Interaction,
        name: str,
        answers: dict[str, str],
    ) -> None:
        if interaction.guild is None:
            return

        application = await self._application(interaction.guild.id, name)
        if application is None or not application["status"]:
            await self._respond(
                interaction, "This application is no longer open."
            )
            return

        channel = (
            interaction.guild.get_channel(application["channel_id"])
            if application["channel_id"]
            else None
        )
        if not isinstance(channel, rum.TextChannel):
            await self._respond(
                interaction, "No review channel is set for this application."
            )
            return

        created_at = int(time.time())
        temporary_id = interaction.id
        await self.bot.database.execute(
            """
            INSERT INTO application_responses
            (id, guild_id, user_id, application_name, responses, upvotes,
             downvotes, status, reason, created_at)
            VALUES (?, ?, ?, ?, ?, 0, 0, 'pending', NULL, ?)
            """,
            (
                temporary_id,
                interaction.guild.id,
                interaction.user.id,
                name,
                json.dumps(answers),
                created_at,
            ),
        )

        response = {
            "id": temporary_id,
            "guild_id": interaction.guild.id,
            "user_id": interaction.user.id,
            "application_name": name,
            "responses": json.dumps(answers),
            "upvotes": 0,
            "downvotes": 0,
            "status": "pending",
            "reason": None,
            "created_at": created_at,
        }
        try:
            message = await channel.send(
                view=ApplicationReviewView(self, response, store=False),
                allowed_mentions=rum.AllowedMentions.none(),
            )
        except (rum.HTTPException, rum.Forbidden):
            await self.bot.database.execute(
                "DELETE FROM application_responses WHERE id = ?", (temporary_id,)
            )
            await self._respond(
                interaction, "I couldn't send your application for review."
            )
            return

        await self.bot.database.execute(
            "UPDATE application_responses SET id = ? WHERE id = ?",
            (message.id, temporary_id),
        )
        await self._respond(
            interaction,
            f"Your application for `{name}` has been submitted.",
        )

    # ------------------------------------------------------------------ reviews

    async def request_decision(
        self, interaction: rum.Interaction, action: str
    ) -> None:
        if interaction.message is None:
            return

        response = await self._response(interaction.message.id)
        if response is None:
            await self._respond(
                interaction, "Application not found."
            )
            return
        if (response["status"] or "pending") != "pending":
            await self._respond(
                interaction, "This application has already been decided."
            )
            return

        await interaction.response.send_modal(
            ReasonModal(self, action, interaction.message.id)
        )

    async def decide(
        self,
        interaction: rum.Interaction,
        action: str,
        message_id: int,
        reason: str,
    ) -> None:
        await interaction.response.defer()

        response = await self._response(message_id)
        if response is None:
            return await self._respond(
                interaction, "Application not found."
            )
        if (response["status"] or "pending") != "pending":
            return await self._respond(
                interaction, "This application has already been decided."
            )

        guild = interaction.guild
        member = guild.get_member(response["user_id"]) if guild else None
        application = (
            await self._application(guild.id, response["application_name"])
            if guild
            else None
        )

        if action == "accept" and member is not None and application is not None:
            for role_id in _role_ids(application["roles"]):
                role = guild.get_role(role_id)
                if role is None or role >= guild.me.top_role:
                    continue
                with suppress(rum.HTTPException, rum.Forbidden):
                    await member.add_roles(
                        role,
                        reason=f"Application for {response['application_name']}",
                    )

        status = "accepted" if action == "accept" else "rejected"
        await self.bot.database.execute(
            "UPDATE application_responses SET status = ?, reason = ? WHERE id = ?",
            (status, reason, message_id),
        )
        response = await self._response(message_id)

        with suppress(rum.HTTPException, rum.NotFound):
            await interaction.followup.edit_message(
                message_id, view=ApplicationReviewView(self, response)
            )

        await self._respond(
            interaction,
            f"Application from <@{response['user_id']}> for "
            f"`{response['application_name']}` has been **{status}**.\n"
            f"> **Reason:** {reason}",
        )

        user = member
        if user is None:
            user = self.bot.get_user(response["user_id"])
            if user is None:
                with suppress(rum.HTTPException, rum.NotFound):
                    user = await self.bot.fetch_user(response["user_id"])

        if user is not None:
            with suppress(rum.HTTPException, rum.Forbidden):
                await user.send(
                    view=card(
                        f"## Application {status.title()}\n"
                        f"**Application**: `{response['application_name']}`\n"
                        f"**Reason**: {reason}"
                    )
                )

    async def vote(self, interaction: rum.Interaction, value: int) -> None:
        if interaction.message is None:
            return

        message_id = interaction.message.id
        user_id = interaction.user.id
        response = await self._response(message_id)
        if response is None:
            return await self._respond(interaction, "Application not found.")
        if (response["status"] or "pending") != "pending":
            return await self._respond(
                interaction, "This application has already been decided."
            )

        current = await self.bot.database.fetchone(
            "SELECT vote FROM application_votes WHERE message_id = ? AND user_id = ?",
            (message_id, user_id),
        )

        if current is not None and current["vote"] == value:
            await self.bot.database.execute(
                "DELETE FROM application_votes WHERE message_id = ? AND user_id = ?",
                (message_id, user_id),
            )
            column = "upvotes" if value == 1 else "downvotes"
            await self.bot.database.execute(
                f"UPDATE application_responses SET {column} = {column} - 1 WHERE id = ?",
                (message_id,),
            )
        else:
            if current is not None:
                column = "upvotes" if current["vote"] == 1 else "downvotes"
                await self.bot.database.execute(
                    f"UPDATE application_responses SET {column} = {column} - 1 WHERE id = ?",
                    (message_id,),
                )
            await self.bot.database.execute(
                """
                INSERT INTO application_votes (message_id, user_id, vote)
                VALUES (?, ?, ?)
                ON CONFLICT (message_id, user_id) DO UPDATE SET vote = excluded.vote
                """,
                (message_id, user_id, value),
            )
            column = "upvotes" if value == 1 else "downvotes"
            await self.bot.database.execute(
                f"UPDATE application_responses SET {column} = {column} + 1 WHERE id = ?",
                (message_id,),
            )

        response = await self._response(message_id)
        with suppress(rum.HTTPException):
            await interaction.response.edit_message(
                view=ApplicationReviewView(self, response)
            )

    @commands.Cog.listener("on_raw_message_delete")
    async def application_deleted(
        self, payload: rum.RawMessageDeleteEvent
    ) -> None:
        record = await self._response(payload.message_id)
        if record is None:
            return

        await self.bot.database.execute(
            "DELETE FROM application_votes WHERE message_id = ?",
            (payload.message_id,),
        )
        await self.bot.database.execute(
            "DELETE FROM application_responses WHERE id = ?",
            (payload.message_id,),
        )

    # ------------------------------------------------------------------- config

    @commands.group(
        name="application", aliases=["app"], invoke_without_command=True
    )
    @in_guild
    async def application(self, ctx: ElinaContext) -> None:
        """Manage your applications"""
        await ctx.send_group_help(ctx.command)

    @application.command(name="create", aliases=["add"], usage="[name]")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def application_create(self, ctx: ElinaContext, name: str) -> None:
        """Create a new application"""

        applications = await self.bot.database.fetchall(
            "SELECT name FROM applications WHERE guild_id = ?", (ctx.guild.id,)
        )
        if len(applications) >= MAX_APPLICATIONS:
            await ctx.warn(
                f"You can only have **{MAX_APPLICATIONS} applications** per server."
            )
            return
        if await self._application(ctx.guild.id, name) is not None:
            await ctx.warn("Application with that name already exists.")
            return

        await self.bot.database.execute(
            "INSERT INTO applications (guild_id, name, questions, status, roles) VALUES (?, ?, '[]', 1, '[]')",
            (ctx.guild.id, name),
        )
        await ctx.approve(
            f"Application `{name}` has been created.\n"
            f"You can now add questions to it using `{ctx.clean_prefix}application question add`."
        )

    @application.command(name="delete", aliases=["remove"], usage="[name]")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def application_delete(self, ctx: ElinaContext, name: str) -> None:
        """Delete an application"""

        if await self._require_application(ctx, name) is None:
            return

        responses = await self.bot.database.fetchall(
            "SELECT id FROM application_responses WHERE guild_id = ? AND application_name = ?",
            (ctx.guild.id, name),
        )
        for response in responses:
            await self.bot.database.execute(
                "DELETE FROM application_votes WHERE message_id = ?",
                (response["id"],),
            )
        await self.bot.database.execute(
            "DELETE FROM application_responses WHERE guild_id = ? AND application_name = ?",
            (ctx.guild.id, name),
        )
        await self.bot.database.execute(
            "DELETE FROM applications WHERE guild_id = ? AND name = ?",
            (ctx.guild.id, name),
        )
        await ctx.approve(f"Application `{name}` has been deleted.")

    @application.command(name="list", aliases=["all"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def application_list(self, ctx: ElinaContext) -> None:
        """List all applications"""

        applications = await self.bot.database.fetchall(
            "SELECT * FROM applications WHERE guild_id = ? ORDER BY name",
            (ctx.guild.id,),
        )
        await self._listing(
            ctx,
            "Applications",
            [
                f"**{application['name']}** - "
                f"{'open' if application['status'] else 'closed'}, "
                f"`{len(_questions(application['questions']))}` questions, "
                f"`{len(_role_ids(application['roles']))}` roles"
                for application in applications
            ],
        )

    @application.command(name="status", usage="[name] [open/closed]")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def application_status(
        self, ctx: ElinaContext, name: str, status: str
    ) -> None:
        """Change the status of an application"""

        if await self._require_application(ctx, name) is None:
            return

        status = status.lower()
        if status not in ("open", "closed"):
            await ctx.warn("Invalid status. Use `open` or `closed`.")
            return

        value = 1 if status == "open" else 0
        await self.bot.database.execute(
            "UPDATE applications SET status = ? WHERE guild_id = ? AND name = ?",
            (value, ctx.guild.id, name),
        )
        await ctx.approve(f"Application `{name}` is now **{status}**")

    @application.command(name="enable")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def application_enable(self, ctx: ElinaContext, name: str) -> None:
        """Open an application for submissions"""

        if await self._require_application(ctx, name) is None:
            return
        await self.bot.database.execute(
            "UPDATE applications SET status = 1 WHERE guild_id = ? AND name = ?",
            (ctx.guild.id, name),
        )
        await ctx.approve(f"Application `{name}` is now **open**")

    @application.command(name="disable")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def application_disable(self, ctx: ElinaContext, name: str) -> None:
        """Close an application for submissions"""

        if await self._require_application(ctx, name) is None:
            return
        await self.bot.database.execute(
            "UPDATE applications SET status = 0 WHERE guild_id = ? AND name = ?",
            (ctx.guild.id, name),
        )
        await ctx.approve(f"Application `{name}` is now **closed**")

    @application.command(name="channel", usage="[name] [channel]")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def application_channel(
        self, ctx: ElinaContext, name: str, channel: rum.TextChannel
    ) -> None:
        """Set the review channel for an application"""

        if await self._require_application(ctx, name) is None:
            return

        await self.bot.database.execute(
            "UPDATE applications SET channel_id = ? WHERE guild_id = ? AND name = ?",
            (channel.id, ctx.guild.id, name),
        )
        await ctx.approve(
            f"Application `{name}` channel has been set to {channel.mention}"
        )

    # ----------------------------------------------------------------- questions

    @application.group(
        name="question",
        aliases=["questions"],
        invoke_without_command=True,
    )
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def application_question(self, ctx: ElinaContext) -> None:
        """Manage questions"""
        await ctx.send_group_help(ctx.command)

    @application_question.command(
        name="add", usage="[name] [question]"
    )
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def application_question_add(
        self, ctx: ElinaContext, name: str, *, question: str
    ) -> None:
        """Add a question to an application"""

        application = await self._require_application(ctx, name)
        if application is None:
            return

        questions = _questions(application["questions"])
        if len(questions) >= MAX_QUESTIONS:
            await ctx.warn(
                f"You can only have **{MAX_QUESTIONS} questions** per application."
            )
            return
        if len(question) > MAX_QUESTION_LENGTH:
            await ctx.warn(
                f"Question can not be longer than **{MAX_QUESTION_LENGTH} characters**"
            )
            return

        questions.append(question)
        await self._set_questions(ctx.guild.id, name, questions)
        await ctx.approve(
            f"Question has been added to application `{name}`\n```{question}```"
        )

    @application_question.command(
        name="remove", usage="[name] [index]"
    )
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def application_question_remove(
        self, ctx: ElinaContext, name: str, question: int
    ) -> None:
        """Remove a question from an application"""

        application = await self._require_application(ctx, name)
        if application is None:
            return

        questions = _questions(application["questions"])
        if not 1 <= question <= len(questions):
            await ctx.warn("Question with that index does not exist.")
            return

        questions.pop(question - 1)
        await self._set_questions(ctx.guild.id, name, questions)
        await ctx.approve(f"Question has been removed from application `{name}`")

    @application_question.command(name="edit", usage="[name] [index] [question]")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def application_question_edit(
        self, ctx: ElinaContext, name: str, question: int, *, new_question: str
    ) -> None:
        """Edit a question in an application"""

        application = await self._require_application(ctx, name)
        if application is None:
            return

        questions = _questions(application["questions"])
        if not 1 <= question <= len(questions):
            await ctx.warn("Question with that index does not exist.")
            return
        if len(new_question) > MAX_QUESTION_LENGTH:
            await ctx.warn(
                f"Question can not be longer than **{MAX_QUESTION_LENGTH} characters**"
            )
            return

        questions[question - 1] = new_question
        await self._set_questions(ctx.guild.id, name, questions)
        await ctx.approve(
            f"Question has been edited in application `{name}`\n```{new_question}```"
        )

    @application_question.command(name="list", usage="[name]")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def application_question_list(
        self, ctx: ElinaContext, name: str
    ) -> None:
        """List all questions in an application"""

        application = await self._require_application(ctx, name)
        if application is None:
            return

        questions = _questions(application["questions"])
        if not questions:
            await ctx.warn("No questions found.")
            return

        await ctx.show(
            card(
                f"## {name}\n"
                + "\n".join(
                    f"**Question {index + 1}**\n```{question}```"
                    for index, question in enumerate(questions)
                )
            )
        )

    # ----------------------------------------------------------------------- roles

    @application.group(
        name="role", aliases=["roles"], invoke_without_command=True
    )
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def application_role(self, ctx: ElinaContext) -> None:
        """Manage application roles"""
        await ctx.send_group_help(ctx.command)

    @application_role.command(name="add", usage="[name] [role]")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def application_role_add(
        self, ctx: ElinaContext, name: str, role: GoodRole
    ) -> None:
        """Add a role to an application"""

        application = await self._require_application(ctx, name)
        if application is None:
            return

        roles = _role_ids(application["roles"])
        if role.id in roles:
            await ctx.warn("Role is already added to this application.")
            return

        roles.append(role.id)
        await self._set_roles(ctx.guild.id, name, roles)
        await ctx.approve(
            f"Role {role.mention} has been added to application `{name}`"
        )

    @application_role.command(name="remove", usage="[name] [role]")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def application_role_remove(
        self, ctx: ElinaContext, name: str, role: rum.Role
    ) -> None:
        """Remove a role from an application"""

        application = await self._require_application(ctx, name)
        if application is None:
            return

        roles = _role_ids(application["roles"])
        if role.id not in roles:
            await ctx.warn("Role is not added to this application.")
            return

        roles.remove(role.id)
        await self._set_roles(ctx.guild.id, name, roles)
        await ctx.approve(
            f"Role {role.mention} has been removed from application `{name}`"
        )

    @application_role.command(name="list", usage="[name]")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def application_role_list(
        self, ctx: ElinaContext, name: str
    ) -> None:
        """List all roles in an application"""

        application = await self._require_application(ctx, name)
        if application is None:
            return

        roles = _role_ids(application["roles"])
        if not roles:
            await ctx.warn("No roles found.")
            return

        await self._listing(
            ctx,
            f"Roles for `{name}`",
            [f"<@&{role_id}>" for role_id in roles],
        )

    # -------------------------------------------------------------------- apply

    @commands.command(name="apply")
    @in_guild
    async def apply(self, ctx: ElinaContext) -> None:
        """Apply for an open application"""

        applications = await self.bot.database.fetchall(
            "SELECT * FROM applications WHERE guild_id = ? AND status = 1 ORDER BY name",
            (ctx.guild.id,),
        )
        if not applications:
            await ctx.warn("No open applications found.")
            return

        await ctx.show(
            ApplicationSelectView(self, applications[:25], ctx.author.id)
        )


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Applications(bot))

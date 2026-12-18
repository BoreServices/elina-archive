from __future__ import annotations

import fnmatch
import json
import re
import time
from contextlib import suppress
from typing import Union

import rum
from rum.ext import commands
from rum.utils import get

from src.core.context import ElinaContext
from src.core.ui.embed import card

MATCH_TYPES = ("exact", "contains", "regex", "wildcard")
ENTRIES_PER_PAGE = 10
ENTRIES_PER_PAGE_PERMISSIONS = 3


def in_guild(function):
    return commands.guild_only()(function)


def timestamp() -> int:
    return int(time.time())


def _reactions(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(value, list):
        return []
    return [str(entry) for entry in value]


def _mention(state: dict) -> str:
    prefix = {"user": "@", "role": "@&", "channel": "#"}.get(
        state["target_type"], "@"
    )
    return f"<{prefix}{state['target_id']}>"


def _parse_reactions(guild: rum.Guild, text: str) -> list[str]:
    """Turn a whitespace separated list of emojis into reaction strings."""
    reactions: list[str] = []
    for raw in text.split():
        emoji = raw.strip()
        if not emoji:
            continue

        if emoji.startswith("<:") or emoji.startswith("<a:"):
            parts = emoji.strip("<>").split(":")
            custom = None
            if len(parts) >= 3:
                with suppress(TypeError, ValueError):
                    custom = guild.get_emoji(int(parts[-1]))
            if custom is None:
                raise commands.BadArgument(
                    f"Emoji `{raw}` is not **available** on this server"
                )
            reactions.append(str(custom))
            continue

        custom = get(guild.emojis, name=emoji.strip(":"))
        if custom is not None:
            reactions.append(str(custom))
            continue

        try:
            partial = rum.PartialEmoji.from_str(emoji)
        except Exception:
            continue
        if partial.is_unicode_emoji():
            reactions.append(partial.name)

    return reactions


def _parse_options(raw: str) -> tuple[str, dict]:
    """Strip ``--flags`` from the response and collect their values."""
    match_type = "exact"
    reply = False
    delete = False
    reactions: list[str] = []
    kept: list[str] = []

    tokens = raw.split()
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token == "--not_strict":
            match_type = "contains"
        elif token == "--reply":
            reply = True
        elif token == "--delete":
            delete = True
        elif token == "--type" and index + 1 < len(tokens):
            index += 1
            value = tokens[index].lower()
            if value not in MATCH_TYPES:
                valid = ", ".join(f"`{entry}`" for entry in MATCH_TYPES)
                raise commands.BadArgument(
                    f"**{value}** is not a valid match type\n"
                    f"> Valid match types: {valid}"
                )
            match_type = value
        elif token == "--reactions" and index + 1 < len(tokens):
            index += 1
            reactions.extend(
                entry for entry in tokens[index].split(",") if entry
            )
        else:
            kept.append(token)
        index += 1

    return " ".join(kept), {
        "match_type": match_type,
        "reply": reply,
        "delete": delete,
        "reactions": reactions,
    }


class ValidEmoji(commands.EmojiConverter):
    """A custom emoji, or a unicode emoji left as-is."""

    async def convert(self, ctx: commands.Context, argument: str) -> str:
        try:
            return str(await super().convert(ctx, argument))
        except commands.BadArgument:
            if not argument or argument.isalnum():
                raise commands.BadArgument("This is not an emoji")
            return argument


class Responders(commands.Cog):
    """Automatic replies and reactions for your server."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    # ------------------------------------------------------------------ helpers

    async def _responder(self, guild_id: int, trigger: str) -> dict | None:
        return await self.bot.database.fetchone(
            "SELECT * FROM responder"
            " WHERE guild_id = ? AND trigger = ? COLLATE NOCASE",
            (guild_id, trigger),
        )

    async def _listing(
        self, ctx: ElinaContext, title: str, entries: list[str]
    ) -> None:
        if not entries:
            await ctx.warn(f"No **{title.lower()}** found.")
            return

        pages = [
            f"## {title}\n" + "\n".join(entries[index : index + ENTRIES_PER_PAGE])
            for index in range(0, len(entries), ENTRIES_PER_PAGE)
        ]
        if len(pages) == 1:
            await ctx.show(card(pages[0]))
        else:
            await ctx.paginate(pages)

    # ----------------------------------------------------------- autoresponder

    @commands.group(
        name="autoresponder", aliases=["ar"], invoke_without_command=True
    )
    @in_guild
    async def autoresponder(self, ctx: ElinaContext) -> None:
        """Set up automatic replies to messages that match a trigger"""
        await ctx.send_group_help(ctx.command)

    @autoresponder.command(
        name="add",
        usage=(
            "autoresponder add hello, hello world"
            " [--type exact|contains|regex|wildcard] [--reply] [--delete]"
            " [--reactions 👍,🔥]"
        ),
    )
    @commands.has_guild_permissions(manage_guild=True)
    @in_guild
    async def ar_add(self, ctx: ElinaContext, *, response: str) -> None:
        """Create a reply for a trigger word"""
        response, options = _parse_options(response)
        parts = response.split(", ", maxsplit=1)
        if len(parts) == 1:
            await ctx.warn(
                "Response not found! Please use `,` to split the trigger"
                " and the response"
            )
            return

        trigger = parts[0].strip()
        reply = parts[1].strip()
        if not trigger:
            await ctx.warn("No trigger found")
            return
        if not reply:
            await ctx.warn(
                "Response not found! Please use `,` to split the trigger"
                " and the response"
            )
            return

        if options["match_type"] == "regex":
            try:
                re.compile(trigger)
            except re.error as error:
                await ctx.warn(
                    f"That trigger is not a valid regex\n```{error}```"
                )
                return

        reactions = (
            _parse_reactions(ctx.guild, " ".join(options["reactions"]))
            if options["reactions"]
            else []
        )

        if await self._responder(ctx.guild.id, trigger) is not None:
            await ctx.warn(f"An autoresponder for **{trigger}** already exists")
            return

        await self.bot.database.execute(
            """
            INSERT INTO responder
            (guild_id, trigger, response, match_type, reply, delete_trigger, reactions, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ctx.guild.id,
                trigger,
                reply,
                options["match_type"],
                int(options["reply"]),
                int(options["delete"]),
                json.dumps(reactions),
                timestamp(),
            ),
        )

        notes = "".join(
            (
                f"\n> Type: `{options['match_type']}`",
                "\n> Replying to the trigger" if options["reply"] else "",
                "\n> Deleting the trigger" if options["delete"] else "",
                f"\n> Reactions: {' '.join(reactions)}" if reactions else "",
            )
        )
        await ctx.approve(f"Added autoresponder for **{trigger}** - {reply}{notes}")

    @autoresponder.command(
        name="remove",
        aliases=["rm", "delete", "del"],
        usage="autoresponder remove hello",
    )
    @commands.has_guild_permissions(manage_guild=True)
    @in_guild
    async def ar_remove(self, ctx: ElinaContext, *, trigger: str) -> None:
        """Remove a reply for a trigger word"""
        record = await self._responder(ctx.guild.id, trigger)
        if record is None:
            await ctx.warn(
                "There is no autoresponder with the trigger you have provided"
            )
            return

        await self.bot.database.execute(
            "DELETE FROM responder WHERE guild_id = ? AND trigger = ?",
            (ctx.guild.id, record["trigger"]),
        )
        await self.bot.database.execute(
            "DELETE FROM responder_scope WHERE guild_id = ? AND trigger = ?",
            (ctx.guild.id, record["trigger"]),
        )
        await ctx.approve(
            f"Deleted the autoresponder for **{record['trigger']}**"
        )

    @autoresponder.command(name="list", aliases=["ls"])
    @in_guild
    async def ar_list(self, ctx: ElinaContext) -> None:
        """View a list of auto-reply triggers in guild"""
        records = await self.bot.database.fetchall(
            "SELECT * FROM responder WHERE guild_id = ? ORDER BY created_at",
            (ctx.guild.id,),
        )
        if not records:
            await ctx.warn("No **autoresponders** are set!")
            return

        entries = []
        for record in records:
            flags = []
            if record["reply"]:
                flags.append("reply")
            if record["delete_trigger"]:
                flags.append("delete")
            if _reactions(record["reactions"]):
                flags.append("reactions")
            suffix = f" ({', '.join(flags)})" if flags else ""
            entries.append(
                f"**{record['trigger']}** (`{record['match_type']}`){suffix}"
                f" -> {record['response'][:80]}"
            )
        await self._listing(ctx, "Autoresponders", entries)

    @autoresponder.command(name="clear", aliases=["reset"])
    @commands.has_guild_permissions(manage_guild=True)
    @in_guild
    async def ar_clear(self, ctx: ElinaContext) -> None:
        """Remove all autoresponders"""
        records = await self.bot.database.fetchall(
            "SELECT trigger FROM responder WHERE guild_id = ?",
            (ctx.guild.id,),
        )
        if not records:
            await ctx.warn("You have **no** autoresponders in this server")
            return

        if not await ctx.yes_no(
            f"Are you sure you want to **CLEAR** all "
            f"{len(records)} autoresponders in this server?"
        ):
            return

        await self.bot.database.execute(
            "DELETE FROM responder WHERE guild_id = ?", (ctx.guild.id,)
        )
        await self.bot.database.execute(
            "DELETE FROM responder_scope WHERE guild_id = ?", (ctx.guild.id,)
        )
        await ctx.approve("Deleted all autoresponders in this server")

    async def _scope(
        self,
        ctx: ElinaContext,
        trigger: str,
        target: Union[rum.User, rum.Role, rum.TextChannel],
        state: str,
    ) -> None:
        record = await self._responder(ctx.guild.id, trigger)
        if record is None:
            await ctx.warn("No autoresponder found with the given trigger")
            return

        trigger = record["trigger"]
        if isinstance(target, rum.Role):
            target_type = "role"
        elif isinstance(target, rum.TextChannel):
            target_type = "channel"
        else:
            target_type = "user"

        parameters = (ctx.guild.id, trigger, state, target_type, target.id)
        existing = await self.bot.database.fetchone(
            "SELECT 1 AS found FROM responder_scope"
            " WHERE guild_id = ? AND trigger = ? AND state = ?"
            " AND target_type = ? AND target_id = ?",
            parameters,
        )
        if existing is not None:
            await self.bot.database.execute(
                "DELETE FROM responder_scope"
                " WHERE guild_id = ? AND trigger = ? AND state = ?"
                " AND target_type = ? AND target_id = ?",
                parameters,
            )
            action = "Removed"
        else:
            await self.bot.database.execute(
                "INSERT INTO responder_scope"
                " (guild_id, trigger, state, target_type, target_id)"
                " VALUES (?, ?, ?, ?, ?)",
                parameters,
            )
            action = "Added"

        await ctx.approve(
            f"{action} {target_type} {target.mention}"
            f" {'to' if action == 'Added' else 'from'} **{state}** permissions"
            f" for trigger **{trigger}**"
        )

    @autoresponder.command(name="allow", usage="autoresponder allow hello comminate")
    @commands.has_guild_permissions(manage_guild=True)
    @in_guild
    async def ar_allow(
        self,
        ctx: ElinaContext,
        trigger: str,
        *,
        target: Union[rum.User, rum.Role, rum.TextChannel],
    ) -> None:
        """Set specific users, channels, or roles as allowed for a trigger"""
        await self._scope(ctx, trigger, target, "allow")

    @autoresponder.command(name="deny", usage="autoresponder deny hello comminate")
    @commands.has_guild_permissions(manage_guild=True)
    @in_guild
    async def ar_deny(
        self,
        ctx: ElinaContext,
        trigger: str,
        *,
        target: Union[rum.User, rum.Role, rum.TextChannel],
    ) -> None:
        """Set specific users, channels, or roles as denied for a trigger"""
        await self._scope(ctx, trigger, target, "deny")

    @autoresponder.command(name="permissions", aliases=["perms"])
    @commands.has_guild_permissions(manage_guild=True)
    @in_guild
    async def ar_permissions(self, ctx: ElinaContext) -> None:
        """Shows the allowed and denied users, roles, and channels for all autoresponder triggers"""
        records = await self.bot.database.fetchall(
            "SELECT trigger FROM responder WHERE guild_id = ? ORDER BY trigger",
            (ctx.guild.id,),
        )
        if not records:
            await ctx.warn("No autoresponder triggers found for this guild.")
            return

        entries = []
        for record in records:
            scopes = await self.bot.database.fetchall(
                "SELECT state, target_type, target_id FROM responder_scope"
                " WHERE guild_id = ? AND trigger = ?",
                (ctx.guild.id, record["trigger"]),
            )
            if not scopes:
                continue

            allowed = " ".join(
                _mention(scope) for scope in scopes if scope["state"] == "allow"
            )
            denied = " ".join(
                _mention(scope) for scope in scopes if scope["state"] == "deny"
            )
            text = f"**{record['trigger']}**"
            if allowed:
                text += f"\n> Allowed: {allowed}"
            if denied:
                text += f"\n> Denied: {denied}"
            entries.append(text)

        if not entries:
            await ctx.warn("No autoresponder triggers have permissions set")
            return

        await ctx.paginate(
            [
                "## Autoresponder Permissions\n"
                + "\n".join(
                    entries[index : index + ENTRIES_PER_PAGE_PERMISSIONS]
                )
                for index in range(
                    0, len(entries), ENTRIES_PER_PAGE_PERMISSIONS
                )
            ]
        )

    # --------------------------------------------------------------- autoreact

    @commands.group(name="autoreact", invoke_without_command=True)
    @in_guild
    async def autoreact(self, ctx: ElinaContext) -> None:
        """Add a reaction(s) to a message"""
        await ctx.send_group_help(ctx.command)

    @autoreact.command(
        name="add", usage="autoreact add panda, :f_thumbsup:"
    )
    @commands.has_guild_permissions(manage_guild=True)
    @in_guild
    async def autoreact_add(self, ctx: ElinaContext, *, content: str) -> None:
        """Adds a reaction trigger to guild"""
        parts = content.split(", ", maxsplit=1)
        if len(parts) == 1:
            await ctx.warn(
                "No reactions found. Make sure to use a `,` to split the"
                " trigger from the reactions"
            )
            return

        trigger = parts[0].strip()
        if not trigger:
            await ctx.warn("No valid trigger found")
            return

        reactions = _parse_reactions(ctx.guild, parts[1])
        if not reactions:
            await ctx.warn(
                "Emojis are not **available** on this server or it's not"
                " a **valid** emoji"
            )
            return

        existing = await self.bot.database.fetchone(
            "SELECT trigger FROM autoreact"
            " WHERE guild_id = ? AND trigger = ? COLLATE NOCASE",
            (ctx.guild.id, trigger),
        )
        if existing is None:
            await self.bot.database.execute(
                "INSERT INTO autoreact (guild_id, trigger, reactions)"
                " VALUES (?, ?, ?)",
                (ctx.guild.id, trigger, json.dumps(reactions)),
            )
        else:
            await self.bot.database.execute(
                "UPDATE autoreact SET reactions = ?"
                " WHERE guild_id = ? AND trigger = ?",
                (json.dumps(reactions), ctx.guild.id, existing["trigger"]),
            )

        await ctx.approve(
            f"Your autoreact for **{trigger}** has been created with the"
            f" reactions {' '.join(reactions)}"
        )

    @autoreact.command(name="remove", aliases=["rm", "delete", "del"], usage="autoreact remove skull")
    @commands.has_guild_permissions(manage_guild=True)
    @in_guild
    async def autoreact_remove(self, ctx: ElinaContext, *, trigger: str) -> None:
        """Removes a reaction trigger in guild"""
        record = await self.bot.database.fetchone(
            "SELECT trigger FROM autoreact"
            " WHERE guild_id = ? AND trigger = ? COLLATE NOCASE",
            (ctx.guild.id, trigger),
        )
        if record is None:
            await ctx.warn("There is no **autoreact** with this trigger")
            return

        await self.bot.database.execute(
            "DELETE FROM autoreact WHERE guild_id = ? AND trigger = ?",
            (ctx.guild.id, record["trigger"]),
        )
        await ctx.approve(f"Removed **{record['trigger']}** from autoreact")

    @autoreact.command(name="list", aliases=["ls"])
    @in_guild
    async def autoreact_list(self, ctx: ElinaContext) -> None:
        """View a list of every reaction trigger in guild"""
        records = await self.bot.database.fetchall(
            "SELECT trigger, reactions FROM autoreact WHERE guild_id = ?",
            (ctx.guild.id,),
        )
        if not records:
            await ctx.warn("There are no autoreactions available in this server")
            return

        await self._listing(
            ctx,
            "Autoreactions",
            [
                f"**{record['trigger']}** - {' '.join(_reactions(record['reactions']))}"
                for record in records
            ],
        )

    @autoreact.command(name="reset")
    @commands.has_guild_permissions(manage_guild=True)
    @in_guild
    async def autoreact_reset(self, ctx: ElinaContext) -> None:
        """Reset all reaction triggers in guild"""
        records = await self.bot.database.fetchall(
            "SELECT trigger FROM autoreact WHERE guild_id = ?",
            (ctx.guild.id,),
        )
        if not records:
            await ctx.warn("There are no autoreactions available in this server")
            return

        if not await ctx.yes_no(
            "Are you sure you want to **RESET** all autoreactions in this server?"
        ):
            return

        await self.bot.database.execute(
            "DELETE FROM autoreact WHERE guild_id = ?", (ctx.guild.id,)
        )
        await ctx.approve("Deleted all autoreactions in this server")

    @autoreact.group(name="channel", invoke_without_command=True)
    @in_guild
    async def autoreact_channel(self, ctx: ElinaContext) -> None:
        """Set up autoreact channel"""
        await ctx.send_group_help(ctx.command)

    @autoreact_channel.command(
        name="add", usage="autoreact channel add #general :f_thumbsup:"
    )
    @commands.has_guild_permissions(manage_guild=True)
    @in_guild
    async def autoreact_channel_add(
        self, ctx: ElinaContext, channel: rum.TextChannel, *, reactions: str
    ) -> None:
        """Add a channel to autoreact"""
        if not channel.slowmode_delay:
            await ctx.warn(
                f"You need to set a **slowmode** to {channel.mention} to use"
                " this feature."
            )
            return

        parsed = _parse_reactions(ctx.guild, reactions)
        if not parsed:
            await ctx.warn(
                "Emojis are not **available** on this server or it's not"
                " a **valid** emoji"
            )
            return

        existing = await self.bot.database.fetchone(
            "SELECT channel_id FROM autoreact_channel"
            " WHERE guild_id = ? AND channel_id = ?",
            (ctx.guild.id, channel.id),
        )
        if existing is None:
            await self.bot.database.execute(
                "INSERT INTO autoreact_channel (guild_id, channel_id, reactions)"
                " VALUES (?, ?, ?)",
                (ctx.guild.id, channel.id, json.dumps(parsed)),
            )
        else:
            await self.bot.database.execute(
                "UPDATE autoreact_channel SET reactions = ?"
                " WHERE guild_id = ? AND channel_id = ?",
                (json.dumps(parsed), ctx.guild.id, channel.id),
            )

        await ctx.approve(
            f"Set {' '.join(parsed)} as **auto reactions** for **{channel.mention}**"
        )

    @autoreact_channel.command(
        name="remove",
        aliases=["rm", "delete", "del"],
        usage="autoreact channel remove #general",
    )
    @commands.has_guild_permissions(manage_guild=True)
    @in_guild
    async def autoreact_channel_remove(
        self, ctx: ElinaContext, channel: rum.TextChannel
    ) -> None:
        """Remove a channel from autoreact"""
        record = await self.bot.database.fetchone(
            "SELECT channel_id FROM autoreact_channel"
            " WHERE guild_id = ? AND channel_id = ?",
            (ctx.guild.id, channel.id),
        )
        if record is None:
            await ctx.warn("There is no **autoreact** with this channel")
            return

        await self.bot.database.execute(
            "DELETE FROM autoreact_channel"
            " WHERE guild_id = ? AND channel_id = ?",
            (ctx.guild.id, channel.id),
        )
        await ctx.approve(f"Removed **auto reactions** from {channel.mention}")

    @autoreact_channel.command(name="list", aliases=["ls"])
    @in_guild
    async def autoreact_channel_list(self, ctx: ElinaContext) -> None:
        """View a list of every channel in autoreact"""
        records = await self.bot.database.fetchall(
            "SELECT channel_id, reactions FROM autoreact_channel"
            " WHERE guild_id = ?",
            (ctx.guild.id,),
        )
        if not records:
            await ctx.warn("There are no autoreactions available in this server")
            return

        await self._listing(
            ctx,
            "Autoreactions",
            [
                f"<#{record['channel_id']}> - {' '.join(_reactions(record['reactions']))}"
                for record in records
            ],
        )

    @autoreact_channel.command(name="reset")
    @commands.has_guild_permissions(manage_guild=True)
    @in_guild
    async def autoreact_channel_reset(self, ctx: ElinaContext) -> None:
        """Reset all autoreact channels in guild"""
        records = await self.bot.database.fetchall(
            "SELECT channel_id FROM autoreact_channel WHERE guild_id = ?",
            (ctx.guild.id,),
        )
        if not records:
            await ctx.warn("There are no autoreactions available in this server")
            return

        if not await ctx.yes_no(
            "Are you sure you want to **RESET** all autoreact channels in this"
            " server?"
        ):
            return

        await self.bot.database.execute(
            "DELETE FROM autoreact_channel WHERE guild_id = ?", (ctx.guild.id,)
        )
        await ctx.approve("Deleted all autoreact channels in this server")

    @commands.command(name="react", usage="react <message> :f_thumbsup:")
    @commands.has_guild_permissions(manage_guild=True)
    @in_guild
    async def react(
        self, ctx: ElinaContext, message: rum.Message, *, emoji: ValidEmoji
    ) -> None:
        """Add a reaction to a message"""
        if message.guild != ctx.guild:
            await ctx.warn("The message must be in this server.")
            return

        try:
            await message.add_reaction(emoji)
        except rum.NotFound:
            await ctx.warn("The message could not be found or has been deleted.")
            return
        except rum.HTTPException as error:
            await ctx.warn(f"Could not add the reaction. Error: `{error}`")
            return

        await ctx.approve(f"Added {emoji} to [`{message.id}`]({message.jump_url})")

    # ------------------------------------------------------------------ listener

    def _matches(self, record: dict, content: str) -> bool:
        trigger = record["trigger"]
        match_type = record["match_type"]

        if match_type == "exact":
            return content.strip().lower() == trigger.strip().lower()
        if match_type == "contains":
            return trigger.lower() in content.lower()
        if match_type == "wildcard":
            return fnmatch.fnmatch(content.lower(), trigger.lower())
        if match_type == "regex":
            try:
                return re.search(trigger, content, re.IGNORECASE) is not None
            except re.error:
                return False
        return False

    async def _permitted(self, message: rum.Message, trigger: str) -> bool:
        scopes = await self.bot.database.fetchall(
            "SELECT state, target_type, target_id FROM responder_scope"
            " WHERE guild_id = ? AND trigger = ?",
            (message.guild.id, trigger),
        )
        if not scopes:
            return True

        def matches(scope: dict) -> bool:
            if scope["target_type"] == "user":
                return scope["target_id"] == message.author.id
            if scope["target_type"] == "role":
                return any(
                    role.id == scope["target_id"] for role in message.author.roles
                )
            if scope["target_type"] == "channel":
                return scope["target_id"] == message.channel.id
            return False

        if any(scope["state"] == "deny" and matches(scope) for scope in scopes):
            return False

        allowed = [scope for scope in scopes if scope["state"] == "allow"]
        if allowed:
            return any(matches(scope) for scope in allowed)
        return True

    async def _respond(self, message: rum.Message, record: dict) -> None:
        for emoji in _reactions(record["reactions"]):
            with suppress(rum.HTTPException, rum.NotFound, rum.Forbidden):
                await message.add_reaction(emoji)

        with suppress(rum.HTTPException, rum.Forbidden):
            if record["reply"]:
                await message.reply(record["response"], mention_author=False)
            else:
                await message.channel.send(record["response"])

        if record["delete_trigger"]:
            with suppress(rum.HTTPException, rum.NotFound, rum.Forbidden):
                await message.delete()

    async def _autoreact(self, message: rum.Message) -> None:
        records = await self.bot.database.fetchall(
            "SELECT trigger, reactions FROM autoreact WHERE guild_id = ?",
            (message.guild.id,),
        )
        content = message.content.lower()
        for record in records:
            if record["trigger"].lower() not in content:
                continue
            for emoji in _reactions(record["reactions"]):
                with suppress(rum.HTTPException, rum.NotFound, rum.Forbidden):
                    await message.add_reaction(emoji)

        channel_records = await self.bot.database.fetchall(
            "SELECT channel_id, reactions FROM autoreact_channel"
            " WHERE guild_id = ?",
            (message.guild.id,),
        )
        for record in channel_records:
            if record["channel_id"] != message.channel.id:
                continue
            for emoji in _reactions(record["reactions"]):
                with suppress(rum.HTTPException, rum.NotFound, rum.Forbidden):
                    await message.add_reaction(emoji)

    async def _autorespond(self, message: rum.Message) -> None:
        records = await self.bot.database.fetchall(
            "SELECT * FROM responder WHERE guild_id = ? ORDER BY created_at",
            (message.guild.id,),
        )
        for record in records:
            if not self._matches(record, message.content):
                continue
            if not await self._permitted(message, record["trigger"]):
                continue
            await self._respond(message, record)
            break

    @commands.Cog.listener("on_message")
    async def responder_message(self, message: rum.Message) -> None:
        if message.guild is None or message.author.bot:
            return
        if message.type not in (rum.MessageType.default, rum.MessageType.reply):
            return
        if self.bot.user is not None and message.author.id == self.bot.user.id:
            return

        prefixes = await self.bot.get_prefix(message)
        if isinstance(prefixes, str):
            prefixes = [prefixes]
        if message.content and any(
            message.content.startswith(prefix) for prefix in prefixes
        ):
            return

        await self._autoreact(message)
        await self._autorespond(message)


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Responders(bot))

from __future__ import annotations

import rum
from rum.ext import commands

from src.core.context import ElinaContext
from src.core.formatting import plural
from src.core.ui.embed import card

ENTRIES_PER_PAGE = 10


def in_guild(function):
    return commands.guild_only()(function)


class Social(commands.Cog):
    """Social media feeds, stream alerts and reposter configuration."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    # ------------------------------------------------------------------ helpers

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

    async def _flag(self, guild_id: int, key: str) -> bool:
        return (await self.bot.settings.get(guild_id, key, "0")) == "1"

    async def _toggle(self, ctx: ElinaContext, key: str, on: str, off: str) -> None:
        enabled = await self._flag(ctx.guild.id, key)
        await self.bot.settings.set(ctx.guild.id, key, "0" if enabled else "1")
        await ctx.approve(off if enabled else on)

    @staticmethod
    def _normalize(platform: str, username: str) -> str:
        username = username.strip()
        if platform == "reddit":
            username = username.removeprefix("r/")
        return username.lstrip("@").lower()

    @staticmethod
    def _display(platform: str, username: str) -> str:
        return f"r/{username}" if platform == "reddit" else f"@{username}"

    async def _feeds(self, guild_id: int, platform: str) -> list[dict]:
        return await self.bot.database.fetchall(
            "SELECT * FROM social_feed WHERE guild_id = ? AND platform = ? ORDER BY username",
            (guild_id, platform),
        )

    async def _feed(
        self, guild_id: int, platform: str, username: str
    ) -> dict | None:
        return await self.bot.database.fetchone(
            "SELECT * FROM social_feed WHERE guild_id = ? AND platform = ? AND username = ?",
            (guild_id, platform, self._normalize(platform, username)),
        )

    async def _subscribe(
        self,
        ctx: ElinaContext,
        platform: str,
        channel: rum.TextChannel | rum.Thread,
        username: str,
    ) -> None:
        username = self._normalize(platform, username)
        if not username:
            await ctx.warn("You need to provide a username.")
            return

        record = await self._feed(ctx.guild.id, platform, username)
        if record is None:
            await self.bot.database.execute(
                "INSERT INTO social_feed (guild_id, platform, username, channel_id) VALUES (?, ?, ?, ?)",
                (ctx.guild.id, platform, username, channel.id),
            )
        else:
            await self.bot.database.execute(
                "UPDATE social_feed SET channel_id = ? WHERE guild_id = ? AND platform = ? AND username = ?",
                (channel.id, ctx.guild.id, platform, username),
            )

        await ctx.approve(
            f"Now receiving **{platform}** updates from {self._display(platform, username)} in {channel.mention}."
        )

    async def _unsubscribe(
        self, ctx: ElinaContext, platform: str, username: str
    ) -> None:
        username = self._normalize(platform, username)
        record = await self._feed(ctx.guild.id, platform, username)
        if record is None:
            await ctx.warn(
                f"{self._display(platform, username)} is not being tracked in this server!"
            )
            return

        await self.bot.database.execute(
            "DELETE FROM social_feed WHERE guild_id = ? AND platform = ? AND username = ?",
            (ctx.guild.id, platform, username),
        )
        await ctx.approve(
            f"No longer receiving updates from {self._display(platform, username)}."
        )

    async def _clear_feeds(self, ctx: ElinaContext, platform: str) -> None:
        records = await self._feeds(ctx.guild.id, platform)
        if not records:
            await ctx.warn(f"No **{platform} feeds** exist for this server!")
            return

        if not await ctx.yes_no(
            f"Are you sure you want to remove all **{platform} feeds**?"
        ):
            return

        await self.bot.database.execute(
            "DELETE FROM social_feed WHERE guild_id = ? AND platform = ?",
            (ctx.guild.id, platform),
        )
        await ctx.approve(
            f"Successfully removed {plural(len(records), f'{platform} feed', markdown='`')}."
        )

    async def _list_feeds(self, ctx: ElinaContext, platform: str) -> None:
        records = await self._feeds(ctx.guild.id, platform)

        entries = []
        for record in records:
            channel = ctx.guild.get_channel_or_thread(record["channel_id"])
            if channel is None:
                continue

            suffix = ""
            if record["role_id"]:
                suffix += f" (mention <@&{record['role_id']}>)"
            if record["template"]:
                suffix += " (custom message)"

            entries.append(
                f"{channel.mention} - **{self._display(platform, record['username'])}**{suffix}"
            )

        if not entries:
            await ctx.warn(f"No **{platform} feeds** exist for this server!")
            return

        await self._listing(ctx, f"{platform.title()} Feeds", entries)

    # --------------------------------------------------------------- reposters

    @commands.group(name="reposter", aliases=["event"], invoke_without_command=True)
    @commands.has_permissions(administrator=True)
    @in_guild
    async def reposter(self, ctx: ElinaContext) -> None:
        """Fine tune reposters which can be used in your server."""
        await ctx.send_group_help(ctx.command)

    @reposter.command(name="prefix")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def reposter_prefix(self, ctx: ElinaContext) -> None:
        """Toggle the reposter prefix."""
        name = self.bot.user.name if self.bot.user else "elina"
        await self._toggle(
            ctx,
            "reposter_prefix",
            f"Now using `{name}` as the reposter prefix.",
            "No longer using the bot's name as the reposter prefix.",
        )

    @reposter.command(name="delete", aliases=["del"])
    @commands.has_permissions(administrator=True)
    @in_guild
    async def reposter_delete(self, ctx: ElinaContext) -> None:
        """Toggle deleting reposted messages."""
        await self._toggle(
            ctx,
            "reposter_delete",
            "Reposted messages will **now** be deleted.",
            "Reposted messages will **no longer** be deleted.",
        )

    @reposter.command(name="embed", aliases=["embeds"])
    @commands.has_permissions(administrator=True)
    @in_guild
    async def reposter_embed(self, ctx: ElinaContext) -> None:
        """Toggle displaying an embed."""
        await self._toggle(
            ctx,
            "reposter_embed",
            "Reposted messages will **now** display an embed.",
            "Reposted messages will **no longer** display an embed.",
        )

    @reposter.group(name="disable", invoke_without_command=True)
    @commands.has_permissions(administrator=True)
    @in_guild
    async def reposter_disable(
        self,
        ctx: ElinaContext,
        reposter: str,
        channel: rum.TextChannel = None,
    ) -> None:
        """Disable a reposter in a specific channel.

        If no channel is provided, the reposter will be disabled globally.
        """
        reposter = reposter.lower()
        if channel is None and not ctx.guild.text_channels:
            await ctx.warn("This server has no text channels!")
            return

        channels = [channel] if channel else ctx.guild.text_channels
        records = await self.bot.database.fetchall(
            "SELECT channel_id FROM social_reposter_disabled WHERE guild_id = ? AND reposter = ?",
            (ctx.guild.id, reposter),
        )
        channel_ids = {record["channel_id"] for record in records}

        if channel and channel.id in channel_ids:
            await ctx.warn(
                f"The **{reposter}** reposter is already disabled in {channel.mention}!"
            )
            return
        if not channel and all(
            candidate.id in channel_ids for candidate in channels
        ):
            await ctx.warn(
                f"The **{reposter}** reposter is already disabled in all channels!"
            )
            return

        await self.bot.database.executemany(
            """
            INSERT INTO social_reposter_disabled (guild_id, channel_id, reposter)
            VALUES (?, ?, ?)
            ON CONFLICT (guild_id, channel_id, reposter) DO NOTHING
            """,
            [(ctx.guild.id, candidate.id, reposter) for candidate in channels],
        )

        if channel is None:
            await ctx.approve(
                f"Disabled **{reposter}** reposting in "
                f"{plural(len(channels), 'channel', markdown='**')}."
            )
        else:
            await ctx.approve(
                f"Disabled **{reposter}** reposting in {channel.mention}."
            )

    @reposter_disable.command(name="list", aliases=["ls"])
    @commands.has_permissions(administrator=True)
    @in_guild
    async def reposter_disable_list(self, ctx: ElinaContext) -> None:
        """View all reposter restrictions."""
        records = await self.bot.database.fetchall(
            "SELECT reposter, channel_id FROM social_reposter_disabled WHERE guild_id = ? ORDER BY reposter, channel_id",
            (ctx.guild.id,),
        )

        grouped: dict[str, list[rum.TextChannel]] = {}
        for record in records:
            channel = ctx.guild.get_channel(record["channel_id"])
            if channel is None:
                continue
            grouped.setdefault(record["reposter"], []).append(channel)

        entries = []
        for reposter, channels in grouped.items():
            shown = ", ".join(channel.mention for channel in channels[:2])
            extra = f" (+{len(channels) - 2})" if len(channels) > 2 else ""
            entries.append(f"**{reposter}** - {shown}{extra}")

        if not entries:
            await ctx.warn("No reposters are disabled for this server!")
            return

        await self._listing(ctx, "Reposters Disabled", entries)

    @reposter.command(name="enable")
    @commands.has_permissions(administrator=True)
    @in_guild
    async def reposter_enable(
        self,
        ctx: ElinaContext,
        reposter: str,
        channel: rum.TextChannel = None,
    ) -> None:
        """Enable a reposter in a specific channel.

        If no channel is provided, the reposter will be enabled globally.
        """
        reposter = reposter.lower()
        records = await self.bot.database.fetchall(
            "SELECT channel_id FROM social_reposter_disabled WHERE guild_id = ? AND reposter = ?",
            (ctx.guild.id, reposter),
        )
        channel_ids = {record["channel_id"] for record in records}

        if channel and channel.id not in channel_ids:
            await ctx.warn(
                f"The **{reposter}** reposter is already enabled in {channel.mention}!"
            )
            return
        if not channel and not channel_ids:
            await ctx.warn(
                f"The **{reposter}** reposter is already enabled in all channels!"
            )
            return

        if channel is None:
            await self.bot.database.execute(
                "DELETE FROM social_reposter_disabled WHERE guild_id = ? AND reposter = ?",
                (ctx.guild.id, reposter),
            )
        else:
            await self.bot.database.execute(
                "DELETE FROM social_reposter_disabled WHERE guild_id = ? AND reposter = ? AND channel_id = ?",
                (ctx.guild.id, reposter, channel.id),
            )

        if channel is None:
            await ctx.approve(
                f"Enabled **{reposter}** reposting in "
                f"{plural(len(channel_ids), 'channel', markdown='**')}."
            )
        else:
            await ctx.approve(
                f"Enabled **{reposter}** reposting in {channel.mention}."
            )

    # ----------------------------------------------------------------- twitter

    @commands.group(name="twitter", aliases=["tw", "x"], invoke_without_command=True)
    @in_guild
    async def twitter(self, ctx: ElinaContext) -> None:
        """Stream new tweets from a user."""
        await ctx.send_group_help(ctx.command)

    @twitter.command(name="add", aliases=["feed"])
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def twitter_add(
        self,
        ctx: ElinaContext,
        channel: rum.TextChannel | rum.Thread,
        username: str,
    ) -> None:
        """Add a channel to receive tweets from a user."""
        await self._subscribe(ctx, "twitter", channel, username)

    @twitter.command(name="remove", aliases=["delete", "del", "rm"])
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def twitter_remove(self, ctx: ElinaContext, username: str) -> None:
        """Remove a channel from receiving tweets from a user."""
        await self._unsubscribe(ctx, "twitter", username)

    @twitter.command(name="clear", aliases=["clean", "reset"])
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def twitter_clear(self, ctx: ElinaContext) -> None:
        """Remove all Twitter feeds."""
        await self._clear_feeds(ctx, "twitter")

    @twitter.command(name="list", aliases=["ls"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def twitter_list(self, ctx: ElinaContext) -> None:
        """View all Twitter feeds."""
        await self._list_feeds(ctx, "twitter")

    # ------------------------------------------------------------------ tiktok

    @commands.group(name="tiktok", aliases=["tt"], invoke_without_command=True)
    @in_guild
    async def tiktok(self, ctx: ElinaContext) -> None:
        """Stream new posts from a user."""
        await ctx.send_group_help(ctx.command)

    @tiktok.command(name="add", aliases=["feed"])
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def tiktok_add(
        self,
        ctx: ElinaContext,
        channel: rum.TextChannel | rum.Thread,
        username: str,
    ) -> None:
        """Add a channel to receive posts from a user."""
        await self._subscribe(ctx, "tiktok", channel, username)

    @tiktok.command(name="remove", aliases=["delete", "del", "rm"])
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def tiktok_remove(self, ctx: ElinaContext, username: str) -> None:
        """Remove a channel from receiving posts from a user."""
        await self._unsubscribe(ctx, "tiktok", username)

    @tiktok.command(name="clear", aliases=["clean", "reset"])
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def tiktok_clear(self, ctx: ElinaContext) -> None:
        """Remove all TikTok feeds."""
        await self._clear_feeds(ctx, "tiktok")

    @tiktok.command(name="list", aliases=["ls"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def tiktok_list(self, ctx: ElinaContext) -> None:
        """View all TikTok feeds."""
        await self._list_feeds(ctx, "tiktok")

    # ----------------------------------------------------------------- youtube

    @commands.group(name="youtube", aliases=["yt"], invoke_without_command=True)
    @in_guild
    async def youtube(self, ctx: ElinaContext) -> None:
        """Stream new videos from a user."""
        await ctx.send_group_help(ctx.command)

    @youtube.command(name="add", aliases=["feed"])
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def youtube_add(
        self,
        ctx: ElinaContext,
        channel: rum.TextChannel | rum.Thread,
        *,
        username: str,
    ) -> None:
        """Add a channel to receive videos from a user."""
        await self._subscribe(ctx, "youtube", channel, username)

    @youtube.command(name="remove", aliases=["delete", "del", "rm"])
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def youtube_remove(self, ctx: ElinaContext, *, username: str) -> None:
        """Remove a channel from receiving videos from a user."""
        await self._unsubscribe(ctx, "youtube", username)

    @youtube.command(name="clear", aliases=["clean", "reset"])
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def youtube_clear(self, ctx: ElinaContext) -> None:
        """Remove all YouTube feeds."""
        await self._clear_feeds(ctx, "youtube")

    @youtube.command(name="list", aliases=["ls"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def youtube_list(self, ctx: ElinaContext) -> None:
        """View all YouTube feeds."""
        await self._list_feeds(ctx, "youtube")

    # -------------------------------------------------------------- soundcloud

    @commands.group(name="soundcloud", aliases=["sc"], invoke_without_command=True)
    @in_guild
    async def soundcloud(self, ctx: ElinaContext) -> None:
        """Stream new tracks from a user."""
        await ctx.send_group_help(ctx.command)

    @soundcloud.command(name="add", aliases=["feed"])
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def soundcloud_add(
        self,
        ctx: ElinaContext,
        channel: rum.TextChannel | rum.Thread,
        *,
        username: str,
    ) -> None:
        """Add a channel to receive tracks from a user."""
        await self._subscribe(ctx, "soundcloud", channel, username)

    @soundcloud.command(name="remove", aliases=["delete", "del", "rm"])
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def soundcloud_remove(self, ctx: ElinaContext, *, username: str) -> None:
        """Remove a channel from receiving tracks from a user."""
        await self._unsubscribe(ctx, "soundcloud", username)

    @soundcloud.command(name="clear", aliases=["clean", "reset"])
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def soundcloud_clear(self, ctx: ElinaContext) -> None:
        """Remove all SoundCloud feeds."""
        await self._clear_feeds(ctx, "soundcloud")

    @soundcloud.command(name="list", aliases=["ls"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def soundcloud_list(self, ctx: ElinaContext) -> None:
        """View all SoundCloud feeds."""
        await self._list_feeds(ctx, "soundcloud")

    # ---------------------------------------------------------------- pinterest

    @commands.group(
        name="pinterest", aliases=["pint", "pintr"], invoke_without_command=True
    )
    @in_guild
    async def pinterest(self, ctx: ElinaContext) -> None:
        """Stream saved pins from a user."""
        await ctx.send_group_help(ctx.command)

    @pinterest.command(name="add", aliases=["feed"])
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def pinterest_add(
        self,
        ctx: ElinaContext,
        channel: rum.TextChannel | rum.Thread,
        username: str,
    ) -> None:
        """Add a channel to receive saved pins from a user."""
        await self._subscribe(ctx, "pinterest", channel, username)

    @pinterest.command(name="remove", aliases=["delete", "del", "rm"])
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def pinterest_remove(self, ctx: ElinaContext, username: str) -> None:
        """Remove a channel from receiving saved pins from a user."""
        await self._unsubscribe(ctx, "pinterest", username)

    @pinterest.command(name="embeds")
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def pinterest_embeds(self, ctx: ElinaContext, username: str) -> None:
        """Enable or disable embeds when a pin is received."""
        username = self._normalize("pinterest", username)
        record = await self._feed(ctx.guild.id, "pinterest", username)
        if record is None:
            await ctx.warn(
                f"{self._display('pinterest', username)} is not being tracked in this server!"
            )
            return

        status = 0 if record["embeds"] else 1
        await self.bot.database.execute(
            "UPDATE social_feed SET embeds = ? WHERE guild_id = ? AND platform = 'pinterest' AND username = ?",
            (status, ctx.guild.id, username),
        )
        await ctx.approve(
            f"{'Now' if status else 'No longer'} displaying **embeds** for "
            f"{self._display('pinterest', username)}."
        )

    @pinterest.command(name="clear", aliases=["clean", "reset"])
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def pinterest_clear(self, ctx: ElinaContext) -> None:
        """Remove all Pinterest feeds."""
        await self._clear_feeds(ctx, "pinterest")

    @pinterest.command(name="list", aliases=["ls"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def pinterest_list(self, ctx: ElinaContext) -> None:
        """View all Pinterest feeds."""
        await self._list_feeds(ctx, "pinterest")

    # ------------------------------------------------------------------- reddit

    @commands.group(name="reddit", aliases=["subreddit"], invoke_without_command=True)
    @in_guild
    async def reddit(self, ctx: ElinaContext) -> None:
        """Stream new submissions from a Subreddit."""
        await ctx.send_group_help(ctx.command)

    @reddit.command(name="add", aliases=["feed"])
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def reddit_add(
        self,
        ctx: ElinaContext,
        channel: rum.TextChannel | rum.Thread,
        subreddit: str,
    ) -> None:
        """Add a channel to receive submissions from a Subreddit."""
        await self._subscribe(ctx, "reddit", channel, subreddit)

    @reddit.command(name="remove", aliases=["delete", "del", "rm"])
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def reddit_remove(self, ctx: ElinaContext, subreddit: str) -> None:
        """Remove a channel from receiving submissions from a Subreddit."""
        await self._unsubscribe(ctx, "reddit", subreddit)

    @reddit.command(name="clear", aliases=["clean", "reset"])
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def reddit_clear(self, ctx: ElinaContext) -> None:
        """Remove all Subreddit feeds."""
        await self._clear_feeds(ctx, "reddit")

    @reddit.command(name="list", aliases=["ls"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def reddit_list(self, ctx: ElinaContext) -> None:
        """View all Subreddit feeds."""
        await self._list_feeds(ctx, "reddit")

    # ------------------------------------------------------------------- twitch

    @commands.group(name="twitch", aliases=["live"], invoke_without_command=True)
    @in_guild
    async def twitch(self, ctx: ElinaContext) -> None:
        """Receive stream alerts from a Twitch user."""
        await ctx.send_group_help(ctx.command)

    @twitch.command(name="add", aliases=["feed"])
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def twitch_add(
        self,
        ctx: ElinaContext,
        channel: rum.TextChannel | rum.Thread,
        username: str,
    ) -> None:
        """Add a channel to receive stream alerts."""
        await self._subscribe(ctx, "twitch", channel, username)

    @twitch.command(name="remove", aliases=["delete", "del", "rm"])
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def twitch_remove(self, ctx: ElinaContext, username: str) -> None:
        """Remove a channel from receiving stream alerts."""
        await self._unsubscribe(ctx, "twitch", username)

    @twitch.command(name="message", aliases=["msg", "template"])
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def twitch_message(
        self, ctx: ElinaContext, username: str, *, template: str
    ) -> None:
        """Set a custom message for a Twitch stream alert.

        The following variables are available:
        > `{stream}`: The stream.
        > `{guild}`: The guild.
        """
        username = self._normalize("twitch", username)
        record = await self._feed(ctx.guild.id, "twitch", username)
        if record is None:
            await ctx.warn(
                f"{self._display('twitch', username)} is not being tracked in this server!"
            )
            return

        await self.bot.database.execute(
            "UPDATE social_feed SET template = ? WHERE guild_id = ? AND platform = 'twitch' AND username = ?",
            (template, ctx.guild.id, username),
        )
        await ctx.approve(
            f"Updated the alert message for {self._display('twitch', username)}."
        )

    @twitch.group(name="role", aliases=["mention"], invoke_without_command=True)
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def twitch_role(
        self, ctx: ElinaContext, username: str, *, role: rum.Role
    ) -> None:
        """Set a role to mention for a Twitch stream alert.

        This is useful for pinging without a custom message.
        """
        username = self._normalize("twitch", username)
        record = await self._feed(ctx.guild.id, "twitch", username)
        if record is None:
            await ctx.warn(
                f"{self._display('twitch', username)} is not being tracked in this server!"
            )
            return

        await self.bot.database.execute(
            "UPDATE social_feed SET role_id = ? WHERE guild_id = ? AND platform = 'twitch' AND username = ?",
            (role.id, ctx.guild.id, username),
        )
        await ctx.approve(
            f"Now mentioning {role.mention} for {self._display('twitch', username)} streams."
        )

    @twitch_role.command(name="remove", aliases=["delete", "del", "rm"])
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def twitch_role_remove(self, ctx: ElinaContext, username: str) -> None:
        """Remove a role from being mentioned for a Twitch stream alert."""
        username = self._normalize("twitch", username)
        record = await self._feed(ctx.guild.id, "twitch", username)
        if record is None:
            await ctx.warn(
                f"{self._display('twitch', username)} is not being tracked in this server!"
            )
            return

        await self.bot.database.execute(
            "UPDATE social_feed SET role_id = NULL WHERE guild_id = ? AND platform = 'twitch' AND username = ?",
            (ctx.guild.id, username),
        )
        await ctx.approve(
            f"No longer mentioning a role for {self._display('twitch', username)} streams."
        )

    @twitch.command(name="clear", aliases=["clean", "reset"])
    @commands.has_permissions(manage_channels=True)
    @in_guild
    async def twitch_clear(self, ctx: ElinaContext) -> None:
        """Remove all Twitch alerts."""
        await self._clear_feeds(ctx, "twitch")

    @twitch.command(name="list", aliases=["ls"])
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def twitch_list(self, ctx: ElinaContext) -> None:
        """View all Twitch alerts."""
        await self._list_feeds(ctx, "twitch")


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Social(bot))

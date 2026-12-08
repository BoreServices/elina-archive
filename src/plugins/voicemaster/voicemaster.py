from __future__ import annotations

from contextlib import suppress

import rum
from rum.ext import commands

from src.core.context import ElinaContext
from src.core.ui.embed import card


class MemberOrRole(commands.Converter):
    async def convert(self, ctx: commands.Context, argument: str):
        try:
            return await commands.MemberConverter().convert(ctx, argument)
        except commands.BadArgument:
            return await commands.RoleConverter().convert(ctx, argument)


class VoiceMaster(commands.Cog):
    """Join-to-create temporary voice channels."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    # ------------------------------------------------------------------ helpers

    async def _hub(self, guild: rum.Guild) -> rum.VoiceChannel | None:
        channel_id = await self.bot.settings.get_int(guild.id, "voicemaster_hub")
        return guild.get_channel(channel_id) if channel_id else None

    async def _category(self, guild: rum.Guild) -> rum.CategoryChannel | None:
        channel_id = await self.bot.settings.get_int(
            guild.id, "voicemaster_category"
        )
        return guild.get_channel(channel_id) if channel_id else None

    async def _owned(
        self, ctx: ElinaContext
    ) -> rum.VoiceChannel | None:
        if not isinstance(ctx.author.voice.channel, rum.VoiceChannel):
            await ctx.warn("You aren't in a voice channel.")
            return None

        channel = ctx.author.voice.channel
        record = await self.bot.database.fetchone(
            "SELECT owner_id FROM voicemaster_channel WHERE channel_id = ?",
            (channel.id,),
        )
        if record is None:
            await ctx.warn("This isn't a Voicemaster channel.")
            return None

        if (
            record["owner_id"] != ctx.author.id
            and ctx.author.id != ctx.guild.owner_id
            and not ctx.author.guild_permissions.manage_channels
        ):
            await ctx.warn("You don't own this channel.")
            return None

        return channel

    async def _owner_id(self, channel: rum.VoiceChannel) -> int | None:
        record = await self.bot.database.fetchone(
            "SELECT owner_id FROM voicemaster_channel WHERE channel_id = ?",
            (channel.id,),
        )
        return record["owner_id"] if record else None

    async def _set_overwrite(
        self,
        channel: rum.VoiceChannel,
        target: rum.Member | rum.Role,
        **permissions: bool,
    ) -> None:
        overwrite = channel.overwrites_for(target)
        for name, value in permissions.items():
            setattr(overwrite, name, value)
        await channel.set_permissions(
            target, overwrite=overwrite, reason="Voicemaster"
        )

    # ------------------------------------------------------------------- config

    @commands.group(name="voicemaster", aliases=["vm"], invoke_without_command=True)
    @commands.guild_only()
    async def voicemaster(self, ctx: ElinaContext) -> None:
        """Join-to-create voice channels."""
        await ctx.send_group_help(ctx.command)

    @voicemaster.command(name="setup")
    @commands.has_permissions(manage_guild=True)
    @commands.bot_has_permissions(manage_channels=True)
    @commands.guild_only()
    async def voicemaster_setup(
        self,
        ctx: ElinaContext,
        hub: rum.VoiceChannel,
        category: rum.CategoryChannel = None,
    ) -> None:
        """Set the voice channel members join to create their own."""

        category = category or hub.category
        await self.bot.settings.set(ctx.guild.id, "voicemaster_hub", hub.id)
        if category is not None:
            await self.bot.settings.set(
                ctx.guild.id, "voicemaster_category", category.id
            )

        await ctx.approve(
            f"Voicemaster is set up: join {hub.mention} to create a channel"
            + (f" in **{category.name}**." if category else ".")
        )

    @voicemaster.command(name="reset", aliases=["disable"])
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def voicemaster_reset(self, ctx: ElinaContext) -> None:
        """Disable Voicemaster."""

        await self.bot.settings.remove(ctx.guild.id, "voicemaster_hub")
        await self.bot.settings.remove(ctx.guild.id, "voicemaster_category")
        await self.bot.database.execute(
            "DELETE FROM voicemaster_channel WHERE guild_id = ?", (ctx.guild.id,)
        )
        await ctx.approve("Voicemaster has been disabled.")

    @voicemaster.command(name="configuration", aliases=["config", "settings"])
    @commands.guild_only()
    async def voicemaster_configuration(self, ctx: ElinaContext) -> None:
        """View the Voicemaster configuration."""

        hub = await self._hub(ctx.guild)
        category = await self._category(ctx.guild)
        active = await self.bot.database.fetchone(
            "SELECT COUNT(*) AS count FROM voicemaster_channel WHERE guild_id = ?",
            (ctx.guild.id,),
        )
        await ctx.show(
            card(
                f"## Voicemaster Configuration\n"
                f"**Creator Channel**: {hub.mention if hub else 'Not set'}\n"
                f"**Category**: {category.name if category else 'Not set'}\n"
                f"**Active Channels**: `{active['count']}`"
            )
        )

    # ------------------------------------------------------ channel management

    @voicemaster.command(name="claim")
    @commands.guild_only()
    async def voicemaster_claim(self, ctx: ElinaContext) -> None:
        """Claim an abandoned Voicemaster channel."""

        if not isinstance(ctx.author.voice.channel, rum.VoiceChannel):
            await ctx.warn("You aren't in a voice channel.")
            return

        channel = ctx.author.voice.channel
        owner_id = await self._owner_id(channel)
        if owner_id is None:
            await ctx.warn("This isn't a Voicemaster channel.")
            return
        if owner_id == ctx.author.id:
            await ctx.warn("You already own this channel.")
            return
        if channel.guild.get_member(owner_id) is not None:
            await ctx.warn("The owner is still in the server.")
            return

        await self.bot.database.execute(
            "UPDATE voicemaster_channel SET owner_id = ? WHERE channel_id = ?",
            (ctx.author.id, channel.id),
        )
        await self._set_overwrite(channel, ctx.author, manage_channels=True)
        await ctx.approve(f"You now own {channel.mention}.")

    @voicemaster.command(name="transfer")
    @commands.guild_only()
    async def voicemaster_transfer(
        self, ctx: ElinaContext, member: rum.Member
    ) -> None:
        """Transfer ownership of your channel."""

        channel = await self._owned(ctx)
        if channel is None:
            return
        if member not in channel.members:
            await ctx.warn(f"{member.mention} isn't in your channel.")
            return

        await self.bot.database.execute(
            "UPDATE voicemaster_channel SET owner_id = ? WHERE channel_id = ?",
            (member.id, channel.id),
        )
        await self._set_overwrite(channel, member, manage_channels=True)
        await ctx.approve(f"Transferred {channel.mention} to {member.mention}.")

    @voicemaster.command(name="name", aliases=["rename"])
    @commands.guild_only()
    async def voicemaster_name(self, ctx: ElinaContext, *, name: str) -> None:
        """Rename your channel."""

        channel = await self._owned(ctx)
        if channel is None:
            return

        await channel.edit(name=name[:100], reason=f"Renamed by {ctx.author}")
        await ctx.approve(f"Renamed your channel to **{name[:100]}**.")

    @voicemaster.command(name="limit")
    @commands.guild_only()
    async def voicemaster_limit(self, ctx: ElinaContext, limit: int) -> None:
        """Set your channel's user limit (0 removes it)."""

        channel = await self._owned(ctx)
        if channel is None:
            return
        if not 0 <= limit <= 99:
            await ctx.warn("The limit must be between **0 and 99**.")
            return

        await channel.edit(user_limit=limit, reason=f"Limit set by {ctx.author}")
        await ctx.approve(
            f"Set your channel's limit to **{limit or 'unlimited'}**."
        )

    @voicemaster.command(name="bitrate")
    @commands.guild_only()
    async def voicemaster_bitrate(self, ctx: ElinaContext, bitrate: int) -> None:
        """Set your channel's bitrate in kbps."""

        channel = await self._owned(ctx)
        if channel is None:
            return
        maximum = ctx.guild.bitrate_limit // 1000
        if not 8 <= bitrate <= maximum:
            await ctx.warn(f"The bitrate must be between **8 and {maximum}** kbps.")
            return

        await channel.edit(bitrate=bitrate * 1000, reason=f"Bitrate set by {ctx.author}")
        await ctx.approve(f"Set your channel's bitrate to **{bitrate} kbps**.")

    @voicemaster.command(name="lock")
    @commands.guild_only()
    async def voicemaster_lock(self, ctx: ElinaContext) -> None:
        """Prevent others from joining your channel."""

        channel = await self._owned(ctx)
        if channel is None:
            return

        await self._set_overwrite(channel, ctx.guild.default_role, connect=False)
        await ctx.approve(f"Locked {channel.mention}.")

    @voicemaster.command(name="unlock")
    @commands.guild_only()
    async def voicemaster_unlock(self, ctx: ElinaContext) -> None:
        """Allow others to join your channel."""

        channel = await self._owned(ctx)
        if channel is None:
            return

        await self._set_overwrite(channel, ctx.guild.default_role, connect=True)
        await ctx.approve(f"Unlocked {channel.mention}.")

    @voicemaster.command(name="ghost", aliases=["hide"])
    @commands.guild_only()
    async def voicemaster_ghost(self, ctx: ElinaContext) -> None:
        """Hide your channel from the channel list."""

        channel = await self._owned(ctx)
        if channel is None:
            return

        await self._set_overwrite(
            channel, ctx.guild.default_role, view_channel=False
        )
        await ctx.approve(f"Hidden {channel.mention}.")

    @voicemaster.command(name="unghost", aliases=["unhide", "reveal"])
    @commands.guild_only()
    async def voicemaster_unghost(self, ctx: ElinaContext) -> None:
        """Show your channel in the channel list."""

        channel = await self._owned(ctx)
        if channel is None:
            return

        await self._set_overwrite(
            channel, ctx.guild.default_role, view_channel=True
        )
        await ctx.approve(f"Revealed {channel.mention}.")

    @voicemaster.command(name="permit", aliases=["allow"])
    @commands.guild_only()
    async def voicemaster_permit(
        self, ctx: ElinaContext, target: MemberOrRole
    ) -> None:
        """Allow a member or role into your channel."""

        channel = await self._owned(ctx)
        if channel is None:
            return

        await self._set_overwrite(channel, target, connect=True, view_channel=True)
        await ctx.approve(f"Permitted {target.mention} to join {channel.mention}.")

    @voicemaster.command(name="reject", aliases=["deny", "kick"])
    @commands.guild_only()
    async def voicemaster_reject(
        self, ctx: ElinaContext, target: MemberOrRole
    ) -> None:
        """Remove a member or role from your channel."""

        channel = await self._owned(ctx)
        if channel is None:
            return

        await self._set_overwrite(channel, target, connect=False, view_channel=False)
        if isinstance(target, rum.Member) and target in channel.members:
            with suppress(rum.HTTPException):
                await target.move_to(None, reason=f"Rejected by {ctx.author}")

        await ctx.approve(f"Rejected {target.mention} from {channel.mention}.")

    # ----------------------------------------------------------------- listeners

    @commands.Cog.listener("on_voice_state_update")
    async def voice_state(
        self,
        member: rum.Member,
        before: rum.VoiceState,
        after: rum.VoiceState,
    ) -> None:
        # Delete empty temporary channels.
        if (
            before.channel is not None
            and before.channel != after.channel
            and isinstance(before.channel, rum.VoiceChannel)
            and not before.channel.members
        ):
            record = await self.bot.database.fetchone(
                "SELECT channel_id FROM voicemaster_channel WHERE channel_id = ?",
                (before.channel.id,),
            )
            if record is not None:
                await self.bot.database.execute(
                    "DELETE FROM voicemaster_channel WHERE channel_id = ?",
                    (before.channel.id,),
                )
                with suppress(rum.HTTPException, rum.NotFound):
                    await before.channel.delete(reason="Voicemaster channel empty")

        if member.bot or after.channel is None:
            return

        hub = await self._hub(member.guild)
        if hub is None or after.channel.id != hub.id:
            return

        category = await self._category(member.guild)
        channel = await member.guild.create_voice_channel(
            name=f"{member.display_name}'s channel",
            category=category,
            reason=f"Voicemaster channel for {member}",
        )
        await self.bot.database.execute(
            "INSERT INTO voicemaster_channel (channel_id, guild_id, owner_id) VALUES (?, ?, ?)",
            (channel.id, member.guild.id, member.id),
        )

        overwrites = {
            member.guild.default_role: rum.PermissionOverwrite(view_channel=True),
            member: rum.PermissionOverwrite(
                manage_channels=True,
                manage_roles=True,
                move_members=True,
                mute_members=True,
                deafen_members=True,
            ),
            member.guild.me: rum.PermissionOverwrite(
                manage_channels=True, move_members=True
            ),
        }
        with suppress(rum.HTTPException):
            await channel.edit(overwrites=overwrites)
            await member.move_to(channel, reason="Voicemaster channel created")


def setup(bot: commands.Bot) -> None:
    bot.add_cog(VoiceMaster(bot))

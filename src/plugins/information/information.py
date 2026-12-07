import psutil
import rum
from datetime import datetime
from rum import ui
from rum.ext import commands

from src.core.context import ElinaContext
from src.core.elina import VERSION
from src.core.ui.embed import ACCENT_COLOUR, card, media_card

AVATAR = "avatar"
SERVER = "server"
DECORATION = "decoration"
BANNER = "banner"


class AvatarView(ui.DesignerView):
    def __init__(
        self, member: rum.Member, author_id: int, shown: str = AVATAR
    ) -> None:
        self.member = member
        self.author_id = author_id
        self.shown = shown

        if shown == SERVER:
            image = member.guild_avatar.url
        elif shown == DECORATION:
            image = member.display_avatar_decoration.url
        else:
            image = member.display_avatar.url

        buttons: list[ui.Button] = []

        if member.guild_avatar:
            server_button = ui.Button(
                label="Global Avatar" if shown == SERVER else "Server Avatar"
            )
            server_button.callback = (
                self.show_avatar if shown == SERVER else self.show_server
            )
            buttons.append(server_button)

        if member.display_avatar_decoration:
            decoration_button = ui.Button(
                label="View Avatar" if shown == DECORATION else "View Decoration"
            )
            decoration_button.callback = (
                self.show_avatar if shown == DECORATION else self.show_decoration
            )
            buttons.append(decoration_button)

        block = ui.Container(
            ui.TextDisplay(f"## {member.display_name}'s Avatar"),
            ui.MediaGallery(rum.MediaGalleryItem(image)),
            colour=ACCENT_COLOUR,
        )
        if buttons:
            block.add_row(*buttons)

        super().__init__(block, timeout=None, store=True)

    async def show_avatar(self, interaction: rum.Interaction) -> None:
        await self.show(interaction, AVATAR)

    async def show_server(self, interaction: rum.Interaction) -> None:
        await self.show(interaction, SERVER)

    async def show_decoration(self, interaction: rum.Interaction) -> None:
        await self.show(interaction, DECORATION)

    async def show(self, interaction: rum.Interaction, shown: str) -> None:
        if interaction.user.id != self.author_id:
            return

        await interaction.response.edit_message(
            view=AvatarView(self.member, self.author_id, shown)
        )


class BannerView(ui.DesignerView):
    def __init__(
        self, member: rum.Member, author_id: int, shown: str = BANNER
    ) -> None:
        self.member = member
        self.author_id = author_id
        if shown == BANNER and not member.banner and member.guild_banner:
            shown = SERVER

        self.shown = shown

        if self.shown == SERVER:
            image = member.guild_banner.url
        elif member.display_banner:
            image = member.display_banner.url
        else:
            image = _accent_image(member)

        block = ui.Container(
            ui.TextDisplay(f"## {member.display_name}'s Banner"),
            ui.MediaGallery(rum.MediaGalleryItem(image)),
            colour=ACCENT_COLOUR,
        )

        if member.guild_banner and member.banner:
            server_button = ui.Button(
                label="Global Banner" if self.shown == SERVER else "Server Banner"
            )
            server_button.callback = (
                self.show_banner if self.shown == SERVER else self.show_server
            )
            block.add_row(server_button)

        super().__init__(block, timeout=None, store=True)

    async def show_banner(self, interaction: rum.Interaction) -> None:
        await self.show(interaction, BANNER)

    async def show_server(self, interaction: rum.Interaction) -> None:
        await self.show(interaction, SERVER)

    async def show(self, interaction: rum.Interaction, shown: str) -> None:
        if interaction.user.id != self.author_id:
            return

        await interaction.response.edit_message(
            view=BannerView(self.member, self.author_id, shown)
        )


def _timestamp(moment: datetime) -> str:
    return moment.strftime("%A, %B %-d, %Y %-I:%M:%S %p")


def _accent_image(member: rum.Member) -> str:
    accent = str(member.accent_color or rum.Colour(0)).strip("#")
    return f"https://singlecolorimage.com/get/{accent}/400x100"


class Information(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    def _guild(
        self, context: ElinaContext, guild_id: int | None
    ) -> rum.Guild | None:
        return self.bot.get_guild(guild_id) if guild_id else context.guild

    async def _listing(
        self, context: ElinaContext, title: str, entries: list[str]
    ) -> None:
        pages = [
            f"## {title}\n" + "\n".join(entries[index : index + 15])
            for index in range(0, len(entries), 15)
        ]

        if len(pages) == 1:
            await context.show(card(pages[0]))
        else:
            await context.paginate(pages)

    @commands.command(name="ping")
    async def ping(self, context: ElinaContext) -> None:
        await context.send(f"...`{round(self.bot.latency * 1000)}ms`")

    @commands.command(name="avatar", aliases=["av", "avi", "pfp", "ab", "ag"])
    async def avatar(
        self, context: ElinaContext, member: rum.Member | None = None
    ) -> None:
        await context.show(AvatarView(member or context.author, context.author.id))

    @commands.command(
        name="serveravatar",
        aliases=["sav", "savi", "spfp", "serverav", "gav", "guildav"],
    )
    async def serveravatar(
        self, context: ElinaContext, member: rum.Member | None = None
    ) -> None:
        target = member or context.author

        if target.guild_avatar is None:
            await context.warn(f"{target.display_name} has no server avatar.")
            return

        await context.show(
            media_card(f"{target.display_name}'s Server Avatar", target.guild_avatar.url)
        )

    @commands.command(name="banner", aliases=["ub", "userbanner"])
    async def banner(
        self, context: ElinaContext, member: rum.Member | None = None
    ) -> None:
        target = member or context.author

        if target.display_banner is None and target.accent_color is None:
            await context.warn(f"{target.display_name} has no banner.")
            return

        await context.show(BannerView(target, context.author.id))

    @commands.command(name="serverbanner", aliases=["sbanner"])
    async def serverbanner(
        self, context: ElinaContext, member: rum.Member | None = None
    ) -> None:
        target = member or context.author

        if target.guild_banner is None:
            await context.warn(f"{target.display_name} has no server banner.")
            return

        await context.show(
            media_card(
                f"{target.display_name}'s Server Banner", target.guild_banner.url
            )
        )

    @commands.command(name="guildicon", aliases=["servericon", "gicon", "sicon"])
    async def guildicon(
        self, context: ElinaContext, guild_id: int | None = None
    ) -> None:
        guild = self._guild(context, guild_id)

        if guild is None:
            await context.warn("i can't see that server.")
            return

        if guild.icon is None:
            await context.warn(f"{guild.name} has no icon.")
            return

        await context.show(media_card(f"{guild.name}'s Icon", guild.icon.url))

    @commands.command(name="guildbanner", aliases=["gbanner"])
    async def guildbanner(
        self, context: ElinaContext, guild_id: int | None = None
    ) -> None:
        guild = self._guild(context, guild_id)

        if guild is None:
            await context.warn("i can't see that server.")
            return

        if guild.banner is None:
            await context.warn(f"{guild.name} has no banner.")
            return

        await context.show(media_card(f"{guild.name}'s Banner", guild.banner.url))

    @commands.command(name="splash")
    async def splash(self, context: ElinaContext, guild_id: int | None = None) -> None:
        guild = self._guild(context, guild_id)

        if guild is None:
            await context.warn("i can't see that server.")
            return

        if guild.splash is None:
            await context.warn(f"{guild.name} has no splash.")
            return

        await context.show(media_card(f"{guild.name}'s Splash", guild.splash.url))

    @commands.command(
        name="serverinfo", aliases=["guildinfo", "sinfo", "si", "ginfo"]
    )
    async def serverinfo(
        self, context: ElinaContext, guild_id: int | None = None
    ) -> None:
        guild = self._guild(context, guild_id)

        if guild is None:
            await context.warn("i can't see that server.")
            return

        online = sum(
            1 for member in guild.members if member.status is not rum.Status.offline
        )
        offline = guild.member_count - online
        roles = [role for role in reversed(guild.roles) if role != guild.default_role]
        listed = ", ".join(role.mention for role in roles[:5])
        remaining = f" (+{len(roles) - 5})" if len(roles) > 5 else ""

        header = [ui.TextDisplay(f"## {guild.name}")]
        if guild.description:
            header.append(ui.TextDisplay(f"> {guild.description}"))

        icon = guild.icon or self.bot.user.display_avatar

        block = ui.Container(
            ui.Section(
                *header,
                accessory=ui.Thumbnail(icon.url),
            ),
            ui.Separator(spacing=rum.SeparatorSpacingSize.small),
            ui.TextDisplay(
                f"ServerID: `{guild.id}`\n"
                f"Created: {_timestamp(guild.created_at)}"
            ),
            ui.Separator(spacing=rum.SeparatorSpacingSize.small),
            ui.TextDisplay(
                f"**General Information**\n"
                f"Owner: {guild.owner.display_name if guild.owner else 'Unknown'}\n"
                f"Verification: {guild.verification_level.name.title()}\n"
                f"Boosts: `{guild.premium_subscription_count}` (Level {guild.premium_tier})"
            ),
            ui.Separator(spacing=rum.SeparatorSpacingSize.small),
            ui.TextDisplay(
                f"**Statistics**\n"
                f"Members: `{guild.member_count:,}` ( `{online:,}` Online and `{offline:,}` Offline)\n"
                f"Text Channels: `{len(guild.text_channels)}`\n"
                f"Voice Channels: `{len(guild.voice_channels)}`"
            ),
            ui.Separator(spacing=rum.SeparatorSpacingSize.small),
            ui.TextDisplay(f"**Roles ({len(roles)})**\n{listed}{remaining}"),
            colour=ACCENT_COLOUR,
        )

        await context.show(ui.DesignerView(block, timeout=None, store=False))

    @commands.command(name="userinfo", aliases=["whois", "uinfo", "info", "ui"])
    async def userinfo(
        self, context: ElinaContext, member: rum.Member | None = None
    ) -> None:
        target = member or context.author

        details = [f"**Created**: {_timestamp(target.created_at)}"]
        if target.joined_at:
            details.append(f"**Joined**: {_timestamp(target.joined_at)}")
        if target.premium_since:
            details.append(f"**Boosted**: {_timestamp(target.premium_since)}")

        block = ui.Container(
            ui.Section(
                ui.TextDisplay(f"## {target.display_name}"),
                ui.TextDisplay(f"> {target.name} ({target.id})"),
                accessory=ui.Thumbnail(target.display_avatar.url),
            ),
            ui.Separator(spacing=rum.SeparatorSpacingSize.small),
            ui.TextDisplay("\n".join(details)),
            colour=ACCENT_COLOUR,
        )

        roles = [
            role
            for role in reversed(target.roles)
            if role != target.guild.default_role
        ]
        if roles:
            listed = ", ".join(role.mention for role in roles[:5])
            remaining = f" (+{len(roles) - 5})" if len(roles) > 5 else ""
            block.add_item(ui.Separator(spacing=rum.SeparatorSpacingSize.small))
            block.add_item(
                ui.TextDisplay(f"**Roles ({len(roles)})**\n{listed}{remaining}")
            )

        await context.show(ui.DesignerView(block, timeout=None, store=False))

    @commands.command(name="roleinfo", aliases=["rinfo", "ri"])
    async def roleinfo(
        self, context: ElinaContext, role: rum.Role | None = None
    ) -> None:
        role = role or context.author.top_role
        members = [member.name for member in role.members]
        listed = ", ".join(members[:7]) + (f" (+{len(members) - 7})" if len(members) > 7 else "")

        await context.show(
            card(
                f"## {role.name}\n"
                f"RoleID: `{role.id}`\n"
                f"Colour: `{str(role.colour).upper()}`\n"
                f"Created: {_timestamp(role.created_at)}\n"
                f"Position: `{role.position}`\n"
                f"Mentionable: {'Yes' if role.mentionable else 'No'}\n"
                f"Hoisted: {'Yes' if role.hoist else 'No'}\n"
                f"{{separator.small}}\n"
                f"**Members ({len(members)})**\n"
                f"{listed or 'No members in this role'}"
            )
        )

    @commands.command(name="channelinfo", aliases=["cinfo", "ci"])
    async def channelinfo(
        self, context: ElinaContext, channel: rum.abc.GuildChannel | None = None
    ) -> None:
        channel = channel or context.channel
        lines = [
            f"## {channel.name}",
            f"ChannelID: `{channel.id}`",
            f"Type: `{channel.type.name.replace('_', ' ').title()}`",
            f"Created: {_timestamp(channel.created_at)}",
        ]

        if channel.category:
            lines.append(f"Category: {channel.category.name}")

        if isinstance(channel, rum.TextChannel) and channel.topic:
            lines.append(f"Topic: {channel.topic}")

        if isinstance(channel, rum.VoiceChannel):
            lines.append(f"Bitrate: `{channel.bitrate // 1000} kbps`")
            lines.append(f"User Limit: `{channel.user_limit or 'Unlimited'}`")

        await context.show(card("\n".join(lines)))

    @commands.command(
        name="membercount", aliases=["mc", "serverstats", "serverstatistics"]
    )
    async def membercount(self, context: ElinaContext) -> None:
        guild = context.guild
        bots = sum(1 for member in guild.members if member.bot)

        await context.show(
            card(
                f"## {guild.name}'s Statistics\n"
                f"**Users**: `{guild.member_count:,}`\n"
                f"**Humans**: `{guild.member_count - bots:,}`\n"
                f"**Bots**: `{bots:,}`"
            )
        )

    @commands.command(name="bots")
    async def bots(self, context: ElinaContext) -> None:
        bots = [member for member in context.guild.members if member.bot]

        if not bots:
            await context.warn("this server has no bots.")
            return

        await self._listing(
            context, f"Bots ({len(bots)})", [member.mention for member in bots]
        )

    @commands.command(name="boosters")
    async def boosters(self, context: ElinaContext) -> None:
        boosters = sorted(
            (member for member in context.guild.members if member.premium_since),
            key=lambda member: member.premium_since,
            reverse=True,
        )

        if not boosters:
            await context.warn("this server has no boosters.")
            return

        await self._listing(
            context,
            f"Boosters ({len(boosters)})",
            [
                f"{member.mention} boosted <t:{int(member.premium_since.timestamp())}:R>"
                for member in boosters
            ],
        )

    @commands.command(name="roles")
    async def roles(self, context: ElinaContext) -> None:
        roles = [
            role
            for role in reversed(context.guild.roles)
            if role != context.guild.default_role
        ]

        if not roles:
            await context.warn("this server has no roles.")
            return

        await self._listing(
            context, f"Roles ({len(roles)})", [role.mention for role in roles]
        )

    @commands.command(name="emotes", aliases=["emojis"])
    async def emotes(self, context: ElinaContext) -> None:
        emotes = context.guild.emojis

        if not emotes:
            await context.warn("this server has no emotes.")
            return

        await self._listing(
            context,
            f"Emotes ({len(emotes)})",
            [f"{emote} `:{emote.name}:`" for emote in emotes],
        )

    @commands.command(name="members", aliases=["inrole"])
    async def members(
        self, context: ElinaContext, role: rum.Role | None = None
    ) -> None:
        role = role or context.author.top_role
        members = role.members

        if not members:
            await context.warn(f"no members have {role.mention}.")
            return

        await self._listing(
            context,
            f"Members in {role.name} ({len(members)})",
            [
                member.mention
                + (" (you)" if member == context.author else "")
                + (" (BOT)" if member.bot else "")
                for member in members
            ],
        )

    @commands.command(name="emoji", aliases=["emote"])
    async def emoji(self, context: ElinaContext, emoji: str) -> None:
        parsed = rum.PartialEmoji.from_str(emoji)

        if parsed.id:
            image = parsed.url
        else:
            codepoints = "-".join(
                f"{ord(character):x}" for character in parsed.name.replace("\ufe0f", "")
            )
            image = f"https://cdn.jsdelivr.net/gh/jdecked/twemoji@15.1.0/assets/72x72/{codepoints}.png"

        await context.show(media_card("Large Emoji", image))

    @commands.command(name="botinfo", aliases=["bi", "about"])
    async def botinfo(self, context: ElinaContext) -> None:
        guilds = len(self.bot.guilds)
        users = sum(guild.member_count or 0 for guild in self.bot.guilds)
        cpu = round(psutil.cpu_percent())
        memory = round(psutil.Process().memory_info().rss / 1024**2)

        await context.show(
            card(
                f"## bore.\n"
                f"Advanced utility bot with hundreds of commands to choose from.\n"
                f"**Trusted by** `{guilds}` **Guilds with** `{users}` **users combined.**\n"
                f"{{separator.small}}\n"
                f"**System**\n"
                f"CPU: `{cpu}%`\n"
                f"Ram: `{memory} MB`\n"
                f"Rum Version: `{rum.__version__}`\n"
                f"{{separator.small}}\n"
                f"-# running elina {VERSION}"
            )
        )


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Information(bot))

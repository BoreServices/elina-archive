import psutil
import rum
from rum import ui
from rum.ext import commands

from src.core.context import ElinaContext
from src.core.elina import VERSION
from src.core.ui.embed import ACCENT_COLOUR, card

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
        self.shown = SERVER if shown == BANNER and not member.banner else shown

        image = (
            member.guild_banner.url
            if self.shown == SERVER
            else member.display_banner.url
        )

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


class Information(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @commands.command(name="ping")
    async def ping(self, context: ElinaContext) -> None:
        await context.send(f"...`{round(self.bot.latency * 1000)}ms`")

    @commands.command(name="avatar")
    async def avatar(
        self, context: ElinaContext, member: rum.Member | None = None
    ) -> None:
        await context.reply(
            view=AvatarView(member or context.author, context.author.id),
            mention_author=False,
            allowed_mentions=rum.AllowedMentions.none(),
        )

    @commands.command(name="banner")
    async def banner(
        self, context: ElinaContext, member: rum.Member | None = None
    ) -> None:
        target = member or context.author

        if target.display_banner is None:
            await context.warn("this user has no banner.")
            return

        await context.reply(
            view=BannerView(target, context.author.id),
            mention_author=False,
            allowed_mentions=rum.AllowedMentions.none(),
        )

    @commands.command(name="serverinfo")
    async def serverinfo(self, context: ElinaContext) -> None:
        guild = context.guild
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
                f"Created: {guild.created_at.strftime('%A, %B %-d, %Y %-I:%M:%S %p')}"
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

        await context.reply(
            view=ui.DesignerView(block, timeout=None, store=False),
            mention_author=False,
            allowed_mentions=rum.AllowedMentions.none(),
        )

    @commands.command(name="botinfo", aliases=["bi", "about"])
    async def botinfo(self, context: ElinaContext) -> None:
        guilds = len(self.bot.guilds)
        users = sum(guild.member_count or 0 for guild in self.bot.guilds)
        cpu = round(psutil.cpu_percent())
        memory = round(psutil.Process().memory_info().rss / 1024**2)

        await context.reply(
            view=card(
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
            ),
            mention_author=False,
            allowed_mentions=rum.AllowedMentions.none(),
        )


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Information(bot))

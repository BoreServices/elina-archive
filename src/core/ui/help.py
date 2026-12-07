import rum
from rum import ui
from rum.ext import commands

from src.core.context import ElinaContext
from src.core.ui.embed import ACCENT_COLOUR

TITLE = "bore."
TAGLINE = (
    "> manage your server with ease\n"
    "> join the rest of us @ the [support](https://discord.gg/zqPJhZ3fy)"
)
PLACEHOLDER = "Make a selection"
OVERVIEW = "overview"
MAX_MODULES = 25


def _count(module: commands.Cog) -> str:
    count = len(module.get_commands())
    return f"{count} command" if count == 1 else f"{count} commands"


def _module_options(modules: list[commands.Cog]) -> list[rum.SelectOption]:
    return [
        rum.SelectOption(
            label=module.qualified_name.lower(),
            value=module.qualified_name,
            description=_count(module),
        )
        for module in modules
    ]


def _options(bot: commands.Bot, module: commands.Cog | None) -> list[rum.SelectOption]:
    modules = [cog for cog in bot.cogs.values() if not isinstance(cog, Help)]
    modules.sort(key=lambda cog: cog.qualified_name)
    options = _module_options(modules)

    if module is not None:
        options.insert(
            0,
            rum.SelectOption(
                label=OVERVIEW,
                value=OVERVIEW,
                description="Select a module below to view its commands.",
            ),
        )

    if not options:
        options.append(
            rum.SelectOption(
                label="no modules",
                value=OVERVIEW,
                description="No plugins are loaded yet.",
            )
        )

    return options[:MAX_MODULES]


def _command_names(module: commands.Cog) -> str:
    listed = sorted(module.get_commands(), key=lambda command: command.name)
    return ", ".join(
        f"{command.name}..."
        if isinstance(command, commands.Group)
        else command.name
        for command in listed
    )


def _header(bot: commands.Bot, module: commands.Cog | None) -> list[ui.Item]:
    thumbnail = ui.Thumbnail(bot.user.display_avatar.url)

    if module is None:
        return [
            ui.Section(
                ui.TextDisplay(f"## {TITLE}"),
                ui.TextDisplay(TAGLINE),
                accessory=thumbnail,
            )
        ]

    listed = _command_names(module)
    items: list[ui.Item] = [
        ui.Section(
            ui.TextDisplay(f"## {module.qualified_name.lower()}."),
            ui.TextDisplay(f"the module has {_count(module)}"),
            accessory=thumbnail,
        )
    ]

    if listed:
        items.append(ui.Separator(spacing=rum.SeparatorSpacingSize.small))
        items.append(ui.TextDisplay(listed))

    return items


class HelpView(ui.DesignerView):
    def __init__(self, bot: commands.Bot, module: commands.Cog | None = None) -> None:
        self.bot = bot
        self.module = module
        self.select = ui.StringSelect(
            placeholder=PLACEHOLDER, options=_options(bot, module)
        )
        self.select.callback = self.select_module

        items = _header(bot, module)
        if module is None:
            footer = [
                ui.Separator(),
                ui.TextDisplay(f"-# {bot.command_prefix}help <command> for more info"),
            ]
        else:
            footer = [ui.Separator()]

        super().__init__(
            ui.Container(
                *items,
                *footer,
                ui.ActionRow(self.select),
                colour=ACCENT_COLOUR,
            ),
            timeout=None,
            store=True,
        )

    async def select_module(self, interaction: rum.Interaction) -> None:
        selected = self.select.values[0]
        module = None if selected == OVERVIEW else self.bot.get_cog(selected)
        await interaction.response.edit_message(view=HelpView(self.bot, module))


class Help(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @commands.command(name="help")
    async def help(self, context: ElinaContext) -> None:
        await context.reply(
            view=HelpView(self.bot),
            mention_author=False,
            allowed_mentions=rum.AllowedMentions.none(),
        )

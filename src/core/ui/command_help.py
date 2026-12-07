import math

import rum
from rum import ui
from rum.ext import commands

from src.core.ui.embed import container

SUBCOMMANDS_PER_PAGE = 25


def _name(command: commands.Command) -> str:
    return " ".join(part for part in (command.full_parent_name, command.name) if part)


def _details(prefix: str, command: commands.Command) -> list[str]:
    name = _name(command)
    signature = command.signature
    example = command.usage or signature
    syntax = " ".join(part for part in (f"{prefix}{name}", signature) if part)
    sample = " ".join(part for part in (f"{prefix}{name}", example) if part)

    return [
        f"**Permissions**: {command.extras.get('permissions', 'N/A')}",
        f"**Parameters**: {signature or 'None'}",
        f"**Aliases**: {', '.join(command.aliases) or 'None'}",
        f"```\nSyntax: {syntax}\nExample: {sample}\n```",
    ]


def command_help_text(prefix: str, command: commands.Command) -> str:
    module = command.cog_name or "Global"
    quote = [f"> {command.short_doc}"] if command.short_doc else []

    return "\n".join(
        [
            f"## Command: {command.name}",
            *quote,
            "{separator.small}",
            *_details(prefix, command),
            "{separator.small}",
            f"-# module: {module}",
        ]
    )


def group_help_text(prefix: str, group: commands.Group, page: int, pages: int) -> str:
    module = group.cog_name or "Global"
    quote = [f"> {group.short_doc}"] if group.short_doc else []

    return "\n".join(
        [
            f"## Group: {group.name}",
            *quote,
            "{separator.small}",
            *_details(prefix, group),
            "{separator.small}",
            f"-# page {page + 1}/{pages} module: {module}",
        ]
    )


def _subcommand_page(group: commands.Group, page: int) -> list[commands.Command]:
    subcommands = list(group.commands)
    return subcommands[page * SUBCOMMANDS_PER_PAGE : (page + 1) * SUBCOMMANDS_PER_PAGE]


def _pages(group: commands.Group) -> int:
    return max(1, math.ceil(len(group.commands) / SUBCOMMANDS_PER_PAGE))


class SubcommandHelpView(ui.DesignerView):
    def __init__(
        self, prefix: str, command: commands.Command, group: commands.Group
    ) -> None:
        self.prefix = prefix
        self.group = group

        back = ui.Button(label="Back")
        back.callback = self.go_back

        block = container(command_help_text(prefix, command))
        block.add_row(back)

        super().__init__(block, timeout=None, store=True)

    async def go_back(self, interaction: rum.Interaction) -> None:
        await interaction.response.edit_message(
            view=GroupHelpView(self.prefix, self.group)
        )


class GroupHelpView(ui.DesignerView):
    def __init__(
        self, prefix: str, group: commands.Group, page: int = 0
    ) -> None:
        self.prefix = prefix
        self.group = group
        self.page = page
        pages = _pages(group)

        self.select = ui.StringSelect(
            placeholder="Select a subcommand",
            options=[
                rum.SelectOption(
                    label=subcommand.name,
                    value=subcommand.name,
                    description=(subcommand.short_doc or "")[:100] or None,
                )
                for subcommand in _subcommand_page(group, page)
            ],
        )
        self.select.callback = self.select_subcommand

        block = container(group_help_text(prefix, group, page, pages))
        block.add_row(self.select)

        if pages > 1:
            self.previous = ui.Button(label="Previous", disabled=page == 0)
            self.previous.callback = self.go_previous
            self.next = ui.Button(label="Next", disabled=page == pages - 1)
            self.next.callback = self.go_next
            block.add_row(self.previous, self.next)

        super().__init__(block, timeout=None, store=True)

    async def select_subcommand(self, interaction: rum.Interaction) -> None:
        subcommand = self.group.get_command(self.select.values[0])
        await interaction.response.edit_message(
            view=SubcommandHelpView(self.prefix, subcommand, self.group)
        )

    async def go_previous(self, interaction: rum.Interaction) -> None:
        await interaction.response.edit_message(
            view=GroupHelpView(self.prefix, self.group, self.page - 1)
        )

    async def go_next(self, interaction: rum.Interaction) -> None:
        await interaction.response.edit_message(
            view=GroupHelpView(self.prefix, self.group, self.page + 1)
        )

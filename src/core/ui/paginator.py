from collections.abc import Sequence

import rum
from rum import ui

from src.core.ui.embed import container

PREVIOUS_EMOJI = "<:left:1560530823848132630>"
SKIP_EMOJI = "<:skipto:1560530830613291128>"
NEXT_EMOJI = "<:right:1560530827643854879>"
CANCEL_EMOJI = "<:cancel:1560530812779237477>"


class Paginator(ui.DesignerView):
    def __init__(self, pages: Sequence[str], author_id: int, page: int = 0) -> None:
        self.pages = list(pages)
        self.author_id = author_id
        self.page = page

        last = page >= len(self.pages) - 1

        self.previous_button = ui.Button(emoji=PREVIOUS_EMOJI, disabled=page == 0)
        self.skip_button = ui.Button(emoji=SKIP_EMOJI, disabled=last)
        self.next_button = ui.Button(emoji=NEXT_EMOJI, disabled=last)
        self.cancel_button = ui.Button(
            emoji=CANCEL_EMOJI, style=rum.ButtonStyle.danger
        )

        self.previous_button.callback = self.previous
        self.skip_button.callback = self.skip
        self.next_button.callback = self.next
        self.cancel_button.callback = self.cancel

        block = container(self.pages[page])
        block.add_row(
            self.previous_button,
            self.skip_button,
            self.next_button,
            self.cancel_button,
        )

        super().__init__(block, timeout=None, store=True)

    async def previous(self, interaction: rum.Interaction) -> None:
        await self.show(interaction, self.page - 1)

    async def skip(self, interaction: rum.Interaction) -> None:
        await self.show(interaction, len(self.pages) - 1)

    async def next(self, interaction: rum.Interaction) -> None:
        await self.show(interaction, self.page + 1)

    async def cancel(self, interaction: rum.Interaction) -> None:
        if interaction.user.id != self.author_id:
            return

        await interaction.message.delete()

    async def show(self, interaction: rum.Interaction, page: int) -> None:
        if interaction.user.id != self.author_id:
            return

        await interaction.response.edit_message(
            view=Paginator(self.pages, self.author_id, page)
        )

from __future__ import annotations

import rum
from rum import ui

from src.core.ui.embed import container


class ConfirmView(ui.DesignerView):
    """A yes/no prompt that only the requesting author can answer."""

    def __init__(self, author_id: int, prompt: str, timeout: float = 60) -> None:
        self.author_id = author_id
        self.value: bool | None = None

        self.confirm_button = ui.Button(
            label="Confirm", style=rum.ButtonStyle.success
        )
        self.cancel_button = ui.Button(label="Cancel", style=rum.ButtonStyle.danger)
        self.confirm_button.callback = self.confirm
        self.cancel_button.callback = self.cancel

        block = container(prompt)
        block.add_row(self.confirm_button, self.cancel_button)

        super().__init__(block, timeout=timeout, store=False)

    async def interaction_check(self, interaction: rum.Interaction) -> bool:
        return interaction.user.id == self.author_id

    async def confirm(self, interaction: rum.Interaction) -> None:
        self.value = True
        await interaction.response.defer()
        self.stop()

    async def cancel(self, interaction: rum.Interaction) -> None:
        self.value = False
        await interaction.response.defer()
        self.stop()

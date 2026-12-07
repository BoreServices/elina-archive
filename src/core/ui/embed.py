import re
from collections.abc import Iterator

from rum import SeparatorSpacingSize, ui

ACCENT_COLOUR = 0x7CCDFD

_SEPARATOR_TOKEN = re.compile(r"\{separator\.(small|large)\}")


def _items(text: str) -> Iterator[ui.Item]:
    parts = _SEPARATOR_TOKEN.split(text)

    for position, part in enumerate(parts):
        if position % 2:
            spacing = (
                SeparatorSpacingSize.large
                if part == "large"
                else SeparatorSpacingSize.small
            )
            yield ui.Separator(spacing=spacing)
        elif stripped := part.strip():
            yield ui.TextDisplay(content=stripped)


def card(text: str) -> ui.DesignerView:
    return ui.DesignerView(
        ui.Container(*_items(text), colour=ACCENT_COLOUR),
        timeout=None,
        store=False,
    )

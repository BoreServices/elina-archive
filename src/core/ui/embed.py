import re
from collections.abc import Iterator

from rum import MediaGalleryItem, SeparatorSpacingSize, ui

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


def container(text: str) -> ui.Container:
    return ui.Container(*_items(text), colour=ACCENT_COLOUR)


def card(text: str) -> ui.DesignerView:
    return ui.DesignerView(container(text), timeout=None, store=False)


def media_card(title: str, url: str) -> ui.DesignerView:
    block = ui.Container(
        ui.TextDisplay(f"## {title}"),
        ui.MediaGallery(MediaGalleryItem(url)),
        colour=ACCENT_COLOUR,
    )
    return ui.DesignerView(block, timeout=None, store=False)

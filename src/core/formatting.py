from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import timedelta


def human_join(
    sequence: Sequence[str], *, delimiter: str = ", ", final: str = "or"
) -> str:
    if not sequence:
        return ""
    if len(sequence) == 1:
        return sequence[0]
    if len(sequence) == 2:
        return f"{sequence[0]} {final} {sequence[1]}"
    return f"{delimiter.join(sequence[:-1])}{delimiter}{final} {sequence[-1]}"


def plural(
    value: int | Iterable[object], word: str = "", *, markdown: str = ""
) -> str:
    count = value if isinstance(value, int) else len(list(value))
    label = word if count == 1 or not word else f"{word}s"
    return f"{markdown}{count}{markdown}{f' {label}' if label else ''}"


def codeblock(text: str, language: str = "") -> str:
    return f"```{language}\n{text}\n```"


def format_timespan(delta: timedelta) -> str:
    """Render a timedelta as ``1 day, 2 hours and 3 minutes``."""
    total = int(delta.total_seconds())
    if total <= 0:
        return "0 seconds"

    units = (
        ("day", 86400),
        ("hour", 3600),
        ("minute", 60),
        ("second", 1),
    )
    parts: list[str] = []
    for name, seconds in units:
        amount, total = divmod(total, seconds)
        if amount:
            parts.append(f"{amount} {name}{'s' if amount != 1 else ''}")

    return human_join(parts[:3], final="and")


def chunk(entries: Sequence[str], size: int) -> list[list[str]]:
    return [list(entries[index : index + size]) for index in range(0, len(entries), size)]

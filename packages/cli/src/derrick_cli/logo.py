"""Derrick's logo, drawn with colored blocks."""

from importlib.resources import files

from rich.console import Console
from rich.style import Style
from rich.text import Text

# Room needed for the welcome text beside the logo, and for the prompt below it.
_TEXT_WIDTH = 64
_PROMPT_HEIGHT = 6


def logo(console: Console) -> Text | None:
    """The logo, as large as fits, or None if the terminal can't show it."""
    if console.color_system not in ("truecolor", "256") or console.width < 80:
        return None
    file = files(__package__).joinpath("logo.txt")
    if not file.is_file():  # it isn't in the repository
        return None
    # The file has the logo in several sizes, largest first.
    sizes = [
        [line.split() for line in picture.splitlines()]
        for picture in file.read_text(encoding="utf-8").strip().split("\n\n")
    ]
    for rows in sizes:
        if (
            len(rows[0]) + _TEXT_WIDTH <= console.width
            and len(rows) + _PROMPT_HEIGHT <= console.height
        ):
            return _draw(rows)
    return _draw(sizes[-1])


def _draw(rows: list[list[str]]) -> Text:
    text = Text(no_wrap=True)
    for row in rows:
        for cell in row:
            if cell == ".":  # transparent
                text.append(" ")
                continue
            block, color, background = cell.split(",")
            text.append(
                block,
                Style(color=f"#{color}", bgcolor=None if background == "-" else f"#{background}"),
            )
        text.append("\n")
    text.right_crop(1)
    return text

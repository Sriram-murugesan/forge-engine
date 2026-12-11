"""Derrick's logo, drawn with colored blocks."""

from importlib.resources import files

from rich.console import Console
from rich.style import Style
from rich.text import Text

WIDTH = 32


def logo(console: Console) -> Text | None:
    """The logo, or None if the terminal can't show it."""
    if console.color_system not in ("truecolor", "256") or console.width < 80:
        return None
    file = files(__package__).joinpath("logo.txt")
    if not file.is_file():  # it isn't in the repository
        return None
    rows = [
        [None if pixel.startswith(".") else f"#{pixel}" for pixel in line.split()]
        for line in file.read_text().splitlines()
    ]
    text = Text(no_wrap=True)
    # Each character is two pixels, one above the other.
    for upper, lower in zip(rows[::2], rows[1::2], strict=True):
        for top, bottom in zip(upper, lower, strict=True):
            if top:
                text.append("▀", Style(color=top, bgcolor=bottom))
            elif bottom:
                text.append("▄", Style(color=bottom))
            else:
                text.append(" ")
        text.append("\n")
    text.right_crop(1)
    return text

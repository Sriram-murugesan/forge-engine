"""Making text safe to show."""

from typing import TYPE_CHECKING
from unicodedata import category

from derrick_engine.sandbox import remove_secrets

if TYPE_CHECKING:
    from derrick_cli.terminal import Terminal

# Joins emoji together.
_ZERO_WIDTH_JOINER = "\N{ZERO WIDTH JOINER}"


def clean(text: str) -> str:
    """Make text safe to show.

    Text from a model or file could otherwise contain codes that control the terminal, or
    invisible characters that disguise what it says.
    """
    return "".join(
        c
        if c.isprintable() or c in "\n\t" or c == _ZERO_WIDTH_JOINER or category(c) == "Zs"
        else f"\\u{ord(c):04x}"
        for c in text.replace("\r\n", "\n")
    )


def warn_if_secret(terminal: "Terminal", text: str) -> None:
    """Derrick removes secrets from what the user says. This tells them."""
    if remove_secrets(text) != text:
        terminal.say(
            "What looked like a secret was removed from your message, so it isn't saved or sent.",
            "yellow",
        )

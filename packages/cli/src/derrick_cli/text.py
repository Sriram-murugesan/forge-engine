"""Making text safe to show."""

from unicodedata import category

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

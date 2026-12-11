"""Showing a model's answer while it arrives."""

from rich.console import Console, ConsoleOptions, RenderResult
from rich.markdown import Markdown
from rich.segment import Segment

from derrick_cli.text import clean


class MarkdownStream:
    """Splits an answer into blocks, such as paragraphs, as each is finished.

    A finished block can be shown for good. Until then, later text could change how it looks.
    """

    def __init__(self) -> None:
        self.partial = ""
        """The start of the next block."""

    def add(self, text: str) -> list[str]:
        """Add some text, returning any blocks that it finishes."""
        self.partial += text
        finished: list[str] = []
        while (end := _end_of_block(self.partial)) is not None:
            finished.append(self.partial[:end])
            self.partial = self.partial[end:]
        return finished

    def finish(self) -> str:
        """Return what's left."""
        rest, self.partial = self.partial, ""
        return rest


def _end_of_block(text: str) -> int | None:
    fence = ""
    started = blank = False
    position = 0
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        # An indented line continues a list, even after a blank one.
        if blank and stripped and not line[0].isspace():
            return position
        mark = stripped[:3]
        if fence:
            fence = "" if mark == fence else fence
        elif mark in ("```", "~~~"):
            fence = mark
        started = started or bool(stripped)
        blank = started and not fence and not stripped and line.endswith("\n")
        position += len(line)
    return None


class SafeMarkdown:
    """Markdown from a model.

    Cleaned after rendering as well, because it can spell out characters as codes such as
    `&#x202e;`. Links show where they lead.
    """

    def __init__(self, text: str) -> None:
        self._markdown = Markdown(clean(text), hyperlinks=False, code_theme="ansi_dark")

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        for segment in console.render(self._markdown, options):
            if not segment.control:
                yield Segment(clean(segment.text), segment.style)

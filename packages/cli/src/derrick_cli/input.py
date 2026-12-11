"""The input box, and menus."""

import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import suppress

from prompt_toolkit.application import Application
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.completion import (
    CompleteEvent,
    Completer,
    Completion,
    WordCompleter,
)
from prompt_toolkit.document import Document
from prompt_toolkit.filters import Condition, has_completions
from prompt_toolkit.formatted_text import StyleAndTextTuples
from prompt_toolkit.history import InMemoryHistory
from prompt_toolkit.input.typeahead import clear_typeahead
from prompt_toolkit.key_binding import KeyBindings, KeyPressEvent
from prompt_toolkit.layout import (
    BufferControl,
    CompletionsMenu,
    ConditionalContainer,
    FormattedTextControl,
    HSplit,
    Layout,
    VSplit,
    Window,
)
from prompt_toolkit.styles import Style

from derrick_cli.terminal import ORANGE
from derrick_cli.text import clean

PROMPT = "❯ "  # noqa: RUF001

# How long Escape waits, in case it starts a longer code.
_ESCAPE_SECONDS = 0.1

_STYLE = Style.from_dict(
    {
        "rule": "#666666",
        "prompt": f"{ORANGE} bold",
        "hint": "#888888",
        "question": "bold",
        "chosen": f"{ORANGE} bold",
        "completion-menu": "bg:default",
        "completion-menu.completion": "bg:default #888888",
        "completion-menu.completion.current": f"bg:default noreverse {ORANGE} bold",
        "completion-menu.meta.completion": "bg:default #888888",
        "completion-menu.meta.completion.current": f"bg:default {ORANGE}",
        "scrollbar.background": "bg:default",
        "scrollbar.button": "bg:default",
    }
)


class _Commands(Completer):
    def __init__(self, commands: Mapping[str, str]) -> None:
        self._commands = commands

    def get_completions(self, document: Document, event: CompleteEvent) -> Iterable[Completion]:
        text = document.text
        if not text.startswith("/"):
            return
        for name, description in self._commands.items():
            if name.startswith(text):
                yield Completion(name, start_position=-len(text), display_meta=description)


class InputBox:
    """Reads the user's prompts."""

    def __init__(self, commands: Mapping[str, str], status: Callable[[], str]) -> None:
        """`commands` are suggested after a slash. `status` is shown under the box."""
        self._commands = _Commands(commands)
        self._status = status
        self._history = InMemoryHistory()

    async def ask(self) -> str:
        """Raises `KeyboardInterrupt` for Ctrl+C and `EOFError` for Ctrl+D."""
        return await _read_text(PROMPT, self._commands, self._status, history=self._history)


async def search(question: str, names: Sequence[str]) -> str:
    """Ask for one of many names, suggesting those that match. Raises as `choose` does."""
    return await _read_text(
        f"{clean(question)} ",
        WordCompleter(list(names), ignore_case=True, match_middle=True, sentence=True),
        lambda: "Type to search · ↑↓ and Enter to choose · Esc to stop",
        must_match=names,
    )


async def _read_text(
    prompt: str,
    completer: Completer,
    status: Callable[[], str],
    *,
    history: InMemoryHistory | None = None,
    must_match: Sequence[str] | None = None,
) -> str:
    """Show an input box. `must_match` are the only answers, so the nearest is used."""
    buffer = Buffer(
        completer=completer, complete_while_typing=True, history=history, multiline=True
    )
    keys = KeyBindings()

    @keys.add("enter")
    def _(event: KeyPressEvent) -> None:
        state = buffer.complete_state
        if state and (state.current_completion or must_match):
            completion = state.current_completion
            if completion is None and buffer.text not in (must_match or ()):
                completion = state.completions[0]
            if completion is not None:
                buffer.apply_completion(completion)
        buffer.append_to_history()
        event.app.exit(result=buffer.text.strip())

    @keys.add("escape", "enter")
    def _(event: KeyPressEvent) -> None:
        buffer.insert_text("\n")

    @keys.add("tab")
    def _(event: KeyPressEvent) -> None:
        if buffer.complete_state:
            buffer.complete_next()
        else:
            buffer.start_completion(select_first=True)

    @keys.add("c-c")
    def _(event: KeyPressEvent) -> None:
        event.app.exit(exception=KeyboardInterrupt())

    @keys.add("c-d", filter=Condition(lambda: not buffer.text))
    def _(event: KeyPressEvent) -> None:
        event.app.exit(exception=EOFError())

    if must_match is not None:

        @keys.add("escape")
        def _(event: KeyPressEvent) -> None:
            event.app.exit(exception=KeyboardInterrupt())

    rule = Window(char="─", height=1, style="class:rule")
    box = HSplit(
        [
            rule,
            VSplit(
                [
                    Window(
                        FormattedTextControl([("class:prompt", prompt)]),
                        width=len(prompt),
                        dont_extend_width=True,
                    ),
                    Window(BufferControl(buffer), wrap_lines=True, dont_extend_height=True),
                ]
            ),
            rule,
            ConditionalContainer(
                Window(
                    FormattedTextControl(lambda: [("class:hint", f"  {clean(status())}")]),
                    height=1,
                ),
                # Stays during a search, to say how.
                filter=Condition(lambda: must_match is not None) | ~has_completions,
            ),
            CompletionsMenu(max_height=10),
            Window(),  # takes the rest of the screen, keeping the box at the top
        ]
    )
    app: Application[str] = Application(
        layout=Layout(box, focused_element=buffer),
        key_bindings=keys,
        style=_STYLE,
        erase_when_done=True,
    )
    app.ttimeoutlen = _ESCAPE_SECONDS

    def start() -> None:
        if must_match is not None:
            buffer.start_completion()

    return await app.run_async(pre_run=start, handle_sigint=False)


async def choose(question: str, options: Sequence[tuple[str, str]]) -> str:
    """Ask a question with a menu of (key, label), returning the key chosen.

    Raises `KeyboardInterrupt` for Ctrl+C or Escape, and `EOFError` for Ctrl+D.

    Nothing is chosen to begin with, and what was typed beforehand doesn't count. Otherwise
    a key pressed before the user had read the question could answer it.
    """
    chosen: int | None = None
    keys = KeyBindings()

    @keys.add("up")
    @keys.add("down")
    def _(event: KeyPressEvent) -> None:
        nonlocal chosen
        down = event.key_sequence[0].key == "down"
        if chosen is None:
            chosen = 0 if down else len(options) - 1
        else:
            chosen = (chosen + (1 if down else -1)) % len(options)

    @keys.add("enter")
    @keys.add("c-j")
    def _(event: KeyPressEvent) -> None:
        if chosen is not None:
            event.app.exit(result=options[chosen][0])

    @keys.add("c-c")
    @keys.add("escape")
    def _(event: KeyPressEvent) -> None:
        event.app.exit(exception=KeyboardInterrupt())

    @keys.add("c-d")
    def _(event: KeyPressEvent) -> None:
        event.app.exit(exception=EOFError())

    for index, (key, _label) in enumerate(options):
        for name in {key, *([str(index + 1)] if index < 9 else [])} - {""}:
            if len(name) == 1:

                @keys.add(name)
                def _(event: KeyPressEvent, key: str = key) -> None:
                    event.app.exit(result=key)

    def render() -> StyleAndTextTuples:
        lines: StyleAndTextTuples = [("class:question", f"{question}\n")]
        for index, (_key, label) in enumerate(options):
            style, mark = ("class:chosen", "→") if index == chosen else ("", " ")
            lines.append((style, f" {mark} {index + 1}. {clean(label)}\n"))
        lines.append(("class:hint", "   ↑↓ and Enter, or a number · Esc to stop"))
        return lines

    app: Application[str] = Application(
        layout=Layout(Window(FormattedTextControl(render), always_hide_cursor=True)),
        key_bindings=keys,
        style=_STYLE,
        erase_when_done=True,
    )
    app.ttimeoutlen = _ESCAPE_SECONDS
    _forget_typing(app)
    return await app.run_async(handle_sigint=False)


def _forget_typing(app: Application[str]) -> None:
    clear_typeahead(app.input)
    with suppress(ImportError):  # on Windows
        import termios

        with suppress(termios.error):
            termios.tcflush(sys.stdin, termios.TCIFLUSH)

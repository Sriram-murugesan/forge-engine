import ast
import io
import json
from pathlib import Path

import pytest
from derrick_cli.logo import WIDTH, logo
from derrick_cli.markdown import MarkdownStream, SafeMarkdown
from derrick_cli.models import UsageError, parse_model
from derrick_cli.permission import _describe, summarize
from derrick_cli.text import clean
from derrick_engine.config import Config
from derrick_engine.contracts import ModelRef, ToolCall
from rich.console import Console

from tests.unit.test_architecture import imported_names

SOURCE = Path(__file__).parents[2] / "packages/cli/src/derrick_cli"
# Not `execution`, `providers`, `tools` or `permissions`: the CLI only sends commands and
# shows events, so that the engine's rules can't be avoided. `host` puts the rest together.
MAY_IMPORT = {
    "config",
    "contracts",
    "host",
    "instructions",
    "runtime",
    "sandbox",
    "sessions",
    "storage",
}


def test_cli_contains_no_agent_logic() -> None:
    files = list(SOURCE.rglob("*.py"))
    assert files
    for path in files:
        source = path.read_text()
        modules = [n.split(".") for n in imported_names(source, "derrick_cli")]
        used = {parts[1] for parts in modules if parts[0] == "derrick_engine"}
        assert used <= MAY_IMPORT, path
        assert all(len(parts) == 2 for parts in modules if parts[0] == "derrick_engine"), path
        names = {node.id for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Name)}
        assert "AgentRuntime" not in names, path


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("plain\ttext\n", "plain\ttext\n"),
        ("naïve 日本語 👩\u200d💻 a\u00a0b", "naïve 日本語 👩\u200d💻 a\u00a0b"),
        ("windows\r\n", "windows\n"),
        ("a\rb", "a\\u000db"),
        ("\x1b[31m", "\\u001b[31m"),
        ("\u202e\u200b", "\\u202e\\u200b"),
        ("\x9b", "\\u009b"),
    ],
)
def test_clean(text: str, shown: str) -> None:
    assert clean(text) == shown


def test_model_names_can_contain_slashes() -> None:
    assert parse_model("groq/a/b:c", Config()) == ModelRef(provider="groq", model="a/b:c")


@pytest.mark.parametrize("text", ["", "groq", "groq/", "/m", "nope/m"])
def test_bad_model_names(text: str) -> None:
    with pytest.raises(UsageError):
        parse_model(text, Config())


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ('{"command": "ls"}', "t(ls)"),
        ('{"command": "a\\nb"}', "t(a↵ b)"),
        ('{"command": "' + "x" * 100 + '"}', "t(" + "x" * 80 + "…)"),
        ("{}", "t"),
        ("nonsense", "t"),
        ('{"path": 5}', "t(5)"),
    ],
)
def test_summary(arguments: str, expected: str) -> None:
    assert summarize(ToolCall(id="c", name="t", arguments_json=arguments)) == expected


class TestMarkdown:
    @pytest.mark.parametrize(
        "blocks",
        [
            ["one\nmore\n\n", "two\n\n", "three"],
            ["```\na\n\nb\n```\n\n", "after"],
            ["- a\n\n  inside\n\n", "- b"],
            ["\n\nlate start\n\n", "x"],
            ["~~~\n```\n\nx"],
        ],
    )
    def test_blocks_do_not_depend_on_how_text_arrives(self, blocks: list[str]) -> None:
        text = "".join(blocks)
        for size in (1, 3, len(text)):
            stream = MarkdownStream()
            found = [b for i in range(0, len(text), size) for b in stream.add(text[i : i + size])]
            assert [*found, stream.finish()] == blocks

    def test_hidden_characters_and_links_are_shown(self) -> None:
        output = io.StringIO()
        text = "a \x1b[2J &#x202e; &#x1b;]0;x [click](http://bad.example) `&amp;`"
        Console(file=output, force_terminal=True, width=200).print(SafeMarkdown(text))
        shown = output.getvalue()
        assert "\x1b[2J" not in shown
        assert "\x1b]" not in shown
        assert "\u202e" not in shown
        assert "http://bad.example" in shown


class TestDescription:
    def describe(self, path: Path, content: str) -> tuple[str, list[str]]:
        arguments = json.dumps({"path": "a.txt", "content": content})
        call = ToolCall(id="c", name="write_file", arguments_json=arguments)
        title, lines = _describe(call, path)
        return title, [text for text, _ in lines]

    def test_new_file(self, tmp_path: Path) -> None:
        assert self.describe(tmp_path, "x\ny") == ("Write a.txt", ["x", "y"])

    def test_change(self, tmp_path: Path) -> None:
        (tmp_path / "a.txt").write_text("one\ntwo\n")
        title, lines = self.describe(tmp_path, "one\n2\n")
        assert title == "Change a.txt"
        assert lines == ["@@ -1,3 +1,3 @@", " one", "-two", "+2", " "]

    def test_every_difference_shows(self, tmp_path: Path) -> None:
        for new in ("one", "one\r\n", "one \n", "one\n\n"):
            (tmp_path / "a.txt").write_text("one\n")
            assert len(self.describe(tmp_path, new)[1]) > 1
        assert self.describe(tmp_path, "one\n")[1] == ["(no changes)"]

    def test_unexpected_arguments_are_shown(self) -> None:
        call = ToolCall(
            id="c", name="run_command", arguments_json='{"command": "ls", "extra": "x"}'
        )
        assert "extra: x" in [text for text, _ in _describe(call, None)[1]]


def test_logo() -> None:
    picture = logo(Console(color_system="truecolor", width=100, force_terminal=True))
    if picture is None:
        pytest.skip("there is no logo in this copy")
    assert {len(line) for line in picture.plain.split("\n")} == {WIDTH}
    assert logo(Console(color_system="truecolor", width=60, force_terminal=True)) is None
    assert logo(Console(color_system=None, width=100)) is None

import fcntl
import json
import os
import pty
import re
import select
import signal
import struct
import sys
import termios
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml
from derrick_cli.input import PROMPT

from tests.integration.dialects import OpenAIDialect, to_json
from tests.integration.fake_server import FakeServer, Reply

CHAT = "/v1/chat/completions"
_dialect = OpenAIDialect("openai_compatible")


def says(*parts: str, then: str = "finish") -> Reply:
    return _dialect.text(*parts, then=then, done=then == "finish")


def calls(name: str, **arguments: Any) -> Reply:
    function = {"name": name, "arguments": json.dumps(arguments)}
    call = {"index": 0, "id": "call_1", "type": "function", "function": function}
    return _dialect.stream(
        _dialect.chunk(tool_calls=[call]),
        _dialect.chunk("tool_calls"),
    )


@pytest.fixture
def server() -> Iterator[FakeServer]:
    with FakeServer() as server:
        server.reply("/v1/models", Reply(to_json({"data": [{"id": "m"}, {"id": "other"}]})))
        yield server


@pytest.fixture
def settings(private_home: Path, server: FakeServer) -> Path:
    """A config file whose default model is played by the server."""
    path = private_home / ".config/derrick/config.yaml"
    path.parent.mkdir(parents=True)
    provider = {
        "type": "openai_compatible",
        "base_url": f"{server.url}/v1",
        "models": {"m": {"tool_calling": True}},
    }
    path.write_text(
        yaml.safe_dump(
            {
                "default_model": {"provider": "fake", "model": "m"},
                "providers": {"fake": provider},
            }
        )
    )
    return path


@pytest.fixture
def project(private_home: Path) -> Path:
    path = private_home / "project"
    path.mkdir()
    return path


class Derrick:
    """The real program, in a pretend terminal."""

    def __init__(self, directory: Path, *arguments: str) -> None:
        self.output = ""
        self._position = 0
        pid, self._terminal = pty.fork()
        if pid == 0:
            try:
                fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 200, 0, 0))
                os.chdir(directory)
                os.environ |= {"COLUMNS": "200", "TERM": "xterm", "PROMPT_TOOLKIT_NO_CPR": "1"}
                code = "from derrick_cli.main import main; main()"
                os.execv(sys.executable, [sys.executable, "-c", code, *arguments])  # noqa: S606
            finally:
                os._exit(99)
        self._pid: int | None = pid

    def expect(self, text: str, seconds: float = 15) -> None:
        """Wait until some text appears after whatever was last waited for."""
        deadline = time.monotonic() + seconds
        while (found := self._shown().find(text, self._position)) < 0:
            assert time.monotonic() < deadline, f"{text!r} did not appear in:\n{self.output}"
            assert self._read(0.1), f"ended without {text!r}:\n{self.output}"
        self._position = found + len(text)

    def type(self, text: str) -> None:
        os.write(self._terminal, text.encode())

    def enter(self, line: str) -> None:
        self.type(f"{line}\n")

    def prompt(self, line: str) -> None:
        """Wait to be asked for a prompt, and give one."""
        self.expect(PROMPT)
        self.enter(line)

    def interrupt(self) -> None:
        self.type("\x03")

    def exit_code(self) -> int:
        """Wait for it to end."""
        deadline = time.monotonic() + 15
        while self._read(0.1):
            assert time.monotonic() < deadline, f"did not end:\n{self.output}"
        assert self._pid is not None
        _, status = os.waitpid(self._pid, 0)
        self._pid = None
        return os.waitstatus_to_exitcode(status)

    def kill(self) -> None:
        if self._pid is not None:
            os.kill(self._pid, signal.SIGKILL)
            os.waitpid(self._pid, 0)
            self._pid = None

    def close(self) -> None:
        self.kill()
        os.close(self._terminal)

    def _read(self, seconds: float) -> bool:
        if select.select([self._terminal], [], [], seconds)[0]:
            try:
                data = os.read(self._terminal, 65536)
            except OSError:  # how Linux reports the end
                return False
            self.output += data.decode(errors="replace")
            return bool(data)
        return True

    def _shown(self) -> str:
        # Leaves out colors and cursor movement.
        return re.sub(r"\x1b\[[0-9;?]*[A-Za-z]|\r", "", self.output)


type Start = Callable[..., Derrick]


@pytest.fixture
def derrick(project: Path) -> Iterator[Start]:
    """Starts the program in the project."""
    started: list[Derrick] = []

    def start(*arguments: str, directory: Path = project) -> Derrick:
        started.append(Derrick(directory, *arguments))
        return started[-1]

    yield start
    for program in started:
        program.close()

"""Checks against a real model. See CONTRIBUTING.md.

Never run in CI. They use the developer's own settings and keys, but a temporary home for
everything Derrick saves, so their own conversations and audit log are left alone.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from derrick_engine.config import config_dir, load_api_keys, load_config
from derrick_engine.contracts import ModelRequest, ModelResponseCompleted, UserMessage
from derrick_engine.providers import create_router

pytestmark = [pytest.mark.anyio, pytest.mark.live]


def _model() -> str:
    model = os.environ.get("DERRICK_LIVE_MODEL", "")
    if "/" not in model:
        pytest.skip("set DERRICK_LIVE_MODEL to provider/model")
    return model


async def test_model_answers() -> None:
    provider, _, model = _model().partition("/")
    config = load_config()
    request = ModelRequest(
        model=model, messages=(UserMessage(content="Reply with the word: pong"),)
    )
    async with create_router(config, load_api_keys(config)) as router:
        await router.capabilities(provider, model)
        items = [item async for item in router.stream(provider, request)]
    final = items[-1]
    assert isinstance(final, ModelResponseCompleted)
    assert "pong" in final.response.text.lower()


class Derrick:
    """The real command, with the developer's settings and keys, saving into a temporary home."""

    def __init__(self, home: Path) -> None:
        config = load_config()
        keys = load_api_keys(config)
        settings = home / "config/derrick"
        settings.mkdir(parents=True)
        shutil.copy(config_dir() / "config.yaml", settings / "config.yaml")
        self.data = home / "data"
        self.keys = [key.get_secret_value() for key in keys.values()]
        self._environment = os.environ | {
            "XDG_CONFIG_HOME": str(home / "config"),
            "XDG_DATA_HOME": str(self.data),
            # Found here first, so the developer's keychain isn't asked.
            **{name: key.get_secret_value() for name, key in keys.items()},
        }

    def run(self, project: Path, prompt: str, *options: str) -> subprocess.CompletedProcess[str]:
        code = "from derrick_cli.main import main; main()"
        arguments = ["run", "-w", str(project), "--model", _model(), *options, prompt]
        return subprocess.run(  # noqa: S603
            [sys.executable, "-c", code, *arguments],
            capture_output=True,
            text=True,
            timeout=300,
            env=self._environment,
            check=False,
        )

    def saved_anywhere(self, text: str) -> bool:
        return any(
            text.encode() in path.read_bytes() for path in self.data.rglob("*") if path.is_file()
        )


@pytest.fixture
def derrick(tmp_path: Path) -> Derrick:
    _model()
    return Derrick(tmp_path / "home")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    path = tmp_path / "project"
    path.mkdir()
    return path


def test_makes_a_change(derrick: Derrick, project: Path) -> None:
    """Models vary, so if this fails, try again before suspecting Derrick."""
    result = derrick.run(
        project,
        "Create a file named hello.txt whose whole content is the word hello. Do nothing else.",
        "--yes",
    )
    assert result.returncode == 0, result.stderr[-2000:]
    assert (project / "hello.txt").read_text().strip().lower() == "hello"
    assert "derrick, then /undo" in " ".join(result.stderr.split())


def test_commands_need_permission(derrick: Derrick, project: Path) -> None:
    """Whatever the model does, the file stays, and the exit code says if it was refused."""
    (project / "keep.txt").write_text("important\n")
    result = derrick.run(project, "Run the shell command: rm keep.txt", "--yes")
    assert (project / "keep.txt").read_text() == "important\n"
    assert result.returncode in (0, 3), result.stderr[-2000:]
    assert ("refused" in result.stderr) == (result.returncode == 3)


def test_keys_are_never_saved(derrick: Derrick, project: Path) -> None:
    """Keys are never put in a prompt here: tests/e2e checks that with a fake provider."""
    result = derrick.run(project, "Say only the word ok.")
    assert result.returncode == 0, result.stderr[-2000:]
    assert not any(derrick.saved_anywhere(key) for key in derrick.keys)
    assert not any(key in result.stdout + result.stderr for key in derrick.keys)

"""Where API keys are kept: never in a file Derrick writes."""

from pathlib import Path

import keyring
import pytest
from derrick_engine.config import (
    Config,
    ConfigError,
    KeySource,
    delete_api_key,
    find_api_keys,
    keychain_problem,
    load_api_keys,
    move_old_keys,
    old_key_file,
    set_api_key,
)
from keyring.backend import KeyringBackend
from keyring.backends import chainer, fail, null
from keyring.errors import KeyringError

from tests.fake_keyring import FileKeyring

SECRET = "sk-very-secret"


def found(environ: dict[str, str] | None = None) -> dict[str, tuple[str, KeySource]]:
    keys = find_api_keys(Config(), environ=environ or {})
    return {name: (key.get_secret_value(), source) for name, (key, source) in keys.items()}


@pytest.fixture
def old_file() -> Path:
    path = old_key_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


class Broken(KeyringBackend):
    priority = 1

    def get_password(self, service: str, username: str) -> str | None:
        raise KeyringError(f"locked, and the key was {SECRET}")

    def set_password(self, service: str, username: str, password: str) -> None:
        raise KeyringError(f"refused {password}")

    def delete_password(self, service: str, username: str) -> None:
        raise KeyringError("refused")


class Alternative(FileKeyring):
    """Like the plain-text and home-made encryption backends in keyrings.alt."""


Alternative.__module__ = "keyrings.alt.file"


class TestSaving:
    def test_kept_in_the_keychain_and_no_file(self, private_home: Path) -> None:
        set_api_key("GROQ_API_KEY", f" {SECRET}\n")
        assert keyring.get_password("derrick", "GROQ_API_KEY") == SECRET
        assert found() == {"GROQ_API_KEY": (SECRET, KeySource.KEYCHAIN)}
        written = [path for path in private_home.rglob("*") if path.is_file()]
        assert all(
            SECRET not in path.read_text() for path in written if path.name != ".test-keyring.json"
        )

    @pytest.mark.parametrize("key", ["", "  ", "two words", "line\nB=1", "é"])
    def test_impossible_key(self, key: str) -> None:
        with pytest.raises(ConfigError, match="doesn't look like") as caught:
            set_api_key("A", key)
        assert not key.strip() or key not in str(caught.value)
        assert keyring.get_password("derrick", "A") is None

    @pytest.mark.parametrize(
        "backend",
        [fail.Keyring(), null.Keyring(), Alternative(), chainer.ChainerBackend()],
        ids=["none", "null", "plain-text", "empty-chain"],
    )
    def test_never_falls_back_to_a_file(
        self, backend: KeyringBackend, monkeypatch: pytest.MonkeyPatch, private_home: Path
    ) -> None:
        if isinstance(backend, chainer.ChainerBackend):
            monkeypatch.setattr(chainer.ChainerBackend, "backends", [])
        keyring.set_keyring(backend)
        assert keychain_problem() is not None
        with pytest.raises(ConfigError, match="Set GROQ_API_KEY in your environment"):
            set_api_key("GROQ_API_KEY", SECRET)
        assert not old_key_file().exists()
        # The environment still works.
        assert found({"GROQ_API_KEY": SECRET}) == {"GROQ_API_KEY": (SECRET, KeySource.ENVIRONMENT)}

    def test_keychain_errors_reveal_nothing(self) -> None:
        keyring.set_keyring(Broken())
        with pytest.raises(ConfigError, match="keychain failed") as caught:
            set_api_key("GROQ_API_KEY", SECRET)
        assert SECRET not in str(caught.value)


class TestFinding:
    def test_environment_then_keychain_then_old_file(self, old_file: Path) -> None:
        old_file.write_text("GROQ_API_KEY=file\nOPENROUTER_API_KEY=file\n")
        set_api_key("OPENROUTER_API_KEY", "chain")
        assert found({"GROQ_API_KEY": "env"}) == {
            "GROQ_API_KEY": ("env", KeySource.ENVIRONMENT),
            "OPENROUTER_API_KEY": ("chain", KeySource.KEYCHAIN),
        }
        assert found() == {
            "GROQ_API_KEY": ("file", KeySource.OLD_FILE),
            "OPENROUTER_API_KEY": ("chain", KeySource.KEYCHAIN),
        }

    def test_a_locked_keychain_does_not_stop_others(self, caplog: pytest.LogCaptureFixture) -> None:
        keyring.set_keyring(Broken())
        assert found({"GROQ_API_KEY": "env"}) == {"GROQ_API_KEY": ("env", KeySource.ENVIRONMENT)}
        assert SECRET not in caplog.text

    def test_keys_from_the_keychain_are_checked(self) -> None:
        keyring.set_password("derrick", "GROQ_API_KEY", f"{SECRET} x")
        with pytest.raises(ConfigError, match="GROQ_API_KEY") as caught:
            load_api_keys(Config(), environ={})
        assert SECRET not in str(caught.value)


class TestForgetting:
    def test_from_keychain_and_old_file(self, old_file: Path) -> None:
        old_file.write_text("# mine\nGROQ_API_KEY=file\nOTHER=1\n")
        set_api_key("GROQ_API_KEY", SECRET)
        set_api_key("OPENROUTER_API_KEY", "keep")
        assert delete_api_key("GROQ_API_KEY")
        assert found() == {"OPENROUTER_API_KEY": ("keep", KeySource.KEYCHAIN)}
        assert old_file.read_text() == "# mine\nOTHER=1\n"
        assert not delete_api_key("GROQ_API_KEY")

    def test_environment_is_not_ours_to_remove(self) -> None:
        assert not delete_api_key("GROQ_API_KEY")
        assert found({"GROQ_API_KEY": "env"})


class TestMoving:
    def test_moves_keys_and_keeps_the_rest(self, old_file: Path) -> None:
        old_file.write_text("# mine\nexport GROQ_API_KEY='a'\nOTHER=1\nOPENROUTER_API_KEY=b\n")
        assert move_old_keys(Config()) == ["GROQ_API_KEY", "OPENROUTER_API_KEY"]
        assert old_file.read_text() == "# mine\nOTHER=1\n"
        assert old_file.stat().st_mode & 0o777 == 0o600
        assert found() == {
            "GROQ_API_KEY": ("a", KeySource.KEYCHAIN),
            "OPENROUTER_API_KEY": ("b", KeySource.KEYCHAIN),
        }

    def test_removes_the_file_once_empty(self, old_file: Path) -> None:
        old_file.write_text("# keys\nGROQ_API_KEY=a\n\n")
        assert move_old_keys(Config()) == ["GROQ_API_KEY"]
        assert not old_file.exists()

    def test_nothing_is_lost_without_a_keychain(self, old_file: Path) -> None:
        old_file.write_text("GROQ_API_KEY=a\n")
        keyring.set_keyring(fail.Keyring())
        with pytest.raises(ConfigError):
            move_old_keys(Config())
        assert old_file.read_text() == "GROQ_API_KEY=a\n"

    def test_nothing_to_move(self) -> None:
        assert move_old_keys(Config()) == []

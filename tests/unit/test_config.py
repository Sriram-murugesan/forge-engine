from pathlib import Path
from typing import Any

import pytest
from derrick_engine.config import (
    Config,
    ConfigError,
    OllamaSettings,
    OpenAICompatibleSettings,
    config_dir,
    load_api_keys,
    load_config,
)
from pydantic import ValidationError

ROOT = Path(__file__).parents[2]
SECRET = "sk-very-secret"


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    directory = tmp_path / "derrick"
    directory.mkdir()
    return directory


class TestLoadConfig:
    def test_defaults_without_a_file(self) -> None:
        assert set(load_config().providers) == {"ollama", "openrouter", "groq"}

    def test_empty_file_gives_defaults(self, home: Path) -> None:
        (home / "config.yaml").write_text("# nothing\n")
        assert load_config() == Config()

    def test_providers_add_to_the_built_in_ones(self, home: Path) -> None:
        (home / "config.yaml").write_text(
            "providers: {ollama: {type: ollama, context_window: 99},"
            " x: {type: openai_compatible, base_url: 'http://localhost:1/v1/'}}"
        )
        providers = load_config().providers
        assert set(providers) == {"ollama", "openrouter", "groq", "x"}
        assert isinstance(providers["ollama"], OllamaSettings)
        assert providers["ollama"].context_window == 99
        assert providers["x"].base_url == "http://localhost:1/v1"

    def test_example_file_is_valid(self) -> None:
        assert load_config(ROOT / "config.example.yaml").default_model is not None

    def test_named_file_must_exist(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigError, match="cannot read"):
            load_config(tmp_path / "missing.yaml")

    @pytest.mark.parametrize(
        "text",
        [
            f"providers: {{groq: {{type: groq, api_key: {SECRET}}}}}",
            f"providers: {{groq: {{type: groq, api_key_env: {SECRET}}}}}",
            f"key: {SECRET}\n  bad: [",
            SECRET,
        ],
        ids=["wrong-field", "wrong-value", "bad-yaml", "not-a-mapping"],
    )
    def test_errors_do_not_reveal_misplaced_keys(self, home: Path, text: str) -> None:
        (home / "config.yaml").write_text(text)
        with pytest.raises(ConfigError) as caught:
            load_config()
        assert SECRET not in str(caught.value)
        assert caught.value.__suppress_context__

    def test_config_in_current_directory_is_ignored(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmp_path / "config.yaml").write_text("retry: {max_attempts: 9}")
        (tmp_path / ".env").write_text("GROQ_API_KEY=planted")
        monkeypatch.chdir(tmp_path)
        assert load_config() == Config()
        assert load_api_keys(Config()) == {}

    def test_relative_config_home_is_ignored(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("XDG_CONFIG_HOME", "here")
        assert config_dir() == Path.home() / ".config/derrick"


class TestSettings:
    @pytest.mark.parametrize(
        "url",
        [
            "localhost:1234",
            "ftp://example.com",
            "file:///etc/passwd",
            "https://user:pass@example.com",
            "https://example.com/?key=x",
            "https://",
        ],
    )
    def test_bad_urls_are_rejected(self, url: str) -> None:
        with pytest.raises(ValidationError):
            OpenAICompatibleSettings(base_url=url)

    @pytest.mark.parametrize(
        ("url", "allowed"),
        [
            ("https://example.com", True),
            ("http://localhost:1", True),
            ("http://127.0.0.1:1", True),
            ("http://[::1]:1", True),
            ("http://example.com", False),
            ("HTTP://example.com", False),
            ("http://localhost.example.com", False),
            ("http://192.168.1.5", False),
        ],
    )
    def test_keys_are_only_sent_encrypted_or_locally(self, url: str, allowed: bool) -> None:
        fields: dict[str, Any] = {"base_url": url, "api_key_env": "KEY"}
        if allowed:
            OpenAICompatibleSettings(**fields)
        else:
            with pytest.raises(ValidationError, match="https"):
                OpenAICompatibleSettings(**fields)

    def test_default_model_needs_a_known_provider(self) -> None:
        with pytest.raises(ValidationError, match="not configured"):
            Config.model_validate({"default_model": {"provider": "nope", "model": "m"}})


class TestApiKeys:
    def test_environment_wins_over_file(self, home: Path) -> None:
        (home / ".env").write_text("GROQ_API_KEY=file\nOPENROUTER_API_KEY=file\nOTHER=x\n")
        keys = load_api_keys(Config(), environ={"GROQ_API_KEY": "env"})
        assert {name: key.get_secret_value() for name, key in keys.items()} == {
            "GROQ_API_KEY": "env",
            "OPENROUTER_API_KEY": "file",
        }

    def test_blank_keys_count_as_missing(self) -> None:
        assert load_api_keys(Config(), environ={"GROQ_API_KEY": "  "}) == {}

    def test_whitespace_is_trimmed(self) -> None:
        keys = load_api_keys(Config(), environ={"GROQ_API_KEY": f" {SECRET}\n"})
        assert keys["GROQ_API_KEY"].get_secret_value() == SECRET

    @pytest.mark.parametrize("bad", [f"{SECRET}\nx", f"{SECRET} x", f"{SECRET}é"])
    def test_impossible_keys_are_rejected_without_revealing_them(self, bad: str) -> None:
        with pytest.raises(ConfigError, match="GROQ_API_KEY") as caught:
            load_api_keys(Config(), environ={"GROQ_API_KEY": bad})
        assert SECRET not in str(caught.value)

    def test_keys_are_hidden_when_printed(self) -> None:
        assert SECRET not in repr(load_api_keys(Config(), environ={"GROQ_API_KEY": SECRET}))

from pathlib import Path

import pytest
import yaml
from derrick_engine.config import ConfigError, load_config, set_api_key, set_default_model
from derrick_engine.contracts import ModelRef

MODEL = ModelRef(provider="groq", model="vendor/model:8b")


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "config/config.yaml"


def change(path: Path, text: str) -> str:
    path.parent.mkdir(exist_ok=True)
    path.write_text(text)
    set_default_model(MODEL, path)
    assert load_config(path).default_model == MODEL
    return path.read_text()


class TestDefaultModel:
    def test_new_file(self, path: Path) -> None:
        set_default_model(MODEL, path)
        assert load_config(path).default_model == MODEL
        assert path.stat().st_mode & 0o777 == 0o600

    @pytest.mark.parametrize(
        "old",
        [
            "default_model:\n  provider: ollama\n  model: a\n",
            "default_model:\n  model: a\n  provider: ollama\n",
            "default_model: {provider: ollama, model: a}\n",
            "default_model: null\n",
            "default_model:\n",
            "",
        ],
    )
    def test_everything_else_is_kept(self, path: Path, old: str) -> None:
        before = "# at the top\nretry:\n  max_attempts: 2 # why\n"
        after = "\n# about permissions\npermissions:\n  filesystem.write: deny\n"
        new = change(path, before + old + after)
        assert before in new
        assert after.strip() in new
        assert yaml.safe_load(new)["retry"] == {"max_attempts": 2}

    @pytest.mark.parametrize("text", ["", "# only a comment\n", "{}\n"])
    def test_nearly_empty_file(self, path: Path, text: str) -> None:
        if text == "{}\n":
            with pytest.raises(ConfigError, match="by hand"):
                change(path, text)
        else:
            assert text.strip() in change(path, text)

    @pytest.mark.parametrize(
        "text",
        [
            "%YAML 1.1\n---\nretry: {}\n",
            "{retry: {}}\n",
            "? default_model\n: {provider: ollama, model: a}\n",
        ],
    )
    def test_unusual_file_is_changed_correctly_or_not_at_all(self, path: Path, text: str) -> None:
        try:
            change(path, text)
        except ConfigError:
            assert path.read_text() == text

    def test_unknown_provider(self, path: Path) -> None:
        change(path, "")
        before = path.read_text()
        with pytest.raises(ConfigError, match="nope"):
            set_default_model(ModelRef(provider="nope", model="m"), path)
        assert path.read_text() == before

    def test_invalid_file_is_left_alone(self, path: Path) -> None:
        with pytest.raises(ConfigError):
            change(path, "nonsense: 1\n")
        assert path.read_text() == "nonsense: 1\n"

    def test_link_is_kept(self, path: Path, tmp_path: Path) -> None:
        real = tmp_path / "dotfiles.yaml"
        real.write_text("retry: {}\n")
        path.parent.mkdir()
        path.symlink_to(real)
        set_default_model(MODEL, path)
        assert path.is_symlink()
        assert load_config(real).default_model == MODEL

    def test_strange_model_name(self, path: Path) -> None:
        model = ModelRef(provider="groq", model='a: "b" # c')
        set_default_model(model, path)
        assert load_config(path).default_model == model


class TestApiKey:
    @pytest.mark.parametrize(
        ("old", "new"),
        [
            ("", "A=new\n"),
            ("B=1", "B=1\nA=new\n"),
            ("# c\nA=old\nB=1\n", "# c\nA=new\nB=1\n"),
            ("export A='old'\n", "A=new\n"),
            ("AA=1\nBA=2\n", "AA=1\nBA=2\nA=new\n"),
        ],
    )
    def test_saving(self, tmp_path: Path, old: str, new: str) -> None:
        path = tmp_path / ".env"
        path.write_text(old)
        path.chmod(0o644)
        set_api_key("A", "new", path)
        assert path.read_text() == new
        assert path.stat().st_mode & 0o777 == 0o600

    @pytest.mark.parametrize("key", ["", "two words", "line\nB=1", "a#b", "a'b", "é"])
    def test_impossible_key(self, tmp_path: Path, key: str) -> None:
        with pytest.raises(ConfigError) as caught:
            set_api_key("A", key, tmp_path / ".env")
        assert not (tmp_path / ".env").exists()
        assert not key or key not in str(caught.value)

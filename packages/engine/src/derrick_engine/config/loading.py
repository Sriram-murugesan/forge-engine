"""Reads settings and API keys from disk and the environment.

Nothing is read from the current directory. If it were, a downloaded repository could
redirect a provider's URL and collect the user's API keys.

Errors never quote file contents, in case someone puts a key in the wrong place.
"""

import os
from collections.abc import Mapping
from pathlib import Path

import yaml
from dotenv import dotenv_values
from pydantic import SecretStr, ValidationError

from derrick_engine.config.settings import Config, OllamaSettings


class ConfigError(Exception):
    """The user's configuration is wrong. The message is safe to show and log."""


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME", "")
    # The XDG specification says to ignore relative paths.
    root = Path(base) if Path(base).is_absolute() else Path.home() / ".config"
    return root / "derrick"


def load_config(path: Path | None = None) -> Config:
    """Read a config file.

    Without a path, reads `config.yaml` from the config directory, or returns the
    defaults if there isn't one.
    """
    if path is None:
        path = config_dir() / "config.yaml"
        if not path.exists():
            return Config()
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"cannot read {path}: {type(exc).__name__}") from None
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" at line {mark.line + 1}" if mark else ""
        raise ConfigError(f"{path} is not valid YAML{where}") from None
    try:
        return Config.model_validate({} if data is None else data)
    except ValidationError as exc:
        # str(exc) would include the offending values.
        problems = "; ".join(
            f"{'.'.join(map(str, error['loc'])) or 'file'}: {error['msg']}"
            for error in exc.errors(include_url=False, include_input=False)
        )
        raise ConfigError(f"{path} is invalid: {problems}") from None


def load_api_keys(
    config: Config,
    *,
    env_file: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> dict[str, SecretStr]:
    """Find the API keys the config refers to, keyed by environment variable name.

    The environment wins over `env_file`, which defaults to `.env` in the config
    directory. Missing keys are left out. Keys are not added to the environment, where
    programs run by tools could inherit them.
    """
    environ = os.environ if environ is None else environ
    env_file = env_file or config_dir() / ".env"
    try:
        from_file = dotenv_values(env_file, interpolate=False)
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"cannot read {env_file}: {type(exc).__name__}") from None

    keys: dict[str, SecretStr] = {}
    for settings in config.providers.values():
        if isinstance(settings, OllamaSettings) or settings.api_key_env is None:
            continue
        name = settings.api_key_env
        key = (environ.get(name) or from_file.get(name) or "").strip()
        if not key:
            continue
        # HTTP libraries quote invalid header values in their errors, exposing the key.
        if not (key.isascii() and key.isprintable() and " " not in key):
            raise ConfigError(f"{name} contains characters that cannot be in an API key")
        keys[name] = SecretStr(key)
    return keys

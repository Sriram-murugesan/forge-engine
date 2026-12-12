"""Where API keys are kept: the environment, or the system's keychain.

Derrick never writes a key to a file. Before 1.0 it kept them in `.env` in the config
directory, so that file is still read, after the other two, until the user moves its keys.
"""

import logging
import os
import re
from collections.abc import Mapping
from enum import StrEnum
from pathlib import Path

import keyring
from dotenv import dotenv_values
from keyring.backend import KeyringBackend
from keyring.backends import chainer, fail, null
from keyring.errors import KeyringError, PasswordDeleteError
from pydantic import SecretStr

from derrick_engine.config.editing import write_file
from derrick_engine.config.loading import ConfigError, config_dir
from derrick_engine.config.settings import Config, OllamaSettings

SERVICE = "derrick"
"""The name keys are filed under in the keychain."""

_logger = logging.getLogger(__name__)


class KeySource(StrEnum):
    ENVIRONMENT = "environment"
    KEYCHAIN = "keychain"
    OLD_FILE = "old_file"
    """The `.env` file used before 1.0, which keeps keys as plain text."""


def old_key_file() -> Path:
    return config_dir() / ".env"


def keychain_problem() -> str | None:
    """Why keys can't be kept in the keychain, or None if they can."""
    try:
        backend = keyring.get_keyring()
    except (KeyringError, RuntimeError) as exc:
        return f"the keychain failed: {type(exc).__name__}"
    if not _secure(backend):
        return "this computer has no keychain that Derrick can use"
    return None


def _secure(backend: KeyringBackend) -> bool:
    """Leaves out backends that keep keys in files of their own, or nowhere."""
    if isinstance(backend, chainer.ChainerBackend):
        return bool(backend.backends) and all(_secure(each) for each in backend.backends)
    if isinstance(backend, fail.Keyring | null.Keyring):
        return False
    return not type(backend).__module__.startswith("keyrings.alt")


def key_names(config: Config) -> dict[str, str]:
    """Each provider that needs a key, and the name of its environment variable."""
    return {
        name: settings.api_key_env
        for name, settings in config.providers.items()
        if not isinstance(settings, OllamaSettings) and settings.api_key_env
    }


def find_api_keys(
    config: Config,
    *,
    environ: Mapping[str, str] | None = None,
    env_file: Path | None = None,
) -> dict[str, tuple[SecretStr, KeySource]]:
    """The keys the config refers to, keyed by environment variable name, and where each is.

    The environment comes first, then the keychain, then the old file. Missing keys are left
    out. Keys are not added to the environment, where programs run by tools could inherit
    them.
    """
    environ = os.environ if environ is None else environ
    old = _read_old_file(env_file or old_key_file())
    use_keychain = keychain_problem() is None
    found: dict[str, tuple[SecretStr, KeySource]] = {}
    for name in sorted(set(key_names(config).values())):
        if key := environ.get(name, "").strip():
            source = KeySource.ENVIRONMENT
        elif use_keychain and (key := _from_keychain(name)):
            source = KeySource.KEYCHAIN
        elif key := (old.get(name) or "").strip():
            source = KeySource.OLD_FILE
        else:
            continue
        found[name] = (SecretStr(_checked(name, key)), source)
    return found


def load_api_keys(
    config: Config,
    *,
    environ: Mapping[str, str] | None = None,
    env_file: Path | None = None,
) -> dict[str, SecretStr]:
    """Like `find_api_keys`, without saying where each key is."""
    found = find_api_keys(config, environ=environ, env_file=env_file)
    return {name: key for name, (key, _) in found.items()}


def set_api_key(name: str, key: str) -> None:
    """Keep a key in the keychain. Raises `ConfigError` if there is no keychain."""
    key = key.strip()
    if not key or not re.fullmatch(r"[\x21-\x7e]+", key):
        raise ConfigError("that doesn't look like an API key")
    if problem := keychain_problem():
        raise ConfigError(f"{problem}. Set {name} in your environment instead")
    try:
        keyring.set_password(SERVICE, name, key)
        saved = keyring.get_password(SERVICE, name)
    except KeyringError as exc:
        # Not the message, in case a backend includes what it was given.
        raise ConfigError(f"the keychain failed: {type(exc).__name__}") from None
    if saved != key:
        raise ConfigError("the keychain didn't keep the key")


def delete_api_key(name: str, *, env_file: Path | None = None) -> bool:
    """Forget a key kept by Derrick, in the keychain or the old file. Returns whether it had one.

    A key in the environment isn't Derrick's to remove.
    """
    removed = False
    if keychain_problem() is None:
        try:
            keyring.delete_password(SERVICE, name)
            removed = True
        except PasswordDeleteError:
            pass
        except KeyringError as exc:
            raise ConfigError(f"the keychain failed: {type(exc).__name__}") from None
    return _remove_from_old_file(env_file or old_key_file(), {name}) or removed


def move_old_keys(config: Config, *, env_file: Path | None = None) -> list[str]:
    """Move keys from the old file into the keychain. Returns the names of those moved.

    Each is removed from the file only once the keychain has it. The rest of the file is kept,
    and the file is deleted if nothing is left in it.
    """
    path = env_file or old_key_file()
    old = _read_old_file(path)
    moved = []
    for name in sorted(set(key_names(config).values())):
        if key := (old.get(name) or "").strip():
            set_api_key(name, _checked(name, key))
            moved.append(name)
    _remove_from_old_file(path, set(moved))
    return moved


def _from_keychain(name: str) -> str:
    try:
        return (keyring.get_password(SERVICE, name) or "").strip()
    except KeyringError as exc:
        # A locked keychain shouldn't stop providers that don't need it.
        _logger.warning("Could not read %s from the keychain: %s", name, type(exc).__name__)
        return ""


def _checked(name: str, key: str) -> str:
    # HTTP libraries quote invalid header values in their errors, exposing the key.
    if not (key.isascii() and key.isprintable() and " " not in key):
        raise ConfigError(f"{name} contains characters that cannot be in an API key")
    return key


def _read_old_file(path: Path) -> dict[str, str | None]:
    try:
        return dict(dotenv_values(path, interpolate=False))
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"cannot read {path}: {type(exc).__name__}") from None


def _remove_from_old_file(path: Path, names: set[str]) -> bool:
    if not names or not path.exists():
        return False
    try:
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"cannot read {path}: {type(exc).__name__}") from None
    pattern = re.compile(
        rf"^[ \t]*(export[ \t]+)?({'|'.join(map(re.escape, names))})[ \t]*=", re.MULTILINE
    )
    kept = [line for line in lines if not pattern.match(line)]
    if len(kept) == len(lines):
        return False
    if any(line.strip() and not line.lstrip().startswith("#") for line in kept):
        write_file(path, "".join(kept), mode=0o600)
    else:
        try:
            path.unlink()
        except OSError as exc:
            raise ConfigError(f"cannot remove {path}: {exc.strerror}") from None
    return True

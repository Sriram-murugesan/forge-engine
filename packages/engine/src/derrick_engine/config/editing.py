"""Changes the user's config file and API keys."""

import json
import os
import re
import stat
from pathlib import Path
from uuid import uuid4

import yaml
from dotenv import dotenv_values

from derrick_engine.config.loading import ConfigError, config_dir, load_config
from derrick_engine.contracts import ModelRef


def set_default_model(model: ModelRef, path: Path | None = None) -> None:
    """Change the default model, leaving the rest of the file as it is.

    Rewriting the file from its parsed form would lose the user's comments.
    """
    path = path or config_dir() / "config.yaml"
    old = load_config(path) if path.exists() else None  # also checks that it's valid
    text = path.read_text(encoding="utf-8") if old else ""
    # JSON strings are valid YAML, so any name is quoted safely.
    block = (
        f"default_model:\n  provider: {json.dumps(model.provider)}\n"
        f"  model: {json.dumps(model.model)}"
    )
    start, end = _find(text, "default_model")
    new = f"{block}\n\n{text}".rstrip() + "\n" if end == 0 else text[:start] + block + text[end:]

    try:
        before, after = yaml.safe_load(text) or {}, yaml.safe_load(new)
        expected = before | {"default_model": model.model_dump()}
    except (yaml.YAMLError, TypeError):
        after, expected = None, {}
    if after != expected:
        raise ConfigError(f"{path} has an unusual layout, so change default_model by hand")
    if old and model.provider not in old.providers:
        raise ConfigError(f"there is no provider called {model.provider!r}")
    _write(path, new)


def _find(text: str, key: str) -> tuple[int, int]:
    """Where a top-level key and its value are. (0, 0) if it isn't there."""
    root = yaml.compose(text, Loader=yaml.SafeLoader) if text else None
    if not isinstance(root, yaml.MappingNode):
        return 0, 0
    for name, value in root.value:
        if name.value == key:
            # A block's own end mark comes after any comments that follow it.
            while isinstance(value, yaml.MappingNode) and not value.flow_style and value.value:
                value = value.value[-1][1]
            return name.start_mark.index, value.end_mark.index
    return 0, 0


def set_api_key(name: str, key: str, path: Path | None = None) -> None:
    """Save an API key in the user's `.env`, readable only by them."""
    path = path or config_dir() / ".env"
    if not re.fullmatch(r"[\x21-\x7e]+", key) or set(key) & set("'\"`\\#$"):
        raise ConfigError("that doesn't look like an API key")
    try:
        text = path.read_text(encoding="utf-8") if path.exists() else ""
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"cannot read {path}: {type(exc).__name__}") from None
    line = f"{name}={key}"
    pattern = re.compile(rf"^[ \t]*(export[ \t]+)?{re.escape(name)}[ \t]*=.*$", re.MULTILINE)
    if pattern.search(text):
        new = pattern.sub(lambda _: line, text)
    else:
        new = (f"{text.rstrip()}\n" if text.strip() else "") + f"{line}\n"
    _write(path, new, mode=0o600)
    if dotenv_values(path, interpolate=False).get(name) != key:
        raise ConfigError(f"{path} has an unusual layout, so add {name} by hand")


def _write(path: Path, text: str, mode: int | None = None) -> None:
    """Replace a file in one step. Links are followed, as some people link their config."""
    path = path.resolve()
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if mode is None:
            mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o600
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as file:
                file.write(text)
            temporary.chmod(mode)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    except OSError as exc:
        raise ConfigError(f"cannot write {path}: {exc.strerror}") from None

"""Changes the user's config file."""

import json
import os
import stat
from pathlib import Path
from uuid import uuid4

import yaml
from pydantic import ValidationError

from derrick_engine.config.loading import ConfigError, config_dir, load_config
from derrick_engine.config.settings import Config, OpenAICompatibleSettings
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
    write_file(path, new)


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


def write_file(path: Path, text: str, mode: int | None = None) -> None:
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


def add_provider(name: str, settings: OpenAICompatibleSettings, path: Path | None = None) -> None:
    """Add an OpenAI-compatible provider, leaving the rest of the file as it is."""
    path = path or config_dir() / "config.yaml"
    old = load_config(path) if path.exists() else Config()
    if name in old.providers:
        raise ConfigError(f"there is already a provider called {name!r}")
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    values = settings.model_dump(mode="json", exclude_defaults=True) | {
        "type": "openai_compatible",
        "base_url": settings.base_url,
    }
    lines = [f"{json.dumps(name)}:"] + [
        f"  {key}: {json.dumps(value)}" for key, value in values.items()
    ]

    _, end = _find(text, "providers")
    if end == 0:
        block = "\n".join(f"  {line}" for line in lines)
        new = (f"{text.rstrip()}\n\n" if text.strip() else "") + f"providers:\n{block}\n"
    else:
        indent = _child_indent(text, "providers")
        if indent is None:
            raise ConfigError(f"{path} has an unusual layout, so add {name!r} by hand")
        block = "\n".join(f"{' ' * indent}{line}" for line in lines)
        new = f"{text[:end].rstrip()}\n{block}\n{text[end:].lstrip(chr(10))}"

    try:
        before, after = yaml.safe_load(text) or {}, yaml.safe_load(new)
        expected = before | {"providers": (before.get("providers") or {}) | {name: values}}
        Config.model_validate(after)
    except (yaml.YAMLError, TypeError, AttributeError, ValidationError):
        after, expected = None, {}
    if after != expected:
        raise ConfigError(f"{path} has an unusual layout, so add {name!r} by hand")
    write_file(path, new)


def _child_indent(text: str, key: str) -> int | None:
    """The column of a top-level block mapping's own keys, or None if it isn't one."""
    root = yaml.compose(text, Loader=yaml.SafeLoader)
    if not isinstance(root, yaml.MappingNode):
        return None
    for name, value in root.value:
        if name.value == key:
            if isinstance(value, yaml.MappingNode) and not value.flow_style and value.value:
                column: int = value.value[0][0].start_mark.column
                return column
            return None
    return None

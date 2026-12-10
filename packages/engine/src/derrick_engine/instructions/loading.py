"""Builds the system message from instruction files.

This is the only module that may create a `SystemMessage`. Only text the user trusts can
go in: Derrick's own instructions, the user's, and those of a workspace the user has
approved. Earlier ones take priority.
"""

from importlib.resources import files
from pathlib import Path

from derrick_engine.config import config_dir
from derrick_engine.contracts import SystemMessage

USER_FILE = "instructions.md"
WORKSPACE_FILE = "DERRICK.md"
MAX_BYTES = 64 * 1024


class InstructionError(Exception):
    """An instruction file exists but cannot be used."""


def load_system_message(
    trusted_workspace: Path | None = None, *, user_directory: Path | None = None
) -> SystemMessage:
    """Combine all the instructions that apply.

    Pass a workspace only if the user has approved it, because its instructions will be
    obeyed. `user_directory` defaults to the config directory.
    """
    sections = [files(__package__).joinpath("core.md").read_text(encoding="utf-8")]
    if text := _read(user_directory or config_dir(), USER_FILE):
        sections.append(f"# The user's instructions\n\n{text}")
    if trusted_workspace and (text := _read(trusted_workspace, WORKSPACE_FILE)):
        sections.append(f"# This workspace's instructions\n\n{text}")
    return SystemMessage(content="\n\n".join(section.strip() for section in sections))


def _read(directory: Path, name: str) -> str:
    """Read an instruction file, or return nothing if there isn't one."""
    path = directory / name
    try:
        if not path.is_file():
            return ""
        # Otherwise a repository could have Derrick send any of the user's files to a model.
        if not path.resolve().is_relative_to(directory.resolve()):
            raise InstructionError(f"{path} links to a file outside its directory")
        with path.open("rb") as file:
            data = file.read(MAX_BYTES + 1)
    except OSError as exc:
        raise InstructionError(f"cannot read {path}: {type(exc).__name__}") from None
    if len(data) > MAX_BYTES:
        raise InstructionError(f"{path} is larger than {MAX_BYTES // 1024} KB")
    try:
        return data.decode("utf-8").strip()
    except UnicodeDecodeError:
        raise InstructionError(f"{path} is not UTF-8 text") from None

import os
from pathlib import Path

import pytest
from derrick_engine.instructions import InstructionError, load_system_message


@pytest.fixture
def user(tmp_path: Path) -> Path:
    path = tmp_path / "user"
    path.mkdir()
    return path


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    path = tmp_path / "workspace"
    path.mkdir()
    return path


def load(user: Path, workspace: Path | None = None) -> str:
    return load_system_message(workspace, user_directory=user).content


def test_core_instructions_need_no_files(user: Path) -> None:
    assert load(user).startswith("You are Derrick")


def test_missing_directory_is_fine(tmp_path: Path) -> None:
    assert load(tmp_path / "nope").startswith("You are Derrick")


def test_order_of_priority(user: Path, workspace: Path) -> None:
    (user / "instructions.md").write_text("from the user\n")
    (workspace / "DERRICK.md").write_text("from the workspace\n")
    content = load(user, workspace)
    assert (
        content.index("You are Derrick")
        < content.index("from the user")
        < content.index("from the workspace")
    )


def test_blank_file_adds_nothing(user: Path) -> None:
    (user / "instructions.md").write_text("  \n")
    assert load(user) == load(user / "nope")


def test_workspace_file_cannot_link_outside(user: Path, workspace: Path, tmp_path: Path) -> None:
    (tmp_path / "id_rsa").write_text("PRIVATE KEY")
    (workspace / "DERRICK.md").symlink_to(tmp_path / "id_rsa")
    with pytest.raises(InstructionError, match="outside"):
        load(user, workspace)


def test_workspace_itself_can_be_a_link(user: Path, workspace: Path, tmp_path: Path) -> None:
    (workspace / "DERRICK.md").write_text("hello")
    link = tmp_path / "link"
    link.symlink_to(workspace)
    assert "hello" in load(user, link)


def test_huge_file_is_rejected(user: Path) -> None:
    (user / "instructions.md").write_text("x" * (64 * 1024 + 1))
    with pytest.raises(InstructionError, match="larger"):
        load(user)


def test_binary_file_is_rejected(user: Path) -> None:
    (user / "instructions.md").write_bytes(b"\xff\xfe")
    with pytest.raises(InstructionError, match="UTF-8"):
        load(user)


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read anything")
def test_unreadable_file_is_an_error(user: Path) -> None:
    (user / "instructions.md").write_text("x")
    (user / "instructions.md").chmod(0)
    with pytest.raises(InstructionError, match="PermissionError"):
        load(user)

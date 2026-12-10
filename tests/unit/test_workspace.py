import os
from pathlib import Path

import pytest
from derrick_engine.sandbox import Workspace, WorkspaceError

SECRET = "top secret"
LIMIT = 1000


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "secret.txt").write_text(SECRET)
    root = tmp_path / "workspace"
    (root / "sub").mkdir(parents=True)
    (root / "a.txt").write_text("hello")
    return root


@pytest.fixture
def workspace(root: Path) -> Workspace:
    return Workspace(root)


class TestNormalUse:
    @pytest.mark.parametrize("path", ["a.txt", "./a.txt", "sub/../a.txt"])
    def test_read(self, workspace: Workspace, path: str) -> None:
        assert workspace.read(path, LIMIT) == b"hello"

    def test_read_absolute_path_inside(self, workspace: Workspace, root: Path) -> None:
        assert workspace.read(str(root / "a.txt"), LIMIT) == b"hello"

    def test_link_within_the_workspace(self, workspace: Workspace, root: Path) -> None:
        (root / "link").symlink_to("a.txt")
        assert workspace.read("link", LIMIT) == b"hello"
        workspace.write("link", b"new")
        assert (root / "a.txt").read_bytes() == b"new"
        assert (root / "link").is_symlink()

    def test_write_creates_directories(self, workspace: Workspace, root: Path) -> None:
        workspace.write("x/y/z.txt", b"new")
        assert (root / "x/y/z.txt").read_bytes() == b"new"

    def test_replacing_keeps_permissions(self, workspace: Workspace, root: Path) -> None:
        (root / "a.txt").chmod(0o750)
        workspace.write("a.txt", b"new")
        assert (root / "a.txt").stat().st_mode & 0o777 == 0o750

    def test_failed_write_changes_nothing(
        self, workspace: Workspace, root: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fail(*_: object, **__: object) -> None:
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(os, "rename", fail)
        with pytest.raises(WorkspaceError, match="No space"):
            workspace.write("a.txt", b"new")
        assert (root / "a.txt").read_text() == "hello"
        assert workspace.list(".") == ["a.txt", "sub/"]

    def test_list(self, workspace: Workspace, root: Path) -> None:
        (root / "link").symlink_to("sub")
        assert workspace.list(".") == ["a.txt", "link@", "sub/"]
        assert workspace.list("sub") == []

    def test_odd_names_are_still_valid_text(self, workspace: Workspace, root: Path) -> None:
        (root / os.fsdecode(b"bad\xff")).touch()
        for name in workspace.list("."):
            name.encode()


class TestEscapes:
    @pytest.mark.parametrize(
        "path", ["../secret.txt", "sub/../../secret.txt", "{parent}/secret.txt", "/etc/passwd"]
    )
    def test_by_path(self, workspace: Workspace, root: Path, path: str) -> None:
        path = path.format(parent=root.parent)
        with pytest.raises(WorkspaceError, match="outside"):
            workspace.read(path, LIMIT)
        with pytest.raises(WorkspaceError, match="outside"):
            workspace.write(path, b"pwned")
        with pytest.raises(WorkspaceError, match="outside"):
            workspace.list(str(Path(path).parent))

    def test_by_similar_name(self, workspace: Workspace, root: Path) -> None:
        sibling = root.parent / "workspace-2"
        sibling.mkdir()
        (sibling / "x").write_text(SECRET)
        with pytest.raises(WorkspaceError, match="outside"):
            workspace.read("../workspace-2/x", LIMIT)

    def test_by_link_to_file(self, workspace: Workspace, root: Path) -> None:
        (root / "link").symlink_to(root.parent / "secret.txt")
        with pytest.raises(WorkspaceError, match="outside"):
            workspace.read("link", LIMIT)
        with pytest.raises(WorkspaceError, match="outside"):
            workspace.write("link", b"pwned")
        assert (root.parent / "secret.txt").read_text() == SECRET

    def test_by_link_to_directory(self, workspace: Workspace, root: Path) -> None:
        (root / "link").symlink_to(root.parent)
        for action in (
            lambda: workspace.read("link/secret.txt", LIMIT),
            lambda: workspace.write("link/new.txt", b"pwned"),
            lambda: workspace.list("link"),
        ):
            with pytest.raises(WorkspaceError, match="outside"):
                action()

    def test_by_broken_link(self, workspace: Workspace, root: Path) -> None:
        (root / "link").symlink_to(root.parent / "new.txt")
        with pytest.raises(WorkspaceError, match="outside"):
            workspace.write("link", b"pwned")
        assert not (root.parent / "new.txt").exists()

    @pytest.mark.parametrize("path", ["link", "link/secret.txt"])
    def test_by_swapping_in_a_link_after_the_check(
        self, workspace: Workspace, root: Path, monkeypatch: pytest.MonkeyPatch, path: str
    ) -> None:
        """Pretend the path was fine when checked, but is a link by the time it's opened."""
        target = root.parent if "/" in path else root.parent / "secret.txt"
        (root / "link").symlink_to(target)
        monkeypatch.setattr(workspace, "_locate", Path)
        with pytest.raises(WorkspaceError):
            workspace.read(path, LIMIT)
        with pytest.raises(WorkspaceError):
            workspace.write(path, b"pwned")
        assert (root.parent / "secret.txt").read_text() == SECRET


class TestOddFiles:
    def test_pipe_does_not_hang(self, workspace: Workspace, root: Path) -> None:
        os.mkfifo(root / "pipe")
        with pytest.raises(WorkspaceError, match="not a file"):
            workspace.read("pipe", LIMIT)
        with pytest.raises(WorkspaceError, match="not a file"):
            workspace.write("pipe", b"x")

    def test_loop_of_links(self, workspace: Workspace, root: Path) -> None:
        (root / "a").symlink_to("b")
        (root / "b").symlink_to("a")
        with pytest.raises(WorkspaceError):
            workspace.read("a", LIMIT)

    @pytest.mark.parametrize("path", ["", ".", "sub", "missing", "a.txt/x", "nul\0", "x" * 5000])
    def test_unreadable_paths(self, workspace: Workspace, path: str) -> None:
        with pytest.raises(WorkspaceError):
            workspace.read(path, LIMIT)

    def test_size_limit(self, workspace: Workspace) -> None:
        assert workspace.read("a.txt", 5) == b"hello"
        with pytest.raises(WorkspaceError, match="larger"):
            workspace.read("a.txt", 4)


class TestProtection:
    @pytest.mark.parametrize(
        "path",
        [".git/hooks/pre-commit", ".git", "sub/.git/config", ".GIT/config", "DERRICK.md"],
    )
    def test_protected_paths(self, workspace: Workspace, root: Path, path: str) -> None:
        with pytest.raises(WorkspaceError, match="protected"):
            workspace.write(path, b"x")
        assert not (root / path).exists()

    def test_protected_through_a_link(self, workspace: Workspace, root: Path) -> None:
        (root / ".git").mkdir()
        (root / "link").symlink_to(".git")
        with pytest.raises(WorkspaceError, match="protected"):
            workspace.write("link/config", b"x")

    def test_similar_names_are_fine(self, workspace: Workspace) -> None:
        workspace.write(".gitignore", b"x")
        workspace.write("sub/DERRICK.md", b"x")


class TestChoosingADirectory:
    @pytest.mark.parametrize("path", ["/", "/etc", "/usr/share", "/proc"])
    def test_system_directories(self, path: str) -> None:
        with pytest.raises(WorkspaceError):
            Workspace(Path(path))

    @pytest.mark.parametrize("path", ["", "..", ".config", ".config/derrick", ".local/share"])
    def test_private_directories(self, private_home: Path, path: str) -> None:
        (private_home / ".config/derrick").mkdir(parents=True)
        (private_home / ".local/share/derrick").mkdir(parents=True)
        with pytest.raises(WorkspaceError, match="private"):
            Workspace(private_home / path)

    def test_project_in_home_is_fine(self, private_home: Path) -> None:
        (private_home / "project").mkdir()
        Workspace(private_home / "project")

    def test_link_to_home_is_not(self, private_home: Path, tmp_path: Path) -> None:
        (tmp_path / "link").symlink_to(private_home)
        with pytest.raises(WorkspaceError):
            Workspace(tmp_path / "link")

    def test_must_be_a_directory(self, tmp_path: Path, root: Path) -> None:
        with pytest.raises(WorkspaceError, match="does not exist"):
            Workspace(tmp_path / "nope")
        with pytest.raises(WorkspaceError, match="not a directory"):
            Workspace(root / "a.txt")

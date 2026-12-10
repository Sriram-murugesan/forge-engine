from pathlib import Path

from derrick_engine.sandbox.programs import find_programs


def test_nothing_installed() -> None:
    assert find_programs().shared == ()


def test_only_programs_are_shared(private_home: Path) -> None:
    for name in (".local/bin/uv", ".local/bin/my-script", ".cargo/bin/tool", ".cargo/credentials"):
        path = private_home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    found = find_programs()
    assert set(found.shared) == {private_home / ".local/bin/uv", private_home / ".cargo/bin"}


def test_newest_version_comes_first(private_home: Path) -> None:
    for version in ("v9.1.0", "v22.0.0"):
        (private_home / ".nvm/versions/node" / version / "bin").mkdir(parents=True)
    assert [path.parent.name for path in find_programs().searched] == ["v22.0.0", "v9.1.0"]


def test_extra_directories(private_home: Path) -> None:
    (private_home / "tools/bin").mkdir(parents=True)
    found = find_programs([Path("~/tools")])
    assert found.shared == (private_home / "tools",)
    assert found.searched == (private_home / "tools", private_home / "tools/bin")


def test_private_directories_are_never_shared(private_home: Path) -> None:
    (private_home / ".config/derrick").mkdir(parents=True)
    unsafe = [Path("~"), Path("/"), Path("~/.config"), Path("~/.config/derrick"), Path("~/none")]
    assert find_programs(unsafe).shared == ()

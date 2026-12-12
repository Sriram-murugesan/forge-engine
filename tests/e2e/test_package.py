"""What would be published: the wheels and source archives of both packages."""

import email
import shutil
import subprocess
import sys
import tarfile
import tomllib
import zipfile
from dataclasses import dataclass
from email.message import Message
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
PACKAGES = {"derrick-engine": "engine", "derrick-cli": "cli"}


@dataclass(frozen=True)
class Built:
    folder: Path
    wheel: Path
    source: Path
    project: dict[str, object]

    def wheel_names(self) -> list[str]:
        with zipfile.ZipFile(self.wheel) as archive:
            return archive.namelist()

    def source_names(self) -> list[str]:
        with tarfile.open(self.source) as archive:
            return archive.getnames()

    def metadata(self) -> Message:
        with zipfile.ZipFile(self.wheel) as archive:
            name = next(n for n in archive.namelist() if n.endswith(".dist-info/METADATA"))
            return email.message_from_bytes(archive.read(name))


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Built]:
    """Build each package from a copy of its folder, as a release would."""
    result = {}
    for name, folder in PACKAGES.items():
        copy = tmp_path_factory.mktemp(folder) / folder
        shutil.copytree(
            ROOT / "packages" / folder, copy, ignore=shutil.ignore_patterns("__pycache__")
        )
        if folder == "cli":  # the logo isn't in the repository, but may be in a working copy
            (copy / "src" / "derrick_cli" / "logo.txt").write_text("private\n")
        subprocess.run(
            [sys.executable, "-m", "hatchling", "build", "-d", "out"],
            cwd=copy,
            check=True,
            capture_output=True,
            timeout=120,
        )
        project = tomllib.loads((copy / "pyproject.toml").read_text())["project"]
        result[name] = Built(
            ROOT / "packages" / folder,
            next((copy / "out").glob("*.whl")),
            next((copy / "out").glob("*.tar.gz")),
            project,
        )
    return result


@pytest.mark.parametrize("name", PACKAGES)
def test_every_module_and_file_is_included(built: dict[str, Built], name: str) -> None:
    package = built[name]
    source = package.folder / "src"
    expected = {
        path.relative_to(source).as_posix()
        for path in source.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts and path.name != "logo.txt"
    }
    assert expected <= set(package.wheel_names())


def test_engine_files_that_are_not_python(built: dict[str, Built]) -> None:
    names = built["derrick-engine"].wheel_names()
    assert "derrick_engine/py.typed" in names
    assert "derrick_engine/instructions/core.md" in names


@pytest.mark.parametrize("name", PACKAGES)
def test_nothing_private_is_published(built: dict[str, Built], name: str) -> None:
    package = built[name]
    for names in (package.wheel_names(), package.source_names()):
        assert not [n for n in names if Path(n).name == "logo.txt"]
        assert not [n for n in names if ".env" in Path(n).name and "example" not in n]
        assert not [n for n in names if n.endswith((".db", ".pyc", ".backup"))]
        assert not [n for n in names if "__pycache__" in n or "/tests/" in n]


@pytest.mark.parametrize("name", PACKAGES)
def test_license(built: dict[str, Built], name: str) -> None:
    package = built[name]
    assert (package.folder / "LICENSE").read_bytes() == (ROOT / "LICENSE").read_bytes()
    assert any(n.endswith(".dist-info/licenses/LICENSE") for n in package.wheel_names())
    assert any(n.endswith("/LICENSE") for n in package.source_names())
    assert package.metadata()["License-Expression"] == "Apache-2.0"


def test_released_together(built: dict[str, Built]) -> None:
    """The command needs exactly the engine it was tested with."""
    engine = built["derrick-engine"].metadata()["Version"]
    cli = built["derrick-cli"].metadata()
    assert cli["Version"] == engine
    assert f"derrick-engine=={engine}" in cli.get_all("Requires-Dist", [])


@pytest.mark.parametrize("name", PACKAGES)
def test_dependencies_have_upper_bounds(built: dict[str, Built], name: str) -> None:
    """A dependency's next major version can't break an installed Derrick."""
    dependencies = built[name].metadata().get_all("Requires-Dist", [])
    assert dependencies
    assert not [d for d in dependencies if "<" not in d and "==" not in d]


@pytest.mark.parametrize("name", PACKAGES)
def test_platform_and_python(built: dict[str, Built], name: str) -> None:
    metadata = built[name].metadata()
    assert metadata["Requires-Python"] == ">=3.12"
    classifiers = metadata.get_all("Classifier", [])
    assert "Operating System :: POSIX :: Linux" in classifiers
    assert not [c for c in classifiers if "Windows" in c or "MacOS" in c]
    assert "github.com" in str(metadata.get_all("Project-URL"))


def test_the_command(built: dict[str, Built]) -> None:
    with zipfile.ZipFile(built["derrick-cli"].wheel) as archive:
        name = next(n for n in archive.namelist() if n.endswith(".dist-info/entry_points.txt"))
        entry_points = archive.read(name).decode()
    # start checks the platform before anything that needs Linux is imported
    assert "derrick = derrick_cli.start:main" in entry_points

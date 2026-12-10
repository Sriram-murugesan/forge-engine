from pathlib import Path

import pytest
from derrick_engine.sandbox import REMOVED, Workspace, WorkspaceError, remove_secrets
from derrick_engine.sandbox.secrets import is_secret_file


@pytest.mark.parametrize(
    "name",
    [".env", ".ENV", ".env.local", "prod.env", ".netrc", "id_ed25519", "credentials.json",
     "secrets.yaml", "service-account-1.json", "site.p12", "main.tfstate"],
)  # fmt: skip
def test_secret_names(name: str) -> None:
    assert is_secret_file(name)


@pytest.mark.parametrize(
    "name",
    [".env.example", ".env.sample", "environment.py", "secrets.py", "id_rsa.pub", "env",
     "credentials.py", "my.environment", "cacert.pem"],
)  # fmt: skip
def test_ordinary_names(name: str) -> None:
    assert not is_secret_file(name)


class TestFiles:
    @pytest.fixture
    def workspace(self, tmp_path: Path) -> Workspace:
        (tmp_path / "sub/.aws").mkdir(parents=True)
        for name in (".env", "sub/.env", "sub/.aws/config"):
            (tmp_path / name).write_text("SECRET")
        (tmp_path / "harmless").symlink_to(".env")
        (tmp_path / "plain.txt").write_text("SECRET")
        (tmp_path / "prod.env").symlink_to("plain.txt")
        return Workspace(tmp_path)

    @pytest.mark.parametrize(
        "path", [".env", "./sub/../.env", "sub/.env", "sub/.aws/config", "harmless", "prod.env"]
    )
    def test_cannot_be_read_or_replaced(self, workspace: Workspace, path: str) -> None:
        with pytest.raises(WorkspaceError, match="secrets"):
            workspace.read(path, 100)
        with pytest.raises(WorkspaceError, match="secrets"):
            workspace.write(path, b"new")
        assert (workspace.root / ".env").read_text() == "SECRET"

    def test_private_directory_outside_the_workspace_does_not_matter(self, tmp_path: Path) -> None:
        root = tmp_path / ".aws/project"
        root.mkdir(parents=True)
        (root / "a.txt").write_text("fine")
        assert Workspace(root).read("a.txt", 100) == b"fine"
        assert Workspace(root).read(str(root / "a.txt"), 100) == b"fine"


class TestValues:
    @pytest.mark.parametrize(
        "secret",
        [
            "sk-proj-" + "a1B2" * 8,
            "sk-or-v1-" + "0a" * 32,
            "gsk_" + "a1B2" * 12,
            "ghp_" + "a1B2" * 9,
            "AKIA" + "ABCD2345" * 2,
            "AIza" + "x" * 35,
            "-----BEGIN RSA PRIVATE KEY-----\nabc\ndef\n-----END RSA PRIVATE KEY-----",
            "-----BEGIN PRIVATE KEY-----\ncut off",
        ],
    )
    def test_removed(self, secret: str) -> None:
        assert remove_secrets(f'key = "{secret}"').startswith(f'key = "{REMOVED}')
        assert secret not in remove_secrets(f"a {secret}")

    @pytest.mark.parametrize(
        "text",
        [
            "task-" + "a1" * 20,
            "sk-this-is-only-a-long-name",
            "-----BEGIN CERTIFICATE-----\nabc\n-----END CERTIFICATE-----",
            "d" * 64,
        ],
    )
    def test_kept(self, text: str) -> None:
        assert remove_secrets(text) == text

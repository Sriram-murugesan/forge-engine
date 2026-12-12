import time
from pathlib import Path, PurePath

import pytest
from derrick_engine.sandbox import (
    REMOVED,
    Workspace,
    WorkspaceError,
    remember_secrets,
    remove_secrets,
)
from derrick_engine.sandbox.secrets import is_secret_file, is_sensitive_path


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


@pytest.mark.parametrize(
    ("path", "sensitive"),
    [
        ("prod.yaml", True),
        ("config/production.json", True),
        ("token_config.yml", True),
        ("db_password", True),
        ("app.secrets.toml", True),
        ("secrets/x.py", True),
        ("credentials/a.txt", True),
        (".git/config", True),
        ("sub/.GIT/HEAD", True),
        ("products.json", False),
        ("tokenizer.py", False),
        ("tokens.py", False),
        ("private/helpers.py", False),
        ("prod/main.go", False),
        ("prod.yaml.example", False),
        (".github/workflows/ci.yml", False),
        ("settings.ini", False),
    ],
)
def test_sensitive_names(path: str, sensitive: bool) -> None:
    assert is_sensitive_path(PurePath(path)) is sensitive


class TestSettings:
    @pytest.mark.parametrize(
        ("text", "kept"),
        [
            ("password: hunter2", "password: "),
            ("  db_password: 'abc12345'", "  db_password: '"),
            ('"api_key": "abcdefg",', '"api_key": "'),
            ("export TOKEN=abcdef123", "export TOKEN="),
            ("passwd=correcthorse # old", "passwd="),
            ("url = https://me:hunter2@example.com/r.git", "url = https://me:"),
        ],
    )
    def test_removed(self, text: str, kept: str) -> None:
        cleaned = remove_secrets(text)
        assert cleaned.startswith(kept + REMOVED)
        assert "hunter2" not in cleaned

    @pytest.mark.parametrize(
        "text",
        [
            "token = get_token()",
            "secret = settings.SECRET_KEY",
            "password = request.form['password']",
            "PASSWORD = None",
            "key: abcdefgh",
            "commit " + "a1b2c3d4" * 5,
            "https://example.com/a:b",
        ],
    )
    def test_code_is_kept(self, text: str) -> None:
        assert remove_secrets(text) == text

    def test_lines_of_a_key(self) -> None:
        line = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7"
        assert remove_secrets(f"id:2:{line}") == f"id:2:{REMOVED}"


class TestOtherNames:
    def test_hard_link_to_a_secret(self, tmp_path: Path) -> None:
        (tmp_path / ".env").write_text("SECRET")
        (tmp_path / "notes.txt").hardlink_to(tmp_path / ".env")
        with pytest.raises(WorkspaceError, match="secrets"):
            Workspace(tmp_path).read("notes.txt", 100)

    def test_hard_link_to_an_ordinary_file(self, tmp_path: Path) -> None:
        (tmp_path / "a").write_text("fine")
        (tmp_path / "b").hardlink_to(tmp_path / "a")
        assert Workspace(tmp_path).read("b", 100) == b"fine"

    def test_private_key_with_an_ordinary_name(self, tmp_path: Path) -> None:
        (tmp_path / "id").write_text("-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n")
        with pytest.raises(WorkspaceError, match="secrets"):
            Workspace(tmp_path).read("id", 100)


class TestMoreSecrets:
    @pytest.mark.parametrize(
        "text",
        [
            "ya29.a0AfH6SMBx3kd8Q2wLzT9vJ4mN0pQr",
            "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N",
            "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",
            "rk_live_51H8xQ2eZvKYlo2C0aBcDeFgHiJk",
            "shpat_0123456789abcdef0123456789abcdef",
            "hvs.CAESIJ3kd8Q2wLzT9vJ4mN0pQrStUvWxYz",
            "Authorization: Bearer 3kd8Q2wLzT9vJ4mN0pQrSt",
            "client = Client('9fK3xQ7vL2mN8pR4tW6yB1cD5hJ0')",
        ],
    )
    def test_removed(self, text: str) -> None:
        cleaned = remove_secrets(text)
        assert REMOVED in cleaned
        assert not any(len(word) > 15 and word in text for word in cleaned.split())

    @pytest.mark.parametrize(
        "text",
        [
            "class _V2BeforeAfterOrPlainValidatorType: ...",
            "def test_files_that_may_hold_secrets_are_not_copied(): ...",
            "commit 3036795a1b2c3d4e5f60718293a4b5c6d7e8f901",
            "id = 123e4567-e89b-12d3-a456-426614174000",
            "warnings.warn(PydanticDeprecatedSince210)",
            "https://github.com/Sriram-murugesan/forge-engine/pull/4",
            "CONSTANT_NAME_WITH_NUMBERS_2024_V2",
            "def fetchUserAccount2024Handler(): ...",
            "class AbstractBaseRepository2Impl99: ...",
        ],
    )
    def test_ordinary_text_is_kept(self, text: str) -> None:
        assert remove_secrets(text) == text

    def test_known_secrets_anywhere(self) -> None:
        remember_secrets(["plainkeyvalue99", "short"])
        assert remove_secrets("x=plainkeyvalue99;") == f"x={REMOVED};"
        assert remove_secrets("too short to matter") == "too short to matter"


class TestSpeed:
    """Patterns that look ahead can scan a long line again from every position: minutes."""

    @pytest.mark.parametrize(
        "text",
        [
            "x" * 200_000,
            "X" * 200_000,
            "1" * 200_000,
            "sk-" * 70_000,
            "a." * 100_000,
            "SG." * 70_000,
            "password" * 25_000,
            "api_key=" + "a" * 200_000,
            "a://b:" * 35_000,
            "eyJa." * 40_000,
        ],
        ids=lambda text: text[:8],
    )
    def test_long_lines(self, text: str) -> None:
        start = time.monotonic()
        remove_secrets(text)
        assert time.monotonic() - start < 1

    def test_long_names(self) -> None:
        name = "MY_APPLICATION_SPECIFIC_PRODUCTION_DATABASE_PASSWORD"
        assert remove_secrets(f"{name}=hunter2horse") == f"{name}={REMOVED}"

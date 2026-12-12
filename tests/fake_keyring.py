"""A keychain for tests, so they never touch the developer's own.

It keeps keys in a file in the test's home directory, which programs started by tests can
share. Chosen in conftest.py, and by PYTHON_KEYRING_BACKEND for those programs.
"""

import json
from pathlib import Path

from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError


class FileKeyring(KeyringBackend):
    priority = 1

    @staticmethod
    def _path() -> Path:
        return Path.home() / ".test-keyring.json"

    def _load(self) -> dict[str, str]:
        path = self._path()
        return json.loads(path.read_text()) if path.exists() else {}

    def get_password(self, service: str, username: str) -> str | None:
        return self._load().get(f"{service}/{username}")

    def set_password(self, service: str, username: str, password: str) -> None:
        keys = self._load()
        keys[f"{service}/{username}"] = password
        self._path().write_text(json.dumps(keys))

    def delete_password(self, service: str, username: str) -> None:
        keys = self._load()
        if keys.pop(f"{service}/{username}", None) is None:
            raise PasswordDeleteError(username)
        self._path().write_text(json.dumps(keys))

import os
from pathlib import Path

import pytest
from derrick_engine.sandbox import Sandbox


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def private_home(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep tests away from the developer's own settings and data."""
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(home / ".local/share"))
    return home


@pytest.fixture
async def sandbox(anyio_backend: str) -> Sandbox:
    found = await Sandbox.detect()
    if found is None:
        if os.environ.get("CI"):
            pytest.fail("the sandbox does not work, so its tests would be skipped")
        pytest.skip("the sandbox does not work on this machine")
    return found

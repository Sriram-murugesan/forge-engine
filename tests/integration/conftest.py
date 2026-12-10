import os

import pytest
from derrick_engine.sandbox import Sandbox


@pytest.fixture
async def sandbox(anyio_backend: str) -> Sandbox:
    found = await Sandbox.detect()
    if found is None:
        if os.environ.get("CI"):
            pytest.fail("the sandbox does not work, so its tests would be skipped")
        pytest.skip("the sandbox does not work on this machine")
    return found

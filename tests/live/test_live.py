"""Checks against a real model. See CONTRIBUTING.md."""

import os

import pytest
from derrick_engine.config import load_api_keys, load_config
from derrick_engine.contracts import ModelRequest, ModelResponseCompleted, UserMessage
from derrick_engine.providers import create_router

pytestmark = [pytest.mark.anyio, pytest.mark.live]


async def test_model_answers() -> None:
    provider, _, model = os.environ.get("DERRICK_LIVE_MODEL", "").partition("/")
    if not model:
        pytest.skip("set DERRICK_LIVE_MODEL to provider/model")
    config = load_config()
    request = ModelRequest(
        model=model, messages=(UserMessage(content="Reply with the word: pong"),)
    )
    async with create_router(config, load_api_keys(config)) as router:
        await router.capabilities(provider, model)
        items = [item async for item in router.stream(provider, request)]
    final = items[-1]
    assert isinstance(final, ModelResponseCompleted)
    assert "pong" in final.response.text.lower()

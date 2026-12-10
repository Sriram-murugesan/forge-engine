"""Builds providers from settings."""

from collections.abc import Mapping

from pydantic import SecretStr

from derrick_engine.config import (
    Config,
    GroqSettings,
    OllamaSettings,
    OpenAICompatibleSettings,
    OpenRouterSettings,
    ProviderSettings,
)
from derrick_engine.contracts import ModelProvider
from derrick_engine.providers.groq import GroqProvider
from derrick_engine.providers.ollama import OllamaProvider
from derrick_engine.providers.openai_compatible import OpenAICompatibleProvider
from derrick_engine.providers.openrouter import OpenRouterProvider
from derrick_engine.providers.router import ModelRouter


def create_router(config: Config, api_keys: Mapping[str, SecretStr]) -> ModelRouter:
    """Build a router for every configured provider.

    A missing API key is reported when that provider is used, so it does not get in the
    way of using the others.
    """
    return ModelRouter(
        [_create(name, settings, api_keys) for name, settings in config.providers.items()],
        retry=config.retry,
        overrides={name: settings.models for name, settings in config.providers.items()},
    )


def _create(
    name: str, settings: ProviderSettings, api_keys: Mapping[str, SecretStr]
) -> ModelProvider:
    match settings:
        case OllamaSettings():
            return OllamaProvider(name, settings)
        case OpenRouterSettings():
            return OpenRouterProvider(name, settings, api_keys)
        case GroqSettings():
            return GroqProvider(name, settings, api_keys)
        case OpenAICompatibleSettings():
            return OpenAICompatibleProvider(name, settings, api_keys)

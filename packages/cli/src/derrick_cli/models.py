"""Choosing a model."""

from derrick_engine.config import Config
from derrick_engine.contracts import ModelRef


class UsageError(Exception):
    """The user asked for something that isn't possible. The message is for them."""


def parse_model(text: str, config: Config) -> ModelRef:
    """Read "provider/model". A model's own name may contain slashes."""
    provider, _, model = text.partition("/")
    if not provider or not model:
        raise UsageError(f"{text!r} should look like provider/model, as in ollama/qwen3:4b")
    if provider not in config.providers:
        raise UsageError(
            f"there is no provider called {provider!r}. Yours are: {', '.join(config.providers)}"
        )
    return ModelRef(provider=provider, model=model)


def default_model(config: Config) -> ModelRef:
    if config.default_model is None:
        raise UsageError("no model has been chosen yet. Run: derrick setup")
    return config.default_model

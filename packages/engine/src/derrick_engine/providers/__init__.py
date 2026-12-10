"""Access to language models."""

from derrick_engine.providers.factory import create_router
from derrick_engine.providers.router import ModelRouter

__all__ = ["ModelRouter", "create_router"]

"""User settings and API keys."""

from derrick_engine.config.credentials import (
    KeySource,
    delete_api_key,
    find_api_keys,
    key_names,
    keychain_problem,
    load_api_keys,
    move_old_keys,
    old_key_file,
    set_api_key,
)
from derrick_engine.config.editing import add_provider, set_default_model
from derrick_engine.config.loading import ConfigError, config_dir, load_config
from derrick_engine.config.settings import (
    CapabilityOverrides,
    CheckpointSettings,
    Config,
    GroqSettings,
    OllamaSettings,
    OpenAICompatibleSettings,
    OpenRouterSettings,
    PermissionRule,
    ProviderSettings,
    RetrySettings,
    TimeoutSettings,
    is_loopback,
)

__all__ = [
    "CapabilityOverrides",
    "CheckpointSettings",
    "Config",
    "ConfigError",
    "GroqSettings",
    "KeySource",
    "OllamaSettings",
    "OpenAICompatibleSettings",
    "OpenRouterSettings",
    "PermissionRule",
    "ProviderSettings",
    "RetrySettings",
    "TimeoutSettings",
    "add_provider",
    "config_dir",
    "delete_api_key",
    "find_api_keys",
    "is_loopback",
    "key_names",
    "keychain_problem",
    "load_api_keys",
    "load_config",
    "move_old_keys",
    "old_key_file",
    "set_api_key",
    "set_default_model",
]

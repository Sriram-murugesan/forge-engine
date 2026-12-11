"""First-time setup."""

from derrick_engine.config import (
    Config,
    OllamaSettings,
    ProviderSettings,
    load_api_keys,
    load_config,
    set_api_key,
    set_default_model,
)
from derrick_engine.contracts import ModelRef, TaskOrigin
from derrick_engine.host import open_engine

from derrick_cli.models import UsageError
from derrick_cli.terminal import Terminal

_MAX_SHOWN = 30


async def set_up(terminal: Terminal) -> None:
    """Help the user choose a model, and save their choice."""
    config = load_config()
    terminal.say("Which provider do you want to use?", "bold")
    keys = load_api_keys(config)
    names = list(config.providers)
    for number, name in enumerate(names, 1):
        terminal.say(f"{number}. {name} ({_describe(config.providers[name], set(keys))})", indent=2)
    provider = _pick(terminal, names)

    key_name = _key_name(config.providers[provider])
    if key_name and key_name not in keys:
        key = terminal.ask_secret(f"Paste your {provider} API key (it won't be shown): ").strip()
        set_api_key(key_name, key)
        terminal.say("Saved, where only you can read it.", "dim")

    async with open_engine(config, TaskOrigin.CLI) as engine:
        models = sorted(await engine.list_models(provider))
        if not models:
            raise UsageError(_no_models(config, provider))
        model = ModelRef(provider=provider, model=_pick_model(terminal, models))
        capabilities = await engine.capabilities(model)
    set_default_model(model)
    terminal.say(f"Derrick will use {provider}/{model.model}.", "green")
    if not capabilities.tool_calling:
        terminal.say(
            "It isn't known to support tools, which Derrick needs. Try another if it fails.",
            "yellow",
        )
    terminal.say("To start, go to a project folder and run: derrick")


def _describe(settings: ProviderSettings, keys: set[str]) -> str:
    if isinstance(settings, OllamaSettings):
        return "on this computer"
    name = _key_name(settings)
    if name is None:
        return settings.base_url
    return "API key found" if name in keys else "needs an API key"


def _key_name(settings: ProviderSettings) -> str | None:
    return None if isinstance(settings, OllamaSettings) else settings.api_key_env


def _no_models(config: Config, provider: str) -> str:
    if isinstance(config.providers[provider], OllamaSettings):
        return "Ollama has no models yet. Download one first: ollama pull qwen3:4b"
    return f"{provider} offers no models"


def _pick(terminal: Terminal, choices: list[str]) -> str:
    while True:
        answer = terminal.ask("Number: ").strip()
        if answer.isdecimal() and 1 <= int(answer) <= len(choices):
            return choices[int(answer) - 1]
        if answer in choices:
            return answer


def _pick_model(terminal: Terminal, models: list[str]) -> str:
    """Choose from a list that can be narrowed, as some providers have hundreds."""
    shown = models
    while True:
        terminal.say("Which model?", "bold")
        for number, name in enumerate(shown[:_MAX_SHOWN], 1):
            terminal.say(f"{number}. {name}", indent=2)
        if len(shown) > _MAX_SHOWN:
            terminal.say(f"… and {len(shown) - _MAX_SHOWN} more", "dim", indent=2)
        answer = terminal.ask("Number, or part of a name to search: ").strip()
        if answer.isdecimal() and 1 <= int(answer) <= min(len(shown), _MAX_SHOWN):
            return shown[int(answer) - 1]
        if answer in models:
            return answer
        shown = [name for name in models if answer.lower() in name.lower()]
        if not shown:
            terminal.say(f"No model's name contains {answer!r}.", "yellow")
            shown = models

# Derrick

An open-source, local-first AI agent runtime that isn't tied to any one model.

Derrick will let open-weight models carry out complex tasks using tools, from a terminal or
a browser extension. You'll be able to switch between local models (Ollama) and hosted ones
(OpenRouter, Groq) without changing the agent.

> **Status: early development.** Derrick can read and write files and run commands in a
> sandbox (Milestone 4), but has no interface yet. See the [roadmap](ROADMAP.md).

## Development

You need [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run pytest
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for all the checks.

To try it by hand, with a Groq API key and, on Linux, bubblewrap:

```bash
uv run python examples/try_derrick.py
```

## Configuration

Settings are optional, and live in `~/.config/derrick/`:

- `config.yaml`: providers and models. Start from [config.example.yaml](config.example.yaml).
- `.env`: API keys. Start from [.env.example](.env.example).

## Documentation

- [PRD.md](PRD.md): what Derrick is for, and what it isn't
- [ARCHITECTURE.md](ARCHITECTURE.md): modules, dependency rules, security model and risks
- [TECH_STACK.md](TECH_STACK.md): technology choices
- [ROADMAP.md](ROADMAP.md): milestones and acceptance criteria
- [DECISIONS.md](DECISIONS.md): why things are the way they are

## License

[Apache-2.0](LICENSE)

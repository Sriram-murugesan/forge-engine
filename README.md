# Derrick

An open-source, local-first AI agent runtime that isn't tied to any one model.

Derrick will let open-weight models carry out complex tasks using tools, from a terminal or
a browser extension. You'll be able to switch between local models (Ollama) and hosted ones
(OpenRouter, Groq) without changing the agent.

> **Status: early development.** Derrick can work on code in a terminal (Milestone 6).
> The browser extension doesn't exist yet. See the [roadmap](ROADMAP.md).

## Getting started

You need [uv](https://docs.astral.sh/uv/) and, to let Derrick run commands on Linux,
[bubblewrap](https://github.com/containers/bubblewrap). From a copy of this repository:

```bash
uv tool install --editable packages/cli
derrick setup   # choose a provider and model, and save your API key
```

Then, in a project's folder, run `derrick`.

| Command | |
|---|---|
| `derrick` or `derrick chat` | Start a conversation |
| `derrick --continue` | Continue this project's latest conversation |
| `derrick --resume ID` | Continue any conversation |
| `derrick run "fix the typo" --yes` | Do one task without asking, for scripts |
| `derrick sessions list` | See saved conversations |
| `derrick models list` | See the models you can use |
| `derrick models use PROVIDER/MODEL` | Choose a model |
| `derrick tools list` | See what Derrick can do, and what it asks about first |
| `derrick config` | See your settings |
| `derrick doctor` | Find out what's wrong |

Derrick asks before it changes files or runs commands. Press Ctrl+C to stop it,
or type `/` to see what else you can do, such as changing the model.

Changed your mind? In a chat, `/undo` puts files back as they were before Derrick's last change or
command. It asks first, and won't replace work you've done since unless you say so. It only undoes
changes to files in the project: not, for example, what a command did to a database elsewhere.

Derrick never shows a model files like `.env` or private keys, and asks each time before reading one
whose name suggests secrets, such as `prod.yaml`. Commands can't see `.git`, because secrets removed from
a project can still be in its history; the model uses Derrick's own `git` tool instead.

Without options, `derrick run` can only read. `--yes` lets it change files. Commands can delete anything
in the project, so they need `--allow run_command` as well. If it changed files, it says so, and `/undo`
in a chat can put them back. In a chat, `/remember we use tabs` makes Derrick remember
something about a project, and `/memory` shows what it remembers. For how well different models do, see
[benchmarks](benchmarks/README.md).

## Development

```bash
uv sync
uv run pytest
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for all the checks.

## Configuration

`derrick setup` covers the basics. Settings live in `~/.config/derrick/config.yaml`; start from
[config.example.yaml](config.example.yaml). `derrick config` shows them.

API keys are never kept in a file. Derrick looks for each one in this order:

1. An environment variable, such as `GROQ_API_KEY` or `OPENROUTER_API_KEY`. Use this for scripts
   and CI.
2. Your system's keychain, where `derrick setup` and `derrick auth login PROVIDER` save it, once
   the provider has accepted it.
3. `~/.config/derrick/.env`, where versions before 1.0 kept keys as plain text. Derrick warns about
   it, and `derrick auth migrate` moves the keys to the keychain.

If there is no keychain, as on many servers, Derrick says so and you use environment variables; it
never falls back to a file. `derrick auth status` shows where each key is, never the key itself, and
`derrick auth logout PROVIDER` forgets one. `derrick providers test` checks that they work.

## Documentation

- [PRD.md](PRD.md): what Derrick is for, and what it isn't
- [ARCHITECTURE.md](ARCHITECTURE.md): modules, dependency rules, security model and risks
- [TECH_STACK.md](TECH_STACK.md): technology choices
- [ROADMAP.md](ROADMAP.md): milestones and acceptance criteria
- [DECISIONS.md](DECISIONS.md): why things are the way they are

## License

[Apache-2.0](LICENSE)

# derrick-cli

Derrick is an open-source AI coding agent for the terminal that isn't tied to any one model.
Use it with hosted models (OpenRouter, Groq, or any OpenAI-compatible provider) or local ones
(Ollama). Derrick asks before it changes files or runs commands, runs commands in a sandbox,
and can undo its changes to your project.

## Requirements

- Linux, or Windows through WSL2. macOS and native Windows aren't supported yet.
- Python 3.12 or later.
- [bubblewrap](https://github.com/containers/bubblewrap), so that Derrick can run commands
  (for example `sudo apt install bubblewrap`).
- A system keychain, such as GNOME Keyring or KWallet, to keep API keys. You can also give keys
  in environment variables instead.

## Install

```bash
uv tool install derrick-cli
derrick setup   # choose a provider and model, and save your API key
```

Then, in a project's folder, run `derrick`. `derrick doctor` finds out what's wrong.

See the [documentation](https://github.com/Sriram-murugesan/forge-engine#readme) for
everything else, including what Derrick protects and what it can't.

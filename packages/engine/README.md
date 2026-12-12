# derrick-engine

The agent runtime behind [Derrick](https://pypi.org/project/derrick-cli/), an open-source AI
coding agent that isn't tied to any one model. It talks to model providers, runs tools with
permission checks and a sandbox, keeps checkpoints so changes can be undone, and saves sessions.

Most people want the `derrick` command instead: `uv tool install derrick-cli`.

This package is released together with `derrick-cli`, and its Python interface isn't stable yet:
it may change in any release. It needs Linux (or Windows through WSL2) and Python 3.12 or later.
See the [documentation](https://github.com/Sriram-murugesan/forge-engine#readme).

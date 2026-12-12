# Technology Stack

Dependencies are added when first used, so that each one is there for a reason.

## In use

| Technology | Purpose | Why |
|---|---|---|
| Python 3.12+ | Engine | Strong AI ecosystem, async and typing |
| Pydantic | Contracts | Validates untrusted data and generates JSON Schema |
| OpenAI Python SDK | OpenRouter, Groq and other OpenAI-style APIs. Its own retries are turned off | Required by the specification |
| httpx | Ollama's native API | Async, with streaming |
| PyYAML | Config files | |
| keyring | API keys in the system's keychain | No plain-text fallback |
| python-dotenv | Reading keys left by versions before 1.0 | |
| SQLAlchemy, aiosqlite, SQLite | The audit log and sessions, and later memory | Required by the specification |
| Typer, Rich | CLI | Required by the specification |
| prompt_toolkit | The chat's input box and menus | Rich can't read keys |
| bubblewrap (system package) | Linux sandbox | Small, and needs no service or administrator rights |
| uv | Packages and workspace | One lockfile for all Python packages |
| Hatchling | Build backend | Standard, and used only when building |
| Pytest | Tests | |
| Ruff | Linting and formatting | Includes security rules |
| mypy (strict) | Type checking | |
| GitHub Actions | CI | |

uv and Hatchling were not in the original specification. Some packaging tool is needed.

The OpenAI SDK brings its own HTTP library, `httpx2`, so two similar ones are installed.

## Planned

| Technology | Purpose | Milestone |
|---|---|---|
| TypeScript, React, Vite, WXT | Browser extension | 7 |
| Chrome Manifest V3, Native Messaging | Extension and its link to the engine | 7 |
| Vitest | TypeScript tests | 7 |
| MCP client | External tools | 8 |

## Not used

**LangChain and LangGraph.** The agent loop is Derrick's core, so it must be under our control.

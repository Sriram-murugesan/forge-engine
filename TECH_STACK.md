# Technology Stack

Dependencies are added when first used, so that each one is there for a reason.

## In use

| Technology | Purpose | Why |
|---|---|---|
| Python 3.12+ | Engine | Strong AI ecosystem, async and typing |
| Pydantic | Contracts | Validates untrusted data and generates JSON Schema |
| uv | Packages and workspace | One lockfile for all Python packages |
| Hatchling | Build backend | Standard, and used only when building |
| Pytest | Tests | |
| Ruff | Linting and formatting | Includes security rules |
| mypy (strict) | Type checking | |
| GitHub Actions | CI | |

uv and Hatchling were not in the original specification. Some packaging tool is needed.

## Planned

| Technology | Purpose | Milestone |
|---|---|---|
| OpenAI Python SDK | OpenRouter and Groq. Its own retries are turned off | 2 |
| httpx | Ollama's native API | 2 |
| PyYAML, python-dotenv | Config files and API keys | 2 |
| bubblewrap (system package) | Linux sandbox | 4 |
| SQLAlchemy, aiosqlite, SQLite | Audit log, sessions and memory | 4 |
| Typer, Rich | CLI | 5 |
| TypeScript, React, Vite, WXT | Browser extension | 7 |
| Chrome Manifest V3, Native Messaging | Extension and its link to the engine | 7 |
| Vitest | TypeScript tests | 7 |
| MCP client | External tools | 8 |

## Not used

**LangChain and LangGraph.** The agent loop is Derrick's core, so it must be under our control.

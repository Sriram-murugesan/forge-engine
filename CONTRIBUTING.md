# Contributing

Everyone taking part is expected to follow the [code of conduct](CODE_OF_CONDUCT.md). To report a
security vulnerability, don't open an issue: see [SECURITY.md](SECURITY.md).

## Setup

Install [uv](https://docs.astral.sh/uv/), then:

```bash
uv sync
```

On Linux, also install [bubblewrap](https://github.com/containers/bubblewrap). Without it, the
sandbox tests are skipped.

## Checks

CI runs these, and all must pass:

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
```

To fix formatting: `uv run ruff check --fix . && uv run ruff format .`

## Rules

**Architecture**
- Follow the [dependency rules](ARCHITECTURE.md#dependency-rules). A test enforces them.
- Keep agent logic in the engine. Interfaces only send commands and show events.
- Discuss major changes or new dependencies in an issue first. Record decisions in
  [DECISIONS.md](DECISIONS.md).

**Security**
- Treat model output, files, web pages and extension messages as untrusted.
- Never run a tool except through `execution`.
- Never commit, log or include credentials in errors. Keep keys in your keychain or environment.
  Tests use a fake keychain (`tests/fake_keyring.py`), so never touch yours.

**Tests**
- [TESTING.md](TESTING.md) says what is tested, and where. Keep it up to date.
- Every change in behavior needs a test. Bug fixes need one that failed before the fix.
- Unit tests go in `tests/unit`. Tests that cross modules or processes go in
  `tests/integration`, and full user journeys in `tests/e2e`. Create these when needed.
- Tests must not call real model providers by default. To try one that you have configured:

  ```bash
  DERRICK_LIVE_MODEL=ollama/qwen3:4b uv run pytest -m live
  ```
- New providers must pass `tests/integration/test_providers.py`. Add a dialect for them.

**Documentation**
- Update it in the same change as the code. Guides for users are in `docs/`; how Derrick works
  inside is in ARCHITECTURE.md, and why, in DECISIONS.md.
- Add what users will notice to the Unreleased section of CHANGELOG.md.

## Releasing

`derrick-engine` and `derrick-cli` are released together, with the same version. Nothing is
published without the maintainer's approval. Before a release:

1. Set the same `version` in both `packages/*/pyproject.toml`, and the CLI's `derrick-engine==`
   pin to match. `tests/e2e/test_package.py` checks this.
2. Run every check above, and the live tests with a free model.
3. Build: `uv build --package derrick-engine -o dist && uv build --package derrick-cli -o dist`.
4. Look at what is in each file in `dist/`, and install it in a clean environment:
   `uv tool install --find-links dist derrick-cli`, then `derrick --version` and `derrick doctor`.
5. In CHANGELOG.md, give the Unreleased section the version and date. For the first release, remove
   the README's note that Derrick isn't on PyPI yet, replace the
   **[contact to be decided before release]** placeholder in CODE_OF_CONDUCT.md with a real private
   contact, turn on GitHub's private vulnerability reporting, which SECURITY.md relies on, and
   rename the GitHub repository to `derrick-cli`, which the links in the packages already use.
6. Publish the engine first, then the CLI, to TestPyPI and then PyPI.

## Pull requests

Keep each to one purpose, and explain what changed and why. Contributions are licensed under
[Apache-2.0](LICENSE).

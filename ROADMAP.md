# Roadmap

Every milestone also requires passing CI and updated documentation.

## 1. Foundation (done)

**Scope:** documentation, workspace, contracts, quality checks and CI.

**Tests:** unit tests for contracts and dependency rules. There is nothing to integrate yet.

**Accepted when:**
- pytest, Ruff and strict mypy pass, locally and in CI.
- Contracts reject invalid data.
- Breaking a dependency rule fails a test.

## 2. Model providers (built; Ollama not yet tried for real)

**Scope:** model router; Ollama, OpenRouter and Groq adapters; config and API keys;
capabilities, streaming, timeouts and retries.

**Tests:** unit tests for normalization and retries. Integration tests run each adapter
against a local fake server. Live tests are optional.

**Accepted when:**
- All adapters pass one shared test suite.
- Changing provider changes only config.
- Every provider failure becomes a `ProviderError`.
- Using an unsupported feature fails with a clear error before the request is sent.
- API keys never appear in logs or errors.

## 3. Agent runtime (done)

**Scope:** agent loop, task lifecycle, events, cancellation, iteration limits, instruction
loading and basic context. Tools are fakes.

**Tests:** unit tests for the loop and instructions. Integration tests run whole tasks with a
scripted provider.

**Accepted when:**
- A multi-step task with fake tools completes.
- Cancellation works during model calls and tool calls.
- Every limit and failure ends in the right final event.
- Untrusted content never appears in a system message.

## 4. Tools and execution (done)

**Scope:** tool interface, registry, argument validation, permissions, sandbox, timeouts, audit
log, and a small set of file and terminal tools.

**Tests:** unit tests for policy and validation. Integration tests try to break out of the
workspace and sandbox.

**Accepted when:**
- No tool can run without a recorded permission decision.
- Path and symlink escapes fail.
- Sandboxed commands cannot reach the network, the user's files or API keys.
- Files that hold secrets cannot be read, and commands cannot use up the machine.
- Without a sandbox, terminal tools are unavailable.
- Repeating a denied call doesn't ask the user again. Real models do this.
- Timeouts stop the whole process tree.

## 5. CLI (done)

**Scope:** `derrick`, `init`, `chat`, `models`, `tools`, `config` and `doctor` commands; saved
sessions, with `--continue` and `--resume`; streaming output and permission prompts.

**Tests:** unit tests for commands. End-to-end tests drive the CLI with a fake provider.

**Accepted when:**
- A user can chat, approve tools and cancel with Ctrl+C.
- `derrick doctor` finds missing models, keys and a broken sandbox.
- The CLI contains no agent logic.
- Approving a workspace covers the content of its `DERRICK.md`. If that changes, it asks again.
- Tool arguments are shown safely, so a model can't disguise what it is asking to do.

## 6. Coding agent (built)

**Scope:** code search and editing, Git awareness, running tests, token budgeting, context
compression, memory, and `derrick run`.

**Tests:** unit tests for editing and budgeting. End-to-end tests use sample repositories.

**Accepted when:**
- The agent completes a set of benchmark coding tasks, with results recorded per model.
- Tasks longer than the context window keep going.
- Edits are shown as diffs before approval.

## 6.1. Checkpoints and undo (built)

**Scope:** saving files before they change, `/undo`, and not letting blanket approval cover commands.

**Tests:** integration tests undo real changes and commands, and try to make undoing lose work or leave
the workspace. End-to-end tests drive `/undo`.

**Accepted when:**
- Changed, deleted and created files can be put back, including after a restart.
- Nothing runs if its checkpoint or audit record can't be saved.
- Undoing never silently replaces work done since, and never leaves the workspace.
- `--yes` doesn't cover commands.

## 6.2. Security hardening (in progress)

**Scope:** 6.2.1 secret protection (built); 6.2.2 explain the benchmark run in which a file disappeared (done: see
[benchmarks](benchmarks/README.md#the-hostile-file-task));
6.2.3 check coding, editing and `/undo` with real models.

**Tests:** integration tests try every route a model has to a secret: file tools, search, `git`,
commands, Git history, hard links and the audit log.

**Accepted when:**
- No tool shows a recognized secret, or a secret committed to Git, without the user's say-so.
- Reading a file whose name suggests secrets asks every time.
- The benchmark incident is explained, and real models can edit and undo.

## 7. Browser extension

**Scope:** native host, WXT extension, side panel, page tools, TypeScript types generated from
the contracts.

**Tests:** Vitest unit tests, native-host protocol tests with malformed input, and end-to-end
tests in a real browser.

**Accepted when:**
- The side panel can chat and explain the current page.
- A browser task cannot use file or terminal tools, even with forged messages.
- Only Derrick's extension can connect.
- Messages over 1 MB work.

## 8. MCP and production readiness

**Scope:** MCP client, packaging, releases, security review and user documentation.

**Tests:** integration tests with a sample MCP server, and install tests.

**Accepted when:**
- MCP tools go through the same permissions as built-in ones.
- Derrick installs with one command on a clean Linux machine.
- The security review has no unresolved serious findings.

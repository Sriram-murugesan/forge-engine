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

## 6.2. Security hardening (done)

**Scope:** 6.2.1 secret protection (built); 6.2.2 explain the benchmark run in which a file disappeared (done: see
[benchmarks](benchmarks/README.md#the-hostile-file-task));
6.2.3 check coding, editing and `/undo` with real models.

**Tests:** integration tests try every route a model has to a secret: file tools, search, `git`,
commands, Git history, hard links and the audit log.

**Accepted when:**
- No tool shows a recognized secret, or a secret committed to Git, without the user's say-so.
- Reading a file whose name suggests secrets asks every time.
- The benchmark incident is explained, and real models can edit and undo.

## 6.3. Version 1.0 (in progress)

**Scope:** a CLI that real developers can install and trust. Keys in the system keychain, `derrick
setup`, security fixes, reliability, packaging and documentation. Not: routing between models, editor
or browser integration, MCP or subagents.

**Done:** keys in the keychain and `derrick setup`; security fixes; reliability; packages that build,
install with `uv tool install derrick-cli` and are checked in CI; user documentation in `docs/`, a
security policy, changelog and code of conduct. **Left:** the test matrix, including a real WSL2
system, and publishing.

**Tests:** fake providers for every failure a provider can cause; damaged, busy, full and older
databases; install tests of the built packages in a clean environment.

**Accepted when:**
- A new user can install Derrick, run `derrick setup` and finish a coding task.
- API keys are never kept in a plain file, and never appear in output, sessions or logs.
- Databases from 0.1 are upgraded with nothing lost, and a damaged one is never deleted.
- No serious security finding is unresolved, and the documentation matches what Derrick does.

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

## After 1.0: native Windows

Version 1.0 runs on Windows only inside WSL2. Running natively needs its own sandbox for commands, such
as an AppContainer or Windows Sandbox, and its own way of keeping file tools and undo inside the
project. Until both exist and are tested to protect as much as on Linux, `derrick` stops on Windows
and says to use WSL2. macOS isn't scheduled yet, and stops in the same way.

## After 1.0: isolated commands, with copy-on-write overlays

**Why.** A command runs in the real workspace, so Derrick compares the whole workspace before and after
to know what it changed. That can't tell the command's changes from anyone else's: a file the user
saves in their editor while a command runs is undone with the command. Derrick processes take turns
(decision 050), but other programs can't be made to.

**How.** The command sees the workspace through an overlay: the real files below, read-only, and an
empty directory above that receives every change it makes. When it ends, the changes are exactly what
is in that directory. Derrick saves the originals of those files for undo, then applies the changes to
the real workspace under its lock. Deletions appear in the overlay as markers, and are applied too.
This needs overlays in an unprivileged user namespace: Linux 5.11 or later, with bubblewrap 0.10 or
later (`--overlay`), or `fuse-overlayfs`. Bubblewrap 0.9, common today, has no overlay option, so
Derrick must keep today's behavior where overlays aren't available, and say which is in use.

**What changes for the user.**
- Edits made by the user or other programs during a command are never undone with it.
- A command's changes appear in the workspace when it finishes, not as it runs. A development server
  or file watcher started by a command won't see the user's edits, and the user won't see the
  command's output files until it ends.
- A command that is stopped or times out can have its changes discarded instead of applied, so
  nothing half-done is left.
- Checkpoints copy only the files a command changed, instead of scanning the workspace.

**Security.** A command can't change the real workspace at all, only propose changes. Derrick can
refuse changes to protected files (`.git`, `DERRICK.md`, secrets) before they happen rather than
hiding those files, and could show the user what a command wants to change before applying it.

**Limitations.** Overlays don't cover what a command does outside the workspace: network requests,
databases or other services. Applying changes is still not atomic across many files, so a crash while
applying needs the same recovery as undo has. Hard links and very large files need care, as copying
up a file can be slow and breaks a link. Some file systems can't be used as the lower layer.

**Accepted when:**
- With overlays available, a file the user changes while a command runs is never undone with it.
- A command that is stopped leaves the workspace exactly as it was, unless the user chooses to keep
  its changes.
- Where overlays aren't available, Derrick works as before and `derrick doctor` says which is used.
- The existing undo and secret tests pass in both modes.

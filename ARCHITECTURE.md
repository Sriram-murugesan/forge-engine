# Architecture

`contracts`, `config`, `providers`, `instructions`, `context`, `events` and `runtime` exist
today. Everything else here is the design that later milestones implement; [ROADMAP.md](ROADMAP.md) says when.

## Overview

Derrick is a Python library with thin clients.

```text
CLI ───────────────────────────┐
                               ├─► runtime ─► model router ─► provider adapters
Extension ─► native host ──────┘      │
                                      └─► execution ─► permissions ─► tool ─► sandbox
```

The CLI and native host each run the engine inside their own process. There is no
background service. They share state through one SQLite database.

Interfaces send **commands** to the runtime and receive **events** from it. That is their
only way to run tasks:

| Direction | Types |
|---|---|
| Interface → runtime | `StartTask`, `CancelTask`, `ResolvePermission` |
| Runtime → interface | `TaskStarted`, `TextDelta`, `ToolCallRequested`, `PermissionRequested`, … |

## Modules

Each is a package in `derrick_engine`.

| Module | Responsible for | Not responsible for |
|---|---|---|
| `contracts` | Types shared by everything | Behavior |
| `config` | User settings and API keys | Workspace settings |
| `runtime` | Agent loop, task lifecycle, limits, cancellation | Running tools directly |
| `providers` | Model router and adapters; normalization, retries | Deciding what to ask |
| `instructions` | Loading and ranking trusted instructions | Untrusted content |
| `context` | Choosing what fits in the model's window | Saving anything |
| `sessions` | Saved conversation history | Long-lived facts |
| `memory` | Long-lived facts and their retrieval | Conversation history |
| `tools` | Registry: which tools exist | Running them |
| `permissions` | Deciding allow, deny or ask | Enforcing the decision |
| `execution` | The only path that runs tools; enforces permissions, timeouts and sandbox | Deciding policy |
| `events` | Delivering events to interfaces | Event types, which are contracts |

### Dependency rules

1. `contracts` imports only Pydantic, the standard library and itself.
2. A module imports another through its package (`derrick_engine.tools`), never its internals
   (`derrick_engine.tools.registry`).
3. No cycles between modules.
4. Only `providers` imports model libraries such as `openai`.
5. Only `instructions` creates a `SystemMessage`, so untrusted text can't end up in one.

`tests/unit/test_architecture.py` enforces these. Also, the engine never prints: in the
native host, stdout carries the protocol. Ruff enforces that.

## How a task runs

1. An interface sends `StartTask`. The host process checks it and creates an `AgentTask`,
   setting the origin itself.
2. The runtime builds the context and calls the model through the router.
3. If the model answers without calling a tool, the task completes.
4. Otherwise, for each tool call, `execution`:
   1. finds the tool and checks the arguments against its schema;
   2. asks `permissions`. If the answer is "ask", it emits `PermissionRequested` and waits
      for `ResolvePermission`;
   3. runs the tool with a timeout, sandboxed if it executes code;
   4. returns an `ExecutionResult`, whatever happened.
5. Results go back to the model and the loop continues, until the task finishes, reaches
   its limit or is cancelled.

Task states:

```text
pending ─► running ◄─► waiting_for_permission
              │
              ├─► completed
              ├─► failed
              └─► cancelled
```

Any unfinished task can also fail or be cancelled.

### Running out of road

| What happens | Result |
|---|---|
| The model's output is empty or unusable | Tried again, up to twice in a row |
| A tool fails or is denied | The model is told, and carries on |
| Tool calls were cut off by the output limit | Not run. The model is told to take smaller steps |
| The last allowed model call asks for tools | Not run, because the model would never see the results |
| Answer too long, blocked by the provider, or a limit reached | The task fails |
| Cancelled | The current model or tool call is stopped |
| A bug in a tool or Derrick | The task fails. Details go to the log, not to the interface |

Every task ends with exactly one `TaskCompleted`, `TaskFailed` or `TaskCancelled`.

### Sessions

Tasks in a session share a conversation, and run one at a time. Conversations are kept in memory
until Milestone 5. Until Milestone 6 manages context size, a very long one will eventually fail.

## Instructions

The system message combines these, with earlier ones taking priority:

1. Derrick's own, in `instructions/core.md`.
2. The user's, in `~/.config/derrick/instructions.md`.
3. The workspace's, in `DERRICK.md`, if the user has approved that workspace.

Agent-specific and task-specific instructions will be added when there is more than one kind of
agent.

## Calling models

`create_router(config, api_keys)` builds a `ModelRouter`, the only way the engine calls models.
The router:

1. finds the provider;
2. checks that the model supports tools or structured output, if the request needs them, so
   that unsupported requests are never sent;
3. streams the response, retrying temporary failures until the first item arrives.

| Provider | API | Where capabilities come from |
|---|---|---|
| Ollama | Native | Ollama reports them per model |
| OpenRouter | OpenAI-style | Its model list |
| Groq | OpenAI-style | Context size from its model list. Tools assumed, as its docs say all models support them. Structured output must be enabled in config |
| Any other | OpenAI-style | Config only |

Config can correct any of these for a model. Adapters turn every failure into a
`ProviderError`. Models' reasoning text is ignored for now.

## Contracts

In `derrick_engine.contracts`. Unknown fields are rejected, and objects are immutable.

| Contract | Purpose | Key decisions |
|---|---|---|
| `ModelProvider` | Adapter interface | Async and streaming. Adapters never retry |
| `ModelCapabilities` | What a model supports | Per model. Unsupported unless claimed |
| `ModelResponse` | A normalized answer | Tool calls are only ever complete |
| `ToolDefinition` | Describes a tool | Permissions must be stated, even if none |
| `ToolCall` | A model's request | Arguments stay raw until parsed, as models emit bad JSON |
| `AgentTask` | A unit of work | Illegal state changes raise an error |
| `AgentEvent` | Progress report | Ordered by `sequence`, not by time |
| `AgentCommand` | Request from an interface | Cannot claim an origin |
| `ToolExecutor` | Runs tools for the runtime | Implemented in Milestone 4 |
| `ExecutionResult` | A tool's outcome | Output is always marked untrusted |

The interface for individual tools is defined in Milestone 4, with the code that runs them.

### Versioning

Commands and events carry `schema_version`. Because unknown fields are rejected, *any*
change to a serialized field needs a new version. The native host and extension
must agree on a version when they connect. Until Milestone 7 only Python uses these types,
so they can change freely.

Pydantic models are the source of truth. In Milestone 7, TypeScript types are generated from
their JSON Schema.

## Security

### What is trusted

| Source | Trusted? |
|---|---|
| Derrick's built-in instructions, the user's config and prompts | Yes |
| Instruction files in a workspace | Only after the user approves that workspace |
| Model output | No |
| File contents, web pages, tool output, MCP servers | No |
| Messages from the extension | No |

### Threats and defenses

| Threat | Defense |
|---|---|
| **Prompt injection:** content tells the model to do harm | Untrusted content never enters the system message. This does not stop injection, so permissions and the sandbox must hold even if the model is fully compromised. In a live test, `gpt-oss-20b` obeyed an instruction in a file and tried to delete another one |
| **Dangerous commands** | Permission check, then sandbox. No sandbox, no terminal tools |
| **Web page reaches the terminal** through the extension | The host limits browser tasks to browser-safe tools, whatever the client asks for |
| **Escaping the workspace** by `..` or symlinks | Resolve real paths and check them when opening the file |
| **Stealing secrets** | The sandbox sees no home directory or API keys. Secrets are kept out of logs, errors and events. Keys are only sent over HTTPS or to this machine |
| **Malicious repository** changes a provider's URL to collect keys | Config and `.env` are never read from the workspace |
| **Sending data out** | No network in the sandbox by default. Network tools need permission |
| **Other extensions** contacting the host | The native host manifest allows only Derrick's extension ID |
| **Runaway tasks** | Iteration limits, timeouts and cancellation |
| **Approval fatigue** | Requests show the exact action. "Allow for session" covers only that tool and permission |

### Sandbox

Bubblewrap on Linux, sharing only the workspace and the system paths needed to run programs.
If it isn't available, tools that run code stay disabled. macOS and Windows
therefore have no terminal tools until a sandbox is added for them.

Some Linux systems restrict the user namespaces bubblewrap needs, so `derrick doctor` must test
that it really works, not just that it is installed.

## Risks

### Bottlenecks

- **Context size.** Small local models fill up quickly. Tool output is truncated and marked
  as such; budgeting and compression come in Milestone 6.
- **SQLite writes.** Two processes may write at once. Use WAL mode, a busy timeout and short
  transactions.
- **Event volume.** Streaming can outrun a slow interface. Waiting text is merged into one
  event, and nothing is dropped.

### Circular dependencies

The likeliest are `runtime` ↔ `execution` and `execution` ↔ `permissions`. Both are avoided
by passing dependencies in at startup, and by keeping shared types in `contracts`.

### Interface communication

- Chrome limits a message *from* the native host to 1 MB, so large ones must be split.
- Chrome ends the native host when its connection closes. Tasks are then cancelled, and the
  extension must reconnect cleanly.
- Manifest V3 stops idle service workers, so the extension cannot keep state in memory alone.
- A permission request may never be answered. It must be cancellable.

### Provider compatibility

- Tool calling, structured output and streaming vary by *model*, even within OpenRouter.
- Ollama's OpenAI-compatible API can't set the context size per request, so long prompts may
  be cut silently. Derrick uses Ollama's native API.
- Models emit malformed JSON and invent tool names. The model gets the error and can try again,
  within the iteration limit.
- Retrying is only safe before any text has been shown to the user.

### Testing

- Model output varies. Tests use a scripted fake provider; CI never calls a real one.
- Adapters are tested against recorded responses, plus optional live tests.
- Sandbox tests need real Linux support, and must not silently skip in CI.
- The browser extension needs end-to-end tests in a real browser.

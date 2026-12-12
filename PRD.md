# Product Requirements

## Vision

Derrick is a general-purpose AI agent runtime. It gives developers selected capabilities of
tools like Claude Code, using open-weight models of their choice, running locally or hosted.

## Problem

Many agent tools are tied to one model vendor or one interface. Developers who want to use
open-weight models must deal with inconsistent tool calling, streaming and context limits,
and decide for themselves how to let a model run commands safely.

## Users

- **Developers** who want a coding agent in the terminal, on models they choose.
- **Browser users** who want help understanding pages, documentation and code.
- **Integrators** who want to embed an agent runtime in their own Python program.

## Principles

1. **Model independence.** Changing provider is configuration, not code.
2. **One runtime.** Every interface uses the same agent loop.
3. **Explicit permission.** The model proposes actions; policy and the user decide.
4. **Local first.** Data stays on the user's machine, apart from what is sent to the model
   provider they choose and to tools they allow.
5. **Observable.** Everything the agent does is reported as an event.
6. **Extensible.** Tools and providers can be added without changing the runtime.

## Requirements

| ID | Requirement | Milestone |
|---|---|---|
| R1 | Use Ollama, OpenRouter and Groq models through one interface | 2 |
| R2 | Adapt to what each model supports, with a clear error where it can't | 2 |
| R3 | Run multi-step tasks with limits, cancellation and error recovery | 3 |
| R4 | Load trusted Markdown instructions, with defined priority | 3 |
| R5 | Register tools dynamically, with schemas and permissions | 4 |
| R6 | Never run a tool without validation and a permission check | 4 |
| R7 | Run terminal commands only inside a sandbox | 4 |
| R8 | Keep an audit log of tool use | 4 |
| R9 | Offer a terminal interface | 5 |
| R10 | Save session history | 5 |
| R11 | Read, search and edit code in a workspace | 6 |
| R12 | Remember facts across sessions, and fit long tasks into the context window | 6 |
| R13 | Offer a browser side panel that uses the local runtime | 7 |
| R14 | Connect to MCP servers | 8 |

Commands: `derrick`, `derrick setup`, `derrick chat`, `derrick models list`,
`derrick models use`, `derrick tools list`, `derrick sessions list`, `derrick config`, `derrick doctor` and
`derrick --resume`. Later: `derrick run`.

Planned browser features: side panel, page understanding, selected-text explanation,
documentation summaries, code extraction, web research and browser tools.

## Non-goals

- Training or hosting models.
- A hosted multi-user service. Optional cloud connectivity may come later.
- Building on LangChain or LangGraph.
- Protection against a malicious user of the same machine account.

## Success criteria

- Switching provider needs no code change.
- A new tool or provider needs no change to the runtime.
- No tool runs without a recorded permission decision.
- The CLI and extension contain no agent loop.

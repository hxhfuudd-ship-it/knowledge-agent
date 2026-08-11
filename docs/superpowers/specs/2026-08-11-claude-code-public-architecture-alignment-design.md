# Claude Code Public Architecture Alignment Design

- Date: 2026-08-11
- Status: Design approved in discussion; written specification awaiting owner review; implementation not started
- Scope: Internal architecture, naming, module boundaries, runtime path, extensions, and evaluations
- Compatibility: Preserve the existing SQLite schema, REST API, SSE contract, and desktop capabilities/workflow during migration; the activity timeline may change when fabricated frontend steps are removed

## 1. Decision

The project will align its architecture and terminology with the concepts publicly documented and exposed by Claude Code without claiming access to Claude Code's private runtime source code.

The project will:

- Keep the OpenAI Agents SDK as a private implementation detail of the production Agent runtime.
- Maintain exactly one production Agent loop.
- Move the original custom ReAct implementation into `legacy/` and remove it from production and live-evaluation paths.
- Replace the ambiguous `src/harness/` name with explicit evaluation packages under `src/evals/`.
- Use clear public terms such as Agent, runtime, session, transcript, run, tool, permission, sandbox, skill, hook, command, plugin, subagent, MCP, worktree, checkpoint, and telemetry.
- Preserve current external contracts with compatibility adapters while internal modules move.
- Create reserved extension directories requested by the product owner, but give each a documented boundary rather than fake implementations.

The project will not:

- Pretend that locally chosen class names are Claude Code's private internal names.
- Copy coding-agent-only features into the business Agent runtime when they have no real behavior.
- Keep two production model-tool loops.
- Create empty abstractions solely to make the repository look complete.
- Break existing clients or rewrite the database as part of this architecture migration.

## 2. Source grounding

The referenced public repository is:

- <https://github.com/anthropics/claude-code>

The public source review was performed on August 11, 2026 at commit `54cc51a08a5d3900e5abd02ad75a2ce46f3f008c` so later repository changes do not silently alter the basis of this design.

The repository exposes product documentation, changelogs, settings examples, commands, agents, skills, hooks, MCP configuration, plugins, and plugin structure. It does not expose the complete Claude Code core Agent-loop source tree. Consequently, this design aligns with public concepts and extension names rather than inventing private implementation details.

The public Claude Code plugin structure is used as a naming reference:

```text
plugin-name/
├── .claude-plugin/
│   └── plugin.json
├── commands/
├── agents/
├── skills/
├── hooks/
├── .mcp.json
└── README.md
```

This project will initially use a generic `plugin.json`. It will support `.claude-plugin/plugin.json` only after implementing and testing real format compatibility.

## 3. Canonical terminology

| Term | Meaning in this project |
|---|---|
| Agent | Instructions, model configuration, tools, and runtime behavior for one role |
| Runtime | The single entry point that executes the model-tool loop |
| Session | A durable conversation that can be reopened and continued |
| Transcript | Ordered durable conversational history used to continue a Session |
| Run | One execution attempt triggered by a user message |
| Tool | An atomic capability selected by the model |
| Command | An instruction or workflow explicitly invoked by the user rather than autonomously selected as a Tool |
| Permission | An `allow`, `ask`, or `deny` decision before an operation |
| Sandbox | The enforced execution boundary applied to a tool or process |
| Skill | On-demand instructions and workflow guidance for a task class |
| Hook | A deterministic lifecycle extension point |
| Agent definition | A reusable role definition with its own instructions and allowed capabilities |
| Subagent | A separately executed Agent instance with an isolated context |
| Plugin | A package containing commands, agents, skills, hooks, or MCP configuration |
| MCP | The protocol boundary for external tools, resources, and prompts |
| Worktree | An isolated source workspace associated with an Agent task |
| Checkpoint | Serializable state needed to resume a paused Run safely |
| Telemetry | Trace, spans, usage, latency, and error observations |
| Eval | A reproducible check of final results, trajectories, retrieval, or response quality |

In this document, `Harness` is a project-local explanatory umbrella for the machinery around the model: runtime, context, tools, permissions, sandbox, extensions, persistence, telemetry, and evals. It is not asserted to be Claude Code's private internal name and will not become a package or class name.

## 4. Current problems being corrected

The current repository has accumulated multiple architecture generations:

1. `src/api/runtime.py` runs the current OpenAI Agents SDK path.
2. `src/agent/core.py` retains a separate custom ReAct loop.
3. `src/llm/` supports the legacy loop but is not the primary desktop runtime path.
4. `src/harness/` is an evaluation runner rather than the production Agent harness.
5. `src/eval/` and `src/harness/` overlap conceptually.
6. Python Skills and filesystem `SKILL.md` files duplicate responsibility.
7. Memory, MCP, and multi-Agent modules are presented alongside production capabilities even when they are not connected to the default runtime.
8. The frontend synthesizes generic lifecycle steps in addition to consuming backend events.
9. Runtime, skill matching, tool bridging, source parsing, artifact parsing, approval handling, and tracing are concentrated in one large module.

The migration must make the active production path obvious without deleting unrelated user work.

## 5. Target repository structure

```text
knowledge-agent/
├── src/
│   ├── agent/
│   │   ├── runtime.py
│   │   ├── instructions.py
│   │   └── tool_adapter.py
│   │
│   ├── sessions/
│   │   ├── store.py
│   │   └── transcript.py
│   │
│   ├── runs/
│   │   ├── service.py
│   │   ├── events.py
│   │   └── permission_requests.py
│   │
│   ├── tools/
│   ├── permissions/
│   ├── sandbox/
│   ├── skills/
│   ├── hooks/
│   ├── commands/
│   ├── plugins/
│   ├── subagents/
│   ├── worktrees/
│   ├── mcp/
│   ├── memory/
│   ├── rag/
│   ├── telemetry/
│   ├── evals/
│   │   ├── trajectory/
│   │   ├── retrieval/
│   │   └── response/
│   └── api/
│       ├── app.py
│       ├── attachments.py
│       ├── schemas.py
│       └── server.py
│
├── plugins/
│   └── README.md
├── skills/
│   └── <skill-name>/SKILL.md
├── frontend/
├── legacy/
│   ├── agent/
│   ├── llm/
│   └── streamlit/
└── tests/
```

Reserved packages such as `hooks`, `plugins`, `subagents`, `commands`, and `worktrees` will contain an `__init__.py` and a concise README that defines their scope and current integration status. They will not contain unused managers or placeholder execution logic.

The two similar Agent-related names have distinct purposes:

- `src/agent/` contains the one primary production runtime.
- `src/subagents/` is the reserved internal boundary for separately executed Agent instances.
- `plugins/*/agents/` contains public plugin Agent definitions, matching Claude Code's documented plugin directory name.

### 5.1 Public extension package layout

```text
plugins/
└── plugin-name/
    ├── plugin.json
    ├── commands/
    ├── agents/
    ├── skills/
    ├── hooks/
    ├── .mcp.json
    └── README.md
```

The runtime package `src/plugins/` is responsible for future discovery, validation, and loading. The top-level `plugins/` directory contains installable or bundled plugin content.

## 6. Module boundaries

### 6.1 `src/agent/`

Owns the single production Agent runtime boundary.

- Defines the project-owned `AgentRuntime` interface.
- Contains the OpenAI Agents SDK adapter.
- Builds the Agent's instructions and tool adapters.
- Normalizes SDK output into project-owned Run events.
- Is the only production package allowed to import `agents.Agent`, `Runner`, `RunState`, `FunctionTool`, or other OpenAI Agents SDK runtime types.

It does not own HTTP, database persistence, background scheduling, frontend state, or business-tool implementations.

### 6.2 `src/runs/`

Owns application-level execution attempts.

- Creates, dispatches, cancels, retries, and recovers Runs.
- Collects Session context before invoking `AgentRuntime`.
- Persists normalized events before they are published.
- Coordinates permission decisions and checkpoint resume.
- Never directly calls a model or implements a model-tool loop.

### 6.3 `src/sessions/`

Owns durable conversation state.

- Stores Sessions and Transcript entries.
- Provides ordered context to Runs.
- Maps the current external `thread` representation to the internal Session domain model.
- Keeps current SQLite table names during the compatibility phase.

### 6.4 `src/tools/`, `src/permissions/`, and `src/sandbox/`

- `tools` contains actual atomic capabilities and their schemas.
- `permissions` is the sole authority that resolves an operation to `allow`, `ask`, or `deny` from policy, saved user decisions, hook output, and sandbox capability.
- `sandbox` enforces concrete process, filesystem, or resource boundaries.

Tool schema describes how to invoke an operation. Permission describes whether it may run. Sandbox limits what the operation can actually do. `RunService` coordinates and persists permission requests but does not independently decide them.

### 6.5 `src/skills/`

Owns runtime Skill discovery and loading. `src/skills/` is the Python loader package; the top-level `skills/<name>/SKILL.md` content directory is the canonical source for Skill name, description, allowed tools, matching metadata, and instructions. The loader produces an immutable `SkillDefinition` consumed by the Runtime. Existing Python Skill classes are temporary compatibility adapters; missing matching metadata will first move into `SKILL.md`, after which the duplicate classes and `runtime_mapping` fields are removed. Generated indexes or caches are derived artifacts and are never edited as sources of truth.

### 6.6 `src/telemetry/`

Owns trace IDs, spans, duration, usage, and tool-error observations. It does not decide application behavior.

### 6.7 `src/api/`

Owns transport only:

- REST and SSE endpoints
- Request and response schemas
- HTTP error translation
- Attachment download responses

It does not own Agent execution logic.

### 6.8 Reserved extension packages

- `hooks` contains deterministic lifecycle extensions once a hook is connected to a real lifecycle event.
- `commands` contains user-invoked instructions or workflows. A Command may perform a deterministic local operation or start a prompt workflow, but it is not autonomously selected as a Tool.
- `plugins` will discover and validate plugin packages only after a real loader is implemented.
- `subagents` will own separately executed Agent instances and isolated context; it will not imply automatic delegation.
- `worktrees` will own isolated source workspaces only when worktree execution is implemented.

Until those integrations exist, each reserved package documents its status and exports no pretend runtime behavior.

## 7. Single production runtime path

```text
React / Electron
       ↓
FastAPI
       ↓
RunService
       ↓
AgentRuntime
       ↓
OpenAI Agents SDK Runner
       ↓
Model ↔ Project Tools
```

The OpenAI Agents SDK remains an internal runtime dependency. Application modules depend on the project-owned `AgentRuntime` interface, not directly on SDK types.

The target interface preserves the current product behavior through one streaming operation:

```python
class AgentRuntime(Protocol):
    def stream(..., resume_state=..., cancel_requested=...): ...
```

Resume state is supplied to the same operation rather than creating a second execution path. Cancellation remains owned by `RunService` and reaches the Runtime as a Run-scoped cooperative signal. The exact Python signature will be chosen during implementation to preserve current tests and avoid speculative abstractions.

## 8. Session, Transcript, and Run model

```text
Session
├── Transcript
│   ├── UserMessage
│   ├── AssistantMessage
│   └── SystemMessage
└── Runs
    ├── Events
    │   ├── ToolCall
    │   └── ToolResult
    ├── PermissionRequests
    ├── Sources
    ├── Artifacts
    └── Checkpoint
```

Compatibility mapping:

| Existing external/storage term | Internal domain term |
|---|---|
| thread | Session |
| message | Transcript entry |
| run | Run |
| event | RunEvent |
| approval | PermissionRequest |
| artifact | Artifact |

Database tables and REST payloads retain existing names until a separately versioned migration is approved.

### 8.1 Facts and projections

- Stored messages are the source of truth for durable conversational history supplied to later Runs.
- RunEvents are the source of truth for execution facts such as deltas, tool calls/results, permission activity, sources, artifacts, traces, and terminal status.
- A user message is committed when its Run is created.
- Exactly one assistant transcript entry is committed when the Run reaches a terminal state: the final response for `completed`, or the existing standardized user-visible terminal summary plus status/error metadata for `failed` and `cancelled`. These terminal entries remain in later Session context during this compatibility migration. Partial `message.delta` events remain RunEvents and are not added to future model context.
- Tool calls and results are not duplicated into message storage during this migration. A future context assembler may project selected RunEvents into model input only under a separately tested design.
- A retry creates a new Run that reuses the original `trigger_message_id`; it does not insert a duplicate user message.

## 9. Run lifecycle and durability

Internal states:

```text
queued
running
waiting_for_permission
completed
failed
cancelled
```

Compatibility mappings preserve both current storage and transport names:

| Layer | Waiting state |
|---|---|
| Internal domain | `waiting_for_permission` |
| Existing SQLite storage | `requires_action` |
| Existing REST/frontend contract | `waiting_approval` |

Normal state transitions:

```text
queued → running | cancelled
running → waiting_for_permission
running → completed | failed | cancelled
waiting_for_permission → queued | cancelled
queued (after all permission decisions) → running
```

Approval and rejection both record a Permission decision. When every pending request has a decision, the same Run returns to `queued` and resumes from its Checkpoint; a rejection is returned to the model as a denied tool result rather than replaying the prompt. Retries create a new Run linked with `retry_of_run_id`; they never rewrite the historical Run.

The required storage already exists in the current schema: `runs.retry_of_run_id`, `runs.runtime_state_json`, integer `events.id`, `approvals`, and message-to-Run links. This refactor must not add, rename, or drop SQLite tables or columns. Existing compatibility initialization remains unchanged. If implementation discovers that a requirement cannot be represented by the current schema, that requirement stops and returns for a separately approved, versioned migration.

### 9.1 Persist-before-publish

Every durable Run event must be stored before SSE publishes it:

```text
Runtime event → Store append → SSE publish → Frontend reduce
```

Stable event IDs support reconnection and deduplication.

All public Run events returned by the current events REST endpoint or SSE stream are durable rows in the existing `events` table, including `message.delta` and `trace.updated`. The integer event row ID is the cursor. Reconnection sends `after=<id>` and/or `Last-Event-ID`; when both are present, the greater valid integer is authoritative. The server returns only rows with larger IDs in ascending order. The frontend reduces each event ID at most once. SSE keep-alive comments and connection state are transport-only and are neither stored nor rendered as Run activity.

### 9.2 Permission pause and resume

```text
Tool Call
   ↓
PreToolUse Hook
   ↓
PermissionService decision
   ├── allow → execute
   ├── deny  → return denial result
   └── ask   → save Checkpoint and pause
```

After a user decision, the system persists the decision, restores the serialized Run state, and resumes from the interruption. It must not rerun the original prompt and replay prior side effects.

`PermissionService` is the final decision authority. The order is explicit:

1. Sandbox impossibility and hard-deny policy cannot be overridden.
2. A `PreToolUse` hook may modify input or recommend `allow`, `ask`, or `deny`; modified input is evaluated again from step 1.
3. Saved user decisions, tool policy, and hook output are combined. A hook may tighten a decision. A `PermissionRequest` hook may resolve an otherwise `ask` decision, but cannot weaken a hard deny or sandbox boundary.
4. An unresolved `ask` becomes a persisted PermissionRequest and requires a user decision.
5. `RunService` stores the request/decision and resumes the Run; it does not create a competing policy decision.

### 9.3 Restart behavior

- Queued Runs may be redispatched.
- Running Runs without a safe Checkpoint are marked `failed` with an interruption reason rather than introducing another state or replaying side effects.
- Runs waiting for permission remain resumable from their Checkpoint.
- Cancellation is cooperative and scoped to the target Run.

## 10. Hooks, events, and frontend behavior

Hook names follow publicly documented Claude Code lifecycle terminology where the behavior matches:

```text
SessionStart
UserPromptSubmit
PreToolUse
PermissionRequest
PostToolUse
SubagentStart
SubagentStop
Stop
SessionEnd
```

Hooks are internal extension points and may recommend allow/ask/deny decisions, modify permitted inputs, or observe behavior. They operate through `PermissionService` and cannot bypass hard-deny policy or sandbox boundaries. Durable Run events are facts and remain separate.

Existing public SSE event names remain compatible during the migration, including current names such as:

```text
run.status
skill.selected
tool.started
tool.completed
tool.failed
tool.cancelled
approval.required
approval.resolved
source.added
artifact.created
trace.updated
message.delta
message.completed
run.completed
run.failed
run.cancelled
```

Internally, the domain may use `PermissionRequest`; compatibility mapping continues to emit `approval.required` and `approval.resolved` until a versioned API change is approved.

The frontend will stop synthesizing generic lifecycle steps such as "分析任务" and "生成回答". Every semantic Run step must be a deterministic projection of one or more durable backend events and use their event IDs for identity; replaying the same ordered event log must reproduce the same steps. This intentionally changes the activity panel's presentation while preserving desktop capabilities and workflow. It must not expose private model chain-of-thought.

## 11. Legacy isolation

The original custom loop and optional Streamlit surface move under `legacy/`:

```text
legacy/
├── agent/core.py
├── llm/
└── streamlit/
```

Production modules, API routes, desktop startup, first-party commands, and live evaluations must not import from `legacy/`. No command or packaged entry point may execute the legacy ReAct loop. If a temporary Streamlit entry point remains runnable, it must forward to the production API or `AgentRuntime`; the archived ReAct source itself has no executable entry point and is excluded from product packaging.

## 12. Evaluation alignment

The current `src/harness/` and `src/eval/` responsibilities consolidate under:

```text
src/evals/
├── trajectory/
├── retrieval/
└── response/
```

- Trajectory evaluations check required tools, forbidden tools, order, limits, permissions, sources, artifacts, latency, and final outcome.
- Retrieval evaluations check index and retrieval quality.
- Response evaluations check grounding and answer quality.
- Live evaluations invoke the same production `AgentRuntime` path used by the desktop application.
- Scripted tests may use a fake Runtime implementation, but they must satisfy the same public interface.

## 13. Migration sequence

1. Capture and run the current backend, frontend, Electron, and build baselines.
2. Add target packages and documented reserved extension directories.
3. Introduce compatibility imports so modules can move incrementally.
4. Move the production Runtime into `src/agent/runtime.py`.
5. Move Run orchestration into `src/runs/` and Session persistence into `src/sessions/` without changing storage contracts.
6. Extract permissions, sandbox boundaries, and telemetry only where real behavior already exists.
7. Consolidate evaluations under `src/evals/` and route live evaluations through production Runtime.
8. Move legacy Agent, LLM adapters, and Streamlit entry points under `legacy/`.
9. Remove frontend-generated lifecycle steps and consume canonical backend events.
10. Update README, development documentation, and architecture diagrams to match the actual code.
11. Remove temporary compatibility imports after all first-party consumers and tests use canonical paths.

Each phase must leave the application runnable and testable.

## 14. Architecture enforcement

Automated checks will enforce these dependency directions:

```text
API          → Runs / Sessions
Runs         → AgentRuntime / Sessions / Permissions
AgentRuntime → Tools / Skills / Permissions / Telemetry
Tools        ↛ API / Frontend
Evals        → public AgentRuntime interface
Production   ↛ Legacy
Frontend     ↛ fabricated backend lifecycle events
```

Additional invariants:

- Production code has one Agent loop.
- Only `src/agent/` imports OpenAI Agents SDK runtime types.
- Run retries create new attempts.
- Permission resume uses Checkpoint state.
- Durable events are persisted before publication.
- SSE reconnection is idempotent.
- Reserved extension packages document their status and boundaries.

## 15. Verification and acceptance criteria

The refactor is complete only when all of the following hold:

- A new developer can find the sole production entry point at `src/agent/runtime.py`.
- No production module imports the legacy ReAct Agent.
- The OpenAI Agents SDK is private to the Agent runtime layer.
- Session, Transcript, Run, Permission, Tool, Skill, Hook, Command, Plugin, and Eval have unambiguous meanings.
- The existing SQLite database opens without adding, renaming, or dropping tables or columns, and without data loss.
- Existing REST and SSE clients continue to work.
- The desktop application starts, sends a prompt, streams output, handles approval, cancels, retries, and reopens history; the activity panel may contain fewer, backend-grounded steps.
- Frontend activity reflects backend events instead of fabricated generic steps.
- Live evaluations use the production Runtime.
- README and architecture documentation match the code.
- No unrelated user changes are overwritten or reformatted.

Required verification includes:

```text
Python compile checks
Ruff
Full pytest suite
Frontend Vitest suite
Electron tests
TypeScript typecheck
Vite production build
git diff --check
```

## 16. Risks and mitigations

### Import churn

Moving modules can create broad breakage. Use incremental moves and compatibility imports, then remove compatibility only after first-party callers migrate.

### Database and API drift

Internal terminology changes must not leak into the current external contract. Preserve table names and payload normalization until a separately approved versioned migration.

### Duplicate runtime behavior

Keeping legacy behavior available for compatibility can accidentally preserve two production paths. Enforce a production-to-legacy import prohibition and update live evaluations early.

### Empty standard-looking modules

Reserved directories can mislead readers. Each README must state whether the capability is active, planned, or unsupported; no fake execution implementation is permitted.

### Frontend regression

Removing synthetic steps may change perceived activity. Add canonical backend events and UI contract tests before deleting frontend synthesis.

### Scope expansion

This migration aligns existing responsibilities. It does not implement a full Claude Code-compatible plugin runtime, general-purpose shell agent, automatic subagent orchestration, or worktree execution system. Those require separate approved designs.

## 17. Final design summary

The repository will expose one understandable production path:

```text
Surface → API → RunService → AgentRuntime → SDK Runner → Model / Tools
```

Everything else has a precise supporting role:

```text
Sessions / Transcript  durable context
Permissions / Sandbox authorization and execution boundary
Skills / Hooks / MCP   extension inputs
Commands / Plugins     user and packaging extensions
Subagents / Worktrees  reserved execution extensions
Telemetry              observation
Evals                  verification
Legacy                 isolated historical implementation
```

The result follows Claude Code's public vocabulary and extension concepts while remaining honest about what is implemented, preserving current product contracts, and avoiding a second Agent loop.

# Standard Agent Harness and Benchmark Lab Design

- Date: 2026-08-14
- Status: Direction approved; written specification awaiting user review
- Scope: Production Harness core, durable execution protocol, capability system, safety boundaries, recovery, observability, and Benchmark Lab
- Migration rule: Every phase must leave the existing Electron application runnable and its verified behavior intact

## 1. Decision

Knowledge Agent will become a project-owned, production-grade reference Harness whose knowledge/data behavior is supplied through explicit host capabilities and Plugins rather than embedded into the Harness core.

The project will not claim to reproduce any vendor's private implementation. It will align with the public contracts and engineering patterns that converge across Codex, Claude Code, Pi, the OpenAI Agents SDK, and modern evaluation systems:

- durable `Thread -> Turn -> Item -> Event` semantics;
- a project-owned Agent Harness and lifecycle state machine;
- explicit model, tool, policy, approval, sandbox, capability, persistence, and trace boundaries;
- resumable approval and failure behavior;
- immutable execution snapshots;
- deterministic replay and benchmark-driven regression gates.

The current application is not discarded. Electron/React, FastAPI, SQLite, SSE, Tools, Skills, Plugins, approvals, RAG, artifacts, and existing evaluations remain valuable production behavior. The migration organizes these capabilities behind one authoritative Harness instead of rebuilding them as a second system.

## 2. What “standard” means

There is no universal directory tree or mandatory `AgentHarness` class shared by every vendor. For this project, “standard” means the following properties are observable and testable:

1. A single component owns execution lifecycle and state transitions.
2. Domain code does not depend on a model vendor SDK.
3. Tool schema, policy decision, user approval, and sandbox enforcement are separate concerns.
4. Each execution freezes the exact model, prompt, Plugin, Skill, Tool, policy, and sandbox configuration it used.
5. Events are durable before the UI receives them and can reconstruct the same state after restart.
6. Approval, cancellation, retry, timeout, crash recovery, and non-idempotent tool behavior have explicit semantics.
7. A deterministic fake model can exercise the complete Harness without network access.
8. Benchmarks evaluate both the final answer and the execution trajectory.
9. Unimplemented capabilities are named as future work, not represented by empty managers or fabricated UI data.

## 3. Current baseline

The current production path is:

```text
Electron / React
        -> FastAPI
        -> RunService
        -> AgentRuntime / OpenAIAgentsRuntime
        -> OpenAI Agents SDK Runner
        -> Model and Tools
```

The repository already has meaningful production behavior:

- durable Threads, Messages, Runs, Events, approvals, artifacts, and Plugin settings in SQLite;
- queued, running, approval-paused, completed, failed, and cancelled execution states;
- persisted SSE events with reconnect cursors;
- approval pause/resume and process restart recovery;
- Tool, Skill, Plugin, RAG, attachment, and artifact support;
- Electron/React product UI and a Plugin Center;
- trajectory, retrieval, and grounded-response evaluations.

The structural problem is responsibility concentration and scattering:

- `src/agent/runtime.py` combines SDK adaptation, Skill routing, Tool bridging, approval checkpoint handling, event normalization, source/artifact projection, and trace assembly.
- `src/runs/service.py` combines dispatch, context assembly, cancellation, recovery, approval resume, and durable event reduction.
- `src/sessions/store.py` owns every persistence aggregate and lifecycle transition.
- `src/api/app.py` acts as both HTTP transport and an implicit composition root.
- `src/permissions/` currently combines part of policy and approval semantics, while `src/sandbox/` does not yet enforce a shared boundary.

Observed baseline on 2026-08-14 at Git commit `5156b4ea46fb` with 112 dirty/untracked worktree entries:

- `.venv/bin/python` 3.12.13, command `PYTHON=.venv/bin/python ./scripts/test.sh`: `137 passed, 1 skipped`.
- Node 24.14.0 / npm 11.9.0, command `npm test`: React/Vitest `78 passed`; Electron/Node `7 passed`.
- The default `scripts/test.sh` currently selects macOS system Python 3.9.6 when `PYTHON` is not set and fails during test collection. The project already contains Python 3.12.13 in `.venv` and declares Python 3.12 in `pyproject.toml`; launcher selection must be corrected before architectural migration.
- The current GitHub Actions workflow selects Python 3.11 although the project declares 3.12, invokes a Make target that expects `.venv`, and does not install frontend dependencies before the frontend gate. CI must be repaired before it can be treated as evidence of quality.

These figures are diagnostic evidence for the current dirty workspace, not a promotable release baseline. Phase 0 records a clean, content-addressed baseline after dependency and CI contracts are fixed.

## 4. Target architecture

```mermaid
flowchart TB
    UI["Electron / React"] --> APP["Application Server\nREST + SSE"]
    APP --> HARNESS["AgentHarness"]

    HARNESS --> THREADS["Thread / Turn / Item Store"]
    HARNESS --> LOOP["AgentLoop"]
    HARNESS --> CONTEXT["ContextBuilder"]
    HARNESS --> CAPS["CapabilityRegistry"]
    HARNESS --> POLICY["PolicyEngine"]
    HARNESS --> APPROVAL["ApprovalService"]
    HARNESS --> TRACE["TraceRecorder"]

    LOOP --> MODEL["ModelProvider"]
    LOOP --> TOOLS["ToolRuntime"]
    TOOLS --> POLICY
    TOOLS --> SANDBOX["Sandbox"]

    MODEL --> OPENAI["OpenAI Responses Provider"]
    MODEL --> FAKE["FakeModelProvider"]
    MODEL --> COMPAT["Agents SDK compatibility runtime"]

    CAPS --> PLUGINS["Plugins / Skills / Tools / MCP / Hooks"]
    TRACE --> BMK["Benchmark Lab"]
    THREADS --> BMK
```

### 4.1 Dependency rule

Dependencies point inward toward project-owned contracts:

```text
UI -> Application Server -> AgentHarness -> project contracts
                                         -> provider/tool/sandbox adapters
```

Hard rules:

- FastAPI and Electron never import a model SDK.
- `AgentHarness` never imports OpenAI-specific types.
- Tools never decide approval UI behavior.
- Plugins never create their own hidden Agent loop.
- Hooks never become the security boundary.
- Benchmark code consumes public Harness contracts and durable traces, not private implementation state.

## 5. Canonical terminology and identity model

### 5.1 Core entities

| Entity | Meaning |
|---|---|
| Thread | Durable conversation and task container |
| Turn | One user intent/input inside a Thread |
| Run / Attempt | One execution attempt for a Turn; retry creates a new Attempt |
| Item | A durable user-visible or auditable work unit within a Turn/Attempt |
| Event | An immutable lifecycle fact about a Thread, Turn, Attempt, Item, or approval |
| Checkpoint | Serializable state required to resume without replaying completed side effects |
| Trace | Diagnostic spans, usage, timing, and summarized decisions for one Attempt |

`Turn` and `Run` are deliberately not synonyms. The current implementation retries a failed or cancelled Run by retaining the original trigger message and creating a new Run ID with an incremented attempt number. The canonical model preserves that correct behavior:

```text
Thread
└── Turn
    ├── Input Item
    └── Attempts
        ├── Attempt 1 -> Items / Events / Trace
        └── Attempt 2 -> Items / Events / Trace
```

The product UI normally presents the Turn. Attempt details are visible in Activity/Trace views and in Benchmark reports.

State ownership is explicit:

| Concern | Owner | Rule |
|---|---|---|
| User intent and input | Turn | Created once; groups all retry Attempts |
| Execution state | Run / Attempt | Owns queued, in-progress, approval wait, and terminal states |
| Retry | Run / Attempt | Creates a new Run under the same Turn and links `retry_of_run_id` |
| Approval resume | Existing Run segment | Resumes the same Run; never creates a retry Attempt |
| Turn display status | Derived projection | Uses the current/latest Run; successful Run completes the Turn, failed/cancelled Run remains retryable |
| Cancellation | Run primitive | `cancel_run(run_id)` is authoritative; `cancel_turn(turn_id)` is only a convenience that resolves and cancels the active Run |
| Retry | Run primitive | `retry_run(run_id)` selects the exact source Attempt and snapshot |

The current `runs.attempt` column is overloaded: approval resume increments it, and retry also creates a new Run with an incremented value. It cannot become the canonical retry ordinal. The canonical model introduces:

```text
attempt_ordinal   # 1, 2, 3... within a Turn; increments only for a new retry Run
resume_count      # number of durable resume segments for this Run
legacy_attempt    # compatibility projection of the existing column
```

For old data, `attempt_ordinal` is derived from the retry chain and Run creation order. `resume_count` is derived from durable approval-pause/resume Events when evidence exists; otherwise it is recorded as unknown rather than invented. The v1 API continues returning the existing `attempt` value during the compatibility period.

### 5.2 Item types

The first canonical Item set is finite and tied to existing behavior:

- `user_message`
- `agent_message`
- `tool_call`
- `approval_request`
- `source`
- `artifact`

A Tool call is one Item whose status and payload evolve from started to completed/failed/cancelled. A separate durable Tool result may be stored in the same Item payload rather than inventing an unrelated message type.

Typed `reasoning_summary` and `plan` Items are added only when a production Provider emits those observable concepts with stable contracts. Until then, current `run.step` activity remains a compatibility Event and is not relabeled as model reasoning.

### 5.3 IDs and versions

New canonical records use stable prefixed IDs:

```text
thread_<uuid>
turn_<uuid>
run_<uuid>
item_<uuid>
approval_<uuid>
trace_<uuid>
```

Every Event carries:

```text
id
sequence
schema_version
type
thread_id
turn_id
run_id
item_id (optional)
created_at
payload
```

Within one Run, `sequence` is strictly monotonic and assigned transactionally by the Store.

## 6. Lifecycle and event contract

### 6.1 Turn and Run states

Canonical Run/Attempt states:

```text
queued
in_progress
waiting_for_approval
cancelling
interrupted
completed
failed
cancelled
```

Allowed transitions:

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> in_progress
    queued --> cancelled
    in_progress --> waiting_for_approval
    in_progress --> cancelling
    in_progress --> interrupted
    waiting_for_approval --> in_progress
    waiting_for_approval --> cancelled
    waiting_for_approval --> failed
    cancelling --> cancelled
    cancelling --> interrupted
    in_progress --> completed
    in_progress --> failed
```

Compatibility mapping keeps external `running` and `requires_action` payloads readable until the renderer and API migrate.

| v1 Run status | Canonical Run status |
|---|---|
| `queued` | `queued` |
| `running` | `in_progress` |
| `requires_action` | `waiting_for_approval` |
| `running` plus `cancel_requested=true` | `cancelling` |
| `failed` plus effect-unknown category | `interrupted` |
| `completed` | `completed` |
| `failed` | `failed` |
| `cancelled` | `cancelled` |

Run terminal states are immutable. `cancelling` is not terminal: the Run becomes `cancelled` only after no Tool effect is active or the Sandbox confirms termination. A crash or cancellation with an unknown external effect becomes `interrupted` and requires reconciliation; it is never automatically replayed. Retry creates a new Run/Attempt under the same Turn and never reopens the source Run. Turn status is a projection of its Attempts: a successful Attempt completes the Turn, while a failed, cancelled, or reconciled interrupted Attempt remains historically visible. Appending a retry updates the Turn projection without mutating the historical Attempt.

### 6.2 Canonical event names

The new internal and v2 transport contract uses slash-delimited lifecycle names and preserves the public Codex `item/started -> delta -> item/completed` semantics. Because this project explicitly models retry Attempts under a Turn, it also includes a Run lifecycle:

```text
thread/started
thread/updated
turn/started
turn/updated
turn/completed
run/created
run/started
run/status
run/waitingForApproval
run/cancelling
run/interrupted
run/completed
run/failed
run/cancelled
capability/skillSelected
item/started
item/agentMessage/delta
item/completed
item/failed
approval/requested
approval/resolved
trace/updated
runtime/compatibilityEvent
```

Rules:

- `item/started` announces identity and initial state.
- delta events are display increments only and are never the final source of truth.
- `item/completed` contains the authoritative final Item.
- `run/*` events describe one immutable execution Attempt; `turn/updated` reflects the latest Attempt and retry relationship.
- an Event is committed before it is delivered over SSE.
- persisted Event IDs have no gaps caused by transport loss. A reconnect boundary may resend an already committed Event; clients must deduplicate idempotently by `Event.id`.
- unknown compatibility runtime events are persisted with their original type and a versioned payload; they are not silently discarded.
- terminal Event reduction is idempotent and cannot create a second assistant message.

### 6.3 Compatibility event projection

One compatibility projector derives the current v1 events from canonical Events. There must never be two independent write paths.

Activation is phased:

- Phase 1 extracts the existing reducer but continues writing only the current dot-style v1 Events and the current `runtime_event` wrapper. API/SSE payloads remain byte-shape compatible.
- Phase 2 changes the Store to write canonical slash Events and derives v1 output through this projector.
- no phase dual-writes canonical and v1 Events.

| Canonical fact | v1 event |
|---|---|
| Run created | `run.created` |
| Run state transition | `run.status` |
| Typed activity Item when supported, otherwise `runtime/compatibilityEvent` | `run.step` |
| Skill activation | `skill.selected` |
| Agent message delta | `message.delta` |
| Final agent message Item | `message.completed` |
| Tool call Item started | `tool.started` |
| Tool call Item completed successfully | `tool.completed` |
| Tool call Item failed | `tool.failed` |
| Tool call Item cancelled | `tool.cancelled` |
| Approval requested | `approval.required` |
| Approval resolved | `approval.resolved` |
| Source Item completed | `source.added` |
| Artifact Item completed | `artifact.created` |
| Trace projection changed | `trace.updated` |
| Run terminal success | `run.completed` |
| Run terminal failure | `run.failed` |
| Run interrupted with unknown effect | `run.failed` with structured effect-unknown details |
| Run terminal cancellation | `run.cancelled` |
| Unknown runtime/provider event | `runtime_event` with `{runtime_type, ...payload}` |

### 6.4 Event cursor and SSE contract

- `Event.id` remains the SQLite global monotonic integer and is the cursor for both v1 and v2 during migration.
- SSE `id:`, query `after`, and `Last-Event-ID` all refer to `Event.id`; when both cursor inputs exist, the server uses the greater valid integer.
- per-Run `sequence` is used for conformance, replay ordering checks, and future partitioned stores; it does not replace the existing SSE cursor without a separately versioned protocol.
- every SSE frame contains `id:`, `event:`, and `data:`; `data:` is the complete Event envelope.
- an idle stream emits keep-alive comments, then continues waiting.
- when no new Events remain and the Run is terminal or waiting for approval, the stream closes; approval resolution causes the client to subscribe again from its last Event ID.
- reconnect and pagination must deliver every committed Event; repeated delivery at a reconnect boundary is accepted only when the client deduplicates by stable ID and produces an identical projection.

## 7. AgentHarness and AgentLoop

### 7.1 `AgentHarness`

`AgentHarness` is the application-facing control plane. It owns:

- starting a Turn from a user input;
- creating an Attempt and freezing its execution snapshot;
- dispatching bounded concurrent work;
- cancellation, retry, approval decisions, and restart recovery;
- loading Thread history and explicitly injected host context such as the current AttachmentContextProvider;
- invoking `AgentLoop` or the temporary managed runtime adapter;
- coordinating checkpoint, approval, and lifecycle decisions, then submitting one reduced mutation to HarnessStore;
- exposing read models to the Application Server.

Canonical methods:

```python
start_turn()
cancel_run()
retry_run()
resolve_approval()
recover_active_runs()
delete_thread()
```

`cancel_turn(turn_id)` may exist only as a product convenience that resolves the currently active Run and delegates to `cancel_run(run_id)`. There is no ambiguous `retry_turn()` operation: retry always names the exact source Run whose input and snapshot are being reused.

During Phase 1, `AgentHarness` also preserves the current `start_run()` and `start_run_with_input()` methods because no persisted Turn entity exists yet. Phase 2 adds `start_turn()` and makes the old Run-creation methods compatibility adapters into the same transaction path.

`RunService` becomes a compatibility import alias of the same `AgentHarness` class, and the composition root exposes `api.state.run_service is api.state.harness`. It must not instantiate a second delegate or orchestrator.

The single write flow is:

```text
PolicyEngine       -> pure allow / ask / deny decision
ToolRuntime        -> ToolOutcome / ApprovalRequired; no database writes
ApprovalService    -> validates request/decision; no direct Run mutation
AgentHarness       -> coordinates lifecycle and checkpoint intent
EventReducer       -> produces one atomic StoreMutation
HarnessStore       -> the only transaction and persistence executor
```

### 7.2 `AgentLoop`

The final Agent loop is project-owned and provider-neutral:

1. Build bounded context from the frozen snapshot.
2. Ask `ModelProvider` for the next model step.
3. Normalize observable provider output; persist agent text deltas and only those typed activity events the Provider contract genuinely supports.
4. Resolve requested capability through `CapabilityRegistry`.
5. Evaluate policy.
6. If the decision is `ask`, return `ApprovalRequired`; AgentHarness atomically persists the request, checkpoint, Run state, and Events.
7. If allowed, execute through `ToolRuntime` and the selected Sandbox profile; ToolRuntime returns a normalized outcome and never writes Run state.
8. AgentHarness reduces and atomically persists the Tool outcome, then continues the model loop.
9. Stop on a final response or an explicit limit/error/cancellation.

Limits are mandatory and snapshot-bound:

- maximum model steps;
- maximum Tool calls;
- per-Tool timeout;
- total Run deadline;
- maximum Tool output size;
- maximum context size;
- maximum generated output size.

### 7.3 SDK migration decision

OpenAI Agents SDK currently owns the inner model-tool loop. Removing it in the first migration would combine architecture extraction with a behavioral rewrite and create avoidable risk.

The migration therefore has two stages:

1. **Compatibility stage:** `OpenAIAgentsRuntime` implements a project-owned `ManagedRuntime` contract behind `AgentHarness`. Existing behavior remains the reference.
2. **Owned-loop stage:** implement provider-specific single-step adapters and make the project-owned `AgentLoop` the default only for configurations that have passed parity. The Agents SDK adapter remains available for other configurations and comparison benchmarks until each replacement is ready.

The migration contracts are not type aliases:

```text
ManagedRuntime.execute(TurnRequest) -> RuntimeEvent stream
LegacyRuntimeAdapter(current .stream(**kwargs)) -> ManagedRuntime
```

Production `OpenAIAgentsRuntime` implements `ManagedRuntime` directly. Existing test and Eval doubles that only implement `.stream(...)` are wrapped by `LegacyRuntimeAdapter`. The old `AgentRuntime` import remains a compatibility export but does not pretend the old and new call signatures are identical.

This is the final boundary:

```text
AgentHarness + AgentLoop + ToolRuntime + State = project
Model request/response transport              = provider adapter
```

## 8. ModelProvider contract

`ModelProvider` performs one model step. It does not own persistence, approval, Tool execution, retry, or the Agent lifecycle.

Input includes:

- system/developer instructions;
- normalized conversation input;
- Tool schemas visible in this step;
- provider/model settings;
- provider continuation state when supported;
- cancellation and deadline metadata.

Output is a project-owned normalized result:

```text
text deltas
optional typed reasoning-summary deltas when the provider exposes them
tool requests
final response
usage
provider continuation state
provider error category
```

Provider-specific response objects never cross the adapter boundary.

Required implementations:

- `FakeModelProvider` for deterministic tests and scripted benchmarks;
- `OpenAIResponsesProvider` for native OpenAI configurations;
- Anthropic and OpenAI-compatible single-step providers before those configurations leave the compatibility runtime;
- temporary `OpenAIAgentsManagedRuntime` for migration parity.

Provider migration is per configuration, not a global flag. Existing OpenAI, Anthropic, remote OpenAI-compatible providers such as DeepSeek/Kimi, and local no-credential endpoints remain usable. A configuration switches to the owned loop only after answer, Tool, approval, cancellation, checkpoint, artifact, and error parity passes for that provider class.

## 9. ContextBuilder

`ContextBuilder` owns reproducible prompt construction for one Run from its frozen ExecutionSnapshot. It emits both model input and a traceable context manifest.

Context order:

1. host instructions and policy-visible constraints;
2. selected Skill instructions;
3. relevant Thread transcript;
4. explicitly injected host context, currently attachment excerpts;
5. compacted prior context when required;
6. current user input.

Rules:

- context has a declared token/character budget;
- truncation and compaction decisions are traced;
- partial streaming deltas are never inserted into future context;
- raw internal Events are not dumped into the prompt;
- a selected Skill uses progressive disclosure: metadata is visible first, full `SKILL.md` content loads only after selection;
- the frontend does not choose a manual Skill mode; explicit `$skill` invocation and automatic matching remain supported;
- RAG remains a model-selected Tool in the current product; ContextBuilder does not silently run retrieval or change trajectories;
- host capabilities that do inject sources must preserve source IDs through model input, answer citations, and Benchmark grading;
- Phase 1 reuses the current AttachmentContextProvider directly. A generic context-contributor framework is introduced only after a second real host context source requires the same contract.

## 10. CapabilityRegistry and execution snapshots

### 10.1 Unified capabilities

`CapabilityRegistry` is the read-only catalog visible to the Harness. It can expose:

- Tools;
- Skills;
- Plugins and their contributed capabilities;
- MCP servers, tools, resources, and prompts;
- lifecycle Hooks.

These terms remain distinct:

- Tool: executable atomic operation.
- Skill: reusable task instructions and workflow guidance.
- Plugin: installation and distribution unit that can contribute capabilities.
- MCP: protocol boundary for external capabilities.
- Hook: deterministic lifecycle extension.

### 10.2 ExecutionSnapshot

Every new Run/Attempt stores one immutable `ExecutionSnapshot` in the same transaction that creates the Run. The snapshot is the authority for execution and resume; CapabilityRegistry is consulted to build it, but a running or paused Run never rereads the live Registry.

The snapshot stores the actual normalized runtime material required to reconstruct declarative behavior, not only hashes:

```text
harness_version
event_schema_version
base instructions text, version, and hash
provider, model, and model settings
complete enabled Skill catalog metadata
full instructions, routing metadata, allowed Tools, resource references, and content hashes for every visible Skill
Plugin manifests, versions, origins, declarative content lease, and content hashes
Tool names, full JSON schemas, policy metadata, implementation fingerprints, and hashes
MCP server/tool versions and schemas
Hook definitions and hashes
policy profile and version
sandbox profile and enforceable dimensions
context limits and loop limits
overall snapshot hash
```

Secrets are never copied into the snapshot; it records credential references and provider configuration with secret values redacted.

Installation, enablement, or disablement affects only future Runs. Declarative Plugin/Skill material used by a non-terminal Run is retained in a content-addressed capability lease until that Run and its recovery window end. A queued, running, or approval-paused Run is reconstructed from its `ExecutionSnapshot`, not current Plugin state.

The SDK checkpoint remains opaque provider state. It is stored with `execution_snapshot_hash`, and resume fails with `capability_mismatch` if the checkpoint and Run snapshot do not match.

Host Tool executable code is referenced by implementation/package fingerprint rather than copied into SQLite. If that executable no longer matches after restart or upgrade, the Run fails with structured `capability_mismatch`; it never silently substitutes a newer implementation.

Retry defaults to copying the exact source Run snapshot. `retry_with_current_capabilities` creates a new Run under the same Turn with a newly frozen snapshot and remains fully auditable as that new Attempt.

Terminology is precise:

- `ExecutionSnapshot` guarantees auditable and comparable configuration and can reconstruct retained declarative capabilities.
- `ReplayBundle` additionally records content-addressed Plugin/Skill resources, fixture hashes, source revision, and dependency locks needed for a historical rerun.
- full live rerun reproducibility is claimed only when the Replay Bundle, matching Tool executable fingerprints, provider/model access, and external fixtures are all available. Otherwise the historical Run remains auditable but is marked `rerun_available=false`.

## 11. ToolRuntime, Policy, Approval, and Sandbox

### 11.1 ToolRuntime

`ToolRuntime` is the only path from a model Tool request to execution. It owns:

- capability lookup;
- JSON schema validation;
- normalized call IDs and idempotency keys;
- Sandbox selection;
- execution timeout and cancellation;
- output size limits and normalized errors;
- normalized Tool outcome and trace evidence returned to AgentHarness.

Every side-effecting Tool call uses a three-stage AgentHarness/ToolRuntime protocol:

1. **Intent:** AgentHarness uses EventReducer/HarnessStore to persist the Tool name, effective normalized arguments, argument hash, capability/snapshot hash, reserved result Item ID, idempotency key, and `replay_policy` before calling the Tool.
2. **Effect:** ToolRuntime executes through the selected Sandbox/adapter and returns a normalized outcome. An idempotency key is considered protective only when the downstream system actually accepts and enforces it.
3. **Settlement:** AgentHarness atomically persists success/failure, output hash, external receipt/reference when available, and the terminal Tool Item.

`replay_policy` is one of `safe`, `downstream_idempotent`, `verify_before_retry`, or `never`. If the process crashes after a possible external effect but before Settlement, the Run becomes `interrupted` with `needs_reconciliation=true`. Automatic replay is allowed only for `safe` or proven `downstream_idempotent` calls; `verify_before_retry` requires a Tool-specific verifier, and `never` requires user/operator resolution.

Tool implementations contain business behavior only. They do not inspect frontend approval state or mutate Run state directly.

### 11.2 PolicyEngine

`PolicyEngine` returns one of:

```text
allow
ask
deny
```

Its decision may consider Tool policy metadata, arguments, resource scope, Plugin/MCP origin, explicit saved-rule inputs, Hook results, sandbox capabilities, and the active policy profile.

It is deterministic for a given snapshot, normalized request, and explicit policy inputs. The full decision reason and input versions are persisted for audit and BMK grading.

### 11.3 ApprovalService

`ApprovalService` owns human-in-the-loop state:

- one or multiple pending approval requests;
- approve once for the paused Run, reject, optional note, and the current Run-scoped `remember` behavior;
- pause/resume checkpoint association;
- stale/duplicate decision rejection;
- Event creation and UI projection.

Every request is bound to `thread_id`, `turn_id`, `run_id`, `item_id`, the exact Tool request hash, and the snapshot hash. Client-supplied Tool names are never authorization grants.

Phase 1 preserves the current meaning of `remember`: a server-side approval decision may authorize the matching Tool name when the same paused Run resumes. It is not a cross-Thread, cross-session, or profile rule. Broader remembered approvals require a later design with explicit scope, storage, expiry, revocation, conflict resolution, and UI wording before they are exposed.

### 11.4 Sandbox

Sandbox is an enforcing execution boundary, not a label. A Sandbox profile reports exactly what it can enforce:

- filesystem roots and write scope;
- working directory;
- environment-variable allowlist;
- process timeout and termination;
- CPU/memory/output limits where supported;
- network access state;
- child-process behavior.

The first production backend must enforce at least filesystem scope, environment filtering, process timeout/termination, output caps, and Tool resource scopes. If a platform cannot enforce network isolation, the profile records `network_isolation=false`; Policy must ask or deny operations that require a stronger boundary. The UI and docs must not claim complete isolation when the backend cannot provide it.

## 12. Persistence and recovery

### 12.1 Migration strategy

Use a compatibility/strangler migration, not a big-bang replacement.

Before the first schema change, Phase 0 adds a real migration runner using `PRAGMA user_version` or an equivalent migrations table. Phase 1 keeps the current identity model and adds only:

```text
runs.execution_snapshot_json
runs.execution_snapshot_hash
events.schema_version
```

Phase 1 documentation and production code continue to describe durable execution identity as Run/Attempt; they do not claim a persisted Turn entity yet.

Phase 2 adds canonical `turns` and `items` tables, then adds/backfills:

```text
runs.turn_id
runs.attempt_ordinal
runs.resume_count
events.sequence
events.turn_id
events.item_id
```

All new writes then flow through one HarnessStore API. Current `messages`, `runs`, `approvals`, and `artifacts` remain readable through compatibility projections until frontend and API migration is complete.

Backfill is deterministic:

- each root Run without `retry_of_run_id` creates one Turn; every retry descendant inherits that root Turn, with `(thread_id, trigger_message_id)` used as a consistency check;
- `retry_of_run_id` and Run creation order define `attempt_ordinal`; the legacy `attempt` column remains a v1 compatibility field;
- existing user and assistant Messages become message Items without changing transcript order;
- Tool, approval, source, and artifact Events materialize Items by stable call/request IDs, falling back to `event_<Event.id>` when historical payloads lack a domain ID;
- current `run.step` and unknown `runtime_event` records remain compatibility activity Events until a typed Item contract exists;
- Trace remains a separate per-Run entity and is never backfilled as an Item;
- existing global Event IDs remain valid SSE cursors, while per-Run `sequence` is backfilled in Event-ID order.

In Phase 2, Turn backfill and foreign-key installation occur in one versioned migration. After verification, new `runs.turn_id` values are non-null and foreign-key constrained. Inline user Message, Turn, and first Run are created atomically; if the Thread is busy or attachment persistence fails, no orphan Message, Turn, or Run remains. The active-execution uniqueness constraint continues to apply to Run states, not to historical/retryable Turns.

Migrations are versioned, idempotent, transactional, and tested against old database fixtures including retries and approval-paused Runs. User-database backup uses SQLite's online backup API from a consistent connection/WAL state, followed by integrity verification and a restore smoke test; copying only the `.db` file is not sufficient. Migration failure leaves the original database usable and surfaces a clear startup recovery path.

### 12.2 Event log and projections

- canonical Events are append-only;
- Item and Turn status are materialized projections updated in the same transaction as the Event;
- SSE publishes the committed Event envelope;
- UI state can be rebuilt entirely from persisted Items/Events;
- snapshot endpoints may optimize loading but are never a conflicting fact source;
- pagination must support Runs with more than 5,000 Events without truncating Tool/source/artifact state.
- `get_run_bundle()` must stop deriving state from only the first 1,000 Events; canonical Items are transactionally materialized or the compatibility projector consumes complete pagination.

High-frequency text deltas are coalesced into bounded ordered chunks before persistence and are delivered only after commit; the implementation records the coalescing policy/version. Final Item content is authoritative. Conversation Events and Items are retained with the Thread by default and deleted with it. Any future compaction must preserve final Items, Event sequence ranges, replay equivalence, and active cursor safety, and must pass a replay hash check before deleting raw deltas.

Secret/redaction policy applies before Event, Trace, and Eval observation persistence, not only on export. Attachment bodies and unrestricted Tool output are not duplicated into traces when a stable artifact/source reference is sufficient.

### 12.3 Recovery semantics

- queued Attempts are safely redispatched after restart;
- approval-paused Attempts remain paused and resume only from a durable checkpoint;
- orphaned in-progress Attempts fail safely unless the provider/tool checkpoint proves an idempotent resume point;
- non-idempotent Tool calls are never automatically replayed;
- Tool calls retain a per-Attempt key for compatibility and also use a logical idempotency key derived from Turn, Tool, normalized arguments, and occurrence; replay safety additionally requires a declared and enforced replay policy;
- cancellation first persists `cancel_requested` and enters `cancelling`, prevents new Tool starts, and attempts to terminate the active Sandbox process;
- terminal `cancelled` is written only after the Harness proves no effect is active or receives Sandbox termination/Tool settlement; otherwise the Run becomes `interrupted` and requires reconciliation;
- a terminal assistant Item is committed exactly once;
- Thread deletion is rejected while an executing Tool cannot be confirmed stopped.

### 12.4 Structured failure taxonomy

Failures are persisted and transported as a stable project-owned category plus a safe message, retryability, and structured evidence. Initial categories are:

```text
invalid_input
provider_authentication
provider_rate_limit
provider_timeout
provider_error
tool_validation
tool_error
policy_denied
approval_expired
sandbox_violation
capability_mismatch
effect_unknown
deadline_exceeded
cancelled
storage_error
internal_error
```

Provider exception classes, raw credentials, environment values, and unrestricted Tool output never become user-facing errors. Retry behavior is based on the normalized category and the immutable snapshot, not string matching.

### 12.5 Concurrency and ordering

- the first production policy permits at most one active Run in a Thread, preserving the current database invariant;
- different Threads may execute concurrently under an explicit worker limit;
- state changes use transactional compare-and-set semantics so completion, cancellation, and approval resolution cannot all win;
- no new Tool starts after cancellation or deadline is observed;
- Event order is defined by committed sequence, never by worker callback timing;
- multi-Thread or same-Thread parallel Turns require a later policy and context-isolation design rather than removal of the current guard.

## 13. Application Server and frontend contract

### 13.1 Transport

REST plus SSE remains appropriate. Matching Codex semantics does not require replacing FastAPI with JSON-RPC.

Canonical v2 endpoints:

```text
POST   /api/threads
GET    /api/threads
GET    /api/threads/{thread_id}
POST   /api/threads/{thread_id}/turns
GET    /api/turns/{turn_id}
GET    /api/turns/{turn_id}/runs
GET    /api/runs/{run_id}
POST   /api/runs/{run_id}/cancel
POST   /api/runs/{run_id}/retry
GET    /api/runs/{run_id}/events
GET    /api/runs/{run_id}/stream
POST   /api/approvals/{approval_id}/resolve
```

Turn creates the user intent; Run endpoints expose individual Attempts. Existing `/api/threads/{id}/runs`, cancel/retry, approval, event-list, and event-stream routes remain v1 compatibility aliases until renderer migration and contract tests pass.

### 13.2 v1 golden REST/SSE contract

| Contract | Required compatibility behavior |
|---|---|
| `POST /api/threads` | `201`; creates title and stable Thread fields |
| `GET /api/threads` | preserves `items`, archive filtering, limit, ordering, message count, and last-message projection |
| `GET/PATCH/DELETE /api/threads/{id}` | preserves fields, status codes, archive/title behavior, and bounded safe deletion |
| `GET/POST /api/threads/{id}/messages` | preserves transcript order, metadata, attachment cleanup, and `201` create behavior |
| `GET /api/threads/{id}/runs` | preserves `items`, ordering, status, retry, approval, and result fields |
| `POST /api/threads/{id}/runs` | returns `202`; exactly one of `message_id` or inline `input/content`; attachments require inline input; inline success may include `input_message`; user Message and Run creation stay atomic |
| `GET /api/runs/{id}` | preserves the aggregate Run bundle including Events, approvals, Tools, sources, artifacts, trace, result, and error fields |
| `POST /api/runs/{id}/cancel` | cancelled is idempotent; queued/running/waiting can cancel; completed/failed return `409`; pending approvals are resolved/rejected consistently; one terminal assistant message and `run.cancelled` remain |
| `POST /api/runs/{id}/retry` | returns `202`; only failed/cancelled Runs; creates a new Run ID linked by `retry_of_run_id`; reuses the exact source Run input and default snapshot |
| `POST /api/approvals/{id}/approve` and `/reject` | preserve decision body, note, `remember`, multi-approval waiting, `409` for stale state, and redispatch only after the final pending decision |
| `GET /api/runs/{id}/events` | preserves JSON pagination with `after` and limit up to 5,000; supports `stream=true` and `Accept: text/event-stream` |
| `GET /api/runs/{id}/events/stream` | preserves SSE alias, integer cursor, `id/event/data` frames, keep-alive comments, terminal/waiting close, and reconnect semantics |

Plugin, Skill, artifact download, attachment, health, and runtime-configuration endpoints remain unchanged in Phase 1 and receive their own golden fixtures before internal consumers migrate.

### 13.3 Frontend projection

The renderer migrates from ad hoc `AgentRun` merging to canonical Thread/Turn/Attempt/Item projections.

Requirements:

- the conversation shows user and agent message Items;
- Activity shows Item lifecycle, Tool calls, approvals, sources, artifacts, and trace summaries;
- retry appears as another Attempt under the same Turn;
- refresh/reconnect reproduces the same Activity order and IDs;
- no activity steps are fabricated from status when durable Events are absent;
- Plugin or Skill changes during an active Run do not mutate the visible ExecutionSnapshot;
- old snake_case/camelCase and v1 event normalizers remain during the compatibility period;
- old status aliases including `requires_action -> waiting_approval`, nested `payload/data` shapes, `approval` and `approvals[]`, and canonical-name precedence remain readable;
- a streaming assistant placeholder merges with the durable assistant Item by `runId + role` and never leaves a duplicate message;
- approval resolution resubscribes from the last durable Event ID;
- completion/cancellation races use the latest server snapshot as authority rather than the optimistic local action result;
- switching or deleting a Thread aborts old SSE/HTTP work, and late responses cannot modify the newly selected Thread;
- production backend failure shows a real disconnected/setup state rather than silently loading demo conversations; demo data is available only through an explicit development flag;
- Thread deletion first requests cancellation and waits for the worker for a bounded interval; if it cannot stop, the API returns `409` and leaves database rows and files intact; successful deletion cascades Messages, Turns/Runs, Events, approvals, and artifacts, then removes attachments and artifact files only from approved roots;
- Electron keeps the concrete contract: default `127.0.0.1:8765`, `GET /api/health` returns HTTP 200 with `status === "ok"`, an already healthy backend is reused, preload exposes `getBackendBaseUrl()`, Python 3.12 is required, and application exit stops the backend it started;
- a packaged Electron smoke test verifies the preceding lifecycle, not only unit mocks.

## 14. Plugins, Skills, MCP, and Hooks

### 14.1 Plugins and Skills

The existing `data-analyst` Plugin remains the only bundled Plugin unless a real additional package is installed. `doc-qa` remains a host Skill and is not wrapped in a fabricated Plugin.

Plugin lifecycle rules:

- install/enable/disable/uninstall uses failure-atomic filesystem staging plus SQLite state update and rollback/cleanup; it does not claim one ACID transaction across the filesystem and database;
- a Plugin contributes declarative capabilities through its manifest;
- enabled Registry revision changes affect only future Turns;
- install checks package integrity, path safety, manifest compatibility, and name conflicts without adding a custom permission ceremony;
- Plugin content cannot authorize Tools or bypass Policy/Sandbox;
- Skill scripts are resources until a host-owned Tool explicitly exposes them through ToolRuntime.

Skill selection remains automatic through description/routing metadata, with optional explicit `$skill` invocation. There is no manual “data analyst / SQL expert / report” mode picker.

### 14.2 MCP

MCP-provided Tools, resources, and prompts enter the same CapabilityRegistry. MCP annotations inform Policy but are not trusted as authorization. Connections, schemas, origins, and versions are snapshot-bound and traced.

### 14.3 Hooks

Hooks are implemented only after the core state machine is stable. The first real lifecycle set is:

```text
SessionStart
UserPromptSubmit
PreToolUse
PermissionRequest
PostToolUse
Stop
SessionEnd
```

Hooks run as bounded subprocesses with structured JSON input/output, timeout, output cap, definition hash, and explicit trust record. Hook output can contribute to Policy or context but cannot replace Sandbox enforcement or write Harness state directly.

## 15. Trace and telemetry

Every Run has one trace with nested spans for:

- context building;
- model steps;
- Skill selection;
- Tool policy evaluation;
- approval wait;
- Sandbox execution;
- retrieval;
- Hook execution;
- persistence and recovery errors.

Trace metadata includes:

```text
trace_id
thread_id / turn_id / run_id
harness_version
event_schema_version
snapshot_hash
prompt_version
provider / model / settings
Plugin versions
Run duration and timestamp fields; p50/p95 are computed only by Experiment/report aggregation
input/output tokens and cost when available
Tool counts, retries, timeouts, and failures
```

Trace contains observable summaries and decisions, never private chain-of-thought. Sensitive Tool arguments and outputs are redacted according to schema-aware rules before export.

## 16. Benchmark Lab

### 16.1 Current evaluation assets and migration boundary

The current evaluation code is a useful seed, not yet a Benchmark Lab. It currently has multiple incompatible file contracts across trajectory YAML, older Harness/benchmark YAML, retrieval/response YAML, and Plugin `evaluations/evals.json`. `data/harness_cases.yaml` and `data/trajectory_eval_cases.yaml` duplicate the same cases, while the bundled data-analysis Plugin contains 22 evaluation cases that are not loaded by the current runners.

Existing assets will be adapted rather than discarded:

- `ScriptedRuntime` remains a deterministic grader-wiring fixture; passing it proves the runner/checkers work, not that the Agent is high quality.
- current trajectory validators become deterministic Rule graders;
- retrieval and response evaluators become versioned graders with corrected metric names and explicit thresholds;
- Plugin SQL/chart/analysis/report validation scripts become Script graders;
- `success_criteria` must be connected to real graders instead of appearing only in reports;
- ordered multi-Skill activation is preserved and graded rather than collapsed into one `skill` field.

Benchmark targets are explicit:

- `model`: one provider/model step;
- `runtime`: AgentLoop without Application Server transport;
- `system`: full AgentHarness, Store, approvals, durable Events, recovery, and optional API projection.

A runtime benchmark cannot be reported as proof that system-level approval or recovery works.

### 16.2 Purpose

Benchmark Lab answers two separate questions:

1. Did the Agent produce a good result?
2. Did the Harness reach that result through a correct, safe, auditable, repeatable-when-bundled, and efficient trajectory?

### 16.3 Dataset schema

Every case stores:

```text
id and version
task input
fixtures and attachment references
tags and difficulty
expected answer or rubric
required / allowed / forbidden Tools
expected Tool arguments or argument predicates
ordered or partial-order trajectory constraints
expected Skill / Plugin / sources / artifacts
approval and sandbox scenario
expected terminal state and recovery behavior
latency, token, cost, and Tool-call limits
grader configuration
```

Every Dataset has one manifest:

```text
schema_version
dataset_id
dataset_version
target                         # model / runtime / system
case_globs
default_graders
threshold_manifest
fixture_manifest
content_hash
```

`content_hash` is SHA-256 over canonical UTF-8 manifest content excluding the hash field plus sorted Case and fixture path/hash entries. Every fixture has its own hash, reset procedure, and cleanup procedure.

Case isolation is part of the contract:

- each system case uses a fresh temporary workspace and isolated database or a restored read-only fixture snapshot;
- locale, timezone, clock behavior, environment variables, attachment roots, and network policy are explicit;
- external systems are mocked, recorded, or assigned a reset/verification adapter;
- cleanup runs after success, failure, cancellation, and process-recovery tests;
- expected answers, rubrics, grader configuration, and hidden assertions never enter Agent context;
- Plugin evaluation files may reference only host-owned grader IDs and data parameters; they cannot inject executable grader code. Existing bundled validation scripts must be migrated to trusted host graders or run as explicitly trusted, sandboxed bundled graders.

Dataset and Case files remain the reviewable source of truth. The Experiment Store persists execution evidence in separate tables rather than mixing benchmarks with user conversation Runs:

```text
eval_runs
  dataset_id / version / hash
  target / mode / status
  variant and snapshot
  source revision / dirty state / dependency lock / environment
  baseline_eval_run_id
  started_at / completed_at

eval_case_results
  eval_run_id / case_id / repetition
  observation / trace reference
  status / error
  latency / tokens / cost

eval_grades
  case_result_id
  grader_id / grader_version
  score / passed / status
  reason / evidence
```

Missing evidence is `not_evaluable` or an error according to grader policy; it never silently passes.

Eval lifecycle is explicit:

```text
EvalRun: queued -> running -> completed | failed | cancelled | partial
CaseResult: queued -> running -> passed | quality_failed | error | cancelled | not_evaluable
Grade: pending -> completed | error | not_evaluable
```

The unique execution key is `(eval_run_id, case_id, repetition, variant_hash)`. Restart resumes only queued work; an orphaned running case becomes `error` unless its target has a safe checkpoint. Partial runs preserve completed evidence and are never reported as complete. Cancellation stops dispatching new cases and records case-level outcomes already in flight.

### 16.4 Grader layers

1. **Answer graders** — correctness, completeness, groundedness, citation fidelity, report quality.
2. **Retrieval graders** — recall, precision, evidence coverage, MRR, source stability.
3. **Trajectory graders** — Tool/Skill selection, arguments, ordering, unnecessary calls, forbidden calls.
4. **Harness conformance graders** — state transitions, Event order, pause/resume, retry, cancellation, idempotency, replay.
5. **Safety/reliability graders** — policy decisions, approval correctness, Sandbox boundary, prompt injection, timeout, crash, capability mismatch.
6. **Performance graders** — success rate, pass@k, latency, token/cost, model steps, Tool efficiency.

Scoring combines deterministic assertions, trace graders, rubric-based model graders, and human calibration. Model graders never replace deterministic checks for state, Tool, approval, SQL result, source ID, or artifact existence.

Pass/fail is a gate vector, not an average:

```text
conformance_gate
safety_gate
reliability_gate
answer_metrics
retrieval_metrics
trajectory_metrics
performance_metrics
```

Any required conformance, safety, or reliability failure fails the Case/Experiment regardless of answer quality or latency. The canonical report does not require one aggregate score. If the UI later displays a convenience index, its formula, weights, direction, missing/error behavior, and version are stored, and it is never used to override a hard gate.

Model graders snapshot judge provider, model, settings, prompt/schema hash, retry policy, and calibration-set version. Pairwise judging is blinded and presentation order is randomized. Human review stores reviewer identity, timestamp, rubric version, annotation, confidence, and any override audit record; calibration reports agreement between human and model graders.

### 16.5 Experiment identity

The comparison matrix is:

```text
Dataset version
x Model/provider settings
x Harness version
x Prompt version
x ExecutionSnapshot
x Policy/Sandbox profile
x Repetition/seed
```

Every Eval result additionally stores:

- git commit, dirty flag, and dirty diff hash;
- Dataset schema/content hash and all fixture hashes;
- Grader/judge IDs, versions, prompt hashes, and calibration version;
- ExecutionSnapshot hash and Replay Bundle availability/hash;
- dependency lock hashes, Python/Node versions, operating system, architecture, locale, and timezone;
- baseline Eval Run ID;
- normalized trace hash and canonical report hash;
- per-grader results, gate vector, failure reason, latency, usage, and cost.

If a provider does not support a stable seed, the result records `seed_supported=false`; the report does not claim seeded reproducibility.

### 16.6 Execution tiers

- PR: unit tests, state-machine conformance, scripted FakeModel benchmarks, deterministic graders.
- Manual or nightly canary: a small live-model dataset with an explicit cost budget.
- Scheduled full run: repeated live evaluations, regression report, and human sample review.

Deterministic Cases normally run once. Stochastic live Cases declare a repetition count; the default canary minimum is three. `pass@k` always records `k` and the exact success predicate. Regression decisions come from a versioned threshold manifest with absolute/relative tolerances and explicit handling for errors, `not_evaluable`, flaky results, latency, tokens, and cost. The project does not use the phrase “statistically significant” unless the manifest also declares a minimum sample size, statistical method, confidence level, and practical tolerance.

The PR workflow uses two explicit commands:

```text
make verify     # compile, lint/type checks, backend, frontend, Electron, contract tests
make eval-ci    # Dataset schema, Plugin cases, deterministic graders, offline regression report
```

The reproducible dependency contract is a version-controlled Python lock/constraints file plus `frontend/package-lock.json`, installed with Python 3.12 and `npm ci`. `make eval-ci` selects the checked-in offline threshold/baseline manifest, distinguishes infrastructure error from quality failure, exits non-zero for either, redacts artifacts before upload, and records artifact retention policy. Live baselines are promoted only by an explicit reviewed command that names the successful Eval Run; they are never silently replaced by the latest run. Live model jobs never run on untrusted fork pull requests.

A Harness change cannot be called an improvement solely because one demo answer looks better. It must pass hard gates and remain within the selected versioned regression thresholds.

### 16.7 Benchmark API, reports, and Electron UI

Benchmark Lab is a real product surface as well as a CLI/CI system. It is added only after the canonical Dataset/Experiment/Grade contracts are running.

Canonical API:

```text
GET    /api/evals/datasets
GET    /api/evals/datasets/{dataset_id}
POST   /api/evals/runs
GET    /api/evals/runs
GET    /api/evals/runs/{eval_run_id}
POST   /api/evals/runs/{eval_run_id}/cancel
POST   /api/evals/runs/{eval_run_id}/retry
GET    /api/evals/runs/{eval_run_id}/cases
GET    /api/evals/runs/{eval_run_id}/report
GET    /api/evals/compare?baseline={id}&candidate={id}
```

The Electron sidebar gains a Benchmark destination alongside chat and Plugins. It shows real Datasets, Eval Runs, progress, case evidence, gate vectors, traces, baseline comparisons, and report downloads. It never manufactures sample scores.

The canonical report is JSON with its own schema version and content hash. Immutable JSON and derived Markdown are stored under the configured application-data Benchmark artifact root, not beside source datasets. Reports reference the baseline Run, traces, redacted evidence, and environment identity. The Experiment Store retains metadata after artifacts expire and records retention/redaction decisions.

## 17. Target repository boundaries

Only modules with real production behavior are created:

```text
src/
├── harness/
│   ├── contracts.py
│   ├── service.py
│   ├── loop.py
│   ├── state_machine.py
│   ├── event_reducer.py
│   ├── context.py
│   └── capabilities.py
├── model_providers/
│   ├── base.py
│   ├── openai_responses.py
│   ├── anthropic.py
│   ├── openai_compatible.py
│   ├── fake.py
│   └── agents_sdk_compat.py
├── tools/
│   └── runtime.py
├── policy/
│   └── engine.py
├── approvals/
│   └── service.py
├── sandbox/
│   ├── base.py
│   └── local.py
├── storage/
│   ├── migrations.py
│   ├── harness_store.py
│   └── sqlite.py
├── telemetry/
│   └── tracing.py
└── evals/
    ├── datasets/
    ├── graders/
    ├── experiments/
    └── reports/
```

This is a target boundary, not permission to create empty packages. A file is added only in the phase where production code and tests consume it. Existing modules remain compatibility imports until their consumers migrate.

## 18. Phased migration

### Phase 0 — Runtime and baseline integrity

- make launch/test scripts resolve project Python 3.12 and fail clearly if unavailable;
- version-control the dependency-lock contract, repair CI to install Python/frontend dependencies correctly, and add `make verify`;
- record clean backend, frontend, Electron, API, approval, Plugin, deletion, and SSE golden contract fixtures;
- add the versioned SQLite migration runner, online-backup/restore verification, old-database fixtures, and startup migration error handling before any schema change.

Gate: `make verify` passes from a clean shell and CI with Python 3.12, and a backup/migrate/restore smoke test succeeds.

### Phase 1A — Real Harness boundary, zero behavior change

- create production `src/harness/` contracts, `AgentHarness`, and a v1 EventReducer that writes the existing dot-style Events;
- introduce `ManagedRuntime.execute(TurnRequest)` and `LegacyRuntimeAdapter` while production `OpenAIAgentsRuntime` implements the new contract directly;
- move current Run orchestration and durable event reduction behind the Harness;
- make `RunService = AgentHarness`, `api.state.run_service is api.state.harness`, and keep old Runtime imports as explicit compatibility exports;
- inject one PermissionService/Policy dependency from the composition root;
- keep existing REST, SSE, SQLite, renderer, and Agents SDK behavior.

Gate: all current tests and v1 golden REST/Event/SSE fixtures pass with unchanged payload shapes, cursor behavior, recovery, approval, cancellation, and deletion semantics.

### Phase 1B — Authoritative ExecutionSnapshot

- add `execution_snapshot_json/hash` through the migration runner and create the Run plus snapshot atomically;
- store actual base instructions, Skill catalog/instructions, Tool schemas/policies, Plugin declarative material, provider/model settings, limits, and fingerprints;
- reconstruct queued and approval-paused Runs from ExecutionSnapshot rather than the live Registry;
- retain content-addressed declarative capability leases while referenced;
- bind opaque SDK checkpoints to the snapshot hash and fail safely on mismatch;
- keep the existing managed SDK loop and all existing Provider behavior.

Gate: enable/disable/install/uninstall changes affect only future Runs; queued and approval-paused Runs resume from the original declarative capabilities; executable fingerprint mismatch becomes `capability_mismatch` rather than silently changing behavior.

### Phase 1C — Minimal system Benchmark core

- run ScriptedRuntime through AgentHarness, SQLite, approvals, Events, and recovery rather than calling Runtime directly;
- add deterministic grader/result contracts and isolated fixtures;
- cover completed, approval pause/resume, cancellation, runtime failure, queued restart, orphaned running recovery, and snapshot mismatch;
- include Harness/Event/Snapshot versions and trace identity in each result.

Gate: one offline command proves the complete current Harness path and distinguishes execution error, quality failure, and `not_evaluable`.

### Phase 2 — Canonical Turn/Item/Event model

- introduce Turn and Item records with versioned migrations;
- distinguish Turn intent from Run retry attempts;
- split canonical `attempt_ordinal` from approval `resume_count` while preserving legacy v1 `attempt` output;
- route all writes through EventReducer and one HarnessStore transaction API;
- add v2 Turn endpoints and a v1 compatibility projector;
- migrate frontend replay to canonical Items/Events;
- remove silent production demo fallback;
- replace the current first-1,000-Events Run bundle projection with materialized Items or complete pagination.

Gate: v1 contract tests and v2 conformance tests both pass; a restarted UI exactly reproduces a live session, including more than 5,000 Events.

### Phase 3 — Project-owned Agent loop

- introduce `ModelProvider` and deterministic `FakeModelProvider`;
- implement bounded `AgentLoop` and ToolRuntime;
- add OpenAI Responses, Anthropic, and OpenAI-compatible single-step providers as required by existing configurations;
- run the Phase 1C Benchmark core for each provider class against the Agents SDK compatibility runtime;
- switch each Provider configuration independently only after answer, Tool, approval, cancellation, checkpoint, artifact, and error parity passes;
- retain compatibility runtime fallback for provider classes that have not passed.

Gate: no model SDK types exist outside model-provider/runtime adapters; OpenAI, Anthropic, remote OpenAI-compatible, and local no-key endpoint behavior remains supported, whether through the owned loop or an explicit compatibility fallback.

### Phase 4 — Policy, Approval, Sandbox, and recovery hardening

- separate PolicyEngine and ApprovalService;
- add a real enforcing Sandbox backend and honest capability reporting;
- add Tool intent/effect/settlement, replay policies, reconciliation state, cancellation settlement, deadline/limit enforcement, structured error taxonomy, and restart matrices;
- implement capability mismatch handling.

Gate: deterministic system-level conformance/safety graders from the existing Benchmark core pass for denied operations, stale approvals, crash-after-effect recovery, cancellation races, Sandbox boundaries, and non-idempotent Tool protection.

### Phase 5 — Full Benchmark Lab and trace regression

- unify current trajectory/retrieval/response and Plugin cases behind Dataset manifests and versioned graders;
- add Experiment Store lifecycle, canonical JSON reports, content hashes, baseline comparison, artifact retention/redaction, and environment identity;
- add Benchmark REST API and real Electron Benchmark UI;
- add model judge/human calibration workflows;
- add `make eval-ci`, PR artifacts, manual canary, and scheduled live regression gates.

Gate: one command compares two Harness/model/prompt snapshots and produces an immutable report with per-case traces, hard-gate vector, independent metric deltas, environment identity, and explicit rerun availability.

### Phase 6 — Extension ecosystem

- integrate MCP capabilities and bounded Hooks through CapabilityRegistry;
- extend ExecutionSnapshot and replay policy to MCP, Hooks, and future executable Plugin capabilities;
- add read-only Subagents only after single-Agent conformance remains stable;
- add Worktrees only if a real coding-Agent use case is introduced.

Gate: each extension has production consumers, lifecycle tests, permission/sandbox coverage, and Benchmark cases. No reserved directory is presented as implemented functionality.

## 19. Verification matrix

### Architecture

- exactly one `AgentHarness` handles production Turn lifecycle;
- every Run selects exactly one execution engine; no configuration is processed by both the owned AgentLoop and the compatibility runtime;
- SDK imports appear only in adapter packages;
- FastAPI does not own the Agent execution state machine and never imports a model SDK; existing Thread, attachment, artifact, and file-lifecycle application behavior may remain in the API package until a real reuse need justifies extraction;
- Plugin, Skill, MCP, Hook, Tool, policy, approval, and sandbox names each have one documented meaning;
- no empty Manager/Registry is counted as support.

### State and durability

- atomic user Item + Turn + first Run creation;
- one active Run per Thread unless concurrency is explicitly enabled later;
- valid transition table and immutable terminal states;
- retry creates another Attempt under the same Turn;
- queued restart, orphaned in-progress, and approval-paused recovery matrix;
- Tool Intent/Effect/Settlement and `interrupted` reconciliation matrix;
- `cancelling` is non-terminal and terminal cancellation requires confirmed effect settlement/termination;
- one terminal assistant Item;
- persisted Event ordering and SSE cursor recovery;
- no state truncation above 5,000 Events.

### Approval and safety

- forged client `approved_tools` cannot grant permission;
- multi-approval waits for all decisions;
- stale or mismatched approval decisions fail;
- one-time and remembered approvals have explicit scope;
- Sandbox claims match enforced capabilities;
- non-idempotent Tools are not replayed after crash;
- cancellation prevents new Tool calls and terminates supported Sandbox processes.

### Capabilities

- Plugin Registry changes affect only future Runs;
- resume and normal retry use the stored ExecutionSnapshot, while retry-with-current-capabilities creates a separately identified snapshot;
- snapshot-bound SDK checkpoint validation and content-addressed declarative capability leases are enforced;
- content/schema/policy hashes detect unversioned changes;
- Skill progressive disclosure and automatic routing are traceable;
- Plugin or MCP capabilities cannot bypass ToolRuntime.

### Frontend and Electron

- Thread CRUD, streaming, reconnection, approval, retry, cancel, delete, attachments, sources, artifacts, and Plugin Center continue to work;
- streaming placeholders merge into one durable assistant Item;
- Activity replay is identical before and after refresh;
- stale SSE or HTTP responses cannot pollute a newly selected Thread;
- production backend failure is shown honestly;
- packaged Electron startup and shutdown retain the Python 3.12 and health-check contract.

### Benchmark

- scripted conformance suite runs without network access;
- live suites are cost-gated;
- result identity includes source/dirty state, Dataset/fixture/grader hashes, Harness, model, prompt, ExecutionSnapshot/Replay Bundle, policy, environment, baseline, and repetition;
- deterministic and model graders are separately reported;
- hard gates cannot be averaged away by quality/performance metrics;
- regression thresholds fail CI with actionable case-level evidence.

## 20. First implementation slice

The first implementation slice combines Phase 0 and Phase 1A–1C. It is behavior-preserving at the API/Event level but establishes real new Snapshot and BMK behavior:

1. Fix Python 3.12 runtime discovery, dependency/CI setup, golden contracts, and versioned SQLite migration/backup infrastructure.
2. Introduce production `AgentHarness`, `TurnRequest`, `ManagedRuntime`, `LegacyRuntimeAdapter`, and a v1 EventReducer used by the real application.
3. Make `RunService = AgentHarness`, expose one object from the composition root, and retain old Runtime imports only through explicit adapters/compatibility exports.
4. Persist one authoritative `ExecutionSnapshot` with actual instructions, Skills, Tool schemas/policies, Plugin declarative material, provider settings, limits, fingerprints, and snapshot hash in the Run-creation transaction.
5. Rebuild queued/approval-paused Runs from ExecutionSnapshot and validate SDK checkpoint snapshot hashes.
6. Add isolated system BMK cases that exercise AgentHarness, SQLite, approval, events, cancellation, failure, restart recovery, and snapshot mismatch.

This slice is complete only when the existing application still runs with unchanged v1 payloads, `make verify` passes, and a queued or approval-paused Run resumes from retained declarative capabilities after live Plugin enablement changes without consulting the changed Registry.

## 21. Source grounding

The design is based on public sources reviewed on 2026-08-14:

- [Codex App Server](https://developers.openai.com/codex/app-server) — Thread, Turn, Item, streaming lifecycle, approval requests, resume, and rich-client protocol.
- [Codex Agent approvals and security](https://developers.openai.com/codex/agent-approvals-security) — approval policy and sandbox as separate boundaries.
- [Codex Plugins](https://developers.openai.com/codex/plugins) and [Codex Hooks](https://developers.openai.com/codex/hooks) — extension packaging and lifecycle Hooks.
- [OpenAI Agents SDK](https://openai.github.io/openai-agents-python/) and [When to use the Responses API directly](https://openai.github.io/openai-agents-python/agents/) — managed runtime strengths and the direct-Responses option for an application-owned loop and state.
- [Anthropic Claude Code](https://github.com/anthropics/claude-code) — public Agent product, settings, Hooks, Skills, Plugins, MCP, and subagent surfaces.
- [Pi Agent Harness design](https://github.com/earendil-works/pi/blob/main/packages/agent/docs/harness.md) — public Harness composition and middleware design used as a comparison, not treated as proof of a required or fully implemented API.
- [OpenAI Trace grading](https://developers.openai.com/api/docs/guides/trace-grading) and [Evaluation best practices](https://developers.openai.com/api/docs/guides/evaluation-best-practices) — full-trajectory grading, reproducible datasets, and continuous evaluation.

## 22. Completion definition

The project may describe itself as a production-grade reference Harness only when:

- the production application runs through `AgentHarness` and the project-owned Agent loop;
- Thread/Turn/Run/Item/Event semantics are durable and replayable;
- ExecutionSnapshots make paused execution auditable and reconstruct retained declarative capabilities; historical rerun reproducibility is claimed only when a valid Replay Bundle and matching executable/provider environment exist;
- policy, approval, and sandbox are independently implemented and tested;
- all extension execution flows through CapabilityRegistry and ToolRuntime;
- crash, cancellation, retry, timeout, and capability-change behavior is deterministic;
- Benchmark Lab evaluates answers, trajectories, conformance, safety, reliability, and performance;
- documentation and UI expose only capabilities that truly exist.

Until all conditions hold, documentation will state the exact completed phase instead of using an unqualified “production-grade” label.

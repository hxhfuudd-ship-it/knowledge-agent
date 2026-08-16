# Claude Code Public Architecture Alignment Implementation Plan

- Date: 2026-08-11
- Design: `docs/superpowers/specs/2026-08-11-claude-code-public-architecture-alignment-design.md`
- Status: Complete
- Constraint: preserve the current SQLite schema, REST/SSE payloads, Electron behavior, and all unrelated working-tree changes

## Baseline

Before implementation:

- Ruff: passed
- Pytest: 94 passed, 1 skipped
- Vitest: 57 passed
- Electron tests: 7 passed
- TypeScript/Vite production build: passed

## Success criteria

1. `src/agent/runtime.py` is the only production model-tool loop and the only production boundary that imports OpenAI Agents SDK runtime types.
2. FastAPI contains transport code only and imports Run/Session services from their canonical packages.
3. The existing SQLite schema, API routes, SSE event names, cursor behavior, approvals, cancellation, retries, and history remain compatible.
4. Top-level `skills/*/SKILL.md` files are the canonical Skill definitions; Python Skill classes no longer drive production routing.
5. Evaluations live under `src/evals/` and live evaluations invoke the production `AgentRuntime` interface.
6. The custom ReAct loop, custom LLM adapters, old multi-Agent orchestrator, and Streamlit implementation are isolated under `legacy/` and are not executable product entry points.
7. `hooks`, `commands`, `plugins`, `subagents`, and `worktrees` have honest documented boundaries without fake managers.
8. Frontend Run steps are deterministic projections of durable backend events and no longer fabricate generic analysis/response steps.
9. Architecture tests enforce the single Runtime, production-to-legacy prohibition, and canonical imports.
10. The complete baseline suite and build remain green.

## Task 1: Establish canonical runtime, run, and session packages

Files:

- Move the production implementation from `src/api/runtime.py` to `src/agent/runtime.py`.
- Add `src/agent/instructions.py` for the primary Agent instructions.
- Add `src/agent/tool_adapter.py` for the project tool list and tool-result normalization helpers.
- Move `src/api/service.py` to `src/runs/service.py`.
- Move `src/api/store.py` to `src/sessions/store.py` and expose `SessionStore`; retain `AgentStore` only as an import alias.
- Add `src/runs/events.py`, `src/runs/permission_requests.py`, and `src/sessions/transcript.py` for real shared domain behavior.
- Leave thin `src/api/runtime.py`, `src/api/service.py`, and `src/api/store.py` compatibility re-exports.
- Update `src/api/app.py` to import only canonical packages.

Verification:

- Existing API tests pass without route or payload changes.
- Compatibility imports and canonical imports resolve to the same implementations.
- No file in `src/api/` imports `agents`.

## Task 2: Make permissions and Skill definitions authoritative

Files:

- Move `ToolPolicy` ownership to `src/permissions/policy.py`; retain the old tools import as an alias.
- Add `src/permissions/service.py` and use it from the production Runtime for `allow`/`ask`/`deny` decisions.
- Add explicit compatibility aliases to each top-level `SKILL.md` and move matching keywords into frontmatter.
- Replace `src/skills/base.py` with a loader that parses the top-level Skill files into immutable definitions.
- Update production Runtime routing to use the loader.
- Remove production imports of the four Python Skill classes after compatibility tests are migrated.

Verification:

- Skill selection is still automatic.
- Existing underscore event/history identifiers remain compatible while canonical Skill names stay kebab-case.
- Missing or malformed Skill files fail clearly; duplicate aliases are rejected.

## Task 3: Consolidate evaluations on the production Runtime

Files:

- Move trajectory harness code to `src/evals/trajectory/`.
- Move retrieval evaluation code to `src/evals/retrieval/`.
- Move response/benchmark evaluation code to `src/evals/response/`.
- Add a small shared evaluator that consumes `AgentRuntime.stream()` without importing an SDK implementation.
- Update Makefile commands, tests, data references, and documentation to use `evals` terminology.
- Keep old Make targets only as documented command aliases where compatibility is useful; do not keep old Python packages.

Verification:

- Scripted trajectory/retrieval/response tests pass.
- Live flags construct `OpenAIAgentsRuntime` through the public `AgentRuntime` interface.
- No live evaluation imports the legacy ReAct Agent.

## Task 4: Isolate legacy implementations and create extension boundaries

Files:

- Move the custom ReAct Agent, custom LLM adapters, old multi-Agent orchestrator, and their private observability helper under `legacy/`.
- Remove root `app.py` as an active Streamlit product entry and archive Streamlit status under `legacy/streamlit/README.md`.
- Make short-term memory compression injectable with a deterministic fallback so `src/memory/` does not import legacy LLM adapters.
- Keep the active RAG path on `SimpleReranker`; isolate the unused LLM reranker behavior with legacy code.
- Add `src/hooks/`, `src/commands/`, `src/plugins/`, `src/subagents/`, `src/worktrees/`, `src/sandbox/`, and `src/telemetry/` package documentation and minimal truthful exports.
- Add top-level `plugins/README.md` describing the generic plugin layout and non-compatibility guarantee.

Verification:

- Production source has no imports from `legacy`.
- No packaged command can execute the ReAct loop.
- Reserved packages state active/planned/unsupported status and expose no pretend execution APIs.

## Task 5: Make frontend activity backend-grounded

Files:

- Remove `analysisStep`, `responseStep`, and snapshot-derived lifecycle synthesis from `frontend/src/hooks/useAgentWorkspace.ts`.
- Project `skill.selected`, `run.step`, tool, permission, source, artifact, message, and terminal events into stable semantic steps.
- Track durable event IDs on projected steps and use deterministic IDs for offline demo events.
- Rebuild Run steps from the ordered event log when reopening history instead of inferring generic steps from Run status.
- Preserve the reliability behavior for SSE resume/deduplication, cancellation races, deletion races, approvals, and failed/cancelled messages.

Verification:

- Replaying the same event list produces identical ordered steps.
- Snapshots with no event log produce no fabricated steps.
- Existing interaction and reliability tests remain green.

## Task 6: Enforce architecture and update documentation

Files:

- Add `tests/test_architecture.py` for canonical dependency rules.
- Update README, development documentation, Makefile help/targets, and module maps to match actual paths.
- Update the design status when implementation is complete.

Verification:

- No stale first-party references to `src.agent.core`, `src.llm`, `src.harness`, `src.eval`, or `src.multi_agent` remain outside `legacy/` and compatibility documentation.
- `git diff --check` passes.

## Final verification

Run:

```text
make compile
make lint
make test
cd frontend && npm test
cd frontend && npm run build
git diff --check
```

Perform one local desktop/API smoke test using the current configured environment. Do not send a real model request unless credentials and user intent make that safe; injected-runtime API tests cover the execution contract without external cost.

## Completion record

Completed on 2026-08-11.

- Python compile: passed.
- Ruff: passed.
- Pytest: 112 passed, 1 skipped.
- Vitest: 60 passed.
- Electron tests: 7 passed.
- TypeScript / Vite production build: passed.
- Architecture tests: 6 passed.
- `git diff --check`: passed.

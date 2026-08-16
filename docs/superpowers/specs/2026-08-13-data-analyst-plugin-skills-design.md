# Data Analyst Plugin and Standard Skills Design

- Date: 2026-08-13
- Status: Implemented — user confirmed
- Scope: standardize data-analysis Skills and define the Plugin boundary
- Non-goal: redesign the Electron UI or replace the production Agent runtime

## 1. Decision

The project keeps one primary production Agent in `src/agent/`. The primary Agent is owned by the product and Harness; it is not owned by a Plugin.

`data-analyst` is a distributable Plugin that contributes data-analysis Skills, optional references/scripts/assets, and optional external-tool declarations. It does not contain a second primary Agent and it does not create a second model loop.

The first public Skill set contains four task-oriented Skills:

1. `analyze-data` — interpret structured data, trends, comparisons, segments, and anomalies.
2. `query-data` — answer exact database questions with read-only, validated queries.
3. `visualize-data` — choose, create, and validate charts or chart-ready data.
4. `write-analysis-report` — produce evidence-backed business reports and executive summaries.

Data profiling and data preparation remain internal workflow stages at first. They become independent Skills only when they have separate user-facing invocation, resources, and evaluation coverage.

`doc-qa` remains a host-level source-grounding Skill for business definitions and documents. It is not duplicated inside `data-analyst`.

## 2. Why the primary Agent is not in the Plugin

The primary Agent owns the product's identity, model policy, session context, permissions, run lifecycle, persistence, and user-facing conversation. Moving it into a Plugin would make the product's core runtime look replaceable and would imply that installing or removing a data package changes the application's main Agent.

The Plugin boundary is for capabilities that can be installed, versioned, enabled, disabled, and evaluated independently. A Plugin may eventually contribute a real specialist subagent, but that requires an explicit isolated-context delegation runtime. A directory named `agents/` alone is not such a runtime.

The dependency direction is therefore:

```text
Primary Agent (src/agent)
        ↓ owns orchestration
Harness (runs, sessions, permissions, tools, telemetry)
        ↓ discovers and activates
Plugin: data-analyst
        ↓ contributes
Skills + references + scripts + assets + optional MCP declarations
```

## 3. Canonical repository layout

```text
knowledge-agent/
├── src/
│   ├── agent/                 # one primary production Agent runtime
│   ├── runs/                  # Run lifecycle and durable events
│   ├── sessions/              # Session and transcript persistence
│   ├── tools/                 # host-owned atomic tools
│   ├── permissions/           # allow / ask / deny decisions
│   ├── skills/                # Skill discovery, catalog, activation
│   └── plugins/               # Plugin discovery and manifest validation
│
├── plugins/
│   └── data-analyst/
│       ├── .codex-plugin/
│       │   └── plugin.json
│       ├── skills/
│       │   ├── analyze-data/
│       │   │   ├── SKILL.md
│       │   │   ├── agents/openai.yaml       # UI metadata only
│       │   │   ├── references/
│       │   │   ├── scripts/
│       │   │   └── evaluations/
│       │   ├── query-data/
│       │   ├── visualize-data/
│       │   └── write-analysis-report/
│       ├── .mcp.json                         # optional external data services
│       └── README.md                         # package usage, not runtime rules
│
└── skills/
    └── doc-qa/                               # host-level Skill during migration
```

The packaged Plugin uses `.codex-plugin/plugin.json` as its manifest. A future compatibility adapter may read Claude-style `.claude-plugin/plugin.json`, but this design does not claim cross-runtime manifest compatibility.

## 4. Skill contract

Every Skill must have a standards-compatible `SKILL.md` with `name` and `description` in frontmatter. The description must state what the Skill does and when it should be used because it is the discovery-time routing signal.

The body contains only the workflow that must be loaded when the Skill activates:

```text
SKILL.md
├── When to use
├── Decision rules
├── Required workflow
├── Stop / clarify conditions
├── Validation gate
├── Output contract
└── Resource map
```

Detailed schema, metric definitions, templates, examples, and deterministic checks belong in the optional resource directories. Harness-only fields such as routing priority, compatibility aliases, and tool policy must not be treated as portable Skill frontmatter; they are loaded from Plugin/runtime metadata during the migration.

### 4.1 `analyze-data`

Responsibilities:

- define the analytical question, metric, dimension, grain, time range, and comparison baseline;
- retrieve or request the required data;
- inspect missingness, duplicates, outliers, sample size, and denominator validity;
- distinguish observed facts, interpretations, hypotheses, and recommendations;
- hand off chart production to `visualize-data` and formal packaging to `write-analysis-report`.

Must not be the default for an exact one-table lookup or a definition-only question.

Resources:

- `references/analysis-playbooks.md`
- `references/data-quality.md`
- `references/metric-contracts.md`
- `scripts/profile_result.py`
- `scripts/validate_analysis_payload.py`

### 4.2 `query-data`

Responsibilities:

- resolve schema, metric definition, grain, joins, filters, and time range;
- generate and execute read-only queries;
- check fields, null behavior, duplicate rows, join cardinality, bounded result size, and aggregate reconciliation;
- explain the result and its limitations.

Must not infer missing tables, silently change metric definitions, or present a failed query as a result.

Resources:

- `references/schema.md`
- `references/metric-to-schema.md`
- `references/query-quality-checklist.md`
- `scripts/validate_query.py`
- `scripts/reconcile_aggregate.py`

### 4.3 `visualize-data`

Responsibilities:

- select a chart based on the analytical question and data shape;
- preserve units, labels, ordering, missing values, and uncertainty;
- generate the project chart payload or chart artifact;
- verify that labels and values match the query result.

It does not invent numbers and does not replace the analysis or report workflow.

Resources:

- `references/chart-selection.md`
- `references/chart-quality.md`
- `scripts/validate_chart_payload.py`

### 4.4 `write-analysis-report`

Responsibilities:

- determine report type, audience, period, cutoff date, and required sections;
- include evidence, metric definitions, tables/charts, limitations, and actionable recommendations;
- keep every important numeric claim traceable to a query, source, or artifact;
- validate the final report before delivery.

Resources:

- `references/report-selection.md`
- `references/evidence-contract.md`
- `references/report-quality-checklist.md`
- `assets/monthly-report.md`
- `assets/weekly-report.md`
- `assets/executive-brief.md`
- `scripts/validate_report.py`

## 5. Automatic activation and orchestration

The user does not choose a Skill from the UI. The primary Agent receives a Skill catalog containing names and descriptions, then activates the relevant Skill through the Harness. Explicit `$skill-name` invocation remains a compatibility and debugging path, not the normal product interaction.

The Harness must support a sequence of Skill activations in one Run. A request such as “分析销售额下降原因，画图并生成月报” may activate:

```text
query-data → analyze-data → visualize-data → write-analysis-report
```

The runtime records each activation as a durable `skill.selected` event with the reason, run phase, and parent task. Skill activation never bypasses Tool permissions.

Ambiguous requests follow this policy:

- If the ambiguity changes the metric, period, or audience materially, ask one clarifying question.
- If the ambiguity is low-risk, choose the narrowest Skill and state the assumption.
- If no Skill description is a credible match, continue with the base Agent or ask for the missing data source.

## 6. Plugin responsibilities

`data-analyst/.codex-plugin/plugin.json` declares package identity, version, description, supported Skills path, and optional interface metadata. It does not define the primary Agent loop.

The Plugin loader must:

1. discover manifests under the configured Plugin directory;
2. validate the manifest and prevent duplicate Plugin/Skill names;
3. discover Skill directories and validate each `SKILL.md`;
4. load optional `agents/openai.yaml` as UI metadata only;
5. register references, scripts, assets, and evaluations as scoped resources;
6. expose declared MCP dependencies without granting them automatically;
7. reject path traversal and resources outside the Plugin root;
8. report Plugin load errors before a Run starts.

The first implementation must not execute arbitrary paths from a manifest. Scripts run only through explicit, allowlisted host wrappers and the existing permission/sandbox policy.

## 7. Tool and resource boundary

Tools remain host-owned in the first version:

| Capability | Owner | Skill use |
|---|---|---|
| `sql_query` | `src/tools/` | `query-data`, `analyze-data`, reports |
| `python_exec` | `src/tools/` | profiling, statistics, chart preparation |
| `create_chart` | `src/tools/` | `visualize-data`, reports |
| `rag_search` / `read_file` | `src/tools/` | definitions, grounding, schema |
| validation scripts | Plugin resource | invoked through host wrappers |

Skills recommend and constrain tools; Permissions decide whether a tool may run; Sandbox enforces the actual execution boundary.

## 8. Evaluation contract

Each Skill has machine-readable evaluations under `evaluations/`. Every evaluation must include:

- the original user query;
- the expected Skill or Skill sequence;
- expected and forbidden tools;
- required clarification or stop behavior;
- observable output and evidence criteria.

Minimum first-release coverage:

- two positive cases per Skill;
- one evidence-insufficient or tool-failure case per Skill;
- one near-miss routing case per Skill;
- mixed-intent routing cases covering multi-Skill sequences;
- the four existing homepage prompts, corrected to route to `doc-qa`, `query-data`, `visualize-data`, and `write-analysis-report` where appropriate.

Evaluation must not assert unstable demo numbers unless it uses a fixed fixture or seed.

## 9. Migration phases

### Phase 1 — Runtime support

- Add Plugin manifest and Skill resource models.
- Extend discovery beyond top-level `skills/*/SKILL.md`.
- Add scoped resource loading and safe script wrappers.
- Preserve current top-level Skill loading as a compatibility path.

### Phase 2 — Package and Skill content

- Create `plugins/data-analyst/` and its four canonical Skills.
- Move detailed rules into references and deterministic checks into scripts.
- Add `agents/openai.yaml` only for UI metadata.
- Keep `doc-qa` host-owned.

### Phase 3 — Model-driven routing

- Replace keyword-only selection with catalog-driven model activation.
- Support multiple Skill activations and explicit handoffs in one Run.
- Persist activation reasons and validation results in the Run trace.

### Phase 4 — UI and Evals

- Generate homepage capability cards from Plugin/Skill metadata.
- Keep the UI free of manual Skill mode switches.
- Add routing, trajectory, and result-quality evaluation suites.

## 10. Success criteria

This design is implemented when:

1. `src/agent/` remains the only primary Agent runtime.
2. Installing or disabling `data-analyst` cannot create a second model loop.
3. The Plugin loader discovers and validates the four Skills and their resources.
4. `SKILL.md` files pass the standard validator and do not depend on custom frontmatter for discovery.
5. A mixed request can activate multiple Skills with durable trace events.
6. Tool permission and sandbox checks remain enforced after Skill activation.
7. Homepage cards are derived from metadata rather than hardcoded prompts.
8. Routing and quality evaluations cover positive, negative, ambiguous, and failed cases.
9. Existing REST/SSE/Electron contracts remain compatible.

## 11. Non-goals

- Replacing the OpenAI Agents SDK in the current runtime.
- Implementing arbitrary third-party Plugin installation in the first pass.
- Adding real subagents before isolated delegation and trace semantics exist.
- Creating separate Skills for every internal function such as cleaning, sorting, or calculating.
- Rebuilding the frontend visual design as part of Skill standardization.

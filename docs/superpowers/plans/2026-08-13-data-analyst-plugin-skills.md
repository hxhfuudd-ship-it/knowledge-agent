# Data Analyst Plugin and Standard Skills Implementation Plan

- Date: 2026-08-13
- Design: `docs/superpowers/specs/2026-08-13-data-analyst-plugin-skills-design.md`
- Status: Complete
- Constraint: preserve the existing primary Agent, REST/SSE contracts, permissions, and unrelated working-tree changes

## Success criteria

1. `plugins/data-analyst/.codex-plugin/plugin.json` passes the official Plugin validator.
2. `analyze-data`, `query-data`, `visualize-data`, and `write-analysis-report` pass the standard Skill validator.
3. The production registry discovers host Skills and enabled Plugin Skills without duplicate identifiers.
4. Skill frontmatter contains only standard discovery fields; host-specific tool permissions and compatibility aliases live in scoped runtime metadata.
5. Automatic routing supports explicit invocation and ordered multi-Skill plans while remaining deterministic and testable offline.
6. Runtime instructions can contain an ordered Skill plan, emit durable activation events, and never bypass Tool permissions.
7. Skill references can be loaded only from the selected Skill root; validation scripts cannot execute arbitrary manifest paths.
8. The frontend receives capability metadata from the API instead of hardcoding the four starter cards.
9. Positive, negative, ambiguous, multi-intent, and failure evaluation cases cover the new Skills.
10. Python tests, frontend tests, production build, official validators, and `git diff --check` pass.

## Task 1: Create the standard Plugin and Skill packages

- Scaffold `plugins/data-analyst/` with `.codex-plugin/plugin.json` and `skills/`.
- Scaffold the four Skill directories with standard `SKILL.md` and `agents/openai.yaml`.
- Add only reusable references, deterministic scripts, report assets, and evaluations.
- Validate every package with the official helper scripts.

Verification:

- No placeholder text remains.
- Manifest paths resolve inside the Plugin root.
- Every Skill description clearly distinguishes its trigger boundary.

## Task 2: Implement Plugin and Skill discovery

- Add immutable Plugin and Skill resource metadata.
- Discover configured Plugin manifests and their Skill paths.
- Preserve top-level host Skill discovery for `doc-qa` and migration compatibility.
- Load `agents/openai.yaml` as UI metadata only.
- Reject duplicate names, path traversal, malformed metadata, and resources outside their roots.

Verification:

- Unit tests cover valid discovery and every rejection path.
- Disabling Plugin discovery leaves the host Skill available.

## Task 3: Implement automatic Skill planning

- Add an ordered `SkillPlan` rather than a single keyword match.
- Support explicit `$skill-name` invocation.
- Route exact queries, analysis, visualization, and report requests to the narrowest applicable Skills.
- Support ordered multi-intent plans without a second model loop.
- Keep the full Skill catalog in primary Agent instructions so the model can use the same semantic boundaries.

Verification:

- The four homepage prompts route correctly.
- Mixed requests produce a stable ordered plan with no duplicates.
- Near-miss and unrelated prompts do not activate inappropriate Skills.

## Task 4: Integrate plans with Runtime and resources

- Inject all selected Skill instructions in plan order.
- Emit one durable `skill.selected` event per activation with phase and reason.
- Use the union of selected Skill tool policies; permissions remain authoritative.
- Add a scoped read-only Skill reference Tool.
- Do not add arbitrary script execution; scripts remain validated Plugin resources until explicit host wrappers are implemented.

Verification:

- Existing approval, resume, cancellation, and completion behavior remains green.
- Runtime tests assert ordered activation events and tool filtering.
- Path traversal cannot read outside a selected Skill root.

## Task 5: Expose metadata and remove hardcoded starter cards

- Add a read-only `/api/skills` endpoint.
- Return canonical name, display name, short description, default prompt, Plugin identity, and availability.
- Fetch starter capabilities in the frontend with a safe local fallback.
- Keep Skill selection automatic; cards submit prompts rather than selecting modes.

Verification:

- API tests cover metadata shape.
- Frontend tests cover fetched and fallback capability cards.

## Task 6: Add evaluation coverage and update documentation

- Add machine-readable Skill evaluations and registry/evaluation tests.
- Update architecture and project documentation to describe the live Plugin loader and standard Skill structure.
- Remove or revise stale claims that Plugin loading is only reserved.

Verification:

- Evaluation fixtures do not depend on unstable random business totals.
- Documentation matches actual implemented behavior.

## Final verification

Run:

```text
python plugin-creator/scripts/validate_plugin.py plugins/data-analyst
python skill-creator/scripts/quick_validate.py <each-skill>
make compile
make lint
make test
cd frontend && npm test
cd frontend && npm run build
git diff --check
```

Perform a local API/desktop smoke test without sending a paid model request unless the configured environment and user intent make it safe.

## Completion record

- Python compile, Ruff, and backend tests: passed (`129 passed, 1 skipped`).
- Runtime/Plugin/architecture focused tests: passed (`56 passed`).
- Frontend and Electron tests: passed (`71` Vitest tests, `7` Electron tests).
- TypeScript/Vite production build: passed.
- Official Plugin and Skill validators: passed.
- `git diff --check`: passed.
- Runtime smoke test: API health and Skill catalog verified after restart; no paid model request made.

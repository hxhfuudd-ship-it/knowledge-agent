# Folder-backed Project Data Analysis Implementation Plan

- Date: 2026-08-15
- Design: `docs/superpowers/specs/2026-08-15-folder-backed-project-data-analysis-design.md`
- Status: In progress
- Constraint: preserve the single Agent Harness, existing Recent Threads, Plugin lifecycle, approvals, and unrelated working-tree changes

## Success criteria

1. Electron can open a local folder as an idempotent Project and show it in the sidebar.
2. Existing Threads remain under Recent; new Project Threads permanently inherit their parent Project.
3. CSV/Parquet files are scanned into an immutable app-managed DuckDB revision with a queryable catalog.
4. Project Runs freeze `project_id`, revision identity, and catalog hash; retries keep the original revision.
5. `sql_query`, `list_tables`, and `describe_table` are bound server-side to the frozen revision and cannot access arbitrary files.
6. Project data analysis never falls back to `data/databases/default.db` and never requires repeated attachments.
7. The sidebar, Project home, scan states, top bar, folder relocation, and native picker work with keyboard and narrow-window layouts.
8. Backend, frontend, Electron, migration, Harness, and end-to-end multi-table tests pass.

## Task 1: Project persistence and API contracts

- Add Project, revision, file, table, and column schema migrations.
- Add immutable `threads.project_id` and audited `runs.project_id/project_revision_id` associations.
- Implement idempotent open, list, detail, patch/archive, rescan, relocate, catalog, and table-detail Store/API methods.
- Keep unscoped current Threads compatible.

Verification:

- Existing database migration and backup tests pass.
- Opening the same canonical path returns one Project.
- Thread/Run Project invariants are enforced atomically.

## Task 2: Project scanner, catalog, and DuckDB revisions

- Add a focused `src/projects/` package for path identity, scanning, importer adapters, catalog records, and atomic revision promotion.
- Support CSV and Parquet.
- Build bounded profiles and inferred relationship hints.
- Store immutable revision databases and catalogs under the host data root.
- Preserve the last ready revision when a replacement scan fails.

Verification:

- Multi-file fixtures import deterministically.
- Bad files yield warnings without discarding good tables.
- Symlink/path escape and mixed-scan revisions are rejected.

## Task 3: Harness and Tool binding

- Add Project context to ExecutionSnapshot v2 with explicit v1 compatibility.
- Resolve Project context from the persisted Thread before Run creation.
- Compare-and-set the Project/revision identity when persisting a Run.
- Construct `list_tables`, `describe_table`, and `sql_query` against the frozen revision.
- Remove `csv_import` and the demo schema from the active data-analyst path.

Verification:

- New Turn uses the active revision; retry uses the source revision.
- SQL is read-only, bounded, and external access is disabled.
- Recent Threads do not receive Project data Tools or a default-database fallback.

## Task 4: Electron and frontend Project experience

- Add trusted native folder picker and reveal-folder IPC.
- Add Project API client types and workspace state.
- Group sidebar Threads under expandable Projects with Recent below.
- Add Project home/catalog, scan/error/empty/missing states, and top-bar Project context.
- Keep attachments message-scoped.

Verification:

- Picker cancellation is a no-op.
- Search, expand/collapse, menus, keyboard focus, and narrow layouts work.
- Creating a task inherits the selected Project.

## Task 5: Integration fixtures and final verification

- Add a small Olist-shaped related-table fixture and deterministic multi-table system case.
- Verify rescan creates a new revision and retry remains on the original revision.
- Update architecture/development documentation and remove ambiguous runtime/repository `project` names touched by this feature.

Final verification:

```text
PYTHON=.venv/bin/python ./scripts/test.sh
cd frontend && npm test
cd frontend && npm run test:electron
cd frontend && npm run build
git diff --check
```

Run the packaged/local Electron application, open a real CSV folder, inspect the catalog, and execute one Project-bound multi-table analysis using the configured model.

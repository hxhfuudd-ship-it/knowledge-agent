# Folder-backed Project Data Analysis Design

- Date: 2026-08-15
- Status: User-approved direction; written specification awaiting final review
- Scope: Local-folder Projects, Project-scoped Threads, durable data catalog revisions, Project-bound analysis Tools, and Codex-style sidebar interaction
- Migration rule: Existing unscoped Threads remain available under Recent, and the Electron application stays runnable throughout the migration
- Non-goals: remote database credentials, URL/Kaggle downloading, multi-root Projects, arbitrary filesystem write access, spreadsheet editing, or replacing the Agent Harness

## 1. Decision

Knowledge Agent will adopt a **folder-backed Project** model matching the supplied Codex-style interaction:

```text
Project = one local folder
Thread  = one durable task/conversation inside that Project
Run     = one execution against an immutable revision of that Project's data
```

Opening a folder creates or reopens one Project. Supported structured-data files under that folder are scanned into a host-owned data catalog and an app-managed DuckDB revision. Tasks created inside the Project automatically inherit that Project; the user does not attach the same files for every question.

The Project folder remains user-owned and read-only to the automatic analysis path. Knowledge Agent stores conversations, catalogs, imported query databases, and generated artifacts in its application-data directory rather than creating hidden files inside the selected folder.

This feature does not turn the folder into prompt text. The Harness supplies a compact catalog to the model and exposes bounded, read-only inspection and SQL Tools. The `data-analyst` Plugin supplies analysis workflows but does not own folder selection, file scanning, storage, credentials, or Tool authorization.

Message attachments retain their existing meaning: temporary context for one message or Thread. A folder is never serialized as an attachment.

## 2. Canonical terminology

| Term | Meaning |
|---|---|
| Project | A durable app entity backed by exactly one local root folder |
| Project root | The canonical absolute path selected through Electron's native directory picker |
| Project revision | An immutable, queryable snapshot produced by one successful folder scan/import |
| Data catalog | Tables, columns, types, row counts, file provenance, profile summaries, and inferred relationship candidates for a revision |
| Thread | A durable task/conversation, optionally owned by one Project |
| Recent Thread | An existing or newly created Thread with no `project_id`; it has attachments but no Project data context |
| Attachment | A message-scoped file copied into app-managed attachment storage |
| Artifact | A Run output such as a chart, report, or exported result |

The user-facing product uses **项目 / Project**. Internal code must not introduce competing names such as `workspace`, `dataset workspace`, or `folder agent` for the same entity. Existing uses of “workspace” for the React layout, evaluation temporary directories, and Git worktrees remain separate implementation concepts.

## 3. Product behavior

### 3.1 Sidebar information architecture

The task sidebar becomes:

```text
New task
Search tasks
Plugins

Projects
  Olist Brazilian E-Commerce
    Analyze sales trends
    Delivery delay and review scores
    Produce an operating report
  Customer churn
    Explain churn drivers

Recent
  Unscoped temporary conversation
```

Rules:

- Project rows use the folder icon and can expand or collapse.
- Child rows are Threads belonging to that Project.
- `Recent` contains only Threads whose `project_id` is null; Project Threads are not duplicated there.
- Clicking a Project selects it and opens its Project home. It does not silently create a new Thread.
- Clicking a child Thread opens that conversation and selects its parent Project.
- `New task` creates a Project Thread when a Project is selected, otherwise an unscoped Recent Thread.
- Search matches Project names, folder basenames, Thread titles, and Thread previews, while preserving the Project grouping in results.
- Reopening a previously removed folder restores the existing Project instead of creating a duplicate.

The Project row menu contains:

```text
New task
Rescan data
Reveal in Finder
Rename display name
Remove from sidebar
```

`Remove from sidebar` archives the Project registration and does not delete the source folder. It is blocked while the Project has an active Run. Reopening the same canonical folder unarchives the Project with its history intact. Destructive deletion of Project history and cached revisions is not part of this first release.

### 3.2 Opening a Project

The Projects section has an `Open folder` action. It calls an Electron main-process IPC handler that uses the native `showOpenDialog` API with `openDirectory`.

The flow is:

1. The user selects one folder.
2. Electron returns the selected absolute path only to the trusted renderer.
3. The renderer asks the local API to open the folder as a Project.
4. The backend resolves and validates the path, reuses an existing Project for the same canonical path, or creates a new Project named from the folder basename.
5. The Project appears immediately with `Scanning` status.
6. A background scan creates a Project revision without blocking sidebar navigation.
7. The Project home progressively reports discovered files, imported tables, warnings, and readiness.
8. Once a revision is ready, new Runs bind to that revision automatically.

Opening a folder with no supported data files is valid. The Project home displays an honest empty state and the Project can still hold Threads and ordinary attachments.

### 3.3 Project home

Selecting a Project row opens a lightweight Project home in the central pane. It shows:

- Project display name and local folder basename;
- data status: `Scanning`, `Ready`, `Ready with warnings`, `Stale`, `Empty`, `Missing folder`, or `Error`;
- number of supported files, imported tables, and total rows when known;
- table cards with name, source file, row count, columns, and compact quality indicators;
- inferred relationship candidates, clearly labelled as inferred rather than declared constraints;
- ignored or failed files with concise reasons;
- `New task`, `Rescan`, and `Reveal in Finder` actions.

Selecting a table opens a table detail view with column names, types, null rate, approximate distinct count, and a bounded preview. The first release does not include a spreadsheet editor or arbitrary row mutation.

### 3.4 Conversation context

When a Project Thread is open:

- the top bar shows the Project name, revision status, and table count;
- all Runs inherit the Thread's Project without asking the user to select a data source again;
- the composer remains focused on task input;
- the paperclip continues to add temporary files only;
- generated charts and reports remain associated with the Thread and the Project revision used by their Run.

A Project association is changed only through an explicit future move operation. The first release does not allow moving an existing Thread between Projects because doing so would make its prior Runs appear to have used a different data context.

### 3.5 Folder changes and missing folders

The system performs a cheap folder fingerprint check when a Project is opened or reselected. While the app is open, one debounced watcher per open Project marks it `Stale` and enqueues at most one replacement scan; repeated filesystem events never create overlapping scans.

- While a replacement revision is building, Runs continue to use the last ready revision.
- When the new revision is atomically promoted, only new Runs use it.
- If a scan fails, the last ready revision remains active and the UI displays the failure.
- If the folder is moved or deleted, Project history remains readable and the UI offers `Relocate folder`.
- If a ready revision still exists, read-only analysis continues against that clearly labelled cached revision while the folder is missing; a Project with no ready revision cannot start a data Run.
- Relocating updates the Project root only after the selected folder passes validation; it does not rewrite historical Run snapshots.

## 4. Domain model and persistence

### 4.1 Main application database

Add the following durable entities to the existing application SQLite database.

`projects`:

```text
id                  stable Project ID
display_name        user-visible name
root_path           canonical absolute path
root_path_key       normalized uniqueness key for the host platform
root_fingerprint    hash of canonical path and stable filesystem identity when available
folder_name         current basename projection
archived            sidebar visibility flag
active_revision_id  nullable ready Project revision
scan_status         idle | scanning | ready | ready_with_warnings | stale | empty | missing | error
last_error          nullable concise scan/open error
created_at
updated_at
last_opened_at
```

`project_revisions`:

```text
id                  stable revision ID
project_id          owning Project
status              building | ready | ready_with_warnings | failed
source_fingerprint  content-derived fingerprint of imported files
catalog_hash        hash of canonical catalog JSON
database_path       app-managed relative DuckDB path
file_count
table_count
row_count
warning_count
created_at
completed_at
error
```

`project_files`:

```text
id
revision_id
relative_path
format
size_bytes
modified_ns
content_hash
import_status       imported | ignored | warning | failed
table_name          nullable
error               nullable
```

`project_tables` and `project_columns` store queryable catalog projections used by the API. The first release stores relationship candidates in the canonical catalog JSON because they are derived hints, not user-authored constraints.

Schema changes:

- add nullable `threads.project_id` with a foreign key to `projects`;
- make a Thread's `project_id` immutable after creation; Project Threads cannot be silently moved or converted into Recent Threads;
- add nullable `runs.project_id` with a foreign key to `projects` for direct audit and consistency checks;
- add nullable `runs.project_revision_id` with a foreign key to `project_revisions`;
- require Project Runs to match both their owning Thread's `project_id` and their frozen `project_revision_id`;
- index Project ordering, `threads.project_id`, revision lookup, and file lookup;
- retain the complete Project context and hashes in the existing immutable execution snapshot as the audit record.

All current Threads are backfilled with `project_id = NULL` and remain under Recent. The current `data/databases/default.db` remains only as a demo/test fixture and is no longer the implicit database for Project Runs.

### 4.2 App-managed filesystem layout

Packaged builds use the Electron/backend application-data root. Development uses the existing configurable `data/` root.

```text
<app-data>/projects/<project-id>/
  revisions/
    <revision-id>/
      data.duckdb
      catalog.json
  staging/
    <scan-id>/
```

Revision construction happens in staging on the same filesystem. The backend writes the DuckDB file and canonical catalog, verifies both, then atomically renames the staging directory and updates `active_revision_id` in one database transaction. A failed scan never replaces a ready revision.

No `.knowledge-agent` directory is written into the user's Project root.

### 4.3 Identity and deduplication

Project identity is the backend-resolved canonical path key, not the display name. Opening the same path twice selects the same Project. Renaming a Project changes only `display_name`.

`root_fingerprint` identifies the folder binding and is computed from a versioned record containing the canonical real path and stable filesystem device/file identity when the platform exposes it. Directory contents, mtimes, and table data are excluded from this fingerprint; those belong to the immutable revision's `source_fingerprint`.

The first release does not attempt automatic identity preservation across arbitrary folder moves. A missing Project is repaired through `Relocate folder`; the user explicitly chooses the new path, after which the Project retains its existing ID and history.

## 5. Data catalog and query runtime

### 5.1 Importer boundary

Create a host-owned importer protocol with focused adapters. The first production slice supports:

- CSV files, including the multi-file Olist dataset;
- Parquet files, because DuckDB supports them without a separate dataframe conversion path.

Other files remain visible as unsupported/ignored rather than being silently treated as tables. JSON, Excel, SQLite, DuckDB, and remote database adapters are excluded from the first release and are not represented as working.

The scanner walks the Project root recursively with bounded limits. It skips hidden VCS/cache directories, app-managed directories, and symlinks that resolve outside the Project root. Limits for total files, per-file size, total imported bytes, scan time, and profiling work are explicit configuration values and are reported in health/runtime metadata.

### 5.2 Deterministic table naming

Each imported file maps to one table in the first release.

- The preferred table name is derived from the relative path without its extension.
- Names are normalized to lowercase SQL identifiers.
- Collisions receive a short stable suffix derived from the relative path.
- Original relative paths and original column names remain in the catalog.
- SQL-visible column identifiers are normalized only when required for query correctness; the catalog records both source and SQL names.

An importer failure for one file does not discard other usable tables. A revision with at least one valid table becomes `ready_with_warnings` when any supported file fails. A folder containing no supported files becomes `empty`; a folder containing supported files but no successfully imported table becomes `failed`.

### 5.3 Profiling and relationship candidates

Catalog creation records, within bounded work limits:

- row count and column count;
- DuckDB column type;
- null count/rate;
- approximate distinct count;
- minimum and maximum for numeric/date columns;
- a small, redacted-by-UI bounded preview;
- candidate primary keys based on uniqueness and nullability;
- candidate joins based on normalized column names, compatible types, and sampled overlap.

Candidate joins are metadata hints only. The Agent must still verify join cardinality and control totals, as required by the `query-data` Skill.

### 5.4 Project-bound Tools

Replace the global `default.db` behavior with Run-scoped Tool construction. The host supplies:

- `list_tables`: list the bound revision's tables and compact descriptions;
- `describe_table`: return verified columns, types, provenance, profile summary, and relationship candidates for one table;
- `sql_query`: execute one bounded, read-only DuckDB query against the bound immutable revision;
- `create_chart`: continue generating an Artifact from already retrieved values.

`csv_import` is removed from the normal `data-analyst` Plugin execution path. Folder ingestion is a Project service, not a model-selected Tool. This prevents an analysis Skill from overwriting a shared database or mixing unrelated datasets.

`sql_query` retains its stable name to avoid unnecessary Plugin and evaluation churn, but its implementation becomes engine-neutral at the Harness boundary and Project-bound at construction time. The `query-data`, `analyze-data`, `visualize-data`, and `write-analysis-report` Skill contracts are updated to inspect the active Project catalog instead of referring to the bundled demo schema.

### 5.5 Query isolation

The model never provides a database path or Project ID to `sql_query`. The Harness binds the Tool to the Run's frozen Project revision.

The query executor:

- opens the revision DuckDB read-only;
- disables external filesystem/network access and extension installation/loading;
- accepts one validated read-only query, including `SELECT` or a read-only `WITH` query;
- rejects mutation, `COPY`, `ATTACH`, `DETACH`, `INSTALL`, `LOAD`, external file readers, and unrestricted pragmas/settings;
- enforces timeout, memory, output-row, and output-byte limits;
- returns structured columns/rows/truncation metadata that the runtime can render as Markdown without losing provenance.

Validation must use a parser/AST or an equivalently authoritative engine boundary. Prefix and keyword-string checks alone are not accepted as the security boundary.

## 6. Harness integration

### 6.1 Context resolution

`AgentHarness` resolves Project context from the persisted Thread, never from a client-supplied Run field:

```text
Thread.project_id
  -> Project.active_revision_id
  -> freeze Project context in Run + ExecutionSnapshot
  -> construct Project-bound Tools
  -> execute the existing Agent loop
```

An unscoped Recent Thread receives no Project data Tools unless a separate temporary-attachment workflow explicitly supplies them. The model must not fall back to `default.db`.

The prompt context contains only a compact Project summary and table catalog. Rows and detailed schemas are obtained through Tools on demand.

### 6.2 Immutable Run binding

The ExecutionSnapshot schema advances from v1 to v2 because its validator requires exact top-level fields. Existing v1 snapshots remain readable through an explicit compatibility path; v1 hashes are never recomputed with v2 fields.

Snapshot v2 includes:

```json
{
  "project_context": {
    "project_id": "prj_...",
    "root_fingerprint": "sha256...",
    "revision_id": "rev_...",
    "revision_hash": "sha256...",
    "catalog_hash": "sha256...",
    "engine": "duckdb",
    "table_names": ["orders", "order_items"]
  }
}
```

The exact field validation and content hashing rules match the existing strict snapshot contract. Raw local paths are persisted in Project storage for host operations but are not placed in model instructions, Tool arguments, UI events, or Plugin content.

Retry creates a new Attempt for the same Turn and reuses the original Project revision from the source Attempt. It does not silently upgrade to the Project's current revision. A new user Turn uses the current active revision.

Snapshot construction and Run creation use a compare-and-set contract: the Store atomically verifies that the Thread still belongs to the expected Project and that `active_revision_id`, `root_fingerprint`, and catalog hash still match the values used to build the snapshot. A concurrent rescan, relocation, or archive therefore fails cleanly instead of creating a half-bound Run.

Revision garbage collection is not implemented until a retention policy can prove that no Run references the revision. First-release revisions are retained.

### 6.3 Ownership boundaries

```text
Electron main process  -> trusted native folder picker / reveal in Finder
ProjectService         -> Project lifecycle, scanning, revisions, catalog
SessionStore           -> durable Project/Thread/Run associations
AgentHarness           -> freeze context and execute one Attempt
ToolRuntime            -> enforce Project-bound Tool and policy contracts
data-analyst Plugin    -> declarative analysis workflow Skills
```

Plugins do not receive unrestricted folder paths, start scans, install data libraries, or manage DuckDB files. Hooks do not participate in the first-release Project lifecycle and never become the Project authority.

Project-scoped attachments and artifacts remain under host-managed roots such as `<app-data>/projects/<project-id>/uploads/` and `<app-data>/projects/<project-id>/artifacts/`. Their metadata includes Project, Thread, Message/Run identity, and every read/delete path is recomputed beneath the appropriate host-owned root. The user's Project root is never added to artifact deletion roots.

### 6.4 Existing naming collisions

The implementation must remove names that currently use “project” to mean the Knowledge Agent repository or a UI health label:

- repository constants named `PROJECT_ROOT` become `APP_ROOT` or `REPOSITORY_ROOT`;
- `KNOWLEDGE_AGENT_PROJECT_ROOT` becomes `KNOWLEDGE_AGENT_APP_ROOT`, with a temporary compatibility alias during migration;
- `AttachmentManager.project_data_root` becomes `host_data_root`;
- the current parameterless `build_project_tools()` becomes `build_host_tools()` until the new `build_project_tools(ProjectExecutionContext)` exists;
- `/api/health` and `RuntimeStatus.project: "default"` stop representing a selected user Project;
- frontend Thread records expose `projectId`, not an ambiguous `project` string;
- Skill and Plugin package paths remain `skill_root` and `plugin_root` concepts, not user Project roots.

The projection verb in names such as `projectCanonicalTurn()` is unrelated and remains unchanged.

## 7. API and Electron contracts

### 7.1 Electron IPC

Extend the existing trusted IPC pattern with:

```text
knowledge-agent:select-project-folder
knowledge-agent:reveal-project-folder
```

The main process verifies the requesting renderer exactly as it already does for Plugin source selection. The renderer receives no general-purpose filesystem API.

### 7.2 REST API

Add:

```text
GET    /api/projects
POST   /api/projects/open
GET    /api/projects/{project_id}
PATCH  /api/projects/{project_id}
POST   /api/projects/{project_id}/rescan
POST   /api/projects/{project_id}/relocate
GET    /api/projects/{project_id}/catalog
GET    /api/projects/{project_id}/tables/{table_name}
```

`POST /api/projects/open` accepts the path returned by trusted Electron IPC, returns `201` for a new Project or `200` for an existing Project, and starts or reuses a scan without creating duplicate concurrent work.

`PATCH /api/projects/{project_id}` handles display-name changes and `archived` state. Removing a Project from the sidebar is therefore an archive operation, not a misleading HTTP delete.

Extend `POST /api/threads` with optional `project_id`. Thread responses include `project_id`; list endpoints continue returning unscoped and Project Threads for compatibility. Run creation does not accept a Project override.

Project scans expose durable status through Project resources. While a Project reports `scanning`, the frontend polls its Project resource at a bounded one-second interval and stops on a terminal scan state or navigation away. Run SSE remains dedicated to Run events and is not overloaded with filesystem lifecycle events.

## 8. Failure semantics

| Failure | Required behavior |
|---|---|
| Folder picker cancelled | No API mutation and no error toast |
| Same folder opened twice | Select/unarchive the existing Project |
| Folder unreadable | Do not create a usable revision; show a concise Project error |
| One malformed CSV | Build remaining tables as `ready_with_warnings` and list the failed file |
| Scan interrupted or app exits | Leave staging unreferenced; clean it on startup; keep the last ready revision |
| Files change during scan | Detect the content-fingerprint mismatch before promotion, discard staging, retry once, then retain the previous revision and report `stale` with an error if files change again |
| Rescan requested twice | Coalesce into one active scan per Project |
| Folder moves | Mark missing and offer relocation; history and cached revisions remain readable |
| Active revision missing/corrupt | Refuse a new Run, report degraded Project state, and request rescan |
| Query timeout/limit | Fail only the Tool call with structured limit information |
| Project archived during active Run | Reject archive with conflict; do not cancel implicitly |

## 9. Testing and acceptance criteria

### 9.1 Backend tests

- migration preserves all existing Threads as unscoped Recent Threads;
- canonical-path deduplication returns one Project for repeated opens;
- Project Threads cannot change `project_id`, and each Project Run matches its Thread and revision;
- scanner stays under the Project root and does not follow escaping symlinks;
- CSV and Parquet import produce deterministic names and catalogs;
- one bad file yields `ready_with_warnings` when other tables succeed;
- staging promotion is atomic and a failed scan preserves the prior revision;
- `sql_query` is bound to the requested revision, read-only, externally isolated, timed, and bounded;
- `csv_import` cannot mutate a Project revision through the analysis Plugin;
- new Runs capture the active revision, while retries retain the original revision;
- Run creation rejects a concurrent Project revision/root change through compare-and-set validation;
- v1 ExecutionSnapshots retain their original validation/hash behavior while new Project Runs use v2;
- missing or corrupt revisions fail before model execution;
- Project archive never deletes the user's folder;
- attachments and artifacts cannot cross Project/Thread ownership or escape host-managed roots.

### 9.2 Electron and frontend tests

- only the trusted renderer can open/reveal a Project folder;
- cancelling the native picker causes no mutation;
- Projects render above Recent and Threads appear under exactly one parent;
- expand/collapse, keyboard navigation, search, selection, and Project menus work;
- opening a Project shows scanning, ready, warning, empty, missing, and error states;
- `New task` inherits the selected Project and creates Recent when no Project is selected;
- Project Threads show Project/revision status in the top bar;
- attachments remain message-scoped and never become Project files implicitly;
- narrow-window behavior retains usable navigation and focus handling.

### 9.3 System acceptance fixture

Add a small committed Olist-shaped fixture with at least three related CSV tables: customers, orders, and order items. A deterministic system test must:

1. open the fixture folder as a Project;
2. wait for a ready revision;
3. create a Project Thread;
4. ask for an aggregate requiring a multi-table join;
5. observe `list_tables`/`describe_table`/`sql_query` on the bound revision;
6. verify the answer against a control total;
7. modify a source file and build a second revision;
8. prove a new Turn uses the second revision and a retry of the original Turn retains the first.

The feature is complete only when the real Electron flow can open a folder containing the Olist CSV files, show all imported tables, and answer a multi-table business question without using `default.db` or reattaching those files.

## 10. Implementation boundaries and sequence

Implementation proceeds as one vertical feature but preserves runnable checkpoints:

1. Add Project/revision persistence and migrations while all existing Threads remain Recent.
2. Add Project service, scanner/importer boundary, DuckDB revisions, and catalog/query tests.
3. Add Project-bound Tools and ExecutionSnapshot v2 Project context.
4. Add REST and Electron IPC contracts.
5. Add sidebar grouping, Project home, top-bar context, and error/loading states.
6. Update the `data-analyst` Plugin contracts and remove its dependence on the demo schema/import Tool.
7. Add the Olist-shaped end-to-end fixture, migration regression tests, and packaged Electron smoke test.

No step may introduce a second Agent loop or a second Plugin runtime. The existing Harness remains the single Run lifecycle authority.

# Plugin Center and Lifecycle Design

- Date: 2026-08-13
- Status: User-confirmed direction; written specification pending final review
- Scope: Codex-aligned Plugin browser, Marketplace sources, installation lifecycle, and runtime Registry refresh
- Non-goals: a separate Skill browser, arbitrary Plugin code execution, dependency installation, Plugin signing, or a Harness rewrite

## 1. Decision

Knowledge Agent will add a first-class **Plugins** destination to the existing sidebar. The page will follow the Codex Plugins information architecture: search, installed Plugins, marketplace tabs, catalog sections, Plugin details, refresh, settings, and an Add menu.

Plugin is the install and management unit. Skill is an implementation detail shown inside a Plugin detail page. There is no separate Skill navigation item or Skill management page.

The current `data-analyst` package is the only bundled Plugin. `doc-qa` remains a host Skill and is not wrapped in a fabricated `knowledge-base` Plugin. The Plugin Center shows only real Plugins discovered from manifests or configured marketplaces.

The product optimizes for **usable open-source installation**:

- accept GitHub repository URLs, configured Git marketplaces, local marketplace roots, local Plugin directories, and `.zip` files;
- detect whether a GitHub source is a marketplace or a single compatible Plugin;
- install a compatible Plugin without a signature review or a custom permission wizard;
- keep only basic integrity checks that prevent broken packages, path escape, name collisions, or project-file overwrite;
- continue to treat Plugin content as declarative: do not import arbitrary Python/JavaScript, run installer scripts, or automatically install npm/pip dependencies.

## 2. Product behavior

### 2.1 Sidebar and navigation

The sidebar primary navigation becomes:

```text
New task
Search tasks
Plugins
```

Opening Plugins replaces the conversation workspace with the Plugin Center. The task sidebar remains visible, while the conversation composer and Run Inspector are not shown on the Plugin page. Selecting or creating a task returns to the conversation workspace.

The existing fixed sidebar-collapse button remains in the same position and works in both views.

### 2.2 Plugin Center layout

The desktop layout follows the supplied Codex reference:

```text
Plugins                                      Refresh  Settings  Add ▾

Work with Knowledge Agent in the tools you use

[ Search plugins ]

Installed
[ installed Plugin icons ... ]

[ Public ] [ Personal ]                              Filter

Featured / category sections
Plugin cards in a two-column list
```

Rules:

- `Installed` contains actual installed Plugins only.
- `Public` contains entries from configured public marketplaces.
- `Personal` contains bundled, local, and user-added sources.
- `Featured` and category sections are generated from marketplace metadata; when no marketplace supplies entries, show an honest empty state instead of demo Plugins.
- Search matches display name, Plugin name, description, category, and bundled Skill names.
- There is no top-level `Skills` tab.

Responsive behavior keeps the same content hierarchy. On narrow windows the two-column catalog becomes one column, and Plugin details open as a full-page view instead of a side panel.

### 2.3 Plugin details

Selecting a Plugin opens its detail page. It shows only information supported by its manifest and source metadata:

- icon, display name, canonical name, description, developer, category;
- version, marketplace/source, installed and enabled state;
- bundled Skills with display name and description;
- declared Apps, connectors, or MCP servers when present and supported;
- Install, Enable, Disable, or Uninstall actions as applicable.

The interaction follows Codex rather than adding a separate Knowledge Agent permission-review flow. Host permissions and approvals continue to apply when a capability actually runs.

Bundled Plugins may be enabled or disabled but cannot be uninstalled. User-installed Plugins may be enabled, disabled, and uninstalled.

### 2.4 Add menu

The Add menu contains:

```text
Add marketplace
  - GitHub shorthand or Git URL
  - Local marketplace directory

Import Plugin
  - GitHub repository URL
  - Local Plugin directory
  - ZIP file
```

For a GitHub repository URL, the backend performs lightweight detection:

1. If the repository root contains `.codex-plugin/plugin.json`, import it as one personal Plugin.
2. If the repository contains a supported `marketplace.json`, add it as a marketplace and display its entries.
3. Otherwise return a concise compatibility error and leave current state unchanged.

Adding a marketplace does not install every Plugin from it. It makes entries browsable; the user installs an entry from its detail page.

## 3. Supported Plugin contract

The first implementation supports declarative Codex-style packages:

```text
plugin-name/
├── .codex-plugin/
│   └── plugin.json
├── skills/                  optional
├── .app.json                optional metadata
├── .mcp.json                optional metadata
└── assets/                  optional
```

`skills/` continues to use the existing standard loader and may contain `SKILL.md`, `agents/openai.yaml`, references, scripts, assets, and evaluations.

First-release execution support is deliberately narrower than discovery:

- bundled Skills are loaded and may be activated automatically;
- Plugin scripts remain resources and run only through existing host-owned wrappers;
- `.app.json` and `.mcp.json` may be shown as declared integrations, but an unsupported integration is labelled as requiring future setup rather than silently executed;
- Claude Code `.claude-plugin` and DeepSeek Cordis packages are not treated as compatible unless an explicit adapter is implemented later.

## 4. Plugin identity and sources

The UI uses a stable Plugin identifier of the form:

```text
<plugin-name>@<marketplace-name>
```

Reserved source names are:

- `builtin` for repository-bundled Plugins;
- `personal` for directly imported local or GitHub Plugins.

Marketplace entries use the marketplace's declared stable name. Runtime Skill names remain globally unique across enabled Plugins. Installing or enabling a Plugin that conflicts with an enabled canonical Skill name or compatibility alias fails without changing the current Registry.

Source kinds are:

- `builtin`
- `marketplace-git`
- `marketplace-local`
- `personal-git`
- `personal-local`
- `personal-zip`

## 5. Backend architecture

### 5.1 `PluginManager`

Add `src/plugins/manager.py` as the single lifecycle authority. It owns:

- discovery across bundled and user Plugin roots;
- configured marketplace snapshots;
- installed/enabled state;
- list and detail projections for the API;
- install, enable, disable, uninstall, refresh, and marketplace operations;
- candidate validation and immutable Skill Registry snapshots;
- a monotonic Registry generation number;
- a lock that serializes lifecycle mutations.

The manager does not execute Plugin code and does not decide Tool permissions.

### 5.2 Filesystem layout

```text
plugins/                         bundled source-controlled Plugins
data/plugins/                    installed user Plugin bundles
data/plugin-marketplaces/        cached Git marketplace snapshots
data/plugin-staging/             same-filesystem temporary installs
```

All three data directories are ignored by Git. Environment variables may override the user and marketplace roots for packaged desktop builds and tests.

### 5.3 Persistence

Reuse the existing SQLite database rather than creating a second state file.

`plugin_installations` stores management state, not deletion authority:

```text
plugin_id
name
marketplace_name
source_kind
source_value
source_revision
version
enabled
installed_at
updated_at
```

`plugin_marketplaces` stores:

```text
name
source_kind
source_value
source_ref
enabled
last_refreshed_at
last_error
```

Deletion paths are always recomputed from a validated Plugin name and a manager-owned root. A path received from the client or read from the database is never used directly as a recursive deletion target.

Bundled Plugins are discovered from `plugins/`; SQLite stores only their enabled override.

### 5.4 Registry integration

Production code stops depending on the permanently cached `default_skill_registry()`.

The Manager constructs a candidate Registry from:

```text
host Skills
+ enabled bundled Plugins
+ enabled installed Plugins
```

The full candidate is validated before one immutable Registry reference is swapped in. API catalog responses and new Runs read the same Manager snapshot.

The legacy host replacements (`data-analysis`, `sql-expert`, and `report-generation`) remain hidden whenever their canonical Plugin replacements are installed, including when that Plugin is temporarily disabled. Disabling `data-analyst` must not resurrect a second legacy data-analysis product surface.

## 6. Install and lifecycle flows

### 6.1 Marketplace refresh

For a Git marketplace, clone or fetch into a manager-owned cache, optionally honoring a requested Git ref. Parse the supported `marketplace.json`, retain the last valid snapshot on refresh failure, and expose the error in Settings.

No Plugin is installed merely by refreshing a marketplace.

### 6.2 Plugin installation

```text
resolve source
→ clone, copy, or extract into staging
→ locate exactly one Plugin root
→ validate manifest and Skill resources
→ validate conflicts against the complete candidate Registry
→ atomically move into data/plugins/<validated-name>
→ persist installation as enabled
→ publish the new Registry generation
```

If any step fails, remove staging and keep the previous installed set and Registry unchanged. First release rejects an existing installed name instead of implementing upgrades or silent overwrite.

### 6.3 Enable and disable

Enable validates the complete candidate Registry before publishing it. Disable removes the Plugin from future Registry snapshots but leaves its files installed.

Both operations are persisted and survive restart.

### 6.4 Uninstall

Uninstall is available only for user-installed Plugins. It removes the Plugin from future Registry snapshots, then removes the exact manager-owned Plugin directory and installation record.

If a non-terminal Run references that Plugin, uninstall returns a clear conflict response and asks the user to wait or cancel the Run. Disable remains available because it does not delete files needed by an existing Run.

## 7. Run consistency

A Run must not change capabilities halfway through because a Plugin was enabled or disabled in another window.

At Run creation, persist a Plugin/Skill catalog snapshot containing:

- Registry generation;
- enabled Plugin IDs and versions;
- canonical Skill names, descriptions, instructions, allowed tools, compatibility aliases, and content hashes.

The Run and approval resume path use that snapshot. New Runs use the latest Manager generation. Existing active, queued, or approval-paused Runs retain their creation-time catalog.

Activated Skills continue to be recorded in the existing `RunState` context. The catalog snapshot closes the remaining gap for Skills that had not yet activated before a pause.

## 8. API contract

```text
GET    /api/plugins
GET    /api/plugins/{plugin_id}
POST   /api/plugins/install
POST   /api/plugins/{plugin_id}/enable
POST   /api/plugins/{plugin_id}/disable
DELETE /api/plugins/{plugin_id}

GET    /api/plugin-marketplaces
POST   /api/plugin-marketplaces
POST   /api/plugin-marketplaces/{name}/refresh
DELETE /api/plugin-marketplaces/{name}
```

`POST /api/plugins/install` accepts a marketplace Plugin identity or a direct GitHub/local/ZIP source. Electron uses the native file picker for local directory and ZIP selection; the web renderer does not type arbitrary filesystem paths.

Responses expose UI-safe manifest and source metadata but not absolute installation, cache, staging, or manifest paths.

Expected errors:

- `404`: unknown Plugin or marketplace;
- `409`: duplicate identity, Skill conflict, bundled uninstall, or Plugin referenced by a non-terminal Run;
- `422`: unsupported repository, invalid manifest, malformed archive, or incompatible Plugin structure;
- `502`: Git or marketplace network refresh failed and no valid cached snapshot exists.

## 9. Basic integrity checks

The implementation intentionally avoids a heavyweight trust or signing system. It keeps only checks necessary to avoid damaging the application:

- reject archive members with absolute paths, `..`, Windows-drive escapes, or symbolic links;
- reject directory sources containing symbolic links or non-regular files;
- apply practical limits to file count, individual file size, and total extracted size;
- require manifest name, directory name, and declared Skill paths to remain inside one Plugin root;
- reject duplicate Plugin identities and Skill identifiers;
- never run install hooks, package-manager commands, or arbitrary repository code;
- preserve the existing host Tool Registry, PermissionService, approval, and sandbox boundaries.

These checks are silent during normal successful installation. The user sees a normal Codex-style install interaction and only receives a concise error when a package cannot be used.

## 10. Frontend components and state

Add the following focused components:

```text
PluginCenter
PluginSearch
InstalledPluginStrip
PluginCatalogSection
PluginCard
PluginDetail
PluginAddMenu
MarketplaceSettings
```

`App` owns the top-level `chat | plugins` view. The workspace hook remains responsible for conversations; a separate `usePluginCatalog` hook owns Plugin and marketplace requests so Plugin lifecycle state does not become tangled with Run streaming state.

Mutations optimistically disable only the clicked control, then refresh the Manager-backed catalog on success. Errors use the existing toast pattern.

## 11. Verification

Backend tests must cover:

- bundled and user discovery, UI projections, ordering, and persistence;
- Git/local marketplace add, refresh, cached fallback, and removal;
- direct local, ZIP, and local-Git fixture installation;
- enable/disable Registry refresh without legacy Skill resurrection;
- user uninstall and bundled uninstall rejection;
- bad manifests, path escape, symlinks, duplicate names, and Skill alias conflicts;
- installation rollback and Registry preservation on every failure path;
- Run catalog snapshots across enable/disable and approval resume;
- API response shapes, status codes, and path redaction.

Frontend tests must cover:

- sidebar navigation and returning to chat;
- search, Public/Personal tabs, installed strip, empty catalog states, and details;
- Add menu, marketplace settings, install, enable, disable, and uninstall states;
- keyboard focus, dialog dismissal, and narrow-window behavior;
- no separate Skill navigation item.

Final verification includes Python compile, Ruff, full backend tests, Vitest, Electron tests, production build, `git diff --check`, and Browser inspection of all primary Plugin interactions.

No paid model call is required to verify Plugin management.

## 12. Success criteria

The feature is complete when:

1. The sidebar has a functional Plugins destination matching the supplied Codex layout and interaction hierarchy.
2. The page contains no separate Skill browser and no invented Plugin cards.
3. `data-analyst` appears as a bundled, enabled, non-uninstallable Plugin and exposes its four Skills in details.
4. A user can add a Git marketplace, browse its real entries, and install a compatible Plugin.
5. A user can directly import a compatible open-source Plugin from GitHub, a local directory, or ZIP.
6. User Plugins can be enabled, disabled, and uninstalled; bundled Plugins can be enabled or disabled.
7. API and Agent Runtime consume one current Registry snapshot, while existing Runs retain their creation-time Plugin catalog.
8. Failed installation or refresh never damages the previous Registry or leaves a visible partial Plugin.
9. Plugin content cannot bypass host Tool permissions, approvals, or sandbox policy.


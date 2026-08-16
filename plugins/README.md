# Plugins

Status: active Plugin content directory.

The host discovers packages through `.codex-plugin/plugin.json`. The current
`data-analyst` package contributes four standard Skills while the product's
single primary Agent remains in `src/agent/`:

- `query-data`
- `analyze-data`
- `visualize-data`
- `write-analysis-report`

`doc-qa` is a host-level Skill under `skills/`; it is intentionally not
duplicated in the data-analysis Plugin.

The implemented layout is:

```text
plugins/data-analyst/
├── .codex-plugin/
│   └── plugin.json
├── skills/
│   ├── query-data/
│   ├── analyze-data/
│   ├── visualize-data/
│   └── write-analysis-report/
└── README.md
```

Each Skill owns its `SKILL.md` and may include scoped `references/`,
`scripts/`, `assets/`, `evaluations/`, and `agents/` metadata. The `agents/`
YAML files describe UI and host runtime metadata; they are not executable
Agents or specialist subagents.

The loader validates manifests, Skill identifiers, declared paths, and
resource boundaries. It does not execute arbitrary Plugin code, install
dependencies, grant tools, or create a second model loop. Tool execution is
host-owned and remains subject to Permission and sandbox policy.

Only `.codex-plugin/plugin.json` is supported. This project does not claim
compatibility with Claude Code's `.claude-plugin/plugin.json` format.

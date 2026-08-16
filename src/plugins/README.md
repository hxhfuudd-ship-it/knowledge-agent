# Plugins runtime boundary

Status: Plugin discovery and manifest validation are active.

This package discovers `.codex-plugin/plugin.json` manifests under the
top-level `plugins/` content directory, validates their identity and Skill
paths, rejects duplicate identifiers and unsafe path boundaries, and returns
immutable definitions to the host Skill Registry. The current
`data-analyst` Plugin contributes `query-data`, `analyze-data`,
`visualize-data`, and `write-analysis-report`; the host-owned `doc-qa` Skill
continues to live under the top-level `skills/` directory.

The primary Agent remains in `src/agent/`. Files below a Skill's `agents/`
directory are metadata: `openai.yaml` is presentation metadata and
`knowledge-agent.yaml` contains host-specific routing and tool-scope values.
Neither file creates an Agent or a second model loop.

Discovery does not execute Plugin code, grant tools, install packages, or
authorize scripts. Tools remain host-owned and every execution is still
subject to the host Permission and sandbox boundaries.

Only the `.codex-plugin/plugin.json` contract is supported. Claude Code's
`.claude-plugin/plugin.json` format is not treated as compatible.

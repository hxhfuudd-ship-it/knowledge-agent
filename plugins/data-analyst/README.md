# Data Analyst Plugin

This plugin contributes four task-oriented Skills to the primary Knowledge Agent:

- `query-data` answers exact questions with read-only, validated queries.
- `analyze-data` explains patterns, comparisons, anomalies, and possible drivers.
- `visualize-data` creates chart payloads that preserve source values and labels.
- `write-analysis-report` turns evidence into a decision-ready report.

The plugin does not contain a primary Agent or a separate model loop. The host Harness owns routing, tool permissions, execution, sessions, and traces. Skill scripts are deterministic validators and must only be invoked through host-approved wrappers.

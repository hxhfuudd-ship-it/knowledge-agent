# Hooks

Status: declarative host contract; runtime execution is opt-in.

`HookDefinition` uses the public lifecycle names `SessionStart`,
`UserPromptSubmit`, `PreToolUse`, `PermissionRequest`, `PostToolUse`,
`SubagentStart`, `SubagentStop`, `Stop`, and `SessionEnd`.  `HookRegistry`
sorts definitions and matches them deterministically.  A host-owned executor
receives immutable JSON context and must run the argv command inside the active
sandbox with a timeout and output cap.  Hook output can recommend
`continue`/`allow`/`ask`/`deny`; it cannot authorize a Tool, bypass Policy, or
start another model loop.

```python
registry = HookRegistry([HookDefinition("audit-sql", "PreToolUse", ("audit",), matcher="sql")])
dispatch = registry.dispatch(HookContext("PreToolUse", payload={"tool_name": "sql_query"}), executor)
```

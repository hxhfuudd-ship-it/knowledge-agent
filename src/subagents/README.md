# Subagents

Status: declarative definition and request/result contract.

`SubagentDefinition` describes an explicitly addressable specialist with its
own instructions, tool allow-list, turn budget, and isolation profile.
`SubagentRegistry.request()` creates a traceable `SubagentRequest` for a
host-owned runner.  Automatic delegation, hidden parallel loops, and a second
production model loop are intentionally not implied by this package.

```python
registry = SubagentRegistry([
    SubagentDefinition("researcher", "Find sources", "Use approved sources only."),
])
request = registry.request("researcher", prompt="Check this claim", parent_run_id=run_id)
result = runner.run(request)
```

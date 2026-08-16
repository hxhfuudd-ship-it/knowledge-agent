# Commands

Status: declarative prompt expansion contract.

`CommandDefinition` describes an explicit slash command such as `/summarize`.
`CommandRegistry.expand()` parses and expands the template into a
`CommandExpansion` that the existing Harness can submit as a normal user
turn.  Commands are never exposed as model-selected Tools and this package
does not run a model loop or execute arbitrary Plugin code.

```python
commands = CommandRegistry([
    CommandDefinition("summarize", "Summarize a file", "Summarize $file", (
        CommandArgument("file", required=True),
    )),
])
request = commands.expand("/summarize report.md")
```

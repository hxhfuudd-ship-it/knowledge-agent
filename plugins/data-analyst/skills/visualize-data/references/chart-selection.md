# Chart Selection

Choose the chart that exposes the intended relationship with the fewest assumptions.

| Question | Preferred form | Conditions |
|---|---|---|
| Compare categories | bar | Use a shared zero baseline for non-negative magnitudes; sort only when order is not semantic |
| Show change over ordered time | line | Use complete, consistently spaced periods and preserve chronological order |
| Show a small part-to-whole | pie | Use only for non-negative, mutually exclusive parts that sum to the documented whole |
| Communicate exact values | table | Prefer when lookup precision matters more than pattern |
| Show one KPI | text plus value | Include period, unit, comparison, and source |

The host's current `create_chart` tool supports `bar`, `line`, and `pie`. Do not pretend unsupported chart types were created. If scatter, histogram, box plot, stacked bars, dual axes, or uncertainty bands are necessary, explain the limitation and return chart-ready data or request an appropriate tool.

Avoid pie charts for many categories, negative values, trends, or totals with omitted categories.

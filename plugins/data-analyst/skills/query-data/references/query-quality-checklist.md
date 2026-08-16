# Query Quality Checklist

## Before execution

- Use exactly one `SELECT` or `WITH ... SELECT` statement.
- Select explicit columns; avoid `SELECT *` unless inspecting a tightly bounded sample.
- Qualify ambiguous columns with table aliases.
- Verify every join key and expected cardinality.
- Apply business filters before aggregation.
- Define how nulls affect counts, sums, and ratios.
- Use `NULLIF(denominator, 0)` for ratios.
- Add deterministic ordering to rankings and bounded details.
- Add `LIMIT` to non-aggregate detail queries.

## Dates

- State the inclusive start and exclusive end where possible.
- Avoid comparing a partial current period with a complete prior period.
- Confirm the column type before date arithmetic; use DuckDB date functions such as `date_trunc` only when the verified type supports them.
- Do not assume a time zone when timestamps are not documented.

## After execution

- Distinguish an empty result from a zero aggregate.
- Check whether the tool truncated the result.
- Compare grouped totals with an independent control total.
- Verify that row count matches the intended output grain.
- Report filters, period, metric definition, and unit with the answer.

---
name: query-data
description: Answer exact questions about structured data by resolving schema and metric definitions, generating read-only SQL, executing bounded queries, and validating joins and aggregates. Use for counts, totals, averages, rankings, filters, grouped results, table relationships, or SQL generation. Do not use for definition-only questions, exploratory driver analysis, chart-only requests, or report writing.
---

# Query Data

Produce a reproducible answer from structured data without changing the database.

## Decision rules

- Require an active Project data revision. Do not fall back to a bundled or implicit database.
- Resolve the metric, grain, filters, time range, and output shape before writing SQL.
- Call `list_tables` before querying an unfamiliar revision.
- Call `describe_table` for every table whose columns, grain, profile, or relationships affect the query.
- Retrieve the business definition when a term such as GMV, repurchase rate, or cancellation rate controls the query.
- Ask one focused question when different reasonable definitions would materially change the result.
- Hand results to `analyze-data`, `visualize-data`, or `write-analysis-report` only when the request needs those additional outcomes.

## Required workflow

1. Write a compact query contract: requested measure, dimensions, population, period, filters, grain, and expected result size.
2. Call `list_tables` and identify candidate tables from the active Project revision.
3. Call `describe_table` for the selected tables. Verify SQL names, source files, column types, grain, profiles, and inferred relationships; never invent fields or joins.
4. Construct one read-only DuckDB `SELECT` or `WITH ... SELECT`. Select only needed columns and bound detail results.
5. Run `scripts/validate_query.py` before execution when a query string is available.
6. Execute with the revision-bound `sql_query`; never provide a database path or Project ID.
7. Check empty results, null behavior, duplicate grain, join cardinality, and truncated output.
8. Reconcile decision-critical aggregates with a simpler control total or run `scripts/reconcile_aggregate.py` on two JSON totals.
9. Explain the result, filters, period, units, source tables, and limitations.

## Stop or clarify

Stop rather than guess when:

- no active Project revision or queryable table is available;
- the requested table, field, or join is not present in the known schema;
- the metric or denominator is ambiguous;
- the result is empty and the difference between no matching rows and missing data is unresolved;
- a required join has unknown cardinality;
- the user requests a write operation or sensitive unrestricted detail.

Never execute `INSERT`, `UPDATE`, `DELETE`, schema changes, pragmas, attach/read functions, or multiple statements.

## Validation gate

Deliver only when:

- the SQL is read-only and contains one statement;
- selected fields exist in `describe_table` output for the frozen revision;
- joins have explicit keys and known cardinality;
- aggregate grain matches the question;
- the result is bounded and control totals reconcile within an explicit tolerance;
- the response identifies the metric scope, period, filters, unit, and source.

## Output contract

Return:

1. the direct answer;
2. a compact result table when useful;
3. the query logic and SQL;
4. metric scope, filters, period, and limitations.

Do not expose SQL when the user asks only for a concise answer unless reproducibility or ambiguity makes it useful.

## Resources

- Read `references/query-quality-checklist.md` for joins, aggregation, dates, nulls, and bounded output.
- Run `scripts/validate_query.py` for deterministic read-only checks.
- Run `scripts/reconcile_aggregate.py` to compare primary and control totals.
- Use `evaluations/evals.json` for routing and result-quality checks.

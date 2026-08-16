---
name: visualize-data
description: Create and validate charts or chart-ready payloads from existing or retrievable data, choosing an appropriate encoding while preserving source values, labels, order, units, missingness, and uncertainty. Use when the user explicitly asks to plot, chart, visualize, compare visually, or add a chart to an analysis. Do not use for a numeric answer with no visual request, unsupported-data storytelling, or full report writing.
---

# Visualize Data

Create the smallest chart that answers the user's question without changing the meaning of the source data.

## Decision rules

- Require verified values from the active Project revision or an existing result; never chart demo values.
- Use existing verified results when available; otherwise activate `query-data` before charting.
- Choose the chart from the analytical question and data shape, not from decoration preferences.
- Prefer bar charts for category comparisons, line charts for ordered time trends, and pie charts only for a small non-negative part-to-whole with a valid total.
- Use a table instead when exact values matter more than visual pattern or when the available chart types would mislead.
- Use `analyze-data` when the request also asks what the pattern means.

## Required workflow

1. Define the visual question, audience, metric, dimension, time order, unit, and source result.
2. Select the chart using `references/chart-selection.md`.
3. Preserve source labels and values. Do not interpolate, smooth, rank, group, or remove missing values without disclosure.
4. Build a payload with `chart_type`, `title`, and `data.labels` / `data.values` compatible with `create_chart`.
5. Run `scripts/validate_chart_payload.py` before chart creation.
6. Create the chart and verify its artifact exists in the run result.
7. State what the chart shows, its period and unit, and any material limitation.

## Stop or clarify

Stop rather than invent a visual when:

- source values are absent or unverifiable;
- labels and values do not align;
- unit, metric, or time order is unresolved;
- the requested chart implies a part-to-whole relationship that the data does not satisfy;
- mixed units would require an unsupported or misleading axis.

Ask one focused question when the choice between alternative metrics or periods would materially change the chart.

## Validation gate

Deliver only when:

- labels and values are non-empty and have equal length;
- values are finite numbers;
- the chart type suits the relationship;
- line-chart labels are in a meaningful supplied order;
- pie values are non-negative and represent a documented whole;
- title, unit, metric, period, and source are traceable;
- the generated values exactly match the verified source result.

## Output contract

Return:

1. the chart artifact;
2. a one- or two-sentence interpretation;
3. metric, period, unit, and source scope;
4. limitations or missing-data treatment when material.

## Resources

- Read `references/chart-selection.md` to select a chart or table.
- Read `references/chart-quality.md` for labeling, ordering, missingness, uncertainty, and accessibility checks.
- Run `scripts/validate_chart_payload.py` before `create_chart`.
- Use `evaluations/evals.json` for positive, near-miss, insufficient-data, and mixed-intent checks.

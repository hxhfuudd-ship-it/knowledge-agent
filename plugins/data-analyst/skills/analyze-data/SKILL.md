---
name: analyze-data
description: Analyze structured data to explain trends, comparisons, segments, anomalies, and plausible drivers with explicit quality checks and evidence. Use when the user asks what changed, why a metric moved, which groups differ, what is unusual, or what actions the data supports. Do not use for a single exact lookup, a chart-only request, report formatting, or a definition-only question.
---

# Analyze Data

Turn an analytical question into evidence-backed findings. Keep observed facts separate from interpretations and recommendations.

## Decision rules

- Require an active Project data revision for new structured-data analysis; never assume demo tables.
- Define the metric, dimension, grain, time range, filters, and comparison baseline before analyzing.
- Use `query-data` first when the required rows or aggregates have not been retrieved.
- Use `visualize-data` when a chart materially clarifies the finding.
- Use `write-analysis-report` only when the requested deliverable is a formal report.
- State a low-risk assumption; ask one focused question when ambiguity changes the metric, period, denominator, or population materially.

## Required workflow

1. Restate the analytical question as a testable objective.
2. Record the analysis contract: metric, grain, population, time range, filters, comparison, and source.
3. Use `list_tables` and `describe_table` to verify the active Project tables, columns, provenance, profiles, and relationship candidates before retrieving unfamiliar data.
4. Inspect row count, missingness, duplicates, coverage, outliers, and denominator validity. Run `scripts/profile_result.py` for JSON row sets when available.
5. Compare like with like. Normalize for population, time coverage, or mix changes when raw totals are misleading.
6. Produce only findings supported by returned data. Label causal explanations as hypotheses unless the design supports causality.
7. Record limitations, alternative explanations, and the next check that would reduce uncertainty.
8. Run `scripts/validate_analysis_payload.py` before presenting a structured analysis payload.

## Stop or clarify

Stop and request missing information when:

- no data source or result set supports the requested analysis;
- the metric definition or denominator is unresolved;
- compared groups use incompatible grains or time windows;
- sample size or coverage is too weak for the requested conclusion;
- a causal claim is requested from observational data without a valid design.

Do not silently replace missing data with estimates or treat correlation as causation.

## Validation gate

Deliver only when:

- every numeric finding has an evidence reference or reproducible calculation;
- metric definitions, filters, period, grain, and units are visible;
- data-quality issues that could change the conclusion are disclosed;
- facts, interpretations, hypotheses, and recommendations are distinguishable;
- the conclusion remains valid under the stated comparison basis.

## Output contract

Return, in order:

1. the answer in one or two sentences;
2. key findings with concrete values and evidence references;
3. method and metric scope;
4. limitations and alternative explanations;
5. recommended next actions, only when supported.

## Resources

- Read `references/analysis-playbooks.md` to choose a comparison, trend, segmentation, anomaly, or driver workflow.
- Read `references/data-quality.md` before interpreting unfamiliar or user-provided data.
- Read `references/metric-contracts.md` when defining a metric or comparison basis.
- Run `scripts/profile_result.py` to profile JSON records without external dependencies.
- Run `scripts/validate_analysis_payload.py` to check evidence and scope fields.
- Use `evaluations/evals.json` for positive, near-miss, failure, and mixed-intent behavior checks.

---
name: write-analysis-report
description: Write a structured, decision-ready analysis report or executive brief from verified metrics, queries, findings, and charts, keeping important claims traceable to evidence. Use when the user requests a weekly or monthly report, business review, management briefing, executive summary, or formal Markdown analysis deliverable. Do not use for a single lookup, chart-only task, exploratory analysis without a report deliverable, or unsupported narrative generation.
---

# Write Analysis Report

Turn verified analysis artifacts into a concise report that lets a reader distinguish evidence, interpretation, risk, and action.

## Decision rules

- Require verified evidence from the active Project revision or existing artifacts; never fill a report from demo data.
- Choose the report form from the audience and decision: monthly report, weekly report, or executive brief.
- Activate `query-data` and `analyze-data` first when metrics and findings do not already exist.
- Activate `visualize-data` only when a chart improves the decision; do not add decorative charts.
- Ask one focused question when period, cutoff date, audience, or decision objective materially changes the report.
- Never fill missing sections with invented metrics, causes, targets, owners, or dates.

## Required workflow

1. Record the title, audience, reporting period, cutoff date, purpose, and requested format.
2. Select a template from `assets/` using `references/report-selection.md`.
3. Build an evidence register for every important numeric or causal claim using `references/evidence-contract.md`.
4. Lead with the answer and the few findings that change a decision.
5. Include metric definitions, period, filters, comparisons, charts or tables, limitations, and actionable recommendations.
6. Distinguish observed facts, interpretations, hypotheses, decisions, and proposed actions.
7. Run `scripts/validate_report.py` on the Markdown report before delivery.

## Stop or clarify

Stop and request evidence when:

- the requested period or cutoff date is unknown;
- important numbers cannot be tied to a source or reproducible calculation;
- the report requires comparisons but the baseline is absent or incompatible;
- the requested causal conclusion is not supported;
- a chart or attachment is referenced but unavailable.

When evidence is incomplete, deliver a clearly labeled partial report only if it remains useful and the missing sections are explicit.

## Validation gate

Deliver only when:

- title, period, cutoff date, audience, and purpose are visible;
- the executive summary matches the detailed evidence;
- important numeric claims carry evidence identifiers;
- metric definitions, units, filters, and comparison baselines are explicit;
- limitations and data-quality concerns are not hidden;
- recommendations name an action, rationale, assigned owner or explicit owner gap, and time horizon where appropriate;
- referenced charts and tables exist and agree with source data.

## Output contract

Return a Markdown report based on the selected asset. Keep it proportional to the decision:

- executive brief: one page when possible;
- weekly report: changes, blockers, and next actions;
- monthly report: summary, KPI table, analysis, risks, and recommendations.

Use evidence identifiers such as `[E1]` next to important claims and define each identifier in an Evidence section.

## Resources

- Read `references/report-selection.md` to select the deliverable.
- Read `references/evidence-contract.md` to make claims traceable.
- Read `references/report-quality-checklist.md` before finalization.
- Copy and fill `assets/monthly-report.md`, `assets/weekly-report.md`, or `assets/executive-brief.md`; remove unused optional sections.
- Run `scripts/validate_report.py` with report context before delivery.
- Use `evaluations/evals.json` for routing, evidence failure, and mixed-intent checks.

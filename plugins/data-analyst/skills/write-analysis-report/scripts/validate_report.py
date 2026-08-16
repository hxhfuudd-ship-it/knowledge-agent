#!/usr/bin/env python3
"""Validate a Markdown analysis report and emit machine-readable JSON."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path


PLACEHOLDER_RE = re.compile(r"\{\{[^{}]+\}\}")
EVIDENCE_REF_RE = re.compile(r"\[(E\d+)\]")
EVIDENCE_DEF_RE = re.compile(r"^\s*[-*]\s+\*\*(E\d+)\*\*\s+[—-]\s+\S", re.MULTILINE)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("path", nargs="?", help="Markdown path; reads stdin when omitted")
    parser.add_argument("--report-type", choices=("monthly", "weekly", "executive"), required=True)
    parser.add_argument("--period", required=True)
    parser.add_argument("--cutoff-date", required=True)
    parser.add_argument("--audience", required=True)
    args = parser.parse_args()

    try:
        report = Path(args.path).read_text(encoding="utf-8") if args.path else sys.stdin.read()
    except OSError as exc:
        print(json.dumps({"ok": False, "status": "error", "errors": [str(exc)]}))
        raise SystemExit(2)

    errors: list[str] = []
    warnings: list[str] = []
    if not report.strip():
        errors.append("report is empty")
    if not re.search(r"^#\s+\S", report, re.MULTILINE):
        errors.append("report needs a level-one title")
    if PLACEHOLDER_RE.search(report):
        errors.append("report contains unresolved placeholders")
    for value, field in ((args.period, "period"), (args.cutoff_date, "cutoff date"), (args.audience, "audience")):
        if value not in report:
            errors.append(f"report does not contain the declared {field}")

    headings = report.lower()
    required_groups = {
        "executive summary": ("executive summary", "bottom line", "核心结论", "摘要"),
        "limitations": ("limitations", "risks and uncertainty", "risks and limitations", "风险", "局限"),
        "recommendations": ("recommendations", "recommended action", "next actions", "建议", "行动"),
        "evidence": ("evidence", "证据"),
    }
    for label, options in required_groups.items():
        if not any(option in headings for option in options):
            errors.append(f"report is missing a {label} section")

    refs = set(EVIDENCE_REF_RE.findall(report))
    defs = set(EVIDENCE_DEF_RE.findall(report))
    if not refs:
        errors.append("report contains no evidence references such as [E1]")
    if not EVIDENCE_DEF_RE.search(report):
        errors.append("report contains no evidence definitions such as '- **E1** — ...'")
    missing_definitions = sorted(refs - defs)
    if missing_definitions:
        errors.append("evidence references missing definitions: " + ", ".join(missing_definitions))
    unused_definitions = sorted(defs - refs)
    if unused_definitions:
        warnings.append("evidence definitions are not referenced: " + ", ".join(unused_definitions))
    if len(report.split()) < 60 and len(report) < 240:
        warnings.append("report is unusually short")

    result = {
        "ok": not errors,
        "status": "fail" if errors else ("warn" if warnings else "pass"),
        "report_type": args.report_type,
        "errors": errors,
        "warnings": warnings,
        "evidence_reference_count": len(refs),
        "evidence_definition_count": len(defs),
    }
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    raise SystemExit(1 if errors else 0)


if __name__ == "__main__":
    main()

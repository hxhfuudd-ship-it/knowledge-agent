#!/usr/bin/env python3
"""Validate an evidence-backed analysis payload supplied as JSON on stdin."""

from __future__ import annotations

import json
import sys
from typing import Any


SCOPE_FIELDS = ("metric", "grain", "time_range", "source")


def text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def main() -> None:
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError as exc:
        print(json.dumps({"ok": False, "status": "error", "errors": [f"invalid JSON: {exc}"]}))
        raise SystemExit(2)

    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(payload, dict):
        errors.append("payload must be an object")
        payload = {}

    if not text(payload.get("question")):
        errors.append("question must be a non-empty string")

    scope = payload.get("scope")
    if not isinstance(scope, dict):
        errors.append("scope must be an object")
        scope = {}
    for field in SCOPE_FIELDS:
        if not text(scope.get(field)):
            errors.append(f"scope.{field} must be a non-empty string")

    findings = payload.get("findings")
    if not isinstance(findings, list) or not findings:
        errors.append("findings must be a non-empty array")
        findings = []
    for index, finding in enumerate(findings):
        if not isinstance(finding, dict):
            errors.append(f"findings[{index}] must be an object")
            continue
        if not text(finding.get("statement")):
            errors.append(f"findings[{index}].statement must be non-empty")
        if not text(finding.get("evidence_ref")):
            errors.append(f"findings[{index}].evidence_ref must be non-empty")
        kind = finding.get("kind")
        if kind not in {"fact", "interpretation", "hypothesis"}:
            errors.append(f"findings[{index}].kind must be fact, interpretation, or hypothesis")

    limitations = payload.get("limitations")
    if not isinstance(limitations, list):
        errors.append("limitations must be an array")
    elif not limitations:
        warnings.append("No limitations were recorded.")
    elif not all(text(item) for item in limitations):
        errors.append("every limitation must be a non-empty string")

    recommendations = payload.get("recommendations", [])
    if not isinstance(recommendations, list) or not all(text(item) for item in recommendations):
        errors.append("recommendations must be an array of non-empty strings")

    result = {
        "ok": not errors,
        "status": "fail" if errors else ("warn" if warnings else "pass"),
        "errors": errors,
        "warnings": warnings,
        "finding_count": len(findings),
    }
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    raise SystemExit(1 if errors else 0)


if __name__ == "__main__":
    main()

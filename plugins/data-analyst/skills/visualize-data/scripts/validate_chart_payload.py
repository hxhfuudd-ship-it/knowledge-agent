#!/usr/bin/env python3
"""Validate a Knowledge Agent create_chart payload from JSON stdin."""

from __future__ import annotations

import json
import math
import sys
from typing import Any


def nonempty(value: Any) -> bool:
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

    chart_type = payload.get("chart_type")
    if chart_type not in {"bar", "line", "pie"}:
        errors.append("chart_type must be bar, line, or pie")
    if not nonempty(payload.get("title")):
        errors.append("title must be a non-empty string")

    data = payload.get("data")
    if not isinstance(data, dict):
        errors.append("data must be an object")
        data = {}
    labels = data.get("labels")
    values = data.get("values")
    if not isinstance(labels, list) or not labels:
        errors.append("data.labels must be a non-empty array")
        labels = []
    elif not all(nonempty(label) for label in labels):
        errors.append("every label must be a non-empty string")
    if not isinstance(values, list) or not values:
        errors.append("data.values must be a non-empty array")
        values = []
    else:
        for index, value in enumerate(values):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
                errors.append(f"data.values[{index}] must be a finite number")
    if labels and values and len(labels) != len(values):
        errors.append("labels and values must have equal length")
    if labels and all(isinstance(label, str) for label in labels) and len(set(labels)) != len(labels):
        warnings.append("duplicate labels may hide distinct groups")
    if chart_type == "pie" and values:
        if any(value < 0 for value in values if isinstance(value, (int, float)) and not isinstance(value, bool)):
            errors.append("pie values cannot be negative")
        if sum(value for value in values if isinstance(value, (int, float)) and not isinstance(value, bool)) <= 0:
            errors.append("pie values must have a positive total")
        if len(values) > 7:
            warnings.append("pie charts with more than seven slices are difficult to read")
    if chart_type == "line" and len(values) < 2:
        warnings.append("a line chart needs at least two points to show change")

    result = {
        "ok": not errors,
        "status": "fail" if errors else ("warn" if warnings else "pass"),
        "errors": errors,
        "warnings": warnings,
        "point_count": len(values),
    }
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    raise SystemExit(1 if errors else 0)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Profile JSON records from stdin and emit a deterministic JSON summary."""

from __future__ import annotations

import json
import math
import sys
from collections import Counter
from typing import Any


def fail(message: str, code: int = 2) -> None:
    print(json.dumps({"ok": False, "status": "error", "errors": [message]}, ensure_ascii=False))
    raise SystemExit(code)


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def profile_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    columns = sorted({key for row in rows for key in row})
    duplicate_count = sum(count - 1 for count in Counter(canonical(row) for row in rows).values() if count > 1)
    profiles: dict[str, Any] = {}

    for column in columns:
        values = [row.get(column) for row in rows]
        present = [value for value in values if value is not None and value != ""]
        numeric = [float(value) for value in present if is_number(value)]
        entry: dict[str, Any] = {
            "missing_count": len(values) - len(present),
            "missing_rate": round((len(values) - len(present)) / len(values), 6) if values else 0,
            "distinct_count": len({canonical(value) for value in present}),
        }
        if present:
            entry["observed_types"] = sorted({type(value).__name__ for value in present})
        if numeric and len(numeric) == len(present):
            entry["numeric"] = {
                "min": min(numeric),
                "max": max(numeric),
                "mean": round(sum(numeric) / len(numeric), 6),
            }
        profiles[column] = entry

    warnings: list[str] = []
    if duplicate_count:
        warnings.append(f"Detected {duplicate_count} duplicate row(s).")
    high_missing = [name for name, item in profiles.items() if item["missing_rate"] > 0.2]
    if high_missing:
        warnings.append("Columns over 20% missing: " + ", ".join(high_missing))

    return {
        "ok": True,
        "status": "warn" if warnings else "pass",
        "row_count": len(rows),
        "column_count": len(columns),
        "duplicate_row_count": duplicate_count,
        "columns": profiles,
        "warnings": warnings,
    }


def main() -> None:
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        fail(f"stdin must contain valid JSON: {exc}")

    rows = payload.get("rows") if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        fail("input must be a JSON array of records or an object with a 'rows' array")
    if not rows:
        fail("records are empty", code=1)
    if not all(isinstance(row, dict) for row in rows):
        fail("every record must be a JSON object")

    print(json.dumps(profile_rows(rows), ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()

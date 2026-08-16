#!/usr/bin/env python3
"""Validate one bounded read-only DuckDB query from --query or stdin."""

from __future__ import annotations

import argparse
import json
import re
import sys


FORBIDDEN = {
    "ALTER", "ANALYZE", "ATTACH", "CREATE", "DELETE", "DETACH", "DROP",
    "INSERT", "PRAGMA", "REINDEX", "REPLACE", "UPDATE", "VACUUM",
}


def strip_comments(query: str) -> str:
    query = re.sub(r"/\*.*?\*/", " ", query, flags=re.DOTALL)
    return re.sub(r"--[^\n]*", " ", query)


def mask_literals(query: str) -> str:
    return re.sub(r"'(?:''|[^'])*'", "''", query)


def validate(query: str) -> dict[str, object]:
    normalized = strip_comments(query).strip()
    errors: list[str] = []
    warnings: list[str] = []
    if not normalized:
        errors.append("query is empty")
    body = normalized[:-1].strip() if normalized.endswith(";") else normalized
    if ";" in mask_literals(body):
        errors.append("multiple SQL statements are not allowed")

    masked = mask_literals(body)
    tokens = re.findall(r"[A-Za-z_]+", masked.upper())
    first = tokens[0] if tokens else ""
    if first not in {"SELECT", "WITH"}:
        errors.append("query must start with SELECT or WITH")
    found_forbidden = sorted(FORBIDDEN.intersection(tokens))
    if found_forbidden:
        errors.append("forbidden SQL keyword(s): " + ", ".join(found_forbidden))
    if first == "WITH" and "SELECT" not in tokens:
        errors.append("WITH query must contain SELECT")

    has_aggregate = bool(re.search(r"\b(COUNT|SUM|AVG|MIN|MAX)\s*\(", masked, re.IGNORECASE))
    has_group_by = bool(re.search(r"\bGROUP\s+BY\b", masked, re.IGNORECASE))
    has_limit = bool(re.search(r"\bLIMIT\s+\d+\b", masked, re.IGNORECASE))
    if not has_aggregate and not has_group_by and not has_limit:
        warnings.append("non-aggregate detail query has no LIMIT")
    if re.search(r"\bSELECT\s+\*", masked, re.IGNORECASE):
        warnings.append("SELECT * may expose unnecessary columns")
    if re.search(r"\bJOIN\b", masked, re.IGNORECASE) and not re.search(r"\b(ON|USING)\b", masked, re.IGNORECASE):
        errors.append("JOIN must declare ON or USING")

    return {
        "ok": not errors,
        "status": "fail" if errors else ("warn" if warnings else "pass"),
        "errors": errors,
        "warnings": warnings,
        "checks": {
            "single_statement": ";" not in mask_literals(body),
            "read_only_start": first in {"SELECT", "WITH"},
            "has_limit": has_limit,
            "has_aggregate": has_aggregate,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--query", help="SQL query; reads stdin when omitted")
    args = parser.parse_args()
    query = args.query if args.query is not None else sys.stdin.read()
    result = validate(query)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    raise SystemExit(0 if result["ok"] else 1)


if __name__ == "__main__":
    main()

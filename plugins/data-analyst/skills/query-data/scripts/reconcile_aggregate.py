#!/usr/bin/env python3
"""Compare a primary aggregate with an independent control total."""

from __future__ import annotations

import argparse
import json
import math
import sys


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--absolute-tolerance", type=float, default=1e-9)
    parser.add_argument("--relative-tolerance", type=float, default=1e-6)
    args = parser.parse_args()
    if args.absolute_tolerance < 0 or args.relative_tolerance < 0:
        print(json.dumps({"ok": False, "status": "error", "errors": ["tolerances must be non-negative"]}))
        raise SystemExit(2)
    try:
        payload = json.load(sys.stdin)
        primary = float(payload["primary"])
        control = float(payload["control"])
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        print(json.dumps({"ok": False, "status": "error", "errors": [f"expected numeric primary and control: {exc}"]}))
        raise SystemExit(2)

    if not math.isfinite(primary) or not math.isfinite(control):
        print(json.dumps({"ok": False, "status": "error", "errors": ["values must be finite"]}))
        raise SystemExit(2)

    difference = primary - control
    allowed = max(args.absolute_tolerance, args.relative_tolerance * max(abs(primary), abs(control)))
    passed = abs(difference) <= allowed
    result = {
        "ok": passed,
        "status": "pass" if passed else "fail",
        "primary": primary,
        "control": control,
        "difference": difference,
        "allowed_difference": allowed,
    }
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    raise SystemExit(0 if passed else 1)


if __name__ == "__main__":
    main()

"""CLI for the deterministic, full-Harness offline benchmark suite."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .runner import SystemBenchmarkRunner, load_cases


def _markdown(results: dict[str, Any]) -> str:
    lines = [
        "# System Benchmark Report",
        "",
        "| Metric | Value |",
        "|---|---:|",
        "| Total | %d |" % results["total"],
        "| Passed | %d |" % results["passed"],
        "| Quality failures | %d |" % results["quality_failure"],
        "| Execution errors | %d |" % results["execution_error"],
        "| Not evaluable | %d |" % results["not_evaluable"],
        "",
    ]
    for detail in results["details"]:
        observation = detail["observation"]
        lines.extend(
            [
                "## [%s] %s" % (detail["status"].upper(), detail["case_id"]),
                "",
                "- Scenario: `%s`" % detail["scenario"],
                "- Run: `%s`" % observation["run_id"],
                "- Terminal state: `%s`" % observation["terminal_state"],
                "- Events: %s" % ", ".join(event["type"] for event in observation["events"]),
            ]
        )
        if detail["failures"]:
            lines.append("- Failed checks: %s" % ", ".join(detail["failures"]))
        if detail["missing_evidence"]:
            lines.append("- Missing evidence: %s" % ", ".join(detail["missing_evidence"]))
        if observation.get("error_category"):
            lines.append("- Error category: `%s`" % observation["error_category"])
        if observation.get("mismatches"):
            lines.append("- Capability mismatches: %d" % len(observation["mismatches"]))
        if detail["runner_error"]:
            lines.append("- Runner error: %s" % detail["runner_error"])
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run offline AgentHarness system benchmarks")
    parser.add_argument("--cases", help="Path to a system benchmark YAML dataset")
    parser.add_argument("--output", help="Write the report to this path")
    parser.add_argument("--format", choices=("json", "markdown"), default="markdown")
    args = parser.parse_args()

    results = SystemBenchmarkRunner().run_cases(load_cases(args.cases))
    content = json.dumps(results, ensure_ascii=False, indent=2) if args.format == "json" else _markdown(results)
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(content, encoding="utf-8")
        print("System benchmark report written to: %s" % output)
    else:
        print(content)
    return 0 if results["passed"] == results["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

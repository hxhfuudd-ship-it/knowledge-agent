"""Compatibility evaluator for the original benchmark case format."""

import argparse
import time
import uuid
from pathlib import Path
from typing import Dict, List, Optional

import yaml

from src.agent.runtime import AgentRuntime, OpenAIAgentsRuntime

from .runner import collect_runtime_result


EVAL_DIR = Path(__file__).parent


class Benchmark:
    """Evaluate simple tool and keyword expectations through AgentRuntime."""

    def __init__(self, runtime: Optional[AgentRuntime] = None):
        self.runtime = runtime
        self.results: List[Dict] = []

    def load_test_cases(self, path: str = None) -> List[Dict]:
        if path is None:
            path = str(EVAL_DIR / "test_cases.yaml")
        with open(path, "r", encoding="utf-8") as file:
            data = yaml.safe_load(file)
        return data.get("test_cases", [])

    def validate_cases(self, test_cases: List[Dict] = None) -> Dict:
        if test_cases is None:
            test_cases = self.load_test_cases()

        details = []
        passed = 0
        for case in test_cases:
            missing = [key for key in ("name", "query", "category") if not case.get(key)]
            ok = (
                not missing
                and isinstance(case.get("expected_tools", []), list)
                and isinstance(case.get("expected_keywords", []), list)
            )
            if ok:
                passed += 1
            details.append(
                {
                    "name": case.get("name", ""),
                    "category": case.get("category", ""),
                    "query": case.get("query", ""),
                    "passed": ok,
                    "latency_ms": 0,
                    "error": "缺少或无效字段: %s" % ", ".join(missing) if missing else "",
                }
            )

        failed = len(test_cases) - passed
        return {
            "total": len(test_cases),
            "passed": passed,
            "failed": failed,
            "pass_rate": passed / len(test_cases) if test_cases else 0,
            "details": details,
        }

    def run(self, test_cases: List[Dict] = None) -> Dict:
        if test_cases is None:
            test_cases = self.load_test_cases()

        self.results = []
        passed = 0
        failed = 0
        for index, case in enumerate(test_cases):
            print("  [%d/%d] %s..." % (index + 1, len(test_cases), case.get("name", "unnamed")), end=" ")
            result = self._run_single(case)
            self.results.append(result)
            if result["passed"]:
                passed += 1
                print("PASS")
            else:
                failed += 1
                print("FAIL - %s" % result.get("error", ""))

        return {
            "total": len(test_cases),
            "passed": passed,
            "failed": failed,
            "pass_rate": passed / len(test_cases) if test_cases else 0,
            "details": self.results,
        }

    def _run_single(self, case: Dict) -> Dict:
        query = case.get("query", "")
        expected_tools = case.get("expected_tools", [])
        expected_keywords = case.get("expected_keywords", [])
        category = case.get("category", "general")
        start = time.perf_counter()
        try:
            if self.runtime:
                output = collect_runtime_result(
                    self.runtime,
                    run_id="benchmark-%s" % uuid.uuid4().hex[:8],
                    prompt=query,
                )
                response = output["response"]
                actual_tools = [
                    str(tool_call.get("tool") or tool_call.get("name") or "")
                    for tool_call in output["tool_calls"]
                ]
            else:
                response = ""
                actual_tools = []

            latency = (time.perf_counter() - start) * 1_000
            tool_match = all(tool in actual_tools for tool in expected_tools) if expected_tools else True
            keyword_match = all(keyword in response for keyword in expected_keywords) if expected_keywords else True
            return {
                "name": case.get("name", ""),
                "category": category,
                "query": query,
                "passed": tool_match and keyword_match,
                "tool_match": tool_match,
                "keyword_match": keyword_match,
                "actual_tools": actual_tools,
                "latency_ms": round(latency, 1),
                "response_preview": response[:200],
            }
        except Exception as exc:
            return {
                "name": case.get("name", ""),
                "category": category,
                "query": query,
                "passed": False,
                "error": str(exc),
                "latency_ms": (time.perf_counter() - start) * 1_000,
            }

    def generate_report(self, results: Dict = None) -> str:
        if results is None:
            results = self.run()

        report = """# Agent 基准测试报告

## 总体结果

| 指标 | 值 |
|------|-----|
| 总用例数 | {total} |
| 通过 | {passed} |
| 失败 | {failed} |
| 通过率 | {pass_rate:.1%} |

## 详细结果

""".format(**results)
        for result in results.get("details", []):
            status = "PASS" if result.get("passed") else "FAIL"
            report += "### [%s] %s\n" % (status, result.get("name", "unnamed"))
            report += "- 查询: %s\n" % result.get("query", "")
            report += "- 耗时: %.0fms\n" % result.get("latency_ms", 0)
            if result.get("actual_tools"):
                report += "- 调用工具: %s\n" % ", ".join(result["actual_tools"])
            if result.get("error"):
                report += "- 错误: %s\n" % result["error"]
            report += "\n"
        return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Agent benchmark cases")
    parser.add_argument("--cases", help="Path to test_cases.yaml")
    parser.add_argument("--output", help="Write Markdown report to this path")
    parser.add_argument("--live", action="store_true", help="Use the production AgentRuntime")
    args = parser.parse_args()

    benchmark = Benchmark(runtime=OpenAIAgentsRuntime() if args.live else None)
    cases = benchmark.load_test_cases(args.cases)
    results = benchmark.run(cases) if args.live else benchmark.validate_cases(cases)
    report = benchmark.generate_report(results)

    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(report, encoding="utf-8")
        print("Report written to: %s" % output_path)
    else:
        print(report)

    return 0 if results.get("failed", 0) == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

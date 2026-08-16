"""Benchmark CLI and runtime validation tests."""

from src.agent.runtime import RuntimeEvent
from src.evals.trajectory.benchmark import Benchmark


def test_benchmark_validate_cases_passes_valid_cases():
    benchmark = Benchmark()
    results = benchmark.validate_cases([
        {
            "name": "case",
            "query": "hello",
            "category": "general",
            "expected_tools": [],
            "expected_keywords": [],
        }
    ])
    assert results["passed"] == 1
    assert results["failed"] == 0
    print("  OK  benchmark validates valid cases")


def test_benchmark_validate_cases_reports_invalid_cases():
    benchmark = Benchmark()
    results = benchmark.validate_cases([{"name": "bad"}])
    assert results["passed"] == 0
    assert results["failed"] == 1
    assert "缺少" in results["details"][0]["error"]
    print("  OK  benchmark reports invalid cases")


class CompletingRuntime:
    def stream(
        self,
        *,
        thread_id,
        history,
        prompt,
        approved_tools,
        resume_state=None,
        approval_decisions=None,
        cancel_requested=None,
    ):
        del thread_id, history, prompt, approved_tools, resume_state, approval_decisions, cancel_requested
        yield RuntimeEvent(
            "tool_completed",
            {
                "id": "call_1",
                "tool_call_id": "call_1",
                "name": "calculator",
                "tool": "calculator",
                "input": {"expression": "1 + 1"},
                "output": "2",
                "success": True,
            },
        )
        yield RuntimeEvent("completed", {"response": "结果是 2", "trace": {}})


def test_benchmark_live_execution_uses_agent_runtime():
    results = Benchmark(runtime=CompletingRuntime()).run(
        [
            {
                "name": "calculator",
                "query": "1 + 1",
                "category": "calculation",
                "expected_tools": ["calculator"],
                "expected_keywords": ["2"],
            }
        ]
    )
    assert results["passed"] == 1
    assert results["details"][0]["actual_tools"] == ["calculator"]

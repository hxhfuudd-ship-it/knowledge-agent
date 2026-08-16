"""Trajectory evaluation tests over the AgentRuntime interface."""

from src.agent.runtime import RuntimeEvent
from src.evals.trajectory import runner as trajectory_runner
from src.evals.trajectory.models import TrajectoryCase, TrajectoryExpectation, TrajectoryLimits
from src.evals.trajectory.runner import ScriptedRuntime, TrajectoryEvalRunner, load_cases


class RecordingRuntime:
    def __init__(self, tool_calls=None, response="完成", artifacts=None):
        self.tool_calls = tool_calls or []
        self.response = response
        self.artifacts = artifacts or []
        self.prompts = []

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
        del thread_id, history, approved_tools, resume_state, approval_decisions
        self.prompts.append(prompt)
        for index, tool_call in enumerate(self.tool_calls, 1):
            call_id = "call_%d" % index
            started = {
                "id": call_id,
                "tool_call_id": call_id,
                "name": tool_call["name"],
                "tool": tool_call["name"],
                "input": tool_call.get("input", {}),
                "status": "running",
            }
            yield RuntimeEvent("tool_started", started)
            yield RuntimeEvent(
                "tool_completed",
                {
                    **started,
                    "output": tool_call.get("output", "ok"),
                    "success": True,
                    "status": "completed",
                },
            )
        for artifact in self.artifacts:
            yield RuntimeEvent("artifact", artifact)
        if cancel_requested and cancel_requested():
            return
        yield RuntimeEvent(
            "completed",
            {
                "response": self.response,
                "skill": None,
                "model": "recording-runtime",
                "trace": {"trace_id": "trace_live", "summary": {"tool_calls": len(self.tool_calls)}},
            },
        )


def test_trajectory_eval_validates_cases():
    results = TrajectoryEvalRunner().validate_cases(
        [
            {
                "name": "case",
                "query": "hello",
                "expect": {"tools": [], "keywords": [], "sources": []},
            }
        ]
    )
    assert results["passed"] == 1
    assert results["failed"] == 0


def test_scripted_runtime_emits_agent_runtime_events():
    runtime = ScriptedRuntime(
        {
            "tool_calls": [{"name": "calculator", "input": {"expression": "1 + 2"}}],
            "tool_outputs": {"calculator": "3"},
            "final_response": "结果是 3。",
        }
    )
    events = list(
        runtime.stream(
            thread_id="eval_case",
            history=[],
            prompt="计算",
            approved_tools=set(),
        )
    )
    assert [event.type for event in events] == ["tool_started", "tool_completed", "completed"]
    assert events[1].data["tool"] == "calculator"
    assert events[-1].data["trace"]["summary"]["tool_calls"] == 1


def test_scripted_trajectory_uses_new_default_cases_and_preserves_chart_path():
    cases = load_cases()
    results = TrajectoryEvalRunner().run_cases([cases[0], cases[2]], live=False)
    calculator, chart = results["details"]

    assert results["passed"] == 2
    assert calculator["mode"] == "scripted"
    assert calculator["tools_used"] == ["calculator"]
    assert calculator["run_id"].startswith("calculator_tool_trace-")
    assert calculator["trace"]["summary"]["tool_calls"] == 1
    assert calculator["checks"]["iterations"] is True
    assert chart["tools_used"] == ["sql_query", "create_chart"]
    assert chart["artifacts"] == [
        {
            "type": "chart",
            "kind": "chart",
            "name": "各部门人数.png",
            "path": "data/charts/各部门人数.png",
            "producer": "create_chart",
        }
    ]


def test_trajectory_eval_detects_forbidden_order_and_limit_violations():
    case = TrajectoryCase(
        name="wrong_order_case",
        query="先查数据再画图",
        expectations=TrajectoryExpectation(
            tools=["sql_query", "create_chart"],
            ordered_tools=["sql_query", "create_chart"],
            forbidden_tools=["calculator"],
            keywords=["图"],
        ),
        limits=TrajectoryLimits(min_tool_calls=2, max_tool_calls=2),
    )
    script = {
        "tool_calls": [
            {"name": "create_chart", "input": {"chart_type": "bar"}},
            {"name": "sql_query", "input": {"query": "SELECT 1"}},
            {"name": "calculator", "input": {"expression": "1 + 1"}},
        ],
        "final_response": "图已生成。",
    }

    detail = TrajectoryEvalRunner().run_case(case, script=script).to_dict()

    assert detail["passed"] is False
    assert detail["checks"]["ordered_tools"] is False
    assert detail["checks"]["forbidden_tools"] is False
    assert detail["checks"]["tool_call_limits"] is False
    assert "工具调用顺序不符合任务轨迹" in detail["violations"]
    assert "调用了禁止工具" in detail["violations"]
    assert "工具调用次数超出边界" in detail["violations"]


def test_live_trajectory_uses_injected_runtime_and_live_case_overrides():
    runtime = RecordingRuntime(
        tool_calls=[{"name": "calculator", "output": "579"}],
        response="计算结果是 579。",
    )
    raw_case = load_cases()[0]

    results = TrajectoryEvalRunner(live_runtime=runtime).run_cases([raw_case], live=True)
    detail = results["details"][0]

    assert results["passed"] == 1
    assert runtime.prompts == [raw_case["live_query"]]
    assert detail["query"] == raw_case["live_query"]
    assert detail["mode"] == "live"
    assert detail["tools_used"] == ["calculator"]


def test_live_trajectory_instantiates_openai_agents_runtime_by_default(monkeypatch):
    runtime = RecordingRuntime(
        tool_calls=[{"name": "calculator", "output": "579"}],
        response="579",
    )
    created = []

    def runtime_factory():
        created.append(True)
        return runtime

    monkeypatch.setattr(trajectory_runner, "OpenAIAgentsRuntime", runtime_factory)
    results = TrajectoryEvalRunner().run_cases([load_cases()[0]], live=True)

    assert created == [True]
    assert results["passed"] == 1

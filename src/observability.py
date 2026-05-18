"""Lightweight observability primitives for Agent runs."""
import time
import uuid
from typing import Any, Dict, List, Optional


class TraceRecorder:
    """Collects per-run events and aggregate metrics."""

    def __init__(self, root_name: str = "agent.run"):
        self.trace_id = uuid.uuid4().hex
        self.started_at = time.time()
        self.root_span_id = self._new_span_id()
        self._spans: List[Dict[str, Any]] = []
        self._span_index: Dict[str, Dict[str, Any]] = {}
        self._root_status = "running"
        self._create_span(
            span_id=self.root_span_id,
            span_type="run",
            name=root_name,
            parent_id=None,
            duration_ms=0,
            status="running",
            metadata={"phase": "root"},
        )

    @staticmethod
    def _new_span_id() -> str:
        return uuid.uuid4().hex[:12]

    def _create_span(
        self,
        span_type: str,
        name: str,
        parent_id: Optional[str],
        duration_ms: float,
        status: str,
        metadata: Optional[dict] = None,
        error: Optional[str] = None,
        span_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        span_id = span_id or self._new_span_id()
        span = {
            "span_id": span_id,
            "parent_id": parent_id,
            "trace_id": self.trace_id,
            "type": span_type,
            "name": name,
            "status": status,
            "duration_ms": round(duration_ms, 2),
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "metadata": metadata or {},
        }
        if error:
            span["error"] = error
        self._spans.append(span)
        self._span_index[span_id] = span
        return span

    def _root_span(self) -> Dict[str, Any]:
        return self._span_index[self.root_span_id]

    def _finalize_root(self):
        root = self._root_span()
        root["duration_ms"] = round((time.time() - self.started_at) * 1000, 2)
        if self._root_status == "running":
            self._root_status = "completed"
        root["status"] = self._root_status

    def add_event(self, event_type: str, name: str, duration_ms: float = 0,
                  metadata: Optional[dict] = None, error: Optional[str] = None):
        self._create_span(
            span_type=event_type,
            name=name,
            parent_id=self.root_span_id,
            duration_ms=duration_ms,
            status="error" if error else "completed",
            metadata=metadata or {},
            error=error,
        )

    def add_llm_call(self, model: str, stop_reason: str, duration_ms: float, usage: Optional[dict] = None):
        self.add_event(
            "llm",
            model or "unknown",
            duration_ms=duration_ms,
            metadata={"stop_reason": stop_reason, "usage": usage or {}},
        )

    def add_tool_call(self, name: str, duration_ms: float, success: bool,
                      input_data: Optional[dict] = None, output: str = "",
                      policy: Optional[dict] = None):
        self.add_event(
            "tool",
            name,
            duration_ms=duration_ms,
            metadata={
                "success": success,
                "input": input_data or {},
                "output_preview": str(output)[:300],
                "policy": policy or {},
            },
        )

    def add_error(self, name: str, error: str, duration_ms: float = 0):
        self._root_status = "error"
        self.add_event("error", name, duration_ms=duration_ms, error=error)

    def summary(self) -> Dict[str, Any]:
        self._finalize_root()
        child_spans = [s for s in self._spans if s["span_id"] != self.root_span_id]
        llm_events = [e for e in child_spans if e["type"] == "llm"]
        tool_events = [e for e in child_spans if e["type"] == "tool"]
        total_usage = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}

        for event in llm_events:
            usage = event.get("metadata", {}).get("usage", {}) or {}
            total_usage["input_tokens"] += int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
            total_usage["output_tokens"] += int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
            total_usage["total_tokens"] += int(usage.get("total_tokens") or 0)

        if total_usage["total_tokens"] == 0:
            total_usage["total_tokens"] = total_usage["input_tokens"] + total_usage["output_tokens"]

        return {
            "trace_id": self.trace_id,
            "total_duration_ms": round((time.time() - self.started_at) * 1000, 2),
            "llm_calls": len(llm_events),
            "tool_calls": len(tool_events),
            "tool_errors": sum(1 for e in tool_events if not e.get("metadata", {}).get("success", False)),
            "tokens": total_usage,
        }

    def to_dict(self) -> Dict[str, Any]:
        self._finalize_root()
        spans = list(self._spans)
        events = [span for span in spans if span["span_id"] != self.root_span_id]
        return {
            "trace_id": self.trace_id,
            "summary": self.summary(),
            "spans": spans,
            "events": events,
        }

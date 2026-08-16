"""Metrics shared by the evaluation packages."""

from typing import Any, Dict, List


class Metrics:
    """Compute aggregate Agent evaluation metrics."""

    @staticmethod
    def tool_accuracy(test_cases: List[Dict]) -> Dict[str, float]:
        total = len(test_cases)
        correct_tool = 0
        correct_params = 0

        for case in test_cases:
            expected = case.get("expected_tool")
            actual = case.get("actual_tool")
            if expected == actual:
                correct_tool += 1
                if case.get("expected_params") == case.get("actual_params"):
                    correct_params += 1

        return {
            "tool_selection_accuracy": correct_tool / total if total else 0,
            "param_accuracy": correct_params / total if total else 0,
            "total_cases": total,
        }

    @staticmethod
    def retrieval_quality(results: List[Dict]) -> Dict[str, float]:
        recalls = []
        mrrs = []

        for result in results:
            relevant = set(result.get("relevant_ids", []))
            retrieved = result.get("retrieved_ids", [])
            if relevant:
                recalls.append(len(relevant & set(retrieved)) / len(relevant))
            else:
                recalls.append(0)

            reciprocal_rank = 0
            for index, document_id in enumerate(retrieved):
                if document_id in relevant:
                    reciprocal_rank = 1 / (index + 1)
                    break
            mrrs.append(reciprocal_rank)

        return {
            "recall_at_k": sum(recalls) / len(recalls) if recalls else 0,
            "mrr": sum(mrrs) / len(mrrs) if mrrs else 0,
            "total_queries": len(results),
        }

    @staticmethod
    def response_quality(evaluations: List[Dict]) -> Dict[str, float]:
        accuracy_scores = [evaluation.get("accuracy", 0) for evaluation in evaluations]
        completeness_scores = [evaluation.get("completeness", 0) for evaluation in evaluations]
        relevance_scores = [evaluation.get("relevance", 0) for evaluation in evaluations]

        count = len(evaluations) or 1
        return {
            "avg_accuracy": sum(accuracy_scores) / count,
            "avg_completeness": sum(completeness_scores) / count,
            "avg_relevance": sum(relevance_scores) / count,
        }

    @staticmethod
    def latency_cost(records: List[Dict[str, Any]]) -> Dict[str, float]:
        latencies = [record.get("latency_ms", 0) for record in records]
        tokens = [record.get("total_tokens", 0) for record in records]

        return {
            "avg_latency_ms": sum(latencies) / len(latencies) if latencies else 0,
            "p95_latency_ms": sorted(latencies)[int(len(latencies) * 0.95)] if latencies else 0,
            "total_tokens": sum(tokens),
            "avg_tokens_per_query": sum(tokens) / len(tokens) if tokens else 0,
        }

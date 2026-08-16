"""确定性重排序器：对检索结果二次排序，提升相关性。"""
from typing import List, Tuple


class SimpleReranker:
    """简易重排序：基于关键词匹配度（不调用 API，用于测试）"""

    def rerank(self, query: str, documents: List[Tuple[str, float, dict]],
               top_k: int = 3) -> List[Tuple[str, float, dict]]:
        query_chars = set(query)

        scored = []
        for doc, orig_score, meta in documents:
            overlap = len(query_chars & set(doc)) / max(len(query_chars), 1)
            combined = orig_score * 0.6 + overlap * 0.4
            scored.append((doc, combined, meta))

        scored.sort(key=lambda x: x[1], reverse=True)
        return scored[:top_k]

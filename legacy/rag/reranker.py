"""Archived LLM reranker superseded by ``src.rag.SimpleReranker``."""

import logging
from typing import List, Tuple

from legacy.llm import create_llm_client

logger = logging.getLogger(__name__)


class Reranker:
    """Use the legacy LLM client to rank retrieved documents."""

    def __init__(self):
        self._llm = None

    def _get_llm(self):
        if self._llm is None:
            self._llm = create_llm_client()
        return self._llm

    def rerank(
        self,
        query: str,
        documents: List[Tuple[str, float, dict]],
        top_k: int = 3,
    ) -> List[Tuple[str, float, dict]]:
        if len(documents) <= top_k:
            return documents

        try:
            doc_list = ""
            for index, (document, _, _) in enumerate(documents):
                truncated = document[:300] + "..." if len(document) > 300 else document
                doc_list += "\n[文档%d] %s\n" % (index, truncated)

            prompt = (
                "请评估以下文档与查询的相关性。\n\n"
                "查询：%s\n\n文档列表：\n%s\n\n"
                "请返回最相关的 %d 个文档编号（从最相关到最不相关），"
                "格式为逗号分隔的数字。只返回数字，如：2,0,4"
            ) % (query, doc_list, top_k)
            response = self._get_llm().chat(
                messages=[{"role": "user", "content": prompt}],
                max_tokens=100,
            )
            indices = [
                int(value.strip())
                for value in response.text.strip().split(",")
                if value.strip().isdigit()
            ]

            reranked = []
            score = 1.0
            for index in indices[:top_k]:
                if 0 <= index < len(documents):
                    document, _, metadata = documents[index]
                    reranked.append((document, score, metadata))
                    score -= 0.1
            return reranked if reranked else documents[:top_k]
        except Exception as exc:
            logger.warning("Legacy LLM reranking failed; preserving original order: %s", exc)
            return documents[:top_k]

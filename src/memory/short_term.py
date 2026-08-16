"""短期记忆：对话上下文窗口管理，支持可注入的摘要器。"""
import logging
from copy import deepcopy
from typing import Callable, Dict, List, Optional

from .. import config

logger = logging.getLogger(__name__)


class ShortTermMemory:
    """滑动窗口管理对话历史，超长时压缩早期对话。"""

    def __init__(
        self,
        max_messages: int = 20,
        namespace: Optional[str] = None,
        summarizer: Optional[Callable[[str], str]] = None,
    ):
        self.max_messages = max_messages
        self.namespace = namespace or config.get("memory.namespace", "default")
        self.messages: List[Dict] = []
        self._summary: str = ""
        self._summarizer = summarizer

    def add(self, role: str, content: str):
        self.messages.append({"role": role, "content": content, "namespace": self.namespace})
        if len(self.messages) > self.max_messages:
            self._compress_and_trim()

    def _compress_and_trim(self):
        keep = self.max_messages // 2
        old_messages = self.messages[:-keep]
        self.messages = self.messages[-keep:]
        old_text = self._messages_to_text(old_messages)

        if self._summarizer:
            try:
                prefix = "之前的对话摘要：%s\n\n" % self._summary if self._summary else ""
                self._summary = self._summarizer(prefix + old_text)
                logger.info("对话已压缩，摘要长度: %d", len(self._summary))
                return
            except Exception as e:
                logger.warning("摘要器调用失败，使用确定性截断: %s", e)

        fallback_text = self._messages_to_text(old_messages[-4:])
        self._summary = (self._summary + "\n" + fallback_text).strip()[-500:]

    @property
    def summary(self) -> str:
        return self._summary

    def get_messages(self) -> List[Dict]:
        return deepcopy(self.messages)

    def get_context(self) -> Dict:
        return {
            "namespace": self.namespace,
            "summary": self._summary,
            "messages": self.get_messages(),
        }

    def get_summary_context(self) -> str:
        parts = []
        if self._summary:
            parts.append("对话摘要：%s" % self._summary)
        for m in self.messages[-10:]:
            role = "用户" if m["role"] == "user" else "助手"
            content = m["content"] if isinstance(m["content"], str) else str(m["content"])
            parts.append("%s: %s" % (role, content[:200]))
        return "\n".join(parts)

    @staticmethod
    def _messages_to_text(messages: List[Dict]) -> str:
        lines = []
        for m in messages:
            role = "用户" if m["role"] == "user" else "助手"
            content = m["content"] if isinstance(m["content"], str) else str(m["content"])
            lines.append("%s: %s" % (role, content[:300]))
        return "\n".join(lines)

    def clear(self):
        self.messages = []
        self._summary = ""

    def __len__(self):
        return len(self.messages)

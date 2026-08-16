"""Transcript assembly contracts shared by Run orchestration."""

from __future__ import annotations

from typing import Protocol


MAX_HISTORICAL_ATTACHMENT_MESSAGES = 12
MAX_HISTORICAL_CONTEXT_CHARS = 32_000


class AttachmentContextProvider(Protocol):
    """Supplies trusted attachment text for a persisted Transcript entry."""

    def build_prompt_context(
        self,
        message: dict,
        *,
        max_chars: int | None = None,
    ) -> str: ...


__all__ = [
    "AttachmentContextProvider",
    "MAX_HISTORICAL_ATTACHMENT_MESSAGES",
    "MAX_HISTORICAL_CONTEXT_CHARS",
]

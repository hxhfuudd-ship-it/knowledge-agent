"""PermissionRequest compatibility helpers for the current approvals API."""

from typing import Literal


PermissionDecision = Literal["approved", "rejected"]


def decision_from_approval(approved: bool) -> PermissionDecision:
    return "approved" if approved else "rejected"


__all__ = ["PermissionDecision", "decision_from_approval"]

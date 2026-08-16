"""Single decision authority for current Tool permission policy."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Mapping

from .policy import ToolPolicy


PermissionDecision = Literal["allow", "ask", "deny"]


@dataclass(frozen=True)
class PermissionResult:
    decision: PermissionDecision
    reason: str

    @property
    def allowed(self) -> bool:
        return self.decision == "allow"


class PermissionService:
    """Resolve policy plus trusted persisted user decisions.

    Hooks and a general sandbox policy are not connected yet, so this service
    intentionally implements only behavior that exists in the product today.
    """

    def evaluate(
        self,
        policy: ToolPolicy | Mapping[str, object],
        *,
        approved: bool = False,
        rejected: bool = False,
    ) -> PermissionResult:
        values = policy.to_dict() if isinstance(policy, ToolPolicy) else dict(policy)
        if rejected:
            return PermissionResult("deny", "user_rejected")
        if approved:
            return PermissionResult("allow", "user_approved")
        if bool(values.get("requires_confirmation")):
            return PermissionResult("ask", "approval_required")
        return PermissionResult("allow", "policy_allows")


__all__ = ["PermissionDecision", "PermissionResult", "PermissionService"]

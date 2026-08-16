"""Declarative policy attached to a Tool."""

import math
from dataclasses import asdict, dataclass
from typing import Tuple


@dataclass(frozen=True)
class ToolPolicy:
    """Trusted runtime policy; model-facing schemas cannot override it."""

    risk_level: str = "medium"
    requires_confirmation: bool = False
    read_only: bool = False
    destructive: bool = False
    idempotent: bool = False
    external_access: bool = False
    allowed_scopes: Tuple[str, ...] = ()
    description: str = ""
    timeout_seconds: float | None = 30.0

    def __post_init__(self):
        if self.risk_level not in {"low", "medium", "high"}:
            raise ValueError("risk_level must be one of: low, medium, high")
        if self.timeout_seconds is not None:
            timeout = float(self.timeout_seconds)
            if not math.isfinite(timeout) or timeout <= 0:
                raise ValueError("timeout_seconds must be a positive finite number or None")

    def to_dict(self) -> dict:
        data = asdict(self)
        data["allowed_scopes"] = list(self.allowed_scopes)
        return data

    def to_mcp_annotations(self) -> dict:
        return {
            "readOnlyHint": self.read_only,
            "destructiveHint": self.destructive,
            "idempotentHint": self.idempotent,
            "openWorldHint": self.external_access,
        }


__all__ = ["ToolPolicy"]

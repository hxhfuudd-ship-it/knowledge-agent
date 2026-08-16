"""Immutable definitions produced by Plugin discovery."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from ..skills.definition import SkillDefinition


@dataclass(frozen=True)
class PluginDefinition:
    name: str
    version: str
    description: str
    root_path: Path
    manifest_path: Path
    skills_path: Path
    skills: tuple[SkillDefinition, ...]
    interface: Mapping[str, Any]
    metadata: Mapping[str, Any]

    @property
    def display_name(self) -> str:
        value = self.interface.get("displayName") or self.interface.get("display_name")
        return str(value).strip() if isinstance(value, str) and value.strip() else self.name

    @property
    def short_description(self) -> str:
        value = self.interface.get("shortDescription") or self.interface.get("short_description")
        return str(value).strip() if isinstance(value, str) and value.strip() else self.description


__all__ = ["PluginDefinition"]

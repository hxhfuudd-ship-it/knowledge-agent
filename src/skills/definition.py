"""Immutable runtime representation of a filesystem Skill."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping


@dataclass(frozen=True)
class SkillInterfaceMetadata:
    """Presentation-only values loaded from ``agents/openai.yaml``."""

    display_name: str | None = None
    short_description: str | None = None
    default_prompt: str | None = None
    brand_color: str | None = None
    icon_small: Path | None = None
    icon_large: Path | None = None


@dataclass(frozen=True)
class SkillResources:
    """Validated, read-only paths scoped to one Skill directory."""

    references: tuple[Path, ...] = ()
    scripts: tuple[Path, ...] = ()
    assets: tuple[Path, ...] = ()
    evaluations: tuple[Path, ...] = ()

    @property
    def all_paths(self) -> tuple[Path, ...]:
        return self.references + self.scripts + self.assets + self.evaluations


@dataclass(frozen=True)
class SkillDefinition:
    name: str
    description: str
    instructions: str
    allowed_tools: tuple[str, ...]
    keywords: tuple[str, ...]
    compatibility_aliases: tuple[str, ...]
    source_path: Path
    metadata: Mapping[str, Any]
    plugin_name: str | None = None
    interface: SkillInterfaceMetadata = SkillInterfaceMetadata()
    resources: SkillResources = SkillResources()
    routing_examples: tuple[str, ...] = ()
    routing_negative_examples: tuple[str, ...] = ()

    @property
    def runtime_name(self) -> str:
        """Current SSE/history identifier retained during compatibility."""

        return self.compatibility_aliases[0] if self.compatibility_aliases else self.name

    @property
    def root_path(self) -> Path:
        return self.source_path.parent

    @property
    def required_tools(self) -> tuple[str, ...]:
        """Tools that must exist before this Skill may be activated.

        ``required_tools`` lives in metadata so existing frozen execution
        snapshots remain readable while Plugin manifests gain an optional
        runtime capability contract.
        """

        raw_tools = self.metadata.get("required_tools", self.metadata.get("required-tools", ()))
        if not isinstance(raw_tools, (list, tuple)):
            return ()
        return tuple(
            dict.fromkeys(
                str(tool).strip()
                for tool in raw_tools
                if isinstance(tool, str) and tool.strip()
            )
        )

    @property
    def requires_project(self) -> bool:
        return bool(self.metadata.get("requires_project", self.metadata.get("requires-project", False)))


__all__ = ["SkillDefinition", "SkillInterfaceMetadata", "SkillResources"]

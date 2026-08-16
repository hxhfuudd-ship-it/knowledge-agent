"""Registry for host and Plugin Skill definitions."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Iterable

from .definition import SkillDefinition
from .loader import DEFAULT_SKILLS_DIR, SkillLoadError, load_skills, validate_skill_identifiers

if TYPE_CHECKING:
    from ..plugins.definition import PluginDefinition


_PLUGIN_REPLACEMENTS = {
    "data-analysis": "analyze-data",
    "report-generation": "write-analysis-report",
    "sql-expert": "query-data",
}


class SkillRegistry:
    def __init__(self, skills: Iterable[SkillDefinition]):
        self._skills = tuple(skills)
        validate_skill_identifiers(self._skills)

    def list_skills(self) -> list[SkillDefinition]:
        return list(self._skills)

    def get(self, name: str) -> SkillDefinition | None:
        normalized = name.casefold()
        for skill in self._skills:
            if normalized in {skill.name.casefold(), *(alias.casefold() for alias in skill.compatibility_aliases)}:
                return skill
        return None

    def match(self, user_input: str) -> SkillDefinition | None:
        normalized = user_input.casefold()
        candidates: list[tuple[int, int, int, str, SkillDefinition]] = []
        for skill in self._skills:
            matches = [keyword for keyword in skill.keywords if keyword.casefold() in normalized]
            if not matches:
                continue
            priority = int(skill.metadata.get("routing-priority", 0) or 0)
            candidates.append((
                max(len(keyword) for keyword in matches),
                len(matches),
                priority,
                skill.name,
                skill,
            ))
        if not candidates:
            return None
        candidates.sort(key=lambda item: (-item[0], -item[1], -item[2], item[3]))
        return candidates[0][4]


def build_skill_registry(
    *,
    host_skills_dir: str | Path = DEFAULT_SKILLS_DIR,
    plugins_dir: str | Path | None = None,
    plugin_definitions: Iterable["PluginDefinition"] | None = None,
    shadowed_skill_names: Iterable[str] | None = None,
) -> SkillRegistry:
    """Combine host Skills with discovered Plugin Skills.

    During migration, each superseded host data Skill is omitted only when its
    named Plugin replacement is present. ``doc-qa`` and unrelated host Skills
    remain available.
    """

    host_skills = load_skills(host_skills_dir, required=False)
    if plugins_dir is not None and plugin_definitions is not None:
        raise ValueError("plugins_dir and plugin_definitions are mutually exclusive")
    plugin_skills: tuple[SkillDefinition, ...] = ()
    discovered_plugins = tuple(plugin_definitions or ())
    if plugins_dir is not None:
        from ..plugins import load_plugins

        discovered_plugins = load_plugins(plugins_dir)
    plugin_skills = tuple(
        skill
        for plugin in discovered_plugins
        for skill in plugin.skills
    )
    plugin_names = {
        skill.name
        for skill in plugin_skills
    }
    shadowed_names = {
        str(name)
        for name in (shadowed_skill_names if shadowed_skill_names is not None else plugin_names)
    }
    host_skills = tuple(
        skill
        for skill in host_skills
        if _PLUGIN_REPLACEMENTS.get(skill.name) not in shadowed_names
    )
    combined = host_skills + plugin_skills
    if not combined:
        raise SkillLoadError("No host or Plugin Skills were discovered")
    return SkillRegistry(combined)


@lru_cache(maxsize=1)
def default_skill_registry() -> SkillRegistry:
    from ..plugins import DEFAULT_PLUGINS_DIR

    return build_skill_registry(plugins_dir=DEFAULT_PLUGINS_DIR)


__all__ = ["SkillRegistry", "build_skill_registry", "default_skill_registry"]

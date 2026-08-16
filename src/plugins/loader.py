"""Discover and validate Plugin manifests under the project Plugin root."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import MappingProxyType
from typing import Any, Iterable, Mapping

from ..skills.loader import SkillLoadError, load_skills, validate_skill_identifiers
from .definition import PluginDefinition


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PLUGINS_DIR = PROJECT_ROOT / "plugins"
_PLUGIN_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\."
    r"(0|[1-9]\d*)\."
    r"(0|[1-9]\d*)"
    r"(?:-(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)(?:\."
    r"(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*))*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)


class PluginLoadError(ValueError):
    pass


def _freeze(value: Any) -> Any:
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


def _required_string(payload: Mapping[str, Any], field: str, path: Path) -> str:
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip():
        raise PluginLoadError("Plugin field %s must be a non-empty string in %s" % (field, path))
    return value.strip()


def _safe_relative_directory(plugin_root: Path, raw_path: Any, *, field: str) -> Path:
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise PluginLoadError("Plugin field %s must be a non-empty relative path" % field)
    relative = Path(raw_path)
    if relative.is_absolute() or ".." in relative.parts:
        raise PluginLoadError("Plugin field %s must stay inside %s" % (field, plugin_root))
    candidate = plugin_root / relative
    current = candidate
    while current != plugin_root:
        if current.is_symlink():
            raise PluginLoadError("Plugin field %s may not use symlinks" % field)
        if plugin_root not in current.parents:
            raise PluginLoadError("Plugin field %s must stay inside %s" % (field, plugin_root))
        current = current.parent
    resolved = candidate.resolve()
    if not resolved.is_relative_to(plugin_root.resolve()):
        raise PluginLoadError("Plugin field %s must stay inside %s" % (field, plugin_root))
    if not resolved.is_dir():
        raise PluginLoadError("Plugin field %s points to a missing directory: %s" % (field, resolved))
    return resolved


def load_plugin(path: str | Path) -> PluginDefinition:
    candidate = Path(path).expanduser().resolve()
    manifest_path = candidate if candidate.is_file() else candidate / ".codex-plugin" / "plugin.json"
    plugin_root = manifest_path.parent.parent.resolve()
    if not manifest_path.is_file():
        raise PluginLoadError("Plugin manifest not found: %s" % manifest_path)
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise PluginLoadError("Unable to read Plugin manifest: %s" % manifest_path) from exc
    except json.JSONDecodeError as exc:
        raise PluginLoadError("Invalid Plugin JSON in %s: %s" % (manifest_path, exc)) from exc
    if not isinstance(payload, dict):
        raise PluginLoadError("Plugin manifest must contain an object in %s" % manifest_path)

    name = _required_string(payload, "name", manifest_path)
    if _PLUGIN_NAME_RE.fullmatch(name) is None:
        raise PluginLoadError("Plugin name must be lowercase hyphen-case in %s" % manifest_path)
    if plugin_root.name != name:
        raise PluginLoadError("Plugin directory %s must match manifest name %s" % (plugin_root.name, name))
    version = _required_string(payload, "version", manifest_path)
    if _SEMVER_RE.fullmatch(version) is None:
        raise PluginLoadError("Plugin version must be strict semver in %s" % manifest_path)
    description = _required_string(payload, "description", manifest_path)
    skills_path = _safe_relative_directory(plugin_root, payload.get("skills", "./skills/"), field="skills")

    try:
        skills = load_skills(skills_path, plugin_name=name)
    except SkillLoadError as exc:
        raise PluginLoadError("Plugin %s has an invalid Skill: %s" % (name, exc)) from exc

    interface = payload.get("interface") or {}
    if not isinstance(interface, dict):
        raise PluginLoadError("Plugin field interface must be an object in %s" % manifest_path)
    metadata = {key: value for key, value in payload.items() if key != "interface"}
    return PluginDefinition(
        name=name,
        version=version,
        description=description,
        root_path=plugin_root,
        manifest_path=manifest_path,
        skills_path=skills_path,
        skills=skills,
        interface=_freeze(interface),
        metadata=_freeze(metadata),
    )


def load_plugins(
    plugins_dir: str | Path = DEFAULT_PLUGINS_DIR,
    *,
    required: bool = False,
) -> tuple[PluginDefinition, ...]:
    root = Path(plugins_dir).expanduser().resolve()
    if not root.is_dir():
        if required:
            raise PluginLoadError("Plugins directory not found: %s" % root)
        return ()
    manifest_paths = sorted(root.glob("*/.codex-plugin/plugin.json"))
    if not manifest_paths:
        if required:
            raise PluginLoadError("No Plugin manifests found under %s" % root)
        return ()
    for manifest_path in manifest_paths:
        plugin_path = manifest_path.parent.parent
        if plugin_path.is_symlink() or not manifest_path.resolve().is_relative_to(root):
            raise PluginLoadError("Plugin manifest must stay inside %s: %s" % (root, manifest_path))
    plugins = tuple(load_plugin(path) for path in manifest_paths)
    return validate_plugin_definitions(plugins)


def validate_plugin_definitions(
    plugins: Iterable[PluginDefinition],
) -> tuple[PluginDefinition, ...]:
    """Validate identifiers across Plugins discovered from one or more roots."""

    definitions = tuple(plugins)
    names: dict[str, Path] = {}
    for plugin in definitions:
        normalized = plugin.name.casefold()
        if normalized in names:
            raise PluginLoadError(
                "Duplicate Plugin name %s in %s and %s"
                % (plugin.name, names[normalized], plugin.manifest_path)
            )
        names[normalized] = plugin.manifest_path
    try:
        validate_skill_identifiers(tuple(skill for plugin in definitions for skill in plugin.skills))
    except SkillLoadError as exc:
        raise PluginLoadError(str(exc)) from exc
    return definitions


__all__ = [
    "DEFAULT_PLUGINS_DIR",
    "PluginLoadError",
    "load_plugin",
    "load_plugins",
    "validate_plugin_definitions",
]

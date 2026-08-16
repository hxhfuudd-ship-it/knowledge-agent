"""Discover and validate filesystem-backed Agent Skills."""

from __future__ import annotations

import re
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

import yaml

from .definition import SkillDefinition, SkillInterfaceMetadata, SkillResources


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SKILLS_DIR = PROJECT_ROOT / "skills"
STANDARD_FRONTMATTER_FIELDS = frozenset({"name", "description"})
_RESOURCE_DIRECTORIES = ("references", "scripts", "assets", "evaluations")
_SKILL_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class SkillLoadError(ValueError):
    pass


def _string_list(value: Any, *, field: str, path: Path) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(item, str) and item.strip() for item in value):
        raise SkillLoadError("%s must be a list of non-empty strings in %s" % (field, path))
    return tuple(dict.fromkeys(item.strip() for item in value))


def _mapping(value: Any, *, field: str, path: Path) -> Mapping[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise SkillLoadError("%s must be a mapping in %s" % (field, path))
    return value


def _read_yaml_mapping(path: Path, *, label: str) -> Mapping[str, Any]:
    try:
        payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except OSError as exc:
        raise SkillLoadError("Unable to read %s in %s" % (label, path)) from exc
    except yaml.YAMLError as exc:
        raise SkillLoadError("Invalid %s YAML in %s: %s" % (label, path, exc)) from exc
    if not isinstance(payload, dict):
        raise SkillLoadError("%s must be a mapping in %s" % (label, path))
    return payload


def _inside(root: Path, candidate: Path, *, label: str) -> Path:
    root = root.resolve()
    candidate = candidate.resolve()
    if not candidate.is_relative_to(root):
        raise SkillLoadError("%s must stay inside %s" % (label, root))
    return candidate


def _reject_symlink_components(path: Path, *, root: Path, label: str) -> None:
    current = path
    while current != root:
        if current.is_symlink():
            raise SkillLoadError("%s may not use symlinks: %s" % (label, path))
        if root not in current.parents:
            raise SkillLoadError("%s must stay inside %s" % (label, root))
        current = current.parent


def _optional_string(value: Any, *, field: str, path: Path) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise SkillLoadError("%s must be a non-empty string in %s" % (field, path))
    return value.strip()


def _boolean(value: Any, *, field: str, path: Path) -> bool:
    if not isinstance(value, bool):
        raise SkillLoadError("%s must be a boolean in %s" % (field, path))
    return value


def _ui_asset_path(value: Any, *, field: str, skill_root: Path, path: Path) -> Path | None:
    raw_path = _optional_string(value, field=field, path=path)
    if raw_path is None:
        return None
    candidate = Path(raw_path)
    if candidate.is_absolute():
        raise SkillLoadError("%s must be relative in %s" % (field, path))
    resolved = _inside(skill_root, skill_root / candidate, label=field)
    if not resolved.is_file():
        raise SkillLoadError("%s points to a missing file in %s" % (field, path))
    return resolved


def _load_interface(skill_root: Path) -> SkillInterfaceMetadata:
    path = skill_root / "agents" / "openai.yaml"
    if not path.exists():
        return SkillInterfaceMetadata()
    if not path.is_file():
        raise SkillLoadError("Skill UI metadata must be a file in %s" % path)
    payload = _read_yaml_mapping(path, label="agents/openai.yaml")
    interface = _mapping(payload.get("interface"), field="interface", path=path)
    return SkillInterfaceMetadata(
        display_name=_optional_string(interface.get("display_name"), field="interface.display_name", path=path),
        short_description=_optional_string(
            interface.get("short_description"),
            field="interface.short_description",
            path=path,
        ),
        default_prompt=_optional_string(
            interface.get("default_prompt"),
            field="interface.default_prompt",
            path=path,
        ),
        brand_color=_optional_string(interface.get("brand_color"), field="interface.brand_color", path=path),
        icon_small=_ui_asset_path(
            interface.get("icon_small"),
            field="interface.icon_small",
            skill_root=skill_root,
            path=path,
        ),
        icon_large=_ui_asset_path(
            interface.get("icon_large"),
            field="interface.icon_large",
            skill_root=skill_root,
            path=path,
        ),
    )


def _load_runtime_metadata(
    skill_root: Path,
) -> tuple[
    tuple[str, ...],
    tuple[str, ...],
    bool,
    tuple[str, ...],
    tuple[str, ...],
    tuple[str, ...],
]:
    path = skill_root / "agents" / "knowledge-agent.yaml"
    if not path.exists():
        return (), (), False, (), (), ()
    if not path.is_file():
        raise SkillLoadError("Skill runtime metadata must be a file in %s" % path)
    payload = _read_yaml_mapping(path, label="agents/knowledge-agent.yaml")
    runtime = _mapping(payload.get("runtime"), field="runtime", path=path)
    routing = _mapping(payload.get("routing"), field="routing", path=path)
    return (
        _string_list(runtime.get("allowed_tools"), field="runtime.allowed_tools", path=path),
        _string_list(runtime.get("required_tools"), field="runtime.required_tools", path=path),
        _boolean(runtime["requires_project"], field="runtime.requires_project", path=path)
        if "requires_project" in runtime
        else False,
        _string_list(
            runtime.get("compatibility_aliases"),
            field="runtime.compatibility_aliases",
            path=path,
        ),
        _string_list(routing.get("examples"), field="routing.examples", path=path),
        _string_list(
            routing.get("negative_examples"),
            field="routing.negative_examples",
            path=path,
        ),
    )


def _resource_files(skill_root: Path, directory: str) -> tuple[Path, ...]:
    root = skill_root / directory
    if not root.exists():
        return ()
    if root.is_symlink() or not root.is_dir():
        raise SkillLoadError("Skill resource directory must be a real directory: %s" % root)
    files: list[Path] = []
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise SkillLoadError("Skill resources may not contain symlinks: %s" % path)
        if path.is_file():
            files.append(_inside(skill_root, path, label="Skill resource"))
    return tuple(files)


def _load_resources(skill_root: Path) -> SkillResources:
    resources = {directory: _resource_files(skill_root, directory) for directory in _RESOURCE_DIRECTORIES}
    return SkillResources(**resources)


def load_skill(
    path: str | Path,
    *,
    plugin_name: str | None = None,
    standard_frontmatter: bool | None = None,
) -> SkillDefinition:
    raw_source_path = Path(path).expanduser().absolute()
    _reject_symlink_components(
        raw_source_path,
        root=raw_source_path.parent.parent,
        label="SKILL.md path",
    )
    source_path = raw_source_path.resolve()
    skill_root = source_path.parent
    if not source_path.is_file():
        raise SkillLoadError("SKILL.md not found: %s" % source_path)
    text = source_path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        raise SkillLoadError("Skill frontmatter must start with --- in %s" % source_path)
    try:
        _prefix, raw_frontmatter, instructions = text.split("---", 2)
    except ValueError as exc:
        raise SkillLoadError("Skill frontmatter is not closed in %s" % source_path) from exc
    try:
        frontmatter = yaml.safe_load(raw_frontmatter) or {}
    except yaml.YAMLError as exc:
        raise SkillLoadError("Invalid Skill YAML in %s: %s" % (source_path, exc)) from exc
    if not isinstance(frontmatter, dict):
        raise SkillLoadError("Skill frontmatter must be a mapping in %s" % source_path)

    raw_name = frontmatter.get("name")
    raw_description = frontmatter.get("description")
    if not isinstance(raw_name, str) or not raw_name.strip():
        raise SkillLoadError("Skill name and description are required in %s" % source_path)
    if not isinstance(raw_description, str) or not raw_description.strip():
        raise SkillLoadError("Skill name and description are required in %s" % source_path)
    name = raw_name.strip()
    description = raw_description.strip()
    if skill_root.name != name:
        raise SkillLoadError("Skill directory %s must match frontmatter name %s" % (skill_root.name, name))
    if not instructions.strip():
        raise SkillLoadError("Skill instructions are empty in %s" % source_path)

    use_standard_frontmatter = plugin_name is not None if standard_frontmatter is None else standard_frontmatter
    if use_standard_frontmatter:
        if len(name) > 64 or _SKILL_NAME_RE.fullmatch(name) is None:
            raise SkillLoadError("Plugin Skill name must be lowercase hyphen-case in %s" % source_path)
        unexpected = sorted(set(frontmatter) - STANDARD_FRONTMATTER_FIELDS)
        if unexpected:
            raise SkillLoadError(
                "Plugin Skill frontmatter only accepts name and description in %s; unexpected: %s"
                % (source_path, ", ".join(unexpected))
            )
        metadata: Mapping[str, Any] = {}
        (
            allowed_tools,
            required_tools,
            requires_project,
            aliases,
            routing_examples,
            negative_examples,
        ) = _load_runtime_metadata(skill_root)
        keywords: tuple[str, ...] = ()
        metadata = MappingProxyType(
            {
                **({"required_tools": required_tools} if required_tools else {}),
                **({"requires_project": True} if requires_project else {}),
            }
        )
    else:
        host_metadata = _mapping(frontmatter.get("metadata"), field="metadata", path=source_path)
        allowed_tools = _string_list(frontmatter.get("allowed-tools"), field="allowed-tools", path=source_path)
        keywords = _string_list(host_metadata.get("keywords"), field="metadata.keywords", path=source_path)
        aliases = _string_list(
            host_metadata.get("compatibility-aliases"),
            field="metadata.compatibility-aliases",
            path=source_path,
        )
        routing_examples = ()
        negative_examples = ()
        metadata = {
            key: value
            for key, value in host_metadata.items()
            if key not in {"keywords", "compatibility-aliases"}
        }

    return SkillDefinition(
        name=name,
        description=description,
        instructions=instructions.strip(),
        allowed_tools=allowed_tools,
        keywords=keywords,
        compatibility_aliases=aliases,
        source_path=source_path,
        metadata=MappingProxyType(dict(metadata)),
        plugin_name=plugin_name,
        interface=_load_interface(skill_root),
        resources=_load_resources(skill_root),
        routing_examples=routing_examples,
        routing_negative_examples=negative_examples,
    )


def validate_skill_identifiers(definitions: tuple[SkillDefinition, ...]) -> None:
    identifiers: dict[str, Path] = {}
    for definition in definitions:
        local_identifiers: set[str] = set()
        for identifier in (definition.name, *definition.compatibility_aliases):
            normalized = identifier.casefold()
            if normalized in local_identifiers or normalized in identifiers:
                other = identifiers.get(normalized, definition.source_path)
                raise SkillLoadError(
                    "Duplicate Skill name or alias %s in %s and %s"
                    % (identifier, other, definition.source_path)
                )
            local_identifiers.add(normalized)
            identifiers[normalized] = definition.source_path


def load_skills(
    skills_dir: str | Path = DEFAULT_SKILLS_DIR,
    *,
    plugin_name: str | None = None,
    required: bool = True,
) -> tuple[SkillDefinition, ...]:
    root = Path(skills_dir).expanduser().resolve()
    if not root.is_dir():
        if required:
            raise SkillLoadError("Skills directory not found: %s" % root)
        return ()
    definitions = tuple(
        load_skill(path, plugin_name=plugin_name)
        for path in sorted(root.glob("*/SKILL.md"))
    )
    if not definitions and required:
        raise SkillLoadError("No SKILL.md files found under %s" % root)
    validate_skill_identifiers(definitions)
    return definitions


__all__ = [
    "DEFAULT_SKILLS_DIR",
    "STANDARD_FRONTMATTER_FIELDS",
    "SkillLoadError",
    "load_skill",
    "load_skills",
    "validate_skill_identifiers",
]

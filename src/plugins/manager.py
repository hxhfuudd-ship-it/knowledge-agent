"""Plugin lifecycle management for bundled and user-installed Plugins.

The loader remains a pure filesystem validator.  This module owns the mutable
parts of the lifecycle: enablement state, user installation, uninstall safety,
and the current immutable Skill Registry snapshot.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Mapping
from urllib.parse import urlparse

from ..sessions.store import SessionStore
from ..skills.registry import SkillRegistry, build_skill_registry
from .definition import PluginDefinition
from .loader import (
    DEFAULT_PLUGINS_DIR,
    PluginLoadError,
    load_plugin,
    load_plugins,
    validate_plugin_definitions,
)


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_USER_PLUGINS_DIR = PROJECT_ROOT / "data" / "plugins"
_PLUGIN_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_MAX_ARCHIVE_FILES = 2_000
_MAX_PLUGIN_BYTES = 50 * 1024 * 1024
_MAX_ARCHIVE_COMPRESSION_RATIO = 200


class PluginManagerError(ValueError):
    """Base error for lifecycle and installation failures."""


class PluginNotFound(PluginManagerError):
    pass


class PluginConflict(PluginManagerError):
    pass


class PluginImmutable(PluginManagerError):
    pass


@dataclass(frozen=True)
class ManagedPlugin:
    definition: PluginDefinition
    origin: str
    enabled: bool

    @property
    def built_in(self) -> bool:
        return self.origin == "bundled"

    @property
    def uninstallable(self) -> bool:
        return not self.built_in


def _json_safe(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_safe(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    return value


class PluginManager:
    """Discover, persist, and atomically publish Plugin lifecycle changes."""

    def __init__(
        self,
        store: SessionStore,
        *,
        bundled_plugins_dir: str | Path = DEFAULT_PLUGINS_DIR,
        user_plugins_dir: str | Path = DEFAULT_USER_PLUGINS_DIR,
        host_skills_dir: str | Path | None = None,
    ):
        self.store = store
        self.bundled_plugins_dir = Path(bundled_plugins_dir).expanduser().resolve()
        self.user_plugins_dir = Path(user_plugins_dir).expanduser().resolve()
        self.host_skills_dir = (
            Path(host_skills_dir).expanduser().resolve()
            if host_skills_dir is not None
            else PROJECT_ROOT / "skills"
        )
        self._lock = threading.RLock()
        self._plugins: dict[str, ManagedPlugin] = {}
        self._registry: SkillRegistry | None = None
        self.reload()

    @property
    def registry(self) -> SkillRegistry:
        with self._lock:
            if self._registry is None:  # pragma: no cover - guarded by reload
                raise PluginManagerError("Plugin Registry is not initialized")
            return self._registry

    def reload(self) -> tuple[ManagedPlugin, ...]:
        """Rediscover packages and atomically publish a new Registry snapshot."""

        with self._lock:
            self.store.initialize()
            bundled = load_plugins(self.bundled_plugins_dir)
            user = load_plugins(self.user_plugins_dir)
            validate_plugin_definitions((*bundled, *user))
            discovered: dict[str, ManagedPlugin] = {}
            for origin, definitions in (("bundled", bundled), ("user", user)):
                for definition in definitions:
                    key = definition.name.casefold()
                    if key in discovered:
                        raise PluginConflict("Duplicate Plugin name: %s" % definition.name)
                    discovered[key] = ManagedPlugin(
                        definition=definition,
                        origin=origin,
                        enabled=True,
                    )

            settings = self.store.list_plugin_settings()
            plugins = {
                key: ManagedPlugin(
                    definition=plugin.definition,
                    origin=plugin.origin,
                    enabled=bool(settings.get(plugin.definition.name, {}).get("enabled", True)),
                )
                for key, plugin in discovered.items()
            }
            enabled_definitions = tuple(
                plugin.definition
                for plugin in plugins.values()
                if plugin.enabled
            )
            shadowed_skill_names = tuple(
                skill.name
                for plugin in plugins.values()
                for skill in plugin.definition.skills
            )
            registry = build_skill_registry(
                host_skills_dir=self.host_skills_dir,
                plugin_definitions=enabled_definitions,
                shadowed_skill_names=shadowed_skill_names,
            )
            self._plugins = plugins
            self._registry = registry
            return tuple(plugins[key] for key in sorted(plugins))

    def list_plugins(self) -> list[dict[str, Any]]:
        with self._lock:
            return [self._project(plugin, detail=False) for plugin in self._sorted_plugins()]

    def get_plugin(self, name: str) -> dict[str, Any]:
        with self._lock:
            return self._project(self._get_record(name), detail=True)

    def enable(self, name: str) -> dict[str, Any]:
        return self._set_enabled(name, True)

    def disable(self, name: str) -> dict[str, Any]:
        return self._set_enabled(name, False)

    def _set_enabled(self, name: str, enabled: bool) -> dict[str, Any]:
        with self._lock:
            plugin = self._get_record(name)
            previous = self.store.list_plugin_settings().get(plugin.definition.name)
            self.store.set_plugin_enabled(plugin.definition.name, enabled)
            try:
                self.reload()
            except Exception:
                if previous is None:
                    self.store.delete_plugin_setting(plugin.definition.name)
                else:
                    self.store.set_plugin_enabled(plugin.definition.name, bool(previous["enabled"]))
                self.reload()
                raise
            return self.get_plugin(plugin.definition.name)

    def install(self, source_path: str | Path) -> dict[str, Any]:
        """Install and enable a Plugin from GitHub, a directory, or a zip."""

        with self._lock:
            source_value = str(source_path).strip()
            git_source = self._git_source(source_value)
            source = None if git_source else Path(source_value).expanduser().absolute()
            if source is not None and not source.exists():
                raise PluginManagerError("Plugin source not found: %s" % source)
            self.user_plugins_dir.parent.mkdir(parents=True, exist_ok=True)
            self.user_plugins_dir.mkdir(parents=True, exist_ok=True)
            stage_area: Path | None = None
            stage_plugin: Path | None = None
            target: Path | None = None
            try:
                stage_area = Path(
                    tempfile.mkdtemp(prefix=".plugin-stage-", dir=str(self.user_plugins_dir.parent))
                )
                if git_source:
                    payload = stage_area / "repository"
                    self._clone_repository(git_source[0], payload, ref=git_source[1])
                    repository_metadata = payload / ".git"
                    if repository_metadata.exists():
                        shutil.rmtree(repository_metadata, ignore_errors=True)
                else:
                    payload = stage_area / "payload"
                    payload.mkdir()
                if source is not None and source.is_dir():
                    self._copy_directory(source, payload)
                elif source is not None and source.is_file() and source.suffix.casefold() == ".zip":
                    self._extract_zip(source, payload)
                elif source is not None:
                    raise PluginManagerError("Plugin source must be a directory or .zip archive")

                source_root = self._locate_plugin_root(payload)
                name = self._manifest_name(source_root)
                target = self.user_plugins_dir / name
                if name.casefold() in self._plugins:
                    raise PluginConflict("Plugin is already installed: %s" % name)
                if target.exists() or target.is_symlink():
                    raise PluginConflict("Plugin target already exists: %s" % name)
                stage_plugin = stage_area / name
                os.replace(source_root, stage_plugin)
                definition = load_plugin(stage_plugin)
                enabled = tuple(
                    plugin.definition
                    for plugin in self._plugins.values()
                    if plugin.enabled
                ) + (definition,)
                shadowed = tuple(
                    skill.name
                    for plugin in self._plugins.values()
                    for skill in plugin.definition.skills
                ) + tuple(skill.name for skill in definition.skills)
                build_skill_registry(
                    host_skills_dir=self.host_skills_dir,
                    plugin_definitions=enabled,
                    shadowed_skill_names=shadowed,
                )
                os.replace(stage_plugin, target)
                self.store.set_plugin_enabled(name, True)
                try:
                    self.reload()
                except Exception:
                    self.store.delete_plugin_setting(name)
                    os.replace(target, stage_plugin)
                    raise
                return self.get_plugin(name)
            except PluginManagerError:
                raise
            except (OSError, PluginLoadError, ValueError, zipfile.BadZipFile) as exc:
                raise PluginManagerError(str(exc)) from exc
            finally:
                if stage_area is not None and stage_area.exists():
                    shutil.rmtree(stage_area, ignore_errors=True)

    @staticmethod
    def _git_source(value: str) -> tuple[str, str | None] | None:
        """Normalize public GitHub repository URLs without embedded secrets."""

        candidate = value.strip()
        shorthand = re.fullmatch(r"([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)", candidate)
        if shorthand:
            return "https://github.com/%s/%s.git" % shorthand.groups(), None
        try:
            parsed = urlparse(candidate)
        except ValueError:
            return None
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return None
        if parsed.username or parsed.password:
            raise PluginManagerError("Plugin Git URL may not contain credentials")
        if parsed.hostname not in {"github.com", "www.github.com"}:
            raise PluginManagerError("Only public GitHub Plugin URLs are supported")
        path_parts = [part for part in parsed.path.split("/") if part]
        if len(path_parts) != 2:
            raise PluginManagerError("GitHub URL must point to a repository root")
        owner, repository = path_parts
        repository = repository.removesuffix(".git")
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", owner) or not re.fullmatch(
            r"[A-Za-z0-9_.-]+", repository
        ):
            raise PluginManagerError("Invalid GitHub Plugin URL")
        return "https://github.com/%s/%s.git" % (owner, repository), parsed.fragment.strip() or None

    @staticmethod
    def _clone_repository(url: str, destination: Path, *, ref: str | None = None) -> None:
        command = ["git", "clone", "--depth", "1", "--filter=blob:none", "--single-branch"]
        if ref:
            command.extend(["--branch", ref])
        command.extend([url, str(destination)])
        environment = dict(os.environ)
        environment["GIT_TERMINAL_PROMPT"] = "0"
        try:
            result = subprocess.run(
                command,
                check=False,
                capture_output=True,
                text=True,
                timeout=90,
                env=environment,
            )
        except FileNotFoundError as exc:
            raise PluginManagerError("Git is required to import a GitHub Plugin") from exc
        except subprocess.TimeoutExpired as exc:
            raise PluginManagerError("GitHub Plugin download timed out") from exc
        if result.returncode != 0:
            raise PluginManagerError("Unable to download the GitHub Plugin; check the URL and network")

    def uninstall(self, name: str) -> None:
        with self._lock:
            plugin = self._get_record(name)
            if plugin.built_in:
                raise PluginImmutable("Bundled Plugin cannot be uninstalled: %s" % name)
            target = self.user_plugins_dir / plugin.definition.name
            if target.resolve() != plugin.definition.root_path.resolve() or target.is_symlink():
                raise PluginManagerError("Refusing to remove an untrusted Plugin path")
            if not target.is_dir():
                raise PluginManagerError("User Plugin directory is missing: %s" % name)
            trash = self.user_plugins_dir.parent / (".plugin-trash-%s-%s" % (name, uuid.uuid4().hex))
            os.replace(target, trash)
            previous = self.store.list_plugin_settings().get(plugin.definition.name)
            try:
                self.store.delete_plugin_setting(plugin.definition.name)
                self.reload()
            except Exception:
                os.replace(trash, target)
                if previous is not None:
                    self.store.set_plugin_enabled(plugin.definition.name, bool(previous["enabled"]))
                self.reload()
                raise
            shutil.rmtree(trash, ignore_errors=True)

    def _sorted_plugins(self) -> list[ManagedPlugin]:
        return [self._plugins[key] for key in sorted(self._plugins)]

    def _get_record(self, name: str) -> ManagedPlugin:
        key = str(name).strip().casefold()
        plugin = self._plugins.get(key)
        if plugin is None:
            raise PluginNotFound("Plugin not found: %s" % name)
        return plugin

    @staticmethod
    def _project(plugin: ManagedPlugin, *, detail: bool) -> dict[str, Any]:
        definition = plugin.definition
        interface = _json_safe(definition.interface)
        if not isinstance(interface, dict):
            interface = {}
        skills = [
            {
                "name": skill.name,
                "description": skill.description,
                "display_name": skill.interface.display_name or skill.name,
                "short_description": skill.interface.short_description or skill.description,
                "allowed_tools": list(skill.allowed_tools),
                "compatibility_aliases": list(skill.compatibility_aliases),
            }
            for skill in definition.skills
        ]
        result = {
            "name": definition.name,
            "version": definition.version,
            "description": definition.description,
            "origin": plugin.origin,
            "source": plugin.origin,
            "source_kind": "builtin" if plugin.built_in else "personal-local",
            "installed": True,
            "enabled": plugin.enabled,
            "built_in": plugin.built_in,
            "uninstallable": plugin.uninstallable,
            "skill_count": len(skills),
            "skill_names": [skill["name"] for skill in skills],
            "display_name": definition.display_name,
            "short_description": definition.short_description,
            "long_description": (
                interface.get("longDescription")
                or interface.get("long_description")
                or definition.description
            ),
            "developer": (
                interface.get("developerName")
                or interface.get("developer_name")
                or _json_safe(definition.metadata.get("author"))
                or ""
            ),
            "category": interface.get("category") or "",
        }
        if detail:
            result["interface"] = interface
            result["skills"] = skills
        return result

    @staticmethod
    def _manifest_name(plugin_root: Path) -> str:
        manifest = plugin_root / ".codex-plugin" / "plugin.json"
        try:
            payload = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise PluginManagerError("Invalid Plugin manifest: %s" % manifest) from exc
        name = payload.get("name") if isinstance(payload, dict) else None
        if not isinstance(name, str) or _PLUGIN_NAME_RE.fullmatch(name.strip()) is None:
            raise PluginManagerError("Plugin manifest name must be lowercase hyphen-case")
        return name.strip()

    @staticmethod
    def _locate_plugin_root(payload: Path) -> Path:
        root_manifest = payload / ".codex-plugin" / "plugin.json"
        if root_manifest.is_file():
            return payload
        candidates = [
            item
            for item in payload.iterdir()
            if item.is_dir() and (item / ".codex-plugin" / "plugin.json").is_file()
        ]
        if len(candidates) != 1 or any(item != candidates[0] for item in payload.iterdir()):
            raise PluginManagerError("Archive must contain exactly one Plugin directory")
        return candidates[0]

    @staticmethod
    def _copy_directory(source: Path, payload: Path) -> None:
        if source.is_symlink():
            raise PluginManagerError("Plugin source may not be a symlink")
        root = source
        if not (root / ".codex-plugin" / "plugin.json").is_file():
            candidates = [
                item
                for item in root.iterdir()
                if item.is_dir() and (item / ".codex-plugin" / "plugin.json").is_file()
            ]
            if len(candidates) != 1:
                raise PluginManagerError("Directory must contain one Plugin manifest")
            root = candidates[0]
        destination = payload / root.name
        files = 0
        total = 0
        for current, directories, filenames in os.walk(root, followlinks=False):
            current_path = Path(current)
            for directory in list(directories):
                path = current_path / directory
                if path.is_symlink():
                    raise PluginManagerError("Plugin source may not contain symlinks")
            for filename in filenames:
                path = current_path / filename
                if path.is_symlink() or not path.is_file():
                    raise PluginManagerError("Plugin source may only contain regular files")
                files += 1
                total += path.stat().st_size
                if files > _MAX_ARCHIVE_FILES or total > _MAX_PLUGIN_BYTES:
                    raise PluginManagerError("Plugin source exceeds size limits")
        for current, directories, filenames in os.walk(root, followlinks=False):
            relative = Path(current).relative_to(root)
            target_dir = destination / relative
            target_dir.mkdir(parents=True, exist_ok=True)
            for filename in filenames:
                source_file = Path(current) / filename
                target_file = target_dir / filename
                shutil.copy2(source_file, target_file)

    @staticmethod
    def _extract_zip(source: Path, payload: Path) -> None:
        try:
            archive = zipfile.ZipFile(source)
        except (OSError, zipfile.BadZipFile) as exc:
            raise PluginManagerError("Invalid Plugin zip archive") from exc
        with archive:
            infos = archive.infolist()
            if len(infos) > _MAX_ARCHIVE_FILES:
                raise PluginManagerError("Plugin archive contains too many files")
            total = sum(int(info.file_size) for info in infos)
            compressed = sum(max(1, int(info.compress_size)) for info in infos)
            if total > _MAX_PLUGIN_BYTES or total > compressed * _MAX_ARCHIVE_COMPRESSION_RATIO:
                raise PluginManagerError("Plugin archive exceeds size limits")
            for info in infos:
                raw_name = str(info.filename)
                if "\\" in raw_name or "\x00" in raw_name:
                    raise PluginManagerError("Plugin archive contains an unsafe path")
                path = PurePosixPath(raw_name)
                if path.is_absolute() or ".." in path.parts or any(":" in part for part in path.parts):
                    raise PluginManagerError("Plugin archive contains an unsafe path")
                mode = (int(info.external_attr) >> 16) & 0o170000
                if mode == stat.S_IFLNK:
                    raise PluginManagerError("Plugin archive may not contain symlinks")
                destination = payload.joinpath(*path.parts)
                if info.is_dir():
                    destination.mkdir(parents=True, exist_ok=True)
                    continue
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info, "r") as source_file, destination.open("wb") as target_file:
                    shutil.copyfileobj(source_file, target_file, length=1024 * 1024)


__all__ = [
    "DEFAULT_USER_PLUGINS_DIR",
    "ManagedPlugin",
    "PluginConflict",
    "PluginImmutable",
    "PluginManager",
    "PluginManagerError",
    "PluginNotFound",
]

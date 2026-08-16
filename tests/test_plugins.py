"""Plugin discovery, scoped resources, and Skill migration tests."""

from __future__ import annotations

import json
import shutil
import zipfile
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from src.plugins import (
    PluginImmutable,
    PluginManager,
    PluginManagerError,
    load_plugin,
    load_plugins,
    PluginLoadError,
)
from src.sessions.store import SessionStore
from src.skills import SkillLoadError, build_skill_registry, load_skill


PROJECT_ROOT = Path(__file__).parent.parent
PLUGINS_DIR = PROJECT_ROOT / "plugins"
HOST_SKILLS_DIR = PROJECT_ROOT / "skills"


def _write_plugin(
    plugins_dir: Path,
    *,
    plugin_name: str = "test-plugin",
    skill_name: str = "test-skill",
    skills_path: str = "./skills/",
    version: str = "1.0.0",
    frontmatter_extra: str = "",
) -> Path:
    plugin_root = plugins_dir / plugin_name
    manifest_dir = plugin_root / ".codex-plugin"
    skill_root = plugin_root / "skills" / skill_name
    manifest_dir.mkdir(parents=True)
    skill_root.mkdir(parents=True)
    (manifest_dir / "plugin.json").write_text(
        json.dumps(
            {
                "name": plugin_name,
                "version": version,
                "description": "Test Plugin",
                "skills": skills_path,
                "interface": {"displayName": "Test Plugin"},
            }
        ),
        encoding="utf-8",
    )
    (skill_root / "SKILL.md").write_text(
        "---\nname: %s\ndescription: Test Skill\n%s---\n# Test\n" % (skill_name, frontmatter_extra),
        encoding="utf-8",
    )
    return plugin_root


def test_project_plugin_discovers_standard_skills_ui_metadata_and_resources():
    plugin = load_plugin(PLUGINS_DIR / "data-analyst")

    assert plugin.name == "data-analyst"
    assert plugin.version == "0.1.0"
    assert [skill.name for skill in plugin.skills] == [
        "analyze-data",
        "query-data",
        "visualize-data",
        "write-analysis-report",
    ]
    for skill in plugin.skills:
        assert skill.plugin_name == plugin.name
        assert skill.interface.display_name
        assert skill.interface.short_description
        assert skill.interface.default_prompt
        assert skill.allowed_tools
        assert skill.routing_examples
        assert all(path.is_relative_to(skill.root_path) for path in skill.resources.all_paths)

    by_name = {skill.name: skill for skill in plugin.skills}
    assert by_name["query-data"].requires_project is True
    assert set(by_name["query-data"].required_tools) == {
        "list_tables",
        "describe_table",
        "sql_query",
    }
    assert by_name["analyze-data"].requires_project is True


def test_plugin_and_resource_models_are_immutable():
    plugin = load_plugin(PLUGINS_DIR / "data-analyst")
    with pytest.raises(FrozenInstanceError):
        plugin.name = "changed"  # type: ignore[misc]
    with pytest.raises(TypeError):
        plugin.interface["displayName"] = "changed"  # type: ignore[index]
    with pytest.raises(AttributeError):
        plugin.interface["capabilities"].append("changed")  # type: ignore[union-attr]
    with pytest.raises(FrozenInstanceError):
        plugin.skills[0].resources.references = ()  # type: ignore[misc]


def test_plugin_loader_rejects_name_version_and_skills_path(tmp_path):
    wrong_name = _write_plugin(tmp_path / "names", plugin_name="folder-name")
    manifest = wrong_name / ".codex-plugin" / "plugin.json"
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    payload["name"] = "other-name"
    manifest.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(PluginLoadError, match="must match"):
        load_plugin(wrong_name)

    bad_version = _write_plugin(tmp_path / "versions", version="1.0")
    with pytest.raises(PluginLoadError, match="strict semver"):
        load_plugin(bad_version)

    escaped = _write_plugin(tmp_path / "paths", skills_path="../outside")
    (escaped.parent / "outside").mkdir()
    with pytest.raises(PluginLoadError, match="stay inside"):
        load_plugin(escaped)


def test_plugin_skill_frontmatter_accepts_only_standard_fields(tmp_path):
    plugin_root = _write_plugin(tmp_path, frontmatter_extra="allowed-tools: [sql_query]\n")
    with pytest.raises(PluginLoadError, match="only accepts name and description"):
        load_plugin(plugin_root)


def test_plugin_skill_name_must_use_standard_hyphen_case(tmp_path):
    plugin_root = _write_plugin(tmp_path, skill_name="invalid_skill")
    with pytest.raises(PluginLoadError, match="lowercase hyphen-case"):
        load_plugin(plugin_root)


def test_skill_loader_rejects_resource_symlink_escape(tmp_path):
    skill_root = tmp_path / "safe-skill"
    references = skill_root / "references"
    references.mkdir(parents=True)
    (skill_root / "SKILL.md").write_text(
        "---\nname: safe-skill\ndescription: Test\n---\n# Test\n",
        encoding="utf-8",
    )
    outside = tmp_path / "outside.md"
    outside.write_text("secret", encoding="utf-8")
    (references / "outside.md").symlink_to(outside)

    with pytest.raises(SkillLoadError, match="symlinks"):
        load_skill(skill_root / "SKILL.md", plugin_name="test-plugin")


def test_plugin_loader_rejects_duplicate_skill_aliases(tmp_path):
    first = _write_plugin(tmp_path, plugin_name="first-plugin", skill_name="first-skill")
    second = _write_plugin(tmp_path, plugin_name="second-plugin", skill_name="second-skill")
    for plugin_root in (first, second):
        skill_root = next((plugin_root / "skills").iterdir())
        agents = skill_root / "agents"
        agents.mkdir()
        (agents / "knowledge-agent.yaml").write_text(
            "runtime:\n  compatibility_aliases: [shared-alias]\n",
            encoding="utf-8",
        )

    with pytest.raises(PluginLoadError, match="Duplicate Skill"):
        load_plugins(tmp_path)


def test_registry_uses_plugin_replacements_but_keeps_doc_qa():
    registry = build_skill_registry(host_skills_dir=HOST_SKILLS_DIR, plugins_dir=PLUGINS_DIR)
    names = [skill.name for skill in registry.list_skills()]

    assert names == [
        "doc-qa",
        "analyze-data",
        "query-data",
        "visualize-data",
        "write-analysis-report",
    ]
    assert registry.get("doc_qa").name == "doc-qa"
    assert registry.get("data_analysis").name == "analyze-data"
    assert registry.get("sql_expert").name == "query-data"
    assert registry.get("report_gen").name == "write-analysis-report"


def test_registry_keeps_host_compatibility_when_no_plugins_are_installed(tmp_path):
    registry = build_skill_registry(host_skills_dir=HOST_SKILLS_DIR, plugins_dir=tmp_path)
    assert [skill.name for skill in registry.list_skills()] == [
        "data-analysis",
        "doc-qa",
        "report-generation",
        "sql-expert",
    ]


def test_registry_only_removes_a_host_skill_when_its_replacement_exists(tmp_path):
    _write_plugin(tmp_path, plugin_name="partial-plugin", skill_name="query-data")
    registry = build_skill_registry(host_skills_dir=HOST_SKILLS_DIR, plugins_dir=tmp_path)

    assert [skill.name for skill in registry.list_skills()] == [
        "data-analysis",
        "doc-qa",
        "report-generation",
        "query-data",
    ]


def test_plugin_manager_persists_bundled_enablement_without_reviving_host_replacements(tmp_path):
    database_path = tmp_path / "agent.db"
    user_plugins = tmp_path / "user-plugins"
    manager = PluginManager(
        SessionStore(str(database_path)),
        bundled_plugins_dir=PLUGINS_DIR,
        user_plugins_dir=user_plugins,
        host_skills_dir=HOST_SKILLS_DIR,
    )

    plugin = manager.get_plugin("data-analyst")
    assert plugin["origin"] == "bundled"
    assert plugin["built_in"] is True
    assert plugin["uninstallable"] is False
    assert plugin["enabled"] is True
    assert plugin["skill_names"] == [
        "analyze-data",
        "query-data",
        "visualize-data",
        "write-analysis-report",
    ]

    disabled = manager.disable("data-analyst")
    assert disabled["enabled"] is False
    assert [skill.name for skill in manager.registry.list_skills()] == ["doc-qa"]

    reopened = PluginManager(
        SessionStore(str(database_path)),
        bundled_plugins_dir=PLUGINS_DIR,
        user_plugins_dir=user_plugins,
        host_skills_dir=HOST_SKILLS_DIR,
    )
    assert reopened.get_plugin("data-analyst")["enabled"] is False
    with pytest.raises(PluginImmutable):
        reopened.uninstall("data-analyst")


def test_plugin_manager_installs_directory_and_uninstalls_only_user_plugin(tmp_path):
    bundled = tmp_path / "bundled"
    source_parent = tmp_path / "sources"
    source = _write_plugin(source_parent, plugin_name="customer-tools", skill_name="customer-lookup")
    user_plugins = tmp_path / "installed"
    manager = PluginManager(
        SessionStore(str(tmp_path / "agent.db")),
        bundled_plugins_dir=bundled,
        user_plugins_dir=user_plugins,
        host_skills_dir=HOST_SKILLS_DIR,
    )

    installed = manager.install(source)
    assert installed["name"] == "customer-tools"
    assert installed["origin"] == "user"
    assert installed["enabled"] is True
    assert installed["uninstallable"] is True
    assert installed["skills"][0]["name"] == "customer-lookup"
    assert (user_plugins / "customer-tools" / ".codex-plugin" / "plugin.json").is_file()
    assert manager.registry.get("customer-lookup") is not None

    manager.uninstall("customer-tools")
    assert not (user_plugins / "customer-tools").exists()
    assert manager.registry.get("customer-lookup") is None


def test_plugin_manager_installs_zip_and_rejects_archive_traversal(tmp_path):
    source = _write_plugin(tmp_path / "sources", plugin_name="zip-tools", skill_name="zip-lookup")
    archive_path = tmp_path / "zip-tools.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        for path in source.rglob("*"):
            if path.is_file():
                archive.write(path, path.relative_to(source.parent))

    user_plugins = tmp_path / "installed"
    manager = PluginManager(
        SessionStore(str(tmp_path / "agent.db")),
        bundled_plugins_dir=tmp_path / "bundled",
        user_plugins_dir=user_plugins,
        host_skills_dir=HOST_SKILLS_DIR,
    )
    assert manager.install(archive_path)["name"] == "zip-tools"

    unsafe_archive = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(unsafe_archive, "w") as archive:
        archive.writestr("../outside.txt", "escape")
    with pytest.raises(PluginManagerError, match="unsafe path"):
        manager.install(unsafe_archive)
    assert not (tmp_path / "outside.txt").exists()


def test_plugin_manager_installs_compatible_github_repository(tmp_path, monkeypatch):
    source = _write_plugin(
        tmp_path / "sources",
        plugin_name="github-tools",
        skill_name="github-lookup",
    )
    manager = PluginManager(
        SessionStore(str(tmp_path / "agent.db")),
        bundled_plugins_dir=tmp_path / "bundled",
        user_plugins_dir=tmp_path / "installed",
        host_skills_dir=HOST_SKILLS_DIR,
    )

    def fake_clone(url, destination, *, ref=None):
        assert url == "https://github.com/example/github-tools.git"
        assert ref == "stable"
        shutil.copytree(source, destination)

    monkeypatch.setattr(manager, "_clone_repository", fake_clone)
    installed = manager.install("https://github.com/example/github-tools#stable")

    assert installed["name"] == "github-tools"
    assert installed["enabled"] is True
    assert manager.registry.get("github-lookup") is not None


def test_plugin_manager_rejects_non_github_remote_sources(tmp_path):
    manager = PluginManager(
        SessionStore(str(tmp_path / "agent.db")),
        bundled_plugins_dir=tmp_path / "bundled",
        user_plugins_dir=tmp_path / "installed",
        host_skills_dir=HOST_SKILLS_DIR,
    )

    with pytest.raises(PluginManagerError, match="Only public GitHub"):
        manager.install("https://example.com/plugin.git")

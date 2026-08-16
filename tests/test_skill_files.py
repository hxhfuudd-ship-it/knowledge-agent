"""Canonical filesystem Skill loading and routing tests."""

from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from src.skills import SkillLoadError, SkillRegistry, load_skill, load_skills


SKILLS_DIR = Path(__file__).parent.parent / "skills"


def test_skill_files_are_the_canonical_runtime_definitions():
    definitions = load_skills(SKILLS_DIR)
    assert [skill.name for skill in definitions] == [
        "data-analysis",
        "doc-qa",
        "report-generation",
        "sql-expert",
    ]
    assert all(skill.description and skill.instructions for skill in definitions)
    assert all(skill.allowed_tools for skill in definitions)
    assert all(skill.keywords for skill in definitions)
    assert all("runtime_mapping" not in skill.source_path.read_text(encoding="utf-8") for skill in definitions)


def test_skill_registry_matches_automatically_and_keeps_compatibility_names():
    registry = SkillRegistry(load_skills(SKILLS_DIR))
    assert registry.match("分析一下各产品销售趋势").runtime_name == "data_analysis"
    assert registry.match("生成一份销售分析报告").runtime_name == "report_gen"
    assert registry.match("知识库里怎么定义 GMV").runtime_name == "doc_qa"
    assert registry.match("查询 orders 表结构").runtime_name == "sql_expert"
    assert registry.match("你好") is None
    assert registry.get("doc-qa") is registry.get("doc_qa")


def test_skill_definition_is_frozen():
    definition = load_skill(SKILLS_DIR / "doc-qa" / "SKILL.md")
    with pytest.raises(FrozenInstanceError):
        definition.name = "changed"  # type: ignore[misc]
    with pytest.raises(TypeError):
        definition.metadata["version"] = "changed"  # type: ignore[index]


def test_skill_loader_rejects_directory_name_mismatch(tmp_path):
    skill_dir = tmp_path / "wrong-directory"
    skill_dir.mkdir()
    path = skill_dir / "SKILL.md"
    path.write_text(
        "---\nname: expected-name\ndescription: test\nallowed-tools: [rag_search]\n"
        "metadata:\n  keywords: [test]\n---\n# Test\n",
        encoding="utf-8",
    )
    with pytest.raises(SkillLoadError, match="must match"):
        load_skill(path)


def test_skill_loader_rejects_duplicate_aliases(tmp_path):
    for name in ("first", "second"):
        skill_dir = tmp_path / name
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_text(
            "---\nname: %s\ndescription: test\nallowed-tools: [rag_search]\n"
            "metadata:\n  compatibility-aliases: [shared]\n  keywords: [test]\n---\n# Test\n" % name,
            encoding="utf-8",
        )
    with pytest.raises(SkillLoadError, match="Duplicate"):
        load_skills(tmp_path)

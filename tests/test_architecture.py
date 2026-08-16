"""Architecture boundaries for the single production Agent runtime."""

from __future__ import annotations

import ast
import os
from pathlib import Path
import subprocess


PROJECT_ROOT = Path(__file__).parent.parent
SRC_ROOT = PROJECT_ROOT / "src"
PLUGINS_ROOT = PROJECT_ROOT / "plugins"
RESERVED_PACKAGES = (
    "commands",
    "hooks",
    "subagents",
    "telemetry",
    "worktrees",
)
REMOVED_PRODUCTION_PATHS = (
    "agent/core.py",
    "eval",
    "harness/cli.py",
    "harness/models.py",
    "harness/runner.py",
    "harness/validators.py",
    "llm",
    "multi_agent",
    "skills/base.py",
    "skills/data_analysis.py",
    "skills/doc_qa.py",
    "skills/report_gen.py",
    "skills/sql_expert.py",
)


def _python_files(root: Path):
    return sorted(path for path in root.rglob("*.py") if "__pycache__" not in path.parts)


def _production_python_files():
    return sorted((*_python_files(SRC_ROOT), *_python_files(PLUGINS_ROOT)))


def _imports(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            yield node.module


def test_production_source_does_not_import_legacy_or_removed_packages():
    forbidden_prefixes = (
        "legacy",
        "src.agent.core",
        "src.eval",
        "src.llm",
        "src.multi_agent",
    )
    violations = []
    for path in _python_files(SRC_ROOT):
        for module in _imports(path):
            if any(module == prefix or module.startswith(prefix + ".") for prefix in forbidden_prefixes):
                violations.append("%s imports %s" % (path.relative_to(PROJECT_ROOT), module))
    assert not violations, "\n".join(violations)


def test_openai_agents_sdk_is_private_to_agent_package():
    violations = []
    for path in _production_python_files():
        for module in _imports(path):
            relative_parts = path.relative_to(PROJECT_ROOT).parts
            is_primary_agent_package = relative_parts[:2] == ("src", "agent")
            if (module == "agents" or module.startswith("agents.")) and not is_primary_agent_package:
                violations.append("%s imports %s" % (path.relative_to(PROJECT_ROOT), module))
    assert not violations, "\n".join(violations)


def test_agent_harness_is_the_single_run_orchestrator(tmp_path):
    from src.api.app import create_app
    from src.harness.service import AgentHarness
    from src.runs.service import RunService

    assert RunService is AgentHarness
    assert "harness.service" in set(_imports(SRC_ROOT / "api" / "app.py"))

    api = create_app(str(tmp_path / "agent.db"))
    try:
        assert isinstance(api.state.harness, AgentHarness)
        assert api.state.harness is api.state.run_service
    finally:
        api.state.harness.shutdown()


def test_only_one_production_model_tool_loop_exists():
    occurrences = []
    agent_constructors = []
    for path in _production_python_files():
        text = path.read_text(encoding="utf-8")
        if "run_streamed(" in text:
            occurrences.append(path.relative_to(PROJECT_ROOT).as_posix())
        if "Agent(" in text:
            agent_constructors.append(path.relative_to(PROJECT_ROOT).as_posix())
        assert "chat_stream(" not in text, "%s contains a second streaming model loop" % path.relative_to(PROJECT_ROOT)
    assert occurrences == ["src/agent/runtime.py"]
    assert agent_constructors == ["src/agent/runtime.py"]


def test_plugin_loader_discovers_capabilities_not_a_second_agent():
    from src.plugins import load_plugins

    plugins = load_plugins(PLUGINS_ROOT, required=True)
    assert plugins
    for plugin in plugins:
        assert plugin.skills
        assert all(skill.plugin_name == plugin.name for skill in plugin.skills)
        assert all(skill.source_path.is_relative_to(plugin.skills_path) for skill in plugin.skills)


def test_removed_production_packages_stay_out_of_src():
    existing = [relative for relative in REMOVED_PRODUCTION_PATHS if (SRC_ROOT / relative).exists()]
    assert not existing, "Legacy production paths returned: %s" % ", ".join(existing)


def test_reserved_extension_packages_are_documented_boundaries_only():
    for package_name in RESERVED_PACKAGES:
        package = SRC_ROOT / package_name
        files = {path.name for path in package.iterdir() if path.is_file()}
        assert {"README.md", "__init__.py"}.issubset(files)
        # Extension packages may expose declarative contracts in modules, but
        # their initializer must remain a thin export surface.  In particular,
        # importing a Hook/Command/Subagent contract must not add another
        # production model loop.
        tree = ast.parse((package / "__init__.py").read_text(encoding="utf-8"))
        assert not any(isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) for node in tree.body)
        assert "Status:" in (package / "README.md").read_text(encoding="utf-8")


def test_legacy_streamlit_is_not_a_product_entrypoint():
    assert not (PROJECT_ROOT / "app.py").exists()
    launcher = (PROJECT_ROOT / "scripts" / "run_app.sh").read_text(encoding="utf-8")
    assert "-m streamlit" not in launcher
    assert "legacy/streamlit/app.py" not in launcher


def test_runtime_launchers_reject_python_older_than_312(tmp_path):
    fake_python = tmp_path / "python3"
    fake_python.write_text(
        "#!/bin/sh\n"
        "if [ \"$1\" = \"-c\" ]; then\n"
        "  echo 3.9\n"
        "fi\n",
        encoding="utf-8",
    )
    fake_python.chmod(0o755)
    environment = {**os.environ, "PYTHON": str(fake_python)}

    for relative_path in ("scripts/test.sh", "scripts/run_app.sh"):
        result = subprocess.run(
            [str(PROJECT_ROOT / relative_path)],
            cwd=PROJECT_ROOT,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode != 0
        assert "requires Python 3.12" in result.stderr
        assert "reports Python 3.9" in result.stderr


def test_runtime_launchers_report_a_missing_python_environment(tmp_path):
    environment = {**os.environ, "PYTHON": str(tmp_path / "missing-python")}

    for relative_path in ("scripts/test.sh", "scripts/run_app.sh"):
        result = subprocess.run(
            [str(PROJECT_ROOT / relative_path)],
            cwd=PROJECT_ROOT,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode != 0
        assert "requires a project Python 3.12 environment" in result.stderr
        assert "make setup-python" in result.stderr


def test_phase_zero_quality_gate_uses_locked_runtimes():
    makefile = (PROJECT_ROOT / "Makefile").read_text(encoding="utf-8")
    test_launcher = (PROJECT_ROOT / "scripts" / "test.sh").read_text(encoding="utf-8")
    workflow = (PROJECT_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    assert "verify: lint test test-frontend" in makefile
    assert "check: verify" in makefile
    assert "$(CURDIR)/.venv/bin/python" in makefile
    assert "${PROJECT_DIR}/.venv/bin/python" in test_launcher
    assert "python-version: '3.12'" in workflow
    assert "run: npm ci" in workflow
    assert workflow.index("run: npm ci") < workflow.index("run: make verify")

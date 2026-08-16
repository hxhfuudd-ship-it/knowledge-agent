"""Configuration loading tests."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from src import config


def test_env_overrides_parse_common_types(monkeypatch):
    monkeypatch.setenv("AGENT_MAX_ITERATIONS", "7")
    monkeypatch.setenv("AGENT_ENFORCE_TOOL_PERMISSIONS", "true")
    monkeypatch.setenv("AGENT_APPROVED_TOOLS", "python_exec,csv_import")
    monkeypatch.setenv("AGENT_RAG_AUTO_INDEX_ON_STARTUP", "false")
    loaded = {}
    config._apply_env_overrides(loaded)

    assert loaded["agent"]["max_iterations"] == 7
    assert loaded["agent"]["enforce_tool_permissions"] is True
    assert loaded["agent"]["approved_tools"] == ["python_exec", "csv_import"]
    assert loaded["rag_runtime"]["auto_index_on_startup"] is False
    print("  OK  env overrides parse common types")


def test_missing_settings_file_still_applies_environment_overrides(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_LLM_MODEL", "test-model-from-env")
    monkeypatch.setattr(config, "_config", None)

    loaded = config.load_config(str(tmp_path / "missing-settings.yaml"))

    assert loaded["llm"]["model"] == "test-model-from-env"


def test_cached_config_picks_up_dotenv_before_returning(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("AGENT_MAX_ITERATIONS=17\n", encoding="utf-8")
    monkeypatch.setenv("KNOWLEDGE_AGENT_ENV_FILE", str(env_file))
    monkeypatch.delenv("AGENT_MAX_ITERATIONS", raising=False)
    monkeypatch.setattr(config, "_config", {"agent": {"max_iterations": 3}})

    loaded = config.load_config()

    assert loaded["agent"]["max_iterations"] == 17

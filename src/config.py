"""全局配置加载器：从 settings.yaml 读取配置，支持环境变量覆盖"""
import os
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

CONFIG_PATH = Path(__file__).parent.parent / "config" / "settings.yaml"
PROJECT_ROOT = CONFIG_PATH.parent.parent
ENV_PATH = PROJECT_ROOT / ".env"

_config = None


def load_config(path: str = None) -> dict:
    """加载 YAML 配置文件"""
    global _config

    # Load the project environment before checking the in-memory cache.  This
    # matters for desktop launches: Electron starts Python with a clean child
    # environment, and importing a module that calls ``config.get`` before the
    # FastAPI app must not permanently cache YAML defaults over ``.env``.
    env_path = Path(os.getenv("KNOWLEDGE_AGENT_ENV_FILE", str(ENV_PATH))).expanduser()
    load_dotenv(env_path, override=False)
    if _config is not None and path is None:
        _apply_env_overrides(_config)
        return _config

    config_path = Path(path) if path else CONFIG_PATH
    if not config_path.exists():
        _config = _default_config()
        _apply_env_overrides(_config)
        return _config

    with open(config_path, "r", encoding="utf-8") as f:
        _config = yaml.safe_load(f) or {}

    _apply_env_overrides(_config)
    return _config


def get(key: str, default: Any = None) -> Any:
    """点号分隔的 key 访问，如 get('llm.model')"""
    config = load_config()
    keys = key.split(".")
    val = config
    for k in keys:
        if isinstance(val, dict):
            val = val.get(k)
        else:
            return default
        if val is None:
            return default
    return val


def set(key: str, value: Any):
    """运行时修改配置（仅内存，不写文件）"""
    config = load_config()
    keys = key.split(".")
    target = config
    for k in keys[:-1]:
        target = target.setdefault(k, {})
    target[keys[-1]] = value


def _apply_env_overrides(config: dict):
    """环境变量覆盖：AGENT_LLM_MODEL -> config['llm']['model']"""
    env_map = {
        "AGENT_LLM_PROVIDER": ("llm", "provider"),
        "AGENT_LLM_MODEL": ("llm", "model"),
        "AGENT_LLM_MAX_TOKENS": ("llm", "max_tokens"),
        "AGENT_LLM_TEMPERATURE": ("llm", "temperature"),
        "AGENT_LLM_BASE_URL": ("llm", "base_url"),
        "AGENT_LLM_API_KEY_ENV": ("llm", "api_key_env"),
        "AGENT_DB_PATH": ("database", "path"),
        "AGENT_RAG_CHUNK_SIZE": ("rag", "chunk_size"),
        "AGENT_RAG_CHUNK_OVERLAP": ("rag", "chunk_overlap"),
        "AGENT_RAG_TOP_K": ("rag", "top_k"),
        "AGENT_RAG_EMBEDDING_MODEL": ("rag", "embedding_model"),
        "AGENT_RAG_AUTO_INDEX_ON_STARTUP": ("rag_runtime", "auto_index_on_startup"),
        "AGENT_MAX_ITERATIONS": ("agent", "max_iterations"),
        "AGENT_SKILL_MATCH": ("agent", "skill_match"),
        "AGENT_ENFORCE_TOOL_PERMISSIONS": ("agent", "enforce_tool_permissions"),
        "AGENT_APPROVED_TOOLS": ("agent", "approved_tools"),
    }
    for env_key, path in env_map.items():
        val = os.environ.get(env_key)
        if val is not None:
            section = config.setdefault(path[0], {})
            section[path[1]] = _parse_env_value(val)


def _parse_env_value(value: str) -> Any:
    normalized = value.strip()
    lowered = normalized.lower()
    if lowered in {"true", "1", "yes", "on"}:
        return True
    if lowered in {"false", "0", "no", "off"}:
        return False
    if "," in normalized:
        return [item.strip() for item in normalized.split(",") if item.strip()]
    try:
        return int(normalized)
    except ValueError:
        pass
    try:
        return float(normalized)
    except ValueError:
        return value


def _default_config() -> dict:
    return {
        "llm": {"model": "claude-sonnet-4-20250514", "max_tokens": 4096, "temperature": 0},
        "database": {"path": "data/databases/default.db"},
        "rag": {"chunk_size": 512, "chunk_overlap": 50, "collection_name": "knowledge_base", "top_k": 5},
        "memory": {
            "short_term_max_messages": 20,
            "long_term_collection": "long_term_memory",
            "namespace": "default",
            "episode_limit": 50,
        },
        "agent": {
            "max_iterations": 10,
            "strategy": "react",
            "enforce_tool_permissions": False,
            "approved_tools": [],
        },
        "rag_runtime": {"auto_index_on_startup": True},
    }


def reload():
    """强制重新加载配置"""
    global _config
    _config = None
    return load_config()

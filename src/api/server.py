"""Command-line entry point for the local desktop Agent API."""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from dotenv import load_dotenv
import uvicorn


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def load_runtime_environment() -> Path:
    """Load the project ``.env`` before importing the FastAPI app.

    Uvicorn imports ``src.api.app`` lazily.  Loading the environment here
    makes direct CLI launches behave the same as Electron launches and avoids
    caching YAML defaults before dotenv overrides are visible.
    """

    env_path = Path(os.getenv("KNOWLEDGE_AGENT_ENV_FILE", str(PROJECT_ROOT / ".env"))).expanduser()
    load_dotenv(env_path, override=False)
    return env_path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the Veyrin desktop API")
    parser.add_argument(
        "--host",
        default=os.getenv("AGENT_API_HOST", os.getenv("HOST", "127.0.0.1")),
        help="Bind host (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.getenv("AGENT_API_PORT", os.getenv("PORT", "8000"))),
        help="Bind port (default: 8000)",
    )
    parser.add_argument("--reload", action="store_true", help="Enable development auto-reload")
    parser.add_argument("--log-level", default=os.getenv("LOG_LEVEL", "info"))
    return parser


def main(argv: list[str] | None = None) -> None:
    load_runtime_environment()
    args = build_parser().parse_args(argv)
    uvicorn.run(
        "src.api.app:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_level=args.log_level,
    )


if __name__ == "__main__":
    main()

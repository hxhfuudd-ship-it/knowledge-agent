#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export PYTHONPYCACHEPREFIX="${PYTHONPYCACHEPREFIX:-/tmp/knowledge-agent-pyc}"

resolve_python() {
  local candidate="${PYTHON:-}"
  local version

  if [[ -z "${candidate}" ]]; then
    candidate="${PROJECT_DIR}/.venv/bin/python"
  elif [[ "${candidate}" != */* ]]; then
    candidate="$(command -v "${candidate}" || true)"
  elif [[ "${candidate}" != /* ]]; then
    candidate="${PROJECT_DIR}/${candidate#./}"
  fi

  if [[ -z "${candidate}" || ! -x "${candidate}" ]]; then
    echo "Knowledge Agent requires a project Python 3.12 environment at ${PROJECT_DIR}/.venv/bin/python." >&2
    echo "Run 'make setup-python', or set PYTHON to an executable Python 3.12 path." >&2
    return 1
  fi

  if ! version="$("${candidate}" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"; then
    echo "Could not inspect Python at ${candidate}." >&2
    return 1
  fi
  if [[ "${version}" != "3.12" ]]; then
    echo "Knowledge Agent requires Python 3.12; ${candidate} reports Python ${version}." >&2
    echo "Run 'make setup-python' to create the supported project environment." >&2
    return 1
  fi

  printf '%s\n' "${candidate}"
}

PYTHON_BIN="$(resolve_python)"
cd "${PROJECT_DIR}"

if [[ ! -f data/databases/default.db ]]; then
  "${PYTHON_BIN}" data/init_db.py >/dev/null
fi

"${PYTHON_BIN}" -m compileall -q src tests legacy import_csv.py mcp_servers data/init_db.py
"${PYTHON_BIN}" -m pytest -q "$@"

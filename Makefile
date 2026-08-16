PYTHON ?= $(CURDIR)/.venv/bin/python
PYTHON_VERSION ?= 3.12
UV ?= uv
NPM ?= npm
export PYTHONPYCACHEPREFIX ?= /tmp/knowledge-agent-pyc

.PHONY: setup setup-python setup-frontend setup-rag setup-legacy check-python compile lint test test-frontend test-embedding doctor init-db run-desktop run-web run-app run-api build-desktop trajectory-eval trajectory-eval-live retrieval-eval response-eval benchmark benchmark-live system-benchmark harness harness-live rag-index rag-eval rag-response-eval check verify

setup: setup-python setup-frontend

setup-python:
	$(UV) python install $(PYTHON_VERSION)
	$(UV) venv --python $(PYTHON_VERSION) .venv
	$(UV) pip install --python .venv/bin/python -r requirements.txt -r requirements-dev.txt

setup-frontend:
	cd frontend && $(NPM) ci

setup-rag: setup-python
	$(UV) pip install --python .venv/bin/python -r requirements-rag.txt

setup-legacy: setup-python
	$(UV) pip install --python .venv/bin/python -r requirements-legacy.txt

check-python:
	@PYTHON_BIN="$(PYTHON)"; \
	case "$$PYTHON_BIN" in \
		*/*) ;; \
		*) PYTHON_BIN=$$(command -v "$$PYTHON_BIN" 2>/dev/null || true) ;; \
	esac; \
	if [ -z "$$PYTHON_BIN" ] || [ ! -x "$$PYTHON_BIN" ]; then \
		echo "Knowledge Agent requires Python 3.12 at $(CURDIR)/.venv/bin/python." >&2; \
		echo "Run 'make setup-python', or set PYTHON to an executable Python 3.12 path." >&2; \
		exit 1; \
	fi; \
	VERSION=$$("$$PYTHON_BIN" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")') || exit 1; \
	if [ "$$VERSION" != "3.12" ]; then \
		echo "Knowledge Agent requires Python 3.12; $$PYTHON_BIN reports Python $$VERSION." >&2; \
		echo "Run 'make setup-python' to create the supported project environment." >&2; \
		exit 1; \
	fi

compile lint test test-embedding doctor init-db run-desktop run-app run-api trajectory-eval trajectory-eval-live retrieval-eval response-eval benchmark benchmark-live system-benchmark rag-index: check-python

compile:
	$(PYTHON) -m compileall -q src tests legacy import_csv.py mcp_servers data/init_db.py

lint:
	PYTHON=$(PYTHON) scripts/lint.sh

test:
	PYTHON=$(PYTHON) scripts/test.sh

test-frontend:
	cd frontend && $(NPM) test

test-embedding:
	RUN_EMBEDDING_TESTS=1 PYTHON=$(PYTHON) scripts/test.sh -m embedding

doctor:
	$(PYTHON) -m src.doctor

init-db:
	PYTHON=$(PYTHON) scripts/init_db.sh

run-desktop:
	cd frontend && KNOWLEDGE_AGENT_PYTHON="$(PYTHON)" $(NPM) run dev

run-web:
	cd frontend && $(NPM) run dev:web

run-app:
	PYTHON=$(PYTHON) scripts/run_app.sh

run-api:
	$(PYTHON) -m src.api.server --port 8765

build-desktop:
	cd frontend && $(NPM) run build

trajectory-eval:
	$(PYTHON) -m src.evals.trajectory.cli --output data/trajectory_eval_report.md

trajectory-eval-live:
	$(PYTHON) -m src.evals.trajectory.cli --live --output data/trajectory_eval_report.md

retrieval-eval:
	$(PYTHON) -m src.evals.retrieval.evaluator --output data/rag_eval_report.md

response-eval:
	$(PYTHON) -m src.evals.response.evaluator --output data/rag_response_eval_report.md

benchmark:
	$(PYTHON) -m src.evals.trajectory.benchmark --output data/benchmark_report.md

benchmark-live:
	$(PYTHON) -m src.evals.trajectory.benchmark --live --output data/benchmark_report.md

system-benchmark:
	$(PYTHON) -m src.evals.system.cli --output data/system_benchmark_report.md

harness: trajectory-eval

harness-live: trajectory-eval-live

rag-index:
	$(PYTHON) -m src.rag.index_cli --force

rag-eval: retrieval-eval

rag-response-eval: response-eval

verify: lint test test-frontend system-benchmark

check: verify

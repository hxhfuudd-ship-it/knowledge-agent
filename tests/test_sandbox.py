"""Concrete LocalProcessSandbox boundary tests."""

from __future__ import annotations

import sys

from src.sandbox import DockerSandbox, LocalProcessSandbox, ProcessLimits
from src.tools.python_tool import PythonTool


def test_local_process_scrubs_secrets_and_uses_a_temporary_cwd(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "must-not-cross-boundary")
    result = LocalProcessSandbox().run(
        [sys.executable, "-c", "import os; print(os.environ.get('OPENAI_API_KEY', 'missing')); print(os.getcwd())"],
        limits=ProcessLimits(timeout_seconds=2, max_output_bytes=2_000),
    )

    assert "must-not-cross-boundary" not in result.stdout
    assert "OPENAI_API_KEY" not in result.environment_keys
    assert result.cwd not in {"", "."}
    assert result.cwd not in str(__file__)


def test_local_process_caps_combined_stdout_and_stderr():
    result = LocalProcessSandbox().run(
        [
            sys.executable,
            "-c",
            "import sys; print('x' * 50000); print('y' * 50000, file=sys.stderr)",
        ],
        limits=ProcessLimits(timeout_seconds=2, max_output_bytes=1_024),
    )

    assert result.output_truncated is True
    assert len(result.stdout.encode("utf-8")) + len(result.stderr.encode("utf-8")) <= 1_024


def test_local_process_timeout_terminates_the_process_group():
    result = LocalProcessSandbox().run(
        [sys.executable, "-c", "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(10)']); time.sleep(10)"],
        limits=ProcessLimits(timeout_seconds=0.1, max_output_bytes=1_024),
    )

    assert result.timed_out is True
    assert result.returncode is not None


def test_python_tool_declares_the_same_timeout_it_enforces():
    tool = PythonTool()
    assert tool.timeout_seconds == tool.TIMEOUT_SECONDS == tool.policy.timeout_seconds


def test_python_tool_rejects_undeclared_nested_modules():
    result = PythonTool().execute("import json.tool")
    assert "禁止导入模块 json.tool" in result


def test_docker_sandbox_command_is_hardened_without_starting_a_container():
    sandbox = DockerSandbox(image="python:3.12-slim")
    command = sandbox._docker_command(
        ["python", "-c", "print('ok')"],
        ProcessLimits(
            timeout_seconds=2,
            max_output_bytes=1_024,
            cpu_seconds=2,
            memory_bytes=64 * 1024 * 1024,
            pids_limit=32,
        ),
        {"LANG": "C.UTF-8"},
    )

    assert "--network=none" in command
    assert "--read-only" in command
    assert "--cap-drop=ALL" in command
    assert "--security-opt=no-new-privileges" in command
    assert "--memory" in command
    assert "67108864b" in command
    assert "--pids-limit" in command
    assert "32" in command
    assert sandbox.capabilities["network_isolation"] is True
    assert sandbox.capabilities["memory_limit"] is True

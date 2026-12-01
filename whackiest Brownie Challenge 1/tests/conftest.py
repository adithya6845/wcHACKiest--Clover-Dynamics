from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"


def run(
    cmd: list[str],
    cwd: Path,
    *,
    env: dict[str, str] | None = None,
    input_text: str | None = None,
) -> subprocess.CompletedProcess:
    full_env = os.environ.copy()
    full_env.update(
        {
            "PYTHONPATH": str(SRC),
            "WHACKIEST_INTERACTIVE": "0",
            "WHACKIEST_NO_LLM": "1",
            "GIT_EDITOR": "true",
            "GIT_CONFIG_NOSYSTEM": "1",
        }
    )
    full_env.pop("OPENAI_API_KEY", None)
    if env:
        full_env.update(env)
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        env=full_env,
        capture_output=True,
        text=True,
        input=input_text,
        timeout=60,
    )


def whackiest(args: list[str], cwd: Path, **kwargs) -> subprocess.CompletedProcess:
    return run([sys.executable, "-m", "whackiest", *args], cwd, **kwargs)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    run(["git", "init", "-q", "-b", "main"], tmp_path)
    run(["git", "config", "user.email", "tester@example.com"], tmp_path)
    run(["git", "config", "user.name", "Tester"], tmp_path)
    (tmp_path / "app.py").write_text("def main():\n    return 1\n", encoding="utf-8")
    run(["git", "add", "."], tmp_path)
    run(["git", "commit", "-qm", "init", "--no-verify"], tmp_path)
    return tmp_path


def log_subject(repo: Path) -> str:
    return run(["git", "log", "-1", "--pretty=%s"], repo).stdout.strip()

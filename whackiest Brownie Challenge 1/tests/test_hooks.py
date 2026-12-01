from __future__ import annotations

import os
from pathlib import Path

from whackiest.installer import HOOK_NAMES

from conftest import log_subject, run, whackiest


def install(repo: Path) -> None:
    result = whackiest(["install"], repo)
    assert result.returncode == 0, result.stderr


def test_install_writes_all_hooks(repo):
    install(repo)
    for name in HOOK_NAMES:
        hook = repo / ".git" / "hooks" / name
        assert hook.is_file()
        assert "whackiest" in hook.read_text(encoding="utf-8")
        if os.name != "nt":
            assert hook.stat().st_mode & 0o111


def test_commit_message_without_prefix_gets_one(repo):
    install(repo)
    (repo / "auth.py").write_text("def google_login():\n    return True\n", encoding="utf-8")
    run(["git", "add", "."], repo)

    result = run(["git", "commit", "-m", "add google login"], repo)
    assert result.returncode == 0, result.stderr
    subject = log_subject(repo)
    assert subject.startswith("whack: ")
    assert "add google login" in subject


def test_empty_message_is_filled_from_staged_changes(repo):
    install(repo)
    (repo / "README.md").write_text("# Docs\n\n## Install\n\nRun it.\n", encoding="utf-8")
    run(["git", "add", "."], repo)

    result = run(["git", "commit"], repo)  # GIT_EDITOR=true from conftest
    assert result.returncode == 0, result.stderr
    assert log_subject(repo) == "scribble: update README"


def test_valid_message_is_untouched(repo):
    install(repo)
    (repo / "tune.py").write_text("def fast():\n    return 1\n", encoding="utf-8")
    run(["git", "add", "."], repo)

    result = run(["git", "commit", "-m", "tune: speed up hot path"], repo)
    assert result.returncode == 0, result.stderr
    assert log_subject(repo) == "tune: speed up hot path"


def test_strict_mode_rejects_missing_prefix(repo):
    install(repo)
    (repo / "notes.md").write_text("hello\n", encoding="utf-8")
    run(["git", "add", "."], repo)

    result = run(["git", "commit", "-m", "random work"], repo, env={"WHACKIEST_STRICT": "1"})
    assert result.returncode != 0
    assert "must start with" in result.stderr or "invalid commit message" in result.stderr
    assert log_subject(repo) == "init"


def test_skip_environment_bypasses_hooks(repo):
    install(repo)
    (repo / "notes.md").write_text("hello\n", encoding="utf-8")
    run(["git", "add", "."], repo)

    result = run(["git", "commit", "-m", "bypass"], repo, env={"WHACKIEST_SKIP": "1"})
    assert result.returncode == 0
    assert log_subject(repo) == "bypass"


def test_existing_hook_is_backed_up_and_chained(repo):
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text("#!/bin/sh\ntouch \"$(git rev-parse --show-toplevel)/custom-ran\"\n", encoding="utf-8")
    hook.chmod(0o755)

    install(repo)
    assert (hook.parent / "pre-commit.whackiest-prev").is_file()

    (repo / "feature.py").write_text("def new_thing():\n    return 1\n", encoding="utf-8")
    run(["git", "add", "."], repo)
    result = run(["git", "commit", "-m", "add new thing"], repo)
    assert result.returncode == 0, result.stderr
    assert (repo / "custom-ran").exists()
    assert log_subject(repo).startswith("whack: ")


def test_uninstall_restores_previous_hook(repo):
    hook = repo / ".git" / "hooks" / "commit-msg"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    hook.chmod(0o755)

    install(repo)
    result = whackiest(["uninstall"], repo)
    assert result.returncode == 0
    assert "whackiest" not in hook.read_text(encoding="utf-8")


def test_suggest_cli_json_output(repo):
    (repo / "auth.py").write_text("def google_login():\n    return True\n", encoding="utf-8")
    run(["git", "add", "."], repo)
    result = whackiest(["suggest", "--json"], repo)
    assert result.returncode == 0, result.stderr
    import json

    payload = json.loads(result.stdout)
    assert payload["prefix"] == "whack"
    assert payload["message"].startswith("whack: ")


def test_suggest_without_staged_changes_fails_cleanly(repo):
    result = whackiest(["suggest"], repo)
    assert result.returncode == 1
    assert "nothing staged" in result.stderr

from __future__ import annotations

from pathlib import Path

from whackiest.config import load_config


def test_defaults_without_config_file(tmp_path: Path):
    cfg = load_config(tmp_path)
    assert cfg.commit.enabled
    assert cfg.commit.interactive
    assert not cfg.commit.strict
    assert cfg.readme.output == "README.md"
    assert "contributing" in cfg.readme.preserve_headings


def test_toml_values_are_loaded(tmp_path: Path):
    (tmp_path / ".whackiest.toml").write_text(
        """
[commit]
strict = true
interactive = false
use_llm = "never"
model = "gpt-4o-mini"

[readme]
output = "DOCS.md"
preserve_headings = ["license", "team"]

[llm]
model = "gemini-3-flash"
""",
        encoding="utf-8",
    )
    cfg = load_config(tmp_path)
    assert cfg.commit.strict is True
    assert cfg.commit.interactive is False
    assert cfg.commit.use_llm == "never"
    assert cfg.readme.output == "DOCS.md"
    assert cfg.readme.preserve_headings == ["license", "team"]
    assert cfg.commit.model == "gpt-4o-mini"  # explicit [commit] wins
    assert cfg.readme.model == "gemini-3-flash"  # [llm] fallback


def test_environment_overrides(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("WHACKIEST_NO_LLM", "1")
    monkeypatch.setenv("WHACKIEST_INTERACTIVE", "0")
    monkeypatch.setenv("WHACKIEST_STRICT", "1")
    cfg = load_config(tmp_path)
    assert cfg.commit.use_llm == "never"
    assert cfg.commit.interactive is False
    assert cfg.commit.strict is True

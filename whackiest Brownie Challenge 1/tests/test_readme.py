from __future__ import annotations

from pathlib import Path

from whackiest import readme
from whackiest.config import load_config


def make_project(tmp_path: Path) -> Path:
    (tmp_path / "README.md").write_text(
        "# Old README\n\n"
        "## Contributing\n\nPRs are welcome.\n\n"
        "## How it works\n\nIt uses a queue and a worker.\n",
        encoding="utf-8",
    )
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "demo-app"\ndescription = "A payments dashboard"\n'
        'dependencies = ["fastapi", "stripe", "pytest"]\n'
        "[project.scripts]\ndemo = \"demo:main\"\n",
        encoding="utf-8",
    )
    (tmp_path / "main.py").write_text("def main():\n    return 'ok'\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_main.py").write_text(
        "def test_main():\n    assert True\n", encoding="utf-8"
    )
    (tmp_path / "PROBLEM_STATEMENT.md").write_text(
        "# Challenge\n\nBuild a fintech dashboard for invoice tracking.\n", encoding="utf-8"
    )
    return tmp_path


def test_context_collection(tmp_path):
    root = make_project(tmp_path)
    ctx = readme.collect_context(root)
    assert ctx.name == "demo-app"
    assert "fastapi" in ctx.dependencies
    assert "stripe" in ctx.dependencies
    assert ctx.has_tests
    assert ctx.problem_statement.startswith("# Challenge")
    assert ctx.category in {"web-app", "fintech"}
    assert any(entry.startswith("tests/") for entry in ctx.tree)


def test_fallback_readme_is_project_specific_and_preserves_sections(tmp_path):
    root = make_project(tmp_path)
    cfg = load_config(root)
    content, meta, ctx = readme.generate(root, cfg, use_llm=False)

    assert meta["source"] == "heuristic"
    assert content.startswith(readme.AUTO_START)
    assert "# demo-app" in content
    assert "A payments dashboard" in content
    assert "## Features" in content
    assert "## Getting Started" in content
    assert "pip install" in content
    assert "## Project Structure" in content
    # preserved documentation
    assert "## Contributing" in content
    assert "PRs are welcome." in content
    assert "## How it works" in content
    assert "It uses a queue and a worker." in content


def test_generation_is_idempotent(tmp_path):
    root = make_project(tmp_path)
    cfg = load_config(root)
    first, _, _ = readme.generate(root, cfg, use_llm=False)
    (root / "README.md").write_text(first, encoding="utf-8")
    second, _, _ = readme.generate(root, cfg, use_llm=False)
    assert second == first


def test_merge_keeps_content_outside_markers():
    existing = (
        "# Project\n\nIntro kept by hand.\n\n"
        f"{readme.AUTO_START}\nold generated\n{readme.AUTO_END}\n\n"
        "## License\n\nMIT\n"
    )
    merged = readme.merge_readme(existing, "# New\n\nbody\n", [])
    assert "Intro kept by hand." in merged
    assert "old generated" not in merged
    assert "## License" in merged
    assert merged.count(readme.AUTO_START) == 1


def test_write_readme_creates_backup(tmp_path):
    root = make_project(tmp_path)
    cfg = load_config(root)
    readme.write_readme(root, "# New\n", cfg)
    backup = root / ".whackiest" / "README.previous.md"
    assert backup.is_file()
    assert "Old README" in backup.read_text(encoding="utf-8")
    assert (root / "README.md").read_text(encoding="utf-8") == "# New\n"


def test_split_sections():
    markdown = "# Title\n\nintro\n\n## One\n\nbody one\n\n## Two\n\nbody two\n"
    sections = readme.split_sections(markdown)
    assert sections == [("One", "body one"), ("Two", "body two")]


def test_project_structure_tree_renders(tmp_path):
    root = make_project(tmp_path)
    ctx = readme.collect_context(root)
    block = readme._project_structure(ctx)
    assert block.startswith("```text")
    assert "tests/" in block
    assert block.rstrip().endswith("```")

"""Configuration for whackiest.

Settings come from three layers (later wins):

1. built-in defaults;
2. ``.whackiest.toml`` at the repository root;
3. environment variables (useful in CI and for one-off experiments).

The file is optional — the tool works with zero configuration.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - older interpreters
    try:
        import tomli as tomllib  # type: ignore[no-redef]
    except ModuleNotFoundError:  # pragma: no cover
        tomllib = None  # type: ignore[assignment]


def _env_flag(name: str) -> bool | None:
    raw = os.environ.get(name)
    if raw is None:
        return None
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


@dataclass
class CommitConfig:
    enabled: bool = True
    interactive: bool = True
    strict: bool = False  # True -> reject messages without a prefix instead of fixing them
    include_body: bool = True
    include_footer: bool = False
    max_description: int = 72
    handle_merges: bool = False
    use_llm: str = "auto"  # auto | always | never
    model: str = ""
    max_diff_chars: int = 14000


@dataclass
class ReadmeConfig:
    enabled: bool = True
    problem_statement: str = ""  # path relative to the repo root
    use_llm: str = "auto"
    model: str = ""
    output: str = "README.md"
    backup: bool = True
    preserve_headings: list[str] = field(
        default_factory=lambda: [
            "contributing",
            "code of conduct",
            "license",
            "licence",
            "acknowledgements",
            "acknowledgments",
            "credits",
            "authors",
            "citation",
        ]
    )


@dataclass
class Config:
    commit: CommitConfig = field(default_factory=CommitConfig)
    readme: ReadmeConfig = field(default_factory=ReadmeConfig)
    source: str = "defaults"

    # ------------------------------------------------------------------ helpers
    def llm_enabled(self, scope: str) -> bool:
        mode = self.commit.use_llm if scope == "commit" else self.readme.use_llm
        mode = (mode or "auto").lower()
        if mode == "never":
            return False
        if mode == "always":
            return bool(os.environ.get("OPENAI_API_KEY"))
        return bool(os.environ.get("OPENAI_API_KEY"))

    def model_for(self, scope: str) -> str:
        explicit = self.commit.model if scope == "commit" else self.readme.model
        return (
            explicit
            or os.environ.get("WHACKIEST_MODEL")
            or os.environ.get("OPENAI_MODEL")
            or "gpt-4o-mini"
        )


def _apply_mapping(obj: object, values: dict) -> None:
    for key, value in values.items():
        if not hasattr(obj, key):
            continue
        if not isinstance(value, (str, int, float, bool, list)):
            continue
        setattr(obj, key, value)


def load_config(root: Path | str | None = None) -> Config:
    cfg = Config()
    root_path = Path(root) if root else Path.cwd()
    candidates = [root_path / ".whackiest.toml", root_path / "whackiest.toml"]
    for candidate in candidates:
        if candidate.is_file():
            cfg.source = str(candidate)
            if tomllib is None:  # pragma: no cover
                print(
                    "whackiest: install `tomli` to read .whackiest.toml on Python < 3.11",
                    file=sys.stderr,
                )
                break
            try:
                data = tomllib.loads(candidate.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:  # pragma: no cover - malformed file
                print(f"whackiest: ignoring {candidate}: {exc}", file=sys.stderr)
                break
            if isinstance(data.get("commit"), dict):
                _apply_mapping(cfg.commit, data["commit"])
            if isinstance(data.get("readme"), dict):
                _apply_mapping(cfg.readme, data["readme"])
            if isinstance(data.get("llm"), dict):
                model = data["llm"].get("model")
                if isinstance(model, str):
                    cfg.commit.model = cfg.commit.model or model
                    cfg.readme.model = cfg.readme.model or model
            break

    # Environment overrides -------------------------------------------------
    if _env_flag("WHACKIEST_NO_LLM"):
        cfg.commit.use_llm = "never"
        cfg.readme.use_llm = "never"
    if os.environ.get("WHACKIEST_MODEL"):
        cfg.commit.model = cfg.readme.model = os.environ["WHACKIEST_MODEL"]
    interactive = _env_flag("WHACKIEST_INTERACTIVE")
    if interactive is not None:
        cfg.commit.interactive = interactive
    strict = _env_flag("WHACKIEST_STRICT")
    if strict is not None:
        cfg.commit.strict = strict
    if _env_flag("WHACKIEST_DISABLE"):
        cfg.commit.enabled = False
    return cfg


def skip_requested() -> bool:
    """True when the developer asked to bypass whackiest entirely."""
    return bool(_env_flag("WHACKIEST_SKIP"))

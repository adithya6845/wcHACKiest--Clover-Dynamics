"""Personalized README generation.

The generator understands a repository from its *contents* (file tree,
dependency manifests, tests, workflows, existing docs) and from an optional
hackathon problem statement, then asks an LLM for a project-specific README
spec.  Without an API key it falls back to a deterministic renderer built from
the same context, so the GitHub Action always produces something sensible.

Generated content lives between ``<!-- whackiest:auto:start -->`` and
``<!-- whackiest:auto:end -->`` markers, which makes repeated runs idempotent.
Sections worth keeping (Contributing, License, custom sections) are preserved
from the previous README.
"""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from . import llm, prompts
from .config import Config
from .gitutils import run_git, truncate

AUTO_START = "<!-- whackiest:auto:start -->"
AUTO_END = "<!-- whackiest:auto:end -->"

IGNORE_DIRS = {
    ".git", "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache",
    "dist", "build", "target", ".next", ".nuxt", "coverage", ".idea", ".vscode",
    "vendor", "tmp", ".mypy_cache", ".ruff_cache", "site-packages", ".tox",
    ".eggs", "htmlcov", ".parcel-cache", ".turbo",
}
IGNORE_SUFFIXES = {
    ".pyc", ".pyo", ".so", ".dll", ".dylib", ".exe", ".png", ".jpg", ".jpeg",
    ".gif", ".ico", ".webp", ".pdf", ".zip", ".gz", ".tar", ".woff", ".woff2",
    ".ttf", ".eot", ".mp4", ".mp3", ".mov", ".lock",
}

LANGUAGE_BY_EXT = {
    ".py": "Python", ".js": "JavaScript", ".jsx": "JavaScript", ".ts": "TypeScript",
    ".tsx": "TypeScript", ".go": "Go", ".rs": "Rust", ".java": "Java",
    ".kt": "Kotlin", ".swift": "Swift", ".rb": "Ruby", ".php": "PHP",
    ".cs": "C#", ".c": "C", ".cpp": "C++", ".h": "C/C++", ".html": "HTML",
    ".css": "CSS", ".scss": "SCSS", ".vue": "Vue", ".svelte": "Svelte",
    ".dart": "Dart", ".sh": "Shell", ".sql": "SQL", ".ipynb": "Jupyter",
    ".sol": "Solidity", ".lua": "Lua", ".ex": "Elixir", ".r": "R",
}

PROBLEM_CANDIDATES = (
    "PROBLEM_STATEMENT.md",
    "problem_statement.md",
    "problem-statement.md",
    "PROBLEM.md",
    "problem.md",
    "hackathon.md",
    "docs/problem_statement.md",
    "docs/problem.md",
    ".whackiest/problem.md",
)

STANDARD_HEADINGS = {
    "features", "feature highlights", "tech stack", "technologies", "technology stack",
    "project structure", "repository structure", "structure", "installation",
    "getting started", "quick start", "setup", "usage", "architecture",
    "testing", "tests", "roadmap", "api", "api reference",
    "models", "datasets", "dataset", "evaluation", "evaluation metrics",
    "security", "security considerations", "commands", "configuration",
    "deployment", "examples", "problem statement", "overview", "about",
    "requirements", "prerequisites", "introduction", "demo", "screenshots",
}

TECH_DISPLAY = {
    "react": "React", "next": "Next.js", "vue": "Vue", "svelte": "Svelte",
    "express": "Express", "fastapi": "FastAPI", "flask": "Flask",
    "django": "Django", "rails": "Ruby on Rails", "spring": "Spring Boot",
    "torch": "PyTorch", "tensorflow": "TensorFlow", "keras": "Keras",
    "sklearn": "scikit-learn", "scikit-learn": "scikit-learn",
    "transformers": "Hugging Face Transformers", "langchain": "LangChain",
    "openai": "OpenAI API", "anthropic": "Anthropic API", "pandas": "pandas",
    "numpy": "NumPy", "streamlit": "Streamlit", "gradio": "Gradio",
    "tailwindcss": "Tailwind CSS", "typescript": "TypeScript",
    "postgresql": "PostgreSQL", "psycopg2": "PostgreSQL", "sqlalchemy": "SQLAlchemy",
    "prisma": "Prisma", "mongoose": "MongoDB", "redis": "Redis",
    "stripe": "Stripe", "plaid": "Plaid", "docker": "Docker", "kubernetes": "Kubernetes",
    "pytest": "pytest", "jest": "Jest", "vitest": "Vitest", "vite": "Vite",
    "webpack": "Webpack", "tensorflowjs": "TensorFlow.js", "onnx": "ONNX",
    "huggingface-hub": "Hugging Face Hub", "celery": "Celery", "playwright": "Playwright",
}


# --------------------------------------------------------------------------- #
# Repository context
# --------------------------------------------------------------------------- #


@dataclass
class Context:
    root: Path
    name: str
    description: str
    tree: list[str]
    languages: list[str]
    dependencies: list[str]
    scripts: dict[str, str]
    entry_points: list[str]
    workflows: list[str]
    has_tests: bool
    has_docker: bool
    license: str
    remote: str
    existing_readme: str
    problem_statement: str
    category: str

    def as_prompt(self) -> dict:
        return {
            "repository": self.name,
            "description": self.description,
            "category_hint": self.category,
            "file_tree": self.tree[:200],
            "languages": self.languages,
            "dependencies": self.dependencies[:60],
            "scripts": self.scripts,
            "entry_points": self.entry_points,
            "github_workflows": self.workflows,
            "has_tests": self.has_tests,
            "has_docker": self.has_docker,
            "license": self.license,
            "git_remote": self.remote,
            "existing_readme": truncate(self.existing_readme, 9000),
            "problem_statement": truncate(self.problem_statement, 7000),
        }


def _walk(root: Path, max_entries: int = 260, max_depth: int = 4) -> list[str]:
    entries: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel = Path(dirpath).relative_to(root)
        depth = len(rel.parts)
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in IGNORE_DIRS and not d.startswith(".") and d != "__MACOSX"
        )
        if depth >= max_depth:
            dirnames[:] = []
        for name in sorted(filenames):
            if name.startswith(".") and name not in {".gitignore", ".env.example", ".dockerignore"}:
                continue
            if Path(name).suffix.lower() in IGNORE_SUFFIXES:
                continue
            entries.append((rel / name).as_posix() if rel.parts else name)
            if len(entries) >= max_entries:
                return entries
    return entries


def _read(path: Path, limit: int = 20000) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return ""


def _dep_name(raw: str) -> str:
    name = re.split(r"[<>=!~\[\s;@(]", raw.strip(), maxsplit=1)[0]
    return name.strip().lower()


def _parse_toml(path: Path) -> dict:
    try:
        import tomllib
    except ModuleNotFoundError:  # pragma: no cover
        try:
            import tomli as tomllib  # type: ignore
        except ModuleNotFoundError:
            return {}
    try:
        return tomllib.loads(_read(path))
    except (ValueError, OSError):
        return {}


def _read_manifests(root: Path) -> tuple[str, str, list[str], dict[str, str], list[str]]:
    """Return (name, description, dependencies, scripts, entry_points)."""
    name = ""
    description = ""
    deps: list[str] = []
    scripts: dict[str, str] = {}
    entry_points: list[str] = []

    pkg = root / "package.json"
    if pkg.is_file():
        import json

        try:
            data = json.loads(_read(pkg))
        except ValueError:
            data = {}
        name = name or str(data.get("name", ""))
        description = description or str(data.get("description", ""))
        for section in ("dependencies", "devDependencies", "peerDependencies"):
            deps.extend(_dep_name(dep) for dep in (data.get(section) or {}))
        scripts.update({str(k): str(v) for k, v in (data.get("scripts") or {}).items()})
        bins = data.get("bin")
        if isinstance(bins, str):
            entry_points.append(bins)
        elif isinstance(bins, dict):
            entry_points.extend(str(v) for v in bins.values())

    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        data = _parse_toml(pyproject)
        project = data.get("project") or {}
        poetry = (data.get("tool") or {}).get("poetry") or {}
        name = name or str(project.get("name") or poetry.get("name") or "")
        description = description or str(project.get("description") or poetry.get("description") or "")
        for raw in project.get("dependencies") or []:
            deps.append(_dep_name(str(raw)))
        for group in (project.get("optional-dependencies") or {}).values():
            for raw in group or []:
                deps.append(_dep_name(str(raw)))
        for raw in (poetry.get("dependencies") or {}):
            deps.append(_dep_name(str(raw)))
        for key, value in (project.get("scripts") or {}).items():
            entry_points.append(f"{key} = {value}")
            scripts[key] = str(value)

    for req in sorted(root.glob("requirements*.txt")):
        for line in _read(req).splitlines():
            line = line.strip()
            if line and not line.startswith(("#", "-", "git+", "http")):
                deps.append(_dep_name(line))

    go_mod = root / "go.mod"
    if go_mod.is_file():
        text = _read(go_mod)
        match = re.search(r"^module\s+(\S+)", text, re.M)
        if match and not name:
            name = match.group(1).rstrip("/").split("/")[-1]
        deps.extend(re.findall(r"^\s+([\w./-]+)\s+v[\d.]+", text, re.M)[:20])

    cargo = root / "Cargo.toml"
    if cargo.is_file():
        data = _parse_toml(cargo)
        package = data.get("package") or {}
        name = name or str(package.get("name", ""))
        description = description or str(package.get("description", ""))
        deps.extend(_dep_name(dep) for dep in (data.get("dependencies") or {}))

    return name, description, [d for d in dict.fromkeys(deps) if d], scripts, entry_points


def _detect_category(ctx: Context) -> str:
    """Guess the project type.

    Structural signals (dependencies, CLI entry points) are strong; prose from
    the problem statement is medium; the existing README is only a weak hint,
    because READMEs tend to mention every technology the team has heard of.
    """
    deps = set(ctx.dependencies)
    problem = ctx.problem_statement.lower()
    readme = ctx.existing_readme.lower()

    words = {
        "ai-ml": ("torch", "pytorch", "tensorflow", "keras", "sklearn", "scikit-learn",
                  "transformers", "langchain", "openai", "anthropic", "onnx", "llm",
                  "model", "models", "dataset", "embedding", "embeddings", "fine-tuning"),
        "fintech": ("stripe", "plaid", "razorpay", "payment", "payments", "invoice",
                    "ledger", "transaction", "transactions", "banking", "fintech", "wallet"),
        "mobile": ("react-native", "expo", "flutter", "android", "ios", "swiftui"),
        "game": ("pygame", "phaser", "unity", "godot", "game engine"),
        "dev-tool": ("click", "typer", "argparse", "commander", "cli", "plugin", "sdk",
                     "command-line", "command line"),
        "web-app": ("react", "next", "nextjs", "vue", "svelte", "express", "fastapi",
                    "flask", "django", "streamlit", "html", "frontend", "dashboard",
                    "web application", "web app"),
    }

    def text_hits(word: str, text: str) -> bool:
        return re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", text) is not None

    scores: dict[str, float] = {}
    for category, vocabulary in words.items():
        score = 0.0
        for word in vocabulary:
            if word in deps:
                score += 4
            if text_hits(word, problem):
                score += 2
            if text_hits(word, readme):
                score += 0.5
        scores[category] = score

    if ctx.entry_points:
        scores["dev-tool"] += 3
    if ctx.has_docker and any(Path(entry).name == "pyproject.toml" for entry in ctx.tree):
        scores["dev-tool"] += 0.5

    best = max(scores, key=lambda key: scores[key])
    if scores[best] == 0:
        if any(entry.endswith(".py") for entry in ctx.tree):
            return "library"
        return "other"
    return best


def _find_readme(root: Path) -> Path | None:
    for candidate in ("README.md", "Readme.md", "readme.md", "README.rst", "README"):
        path = root / candidate
        if path.is_file():
            return path
    return None


def _find_problem(root: Path, explicit: str = "") -> str:
    if explicit:
        path = Path(explicit)
        if not path.is_absolute():
            path = root / path
        return _read(path, 8000)
    for candidate in PROBLEM_CANDIDATES:
        path = root / candidate
        if path.is_file():
            return _read(path, 8000)
    return ""


def collect_context(root: Path, problem_path: str = "") -> Context:
    tree = _walk(root)
    name, description, deps, scripts, entry_points = _read_manifests(root)

    language_counts: dict[str, int] = {}
    for entry in tree:
        language = LANGUAGE_BY_EXT.get(Path(entry).suffix.lower())
        if language:
            language_counts[language] = language_counts.get(language, 0) + 1
    languages = [lang for lang, _ in sorted(language_counts.items(), key=lambda kv: -kv[1])[:6]]

    readme_path = _find_readme(root)
    existing = _read(readme_path, 12000) if readme_path else ""

    workflows = sorted(
        p.name for p in (root / ".github" / "workflows").glob("*.y*ml")
    ) if (root / ".github" / "workflows").is_dir() else []

    license_file = next(
        (p.name for p in root.glob("LICENSE*") if p.is_file()), ""
    )
    has_tests = any(
        re.search(r"(^|/)(tests?|__tests__)/|test_[^/]+\.py$|_test\.(py|go)$|\.(test|spec)\.[jt]sx?$", entry)
        for entry in tree
    )
    has_docker = any(Path(entry).name.lower() in {"dockerfile", "docker-compose.yml", "compose.yaml"} for entry in tree)

    try:
        remote = run_git("remote", "get-url", "origin", cwd=root, check=False).strip()
    except Exception:  # noqa: BLE001
        remote = ""

    context = Context(
        root=root,
        name=name or root.name,
        description=description,
        tree=tree,
        languages=languages,
        dependencies=deps,
        scripts=scripts,
        entry_points=entry_points,
        workflows=workflows,
        has_tests=has_tests,
        has_docker=has_docker,
        license=license_file,
        remote=remote,
        existing_readme=existing,
        problem_statement=_find_problem(root, problem_path),
        category="",
    )
    context.category = _detect_category(context)
    return context


# --------------------------------------------------------------------------- #
# README spec (LLM or deterministic fallback)
# --------------------------------------------------------------------------- #


def _clean_spec(spec: dict, ctx: Context) -> dict:
    def text(value: object, limit: int = 4000) -> str:
        return str(value or "").strip()[:limit]

    def ascii_only(value: str) -> str:
        return re.sub(r"[^\x20-\x7e]", "", value).strip()

    def normalize_bullets(body: str) -> str:
        body = re.sub(r"(?m)^\s*[•▪◦]\s+", "- ", body)
        return body

    name = text(spec.get("project_name"), 80) or ctx.name
    tagline = text(spec.get("tagline"), 140) or ctx.description or "Project overview"
    intro = text(spec.get("intro"), 1500)

    badges = []
    for badge in spec.get("badges") or []:
        if isinstance(badge, dict) and badge.get("label") and badge.get("message"):
            label = ascii_only(text(badge.get("label"), 40))
            message = ascii_only(text(badge.get("message"), 60))
            if not label or not message:
                continue
            badges.append({
                "label": label,
                "message": message,
                "color": text(badge.get("color"), 20) or "555555",
            })

    sections = []
    seen: set[str] = set()
    for section in spec.get("sections") or []:
        if not isinstance(section, dict):
            continue
        heading = text(section.get("heading"), 80).lstrip("#").strip()
        body = normalize_bullets(text(section.get("body"), 6000))
        if not heading or not body:
            continue
        key = heading.lower()
        if key in seen or key in {"title", "tagline"}:
            continue
        seen.add(key)
        sections.append({"heading": heading, "body": body})

    tech_stack = [text(item, 40) for item in (spec.get("tech_stack") or []) if text(item, 40)][:15]
    problem = text(spec.get("problem_summary"), 1200)
    return {
        "project_name": name,
        "tagline": tagline,
        "category": text(spec.get("category"), 30) or ctx.category,
        "intro": intro,
        "badges": badges[:6],
        "sections": sections[:12],
        "tech_stack": tech_stack,
        "problem_summary": problem,
    }


def _installation_commands(ctx: Context) -> list[str]:
    commands: list[str] = []
    if any(Path(entry).name == "package.json" for entry in ctx.tree):
        commands.append("npm install")
        if "dev" in ctx.scripts:
            commands.append("npm run dev")
        elif "start" in ctx.scripts:
            commands.append("npm start")
    if any(Path(entry).name in {"pyproject.toml", "requirements.txt"} for entry in ctx.tree):
        commands.append("python -m venv .venv && source .venv/bin/activate")
        commands.append("pip install -r requirements.txt" if any(
            Path(entry).name == "requirements.txt" for entry in ctx.tree
        ) else "pip install -e .")
    if any(Path(entry).name == "go.mod" for entry in ctx.tree):
        commands.append("go run ./...")
    if any(Path(entry).name == "Cargo.toml" for entry in ctx.tree):
        commands.append("cargo run")
    if ctx.has_docker:
        commands.append("docker compose up --build")
    return commands


def _fallback_spec(ctx: Context) -> dict:
    """Deterministic README when no LLM is configured."""
    tech = [TECH_DISPLAY.get(dep, dep) for dep in ctx.dependencies[:8]]
    tech = [t for t in dict.fromkeys(tech) if t]
    if not tech:
        tech = ctx.languages[:5]

    features = []
    if ctx.problem_statement:
        features.append("Built for: " + ctx.problem_statement.strip().splitlines()[0][:160])
    if ctx.entry_points:
        features.append("Entry points: " + ", ".join(e.split("=")[0].strip() for e in ctx.entry_points[:5]))
    if ctx.scripts:
        features.append("Available scripts: " + ", ".join(sorted(ctx.scripts)[:8]))
    if not features:
        features.append("TODO: describe the key features of this project.")

    commands = _installation_commands(ctx)
    sections = [
        {"heading": "Features", "body": "\n".join(f"- {item}" for item in features)},
        {"heading": "Tech Stack", "body": "\n".join(f"- {item}" for item in tech) or "- TBD"},
        {
            "heading": "Getting Started",
            "body": "```bash\n" + "\n".join(commands) + "\n```" if commands else "Describe setup steps here.",
        },
    ]
    if ctx.entry_points:
        usage = "\n".join(f"- `{entry}`" for entry in ctx.entry_points[:8])
        sections.append({"heading": "Usage", "body": usage})
    if ctx.has_tests:
        runner = "pytest" if any(Path(e).name == "pyproject.toml" for e in ctx.tree) else "npm test"
        sections.append({"heading": "Testing", "body": f"```bash\n{runner}\n```"})

    return {
        "project_name": ctx.name,
        "tagline": ctx.description or "Project overview",
        "category": ctx.category,
        "intro": (
            f"{ctx.name} is a {ctx.category.replace('-', ' ')} project"
            + (f" built with {', '.join(tech[:4])}" if tech else "")
            + ". This README was generated from the repository contents; "
            "add an OPENAI_API_KEY for a richer, AI-written description."
        ),
        "badges": [],
        "sections": sections,
        "tech_stack": tech,
        "problem_summary": "",
    }


def build_spec(ctx: Context, cfg: Config, use_llm: bool | None = None) -> tuple[dict, str]:
    allowed = cfg.llm_enabled("readme") if use_llm is None else use_llm
    if allowed:
        try:
            payload = llm.chat_json(
                prompts.README_SYSTEM,
                prompts.readme_user(ctx.as_prompt()),
                model=cfg.model_for("readme"),
                timeout=120.0,
                max_tokens=6000,
                temperature=0.3,
            )
            return _clean_spec(payload, ctx), "llm"
        except llm.LLMError as exc:
            print(
                f"whackiest: README model unavailable ({exc}); using deterministic generator",
                file=sys.stderr,
            )
    return _clean_spec(_fallback_spec(ctx), ctx), "heuristic"


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #


def _badge_url(badge: dict) -> str:
    label = badge["label"].replace(" ", "_").replace("-", "--")
    message = badge["message"].replace(" ", "_").replace("-", "--")
    return f"https://img.shields.io/badge/{label}-{message}-{badge['color']}"


def _tree_block(entries: list[str], root_name: str, max_lines: int = 45) -> str:
    tree: dict = {}
    for entry in entries:
        parts = entry.split("/")
        node = tree
        for part in parts:
            node = node.setdefault(part, {})

    lines: list[str] = [f"{root_name}/"]

    def walk(node: dict, prefix: str) -> None:
        items = sorted(node.items(), key=lambda kv: (not kv[1], kv[0]))
        for index, (name, child) in enumerate(items):
            if len(lines) >= max_lines:
                return
            last = index == len(items) - 1
            connector = "└── " if last else "├── "
            lines.append(f"{prefix}{connector}{name}{'/' if child else ''}")
            if child:
                walk(child, prefix + ("    " if last else "│   "))

    walk(tree, "")
    if len(entries) > max_lines:
        lines.append("...")
    return "```text\n" + "\n".join(lines) + "\n```"


def _project_structure(ctx: Context) -> str:
    top = [entry for entry in ctx.tree if entry.count("/") <= 2][:90]
    return _tree_block(top, ctx.name)


def render_spec(spec: dict, ctx: Context) -> str:
    lines: list[str] = [f"# {spec['project_name']}", ""]
    if spec["tagline"]:
        lines += [f"> {spec['tagline']}", ""]
    for badge in spec["badges"]:
        lines.append(f"![{badge['label']}]({_badge_url(badge)})")
    if spec["badges"]:
        lines.append("")
    if spec["intro"]:
        lines += [spec["intro"], ""]

    headings = {section["heading"].lower() for section in spec["sections"]}
    if spec["problem_summary"] and not any("problem" in heading for heading in headings):
        lines += ["## Problem Statement", "", spec["problem_summary"], ""]
    if spec["tech_stack"] and not any("tech" in heading or "stack" in heading for heading in headings):
        items = "\n".join(f"- {item}" for item in spec["tech_stack"])
        lines += ["## Tech Stack", "", items, ""]

    for section in spec["sections"]:
        lines += [f"## {section['heading']}", "", section["body"].strip(), ""]

    if not any("structure" in heading or "architecture" in heading for heading in headings):
        lines += ["## Project Structure", "", _project_structure(ctx), ""]

    return "\n".join(lines).rstrip() + "\n"


def split_sections(markdown: str) -> list[tuple[str, str]]:
    """Return ``(heading, body)`` for every level-2 heading."""
    sections: list[tuple[str, str]] = []
    current: str | None = None
    buffer: list[str] = []
    for line in markdown.splitlines():
        if line.startswith("## "):
            if current is not None:
                sections.append((current, "\n".join(buffer).strip()))
            current = line[3:].strip()
            buffer = []
        elif current is not None:
            buffer.append(line)
    if current is not None:
        sections.append((current, "\n".join(buffer).strip()))
    return sections


def merge_readme(existing: str, generated: str, preserve: list[str]) -> str:
    if not existing.strip():
        return f"{AUTO_START}\n\n{generated.rstrip()}\n\n{AUTO_END}\n"

    if AUTO_START in existing and AUTO_END in existing:
        before = existing.split(AUTO_START, 1)[0]
        after = existing.split(AUTO_END, 1)[1]
        return f"{before}{AUTO_START}\n\n{generated.rstrip()}\n\n{AUTO_END}{after}".lstrip()

    generated_headings = {heading.lower() for heading, _ in split_sections(generated)}

    def covered_by_generated(key: str) -> bool:
        for generated_heading in generated_headings:
            if key == generated_heading:
                return True
            if len(key) >= 5 and re.search(rf"\b{re.escape(key)}\b", generated_heading):
                return True
            if len(generated_heading) >= 5 and re.search(rf"\b{re.escape(generated_heading)}\b", key):
                return True
        return False

    kept: list[tuple[str, str]] = []
    for heading, body in split_sections(existing):
        key = heading.lower()
        # "Contributing & License" in the generated README already covers a
        # preserved "Contributing" section — do not duplicate it.
        if covered_by_generated(key):
            continue
        preserve_match = any(token in key for token in preserve)
        custom = key not in STANDARD_HEADINGS
        if preserve_match or custom:
            kept.append((heading, body))

    block = f"{AUTO_START}\n\n{generated.rstrip()}\n\n{AUTO_END}\n"
    if kept:
        block += "\n" + "\n\n".join(f"## {heading}\n\n{body}".rstrip() for heading, body in kept) + "\n"
    return block


def generate(
    root: Path,
    cfg: Config,
    problem: str = "",
    use_llm: bool | None = None,
) -> tuple[str, dict, Context]:
    ctx = collect_context(root, problem or cfg.readme.problem_statement)
    spec, source = build_spec(ctx, cfg, use_llm=use_llm)
    generated = render_spec(spec, ctx)
    merged = merge_readme(ctx.existing_readme, generated, cfg.readme.preserve_headings)
    return merged, {"spec": spec, "source": source}, ctx


def write_readme(root: Path, content: str, cfg: Config, output: str | None = None) -> Path:
    target = root / (output or cfg.readme.output)
    if target.is_file() and cfg.readme.backup:
        backup = root / ".whackiest" / f"{target.stem}.previous{target.suffix}"
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_text(target.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
    target.write_text(content, encoding="utf-8")
    return target

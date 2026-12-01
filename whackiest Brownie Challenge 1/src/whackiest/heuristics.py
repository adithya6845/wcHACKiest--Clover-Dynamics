"""Heuristic commit classification.

The classifier works in three passes:

1. **Path evidence** — what kind of files changed (docs, tests, UI, ML,
   configs, renames ...).
2. **Content evidence** — weighted keyword / structure rules scanned over the
   added and removed diff lines (routes, error handling, CSS properties,
   model code, caches ...).
3. **Context evidence** — branch names, whole-change shape (docs-only,
   tests-only, mostly-new-files ...).

Each piece of evidence adds weight to one of the nine wHACKiest categories.
The result keeps *all* scores so ambiguous commits (for example a feature that
also touches styles and tests) can be presented as alternatives instead of
being forced into a single answer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .categories import PREFIXES, label, tie_rank
from .gitutils import FileChange

# --------------------------------------------------------------------------- #
# File-type knowledge
# --------------------------------------------------------------------------- #

CODE_EXTS = {
    ".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs",
    ".go", ".rs", ".rb", ".php", ".java", ".kt", ".kts", ".swift",
    ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".scala", ".clj",
    ".ex", ".exs", ".erl", ".lua", ".dart", ".vue", ".svelte", ".astro",
    ".sh", ".bash", ".zsh", ".ps1", ".sql", ".graphql", ".proto",
}

DOC_EXTS = {".md", ".mdx", ".rst", ".adoc", ".asciidoc", ".txt", ".org"}

UI_EXTS = {
    ".css", ".scss", ".sass", ".less", ".styl", ".html", ".htm",
    ".jsx", ".tsx", ".vue", ".svelte", ".astro", ".hbs", ".pug", ".ejs",
}

ML_EXTS = {".ipynb", ".onnx", ".pkl", ".joblib", ".h5", ".pt", ".pth", ".ckpt", ".safetensors"}

TEST_PATH_RE = re.compile(
    r"(^|/)(tests?|__tests__|specs?|e2e|cypress|playwright)(/|$)"
    r"|(^|/)test_[^/]+\.py$"
    r"|_test\.(py|go|rs|rb|exs)$"
    r"|\.(test|spec)\.[jt]sx?$"
    r"|^conftest\.py$"
)

DOC_PATH_RE = re.compile(
    r"(^|/)(docs?|documentation)/"
    r"|(^|/)(readme|changelog|changes|contributing|code_of_conduct|security)"
    r"|\.(md|mdx|rst|adoc)$",
    re.I,
)

UI_PATH_RE = re.compile(
    r"(^|/)(components?|styles?|ui|views?|pages?|layouts?|themes?|frontend|static|templates?|assets?)/",
    re.I,
)

ML_PATH_RE = re.compile(
    r"(^|/)(models?|training|train|inference|predict(ion)?|ml|ai|notebooks?|datasets?|embeddings?|rag|agents?|prompts?)(/|$)"
    r"|(^|/)(train|training|inference|predict|model|dataset|embedding)s?\.py$",
    re.I,
)

EXPERIMENT_PATH_RE = re.compile(r"(experiment|poc|spike|prototype|playground|scratch|sandbox|wip|tmp)", re.I)
PERF_PATH_RE = re.compile(r"(cache|perf|bench|optimi[sz])", re.I)
CI_PATH_RE = re.compile(r"(^\.github/workflows/|^\.gitlab-ci|jenkinsfile|^\.circleci/|dockerfile$|docker-compose)", re.I)
CONFIG_NAMES = {
    "pyproject.toml", "setup.py", "setup.cfg", "package.json", "tsconfig.json",
    "makefile", "go.mod", "cargo.toml", "pom.xml", "build.gradle", "settings.gradle",
    ".eslintrc", ".prettierrc", "vite.config.ts", "webpack.config.js", "next.config.js",
    "requirements.txt", "requirements-dev.txt", "environment.yml", "tox.ini", "noxfile.py",
}

DOC_NAME_HINTS = (
    ("install", "installation guide"),
    ("setup", "installation guide"),
    ("getting-started", "getting started guide"),
    ("contribut", "contributing guide"),
    ("changelog", "changelog"),
    ("api", "API docs"),
    ("architect", "architecture docs"),
    ("deploy", "deployment guide"),
    ("usage", "usage guide"),
    ("security", "security docs"),
)


def is_code(change: FileChange) -> bool:
    return change.ext in CODE_EXTS


def is_doc(change: FileChange) -> bool:
    return bool(DOC_PATH_RE.search(change.path.lower())) and not TEST_PATH_RE.search(change.path.lower())


def is_test(change: FileChange) -> bool:
    return bool(TEST_PATH_RE.search(change.path.lower()))


def is_ui(change: FileChange) -> bool:
    return change.ext in UI_EXTS or (bool(UI_PATH_RE.search(change.path)) and change.ext in CODE_EXTS)


def is_ml(change: FileChange) -> bool:
    return change.ext in ML_EXTS or bool(ML_PATH_RE.search(change.path))


# --------------------------------------------------------------------------- #
# Diff-content rules
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Rule:
    pattern: re.Pattern
    category: str
    weight: float
    cap: int
    why: str


ADDED_RULES: tuple[Rule, ...] = (
    # New features ------------------------------------------------------
    Rule(re.compile(r"""@\w+\.(get|post|put|patch|delete)\(\s*["']/""", re.I), "whack", 1.6, 3, "new API route"),
    Rule(re.compile(r"""\b(?:app|router)\.(get|post|put|patch|delete)\(\s*["']/""", re.I), "whack", 1.6, 3, "new API route"),
    Rule(re.compile(r"^\s*(?:async\s+)?def\s+(?:create|add|register|enable|upload|login|logout|search|filter|export|import|invite|share|connect|subscribe)_\w+"), "whack", 1.0, 3, "new feature handler"),
    Rule(re.compile(r"^\s*export\s+(?:default\s+)?(?:async\s+)?(?:function|class)\s+\w+"), "whack", 0.9, 3, "new exported module"),
    Rule(re.compile(r"addEventListener\(|useState\(|useEffect\(|useQuery\(|useMutation\("), "whack", 0.5, 4, "new UI behaviour"),
    # Bug fixes ---------------------------------------------------------
    Rule(re.compile(r"^\s*(?:try|except\b|catch\s*\(|finally\s*:)"), "unbreak", 0.8, 4, "error handling added"),
    Rule(re.compile(r"\b(?:is\s+None|is\s+null|===?\s*null|\?\?|\?\.)"), "unbreak", 0.7, 5, "null / undefined guard"),
    Rule(re.compile(r"\b(?:fix|bug|hotfix|workaround|regression|edge case|fallback|retry|timeout)\b", re.I), "unbreak", 0.9, 4, "bug-fix wording"),
    Rule(re.compile(r"^\s*(?:async\s+)?def\s+(?:fix|resolve|repair|patch|hotfix)_\w+"), "unbreak", 1.4, 2, "bug-fix handler"),
    # UI / UX ------------------------------------------------------------
    Rule(re.compile(r"className=|class=|style=\{|style=\""), "polish", 0.6, 5, "UI markup"),
    Rule(re.compile(r"\b(?:padding|margin|border-radius|box-shadow|font-size|background(?:-color)?|color|display:\s*(?:flex|grid)|gap)\s*:"), "polish", 0.5, 6, "CSS styling"),
    Rule(re.compile(r"@media|:hover|transition:|animation:|@keyframes"), "polish", 0.6, 4, "responsive / animation styling"),
    Rule(re.compile(r"\b(?:aria-\w+|role=|alt=|tabIndex|focus-visible)\b"), "polish", 0.5, 4, "accessibility polish"),
    # AI / ML -------------------------------------------------------------
    Rule(re.compile(r"\b(?:import|from)\s+(?:torch|tensorflow|keras|sklearn|transformers|langchain|openai|anthropic|jax|numpy|pandas)\b"), "brainwave", 1.0, 4, "ML library usage"),
    Rule(re.compile(r"\.(?:fit|train|predict|evaluate)\(|model\.save\(|torch\.save\(|checkpoint\b"), "brainwave", 1.0, 4, "model training / inference"),
    Rule(re.compile(r"\b(?:embedding|tokenizer|prompt|completion|fine-?tun|epoch|loss|accuracy|precision|recall|inference|neural|dataset|vector\s?store|rag)\b", re.I), "brainwave", 0.8, 5, "ML concepts"),
    # Experiments ---------------------------------------------------------
    Rule(re.compile(r"\b(?:experiment|prototype|proof of concept|poc|spike|playground|feature[_-]?flag|a/?b test|canary)\b", re.I), "experiment", 0.8, 4, "experimental wording"),
    # Architecture --------------------------------------------------------
    Rule(re.compile(r"^\s*class\s+\w+\((?:ABC|Protocol|BaseModel|Interface|Base\w+)\)"), "blueprint", 1.0, 3, "new abstraction / interface"),
    Rule(re.compile(r"@abstractmethod|@dataclass|@protocol|@interface|implements\s+\w+"), "blueprint", 0.6, 3, "architecture pattern"),
    Rule(re.compile(r"\b(?:refactor|restructure|deprecat|extract(?:ed)?\s+(?:into|to)|split\s+(?:into|out))\b", re.I), "blueprint", 0.8, 3, "refactoring wording"),
    Rule(re.compile(r"^\s*(?:from\s+\.[\w.]*\s+import|import\s+.*\s+from\s+['\"]\./)"), "blueprint", 0.3, 4, "module wiring"),
    # Documentation -------------------------------------------------------
    Rule(re.compile(r"^\s*#{2,4}\s+\S"), "scribble", 0.4, 5, "documentation headings"),
    # Performance ---------------------------------------------------------
    Rule(re.compile(r"@lru_cache|@cache\b|functools\.cache|cachetools|@memoize"), "tune", 1.6, 2, "cache decorator"),
    Rule(re.compile(r"\b(?:lru_cache|cache|memo(?:ize|ise)?|batch(?:ed|ing)?|vectoriz|precompute|debounce|throttle)\b", re.I), "tune", 0.9, 4, "caching / batching"),
    Rule(re.compile(r"\basync\s+def\b|\bawait\b|ThreadPool|ProcessPool|connection pool|streaming|pagination", re.I), "tune", 0.5, 4, "concurrency / streaming"),
    Rule(re.compile(r"\bO\(1\)|optimi[sz]ed?|faster|performance\b", re.I), "tune", 0.5, 3, "performance wording"),
    # Testing -------------------------------------------------------------
    Rule(re.compile(r"^\s*(?:async\s+)?def\s+test_|\bit\(|\bdescribe\(|\btest\(|@pytest|unittest\.|assert\s+|expect\("), "checkpoint", 0.8, 5, "test assertions"),
    Rule(re.compile(r"\b(?:fixture|mock|patch|coverage|snapshot)\b", re.I), "checkpoint", 0.5, 4, "test tooling"),
)

REMOVED_RULES: tuple[Rule, ...] = (
    Rule(re.compile(r"\b(?:sleep|time\.sleep|delay|retry)\b"), "tune", 0.5, 3, "removed slow path"),
    Rule(re.compile(r"\b(?:raise|except|error|exception|timeout|null)\b", re.I), "unbreak", 0.6, 4, "replaced failing logic"),
    Rule(re.compile(r"print\(|console\.log\("), "blueprint", 0.4, 3, "removed debug output"),
)

BUG_TERMS = (
    "race condition",
    "memory leak",
    "deadlock",
    "timeout",
    "null pointer",
    "off-by-one",
    "hydration",
    "regression",
    "exception",
    "crash",
    "overflow",
    "encoding",
    "fallback",
    "retry",
    "undefined",
    "404",
    "500",
    "parse",
    "render",
    "error",
)

BRANCH_HINTS: tuple[tuple[str, str, float], ...] = (
    ("hotfix", "unbreak", 3.0),
    ("bugfix", "unbreak", 3.0),
    ("fix", "unbreak", 2.5),
    ("bug", "unbreak", 2.5),
    ("feat", "whack", 2.5),
    ("feature", "whack", 2.5),
    ("docs", "scribble", 3.0),
    ("doc", "scribble", 2.0),
    ("test", "checkpoint", 3.0),
    ("tests", "checkpoint", 3.0),
    ("perf", "tune", 3.0),
    ("refactor", "blueprint", 3.0),
    ("arch", "blueprint", 2.0),
    ("experiment", "experiment", 3.0),
    ("spike", "experiment", 2.5),
    ("poc", "experiment", 2.5),
    ("ui", "polish", 2.0),
    ("style", "polish", 2.0),
    ("design", "polish", 2.0),
    ("ml", "brainwave", 3.0),
    ("model", "brainwave", 2.0),
    ("ai", "brainwave", 2.0),
)

HINT_KEYWORDS: dict[str, tuple[str, float]] = {
    "fix": ("unbreak", 1.5),
    "bug": ("unbreak", 1.5),
    "broken": ("unbreak", 1.5),
    "error": ("unbreak", 1.0),
    "crash": ("unbreak", 1.5),
    "feat": ("whack", 1.5),
    "feature": ("whack", 1.5),
    "add": ("whack", 1.0),
    "login": ("whack", 1.0),
    "signup": ("whack", 1.0),
    "ui": ("polish", 1.5),
    "style": ("polish", 1.0),
    "layout": ("polish", 1.0),
    "docs": ("scribble", 2.0),
    "readme": ("scribble", 2.0),
    "doc": ("scribble", 1.5),
    "test": ("checkpoint", 2.0),
    "tests": ("checkpoint", 2.0),
    "perf": ("tune", 2.0),
    "performance": ("tune", 1.5),
    "cache": ("tune", 1.0),
    "refactor": ("blueprint", 2.0),
    "arch": ("blueprint", 1.5),
    "model": ("brainwave", 1.5),
    "ml": ("brainwave", 2.0),
    "train": ("brainwave", 1.0),
    "prototype": ("experiment", 2.0),
    "experiment": ("experiment", 2.0),
}


# --------------------------------------------------------------------------- #
# Focus extraction
# --------------------------------------------------------------------------- #


@dataclass
class Focus:
    new_files: list[str] = field(default_factory=list)
    modified_files: list[str] = field(default_factory=list)
    symbols: list[str] = field(default_factory=list)
    components: list[str] = field(default_factory=list)
    routes: list[str] = field(default_factory=list)
    css_classes: list[str] = field(default_factory=list)
    bug_terms: list[str] = field(default_factory=list)
    doc_files: list[str] = field(default_factory=list)
    test_files: list[str] = field(default_factory=list)
    ml_terms: list[str] = field(default_factory=list)


ADDED_PATTERNS = (
    ("symbol", re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_]\w*)")),
    ("symbol", re.compile(r"^\s*class\s+([A-Za-z_]\w*)")),
    ("symbol", re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)")),
    ("component", re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Z][\w$]*)\s*=")),
    ("component", re.compile(r"^\s*<([A-Z][\w]*)[\s/>]")),
    ("symbol", re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+([a-z_$][\w$]*)\s*=\s*(?:async\s*)?\(")),
    ("css", re.compile(r"^\s*\.([a-z][\w-]*)\s*[,{]")),
)

ROUTE_PATTERNS = (
    re.compile(r"""@\w+\.(get|post|put|patch|delete)\(\s*["'](/[^"']*)""", re.I),
    re.compile(r"""\b(?:app|router|server)\.(get|post|put|patch|delete)\(\s*["'](/[^"']*)""", re.I),
)

ML_TERMS = (
    "prediction", "training", "inference", "embedding", "retrieval", "ranking",
    "classification", "regression", "fine-tuning", "finetune", "tokenizer",
    "transformer", "neural", "dataset", "evaluation", "agent", "rag", "prompt",
    "llm", "vector", "recommendation", "vision", "ocr", "speech", "chatbot",
    "train", "model",
)

ML_VERB_MAP = {
    "train": "training",
    "training": "training",
    "predict": "prediction",
    "prediction": "prediction",
    "infer": "inference",
    "inference": "inference",
    "evaluate": "evaluation",
    "evaluation": "evaluation",
    "classify": "classification",
    "classification": "classification",
    "embed": "embedding",
    "embedding": "embedding",
    "rank": "ranking",
    "retrieve": "retrieval",
    "finetune": "fine-tuning",
    "fine": "fine-tuning",
    "generate": "generation",
}


def humanize(name: str) -> str:
    """``google_login`` / ``LoginButton`` / ``api-client`` -> readable words."""
    name = Path(name).name
    if "." in name:
        name = name.rsplit(".", 1)[0]
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    name = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", name)
    name = name.replace("_", " ").replace("-", " ")
    name = re.sub(r"\s+", " ", name).strip().lower()
    return name


def _unique(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        key = item.lower()
        if key and key not in seen:
            seen.add(key)
            out.append(item)
    return out


GENERIC_STEMS = {
    "index", "main", "__init__", "init", "app", "utils", "util", "helpers",
    "helper", "config", "settings", "setup", "types", "constants", "common",
    "base", "core", "lib", "src", "module", "modules", "deps", "env", "vars",
    "api", "routes", "router", "server", "client", "services", "service",
}

STRIP_PREFIX = re.compile(
    r"^(?:get|set|create|add|new|handle|on|do|make|build|register|ensure|init|fetch|load|use|render)_"
)

GENERIC_SYMBOLS = {
    "main", "init", "setup", "run", "start", "new", "default", "handler",
    "test", "tests", "__init__", "get", "post", "put", "delete", "patch",
    "create", "update", "handle", "render", "app", "index", "self", "cls",
}


def _symbol_subject(name: str) -> str:
    words = humanize(name)
    stripped = STRIP_PREFIX.sub("", words.replace(" ", "_"))
    subject = stripped.replace("_", " ")
    if not subject or subject in GENERIC_SYMBOLS or len(subject) < 3:
        subject = words
    if subject in GENERIC_SYMBOLS or len(subject) < 3:
        return ""
    return subject


def _route_subject(method: str, path: str) -> str:
    path = re.sub(r"\{[^}]*\}|:\w+|\*", "", path).strip("/")
    if not path:
        return ""
    parts = [p for p in path.split("/") if p and p not in {"api", "v1", "v2", "v3", "rest"}]
    tail = "/".join(parts[-2:])
    return f"{method.upper()} endpoint /{tail}"


def extract_focus(changes: list[FileChange], diff_text: str) -> Focus:
    focus = Focus()
    for change in changes:
        if change.is_noise:
            continue
        if change.status in ("A", "C"):
            focus.new_files.append(change.path)
        else:
            focus.modified_files.append(change.path)
        if is_doc(change):
            focus.doc_files.append(change.path)
        if is_test(change):
            focus.test_files.append(change.path)

    lines_added = [
        line[1:] for line in diff_text.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    ]
    lines_removed = [
        line[1:] for line in diff_text.splitlines()
        if line.startswith("-") and not line.startswith("---")
    ]

    symbols: list[str] = []
    components: list[str] = []
    routes: list[str] = []
    css: list[str] = []
    ml_terms: list[str] = []

    for line in lines_added[:6000]:
        for kind, pattern in ADDED_PATTERNS:
            match = pattern.search(line)
            if not match:
                continue
            name = match.group(1)
            if kind == "symbol":
                symbols.append(name)
            elif kind == "component":
                components.append(name)
            else:
                css.append(name)
        for pattern in ROUTE_PATTERNS:
            match = pattern.search(line)
            if match:
                route = _route_subject(match.group(1), match.group(2))
                if route:
                    routes.append(route)
        lowered = line.lower()
        for term in ML_TERMS:
            if term in lowered:
                ml_terms.append(term)

    # Removed lines describe the failure being repaired; added lines describe the
    # guard being introduced — scan both, preferring removed evidence.
    removed_text = "\n".join(lines_removed).lower()
    added_text = "\n".join(lines_added).lower()
    for term in BUG_TERMS:
        if term in removed_text or term in added_text:
            focus.bug_terms.append(term)

    focus.symbols = [s for s in _unique(symbols) if not re.match(r"^test", s, re.I)]
    focus.components = _unique(components)
    focus.routes = _unique(routes)
    focus.css_classes = _unique(css)
    focus.ml_terms = _unique(ml_terms)
    return focus


# --------------------------------------------------------------------------- #
# Scoring
# --------------------------------------------------------------------------- #


def _bump(scores: dict[str, float], reasons: dict[str, list[str]], category: str, weight: float, why: str) -> None:
    if weight <= 0:
        return
    scores[category] += weight
    if why and why not in reasons[category] and len(reasons[category]) < 5:
        reasons[category].append(why)


def _branch_tokens(branch: str) -> set[str]:
    return {token for token in re.split(r"[^a-z0-9]+", branch.lower()) if token}


def score_changes(
    changes: list[FileChange],
    diff_text: str,
    branch: str | None = None,
    hint: str | None = None,
) -> tuple[dict[str, float], dict[str, list[str]]]:
    scores = {prefix: 0.0 for prefix in PREFIXES}
    reasons: dict[str, list[str]] = {prefix: [] for prefix in PREFIXES}
    meaningful = [c for c in changes if not c.is_noise]

    # ---- per-file evidence -------------------------------------------------
    for change in meaningful:
        path = change.path
        lowered = path.lower()
        code = is_code(change)
        doc = is_doc(change)
        test = is_test(change)
        ui = is_ui(change)
        ml = is_ml(change)

        if doc:
            _bump(scores, reasons, "scribble", 2.5, f"documentation: {path}")
        if test:
            _bump(scores, reasons, "checkpoint", 2.5, f"tests: {path}")
        if ui:
            _bump(scores, reasons, "polish", 1.8, f"UI file: {path}")
        if ml:
            _bump(scores, reasons, "brainwave", 2.5, f"ML file: {path}")
        if EXPERIMENT_PATH_RE.search(lowered):
            _bump(scores, reasons, "experiment", 2.2, f"experimental path: {path}")
        if PERF_PATH_RE.search(lowered):
            _bump(scores, reasons, "tune", 2.0, f"performance path: {path}")
        if CI_PATH_RE.search(lowered) or Path(path).name.lower() in CONFIG_NAMES:
            _bump(scores, reasons, "blueprint", 0.9, f"project config: {path}")

        if change.status in ("R", "C"):
            _bump(scores, reasons, "blueprint", 1.2, f"renamed: {path}")
        elif change.status == "D":
            if doc:
                _bump(scores, reasons, "scribble", 0.8, f"removed docs: {path}")
            elif code:
                _bump(scores, reasons, "blueprint", 0.8, f"removed code: {path}")
        elif code and not doc and not test:
            if change.status == "A":
                _bump(scores, reasons, "whack", 1.2, f"new module: {path}")
            else:
                _bump(scores, reasons, "whack", 0.4, f"code change: {path}")

    # ---- diff content evidence --------------------------------------------
    added_lines = [
        line[1:] for line in diff_text.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    ][:8000]
    removed_lines = [
        line[1:] for line in diff_text.splitlines()
        if line.startswith("-") and not line.startswith("---")
    ][:8000]

    for rule in ADDED_RULES:
        hits = sum(1 for line in added_lines if rule.pattern.search(line))
        if hits:
            _bump(scores, reasons, rule.category, rule.weight * min(hits, rule.cap), rule.why)
    for rule in REMOVED_RULES:
        hits = sum(1 for line in removed_lines if rule.pattern.search(line))
        if hits:
            _bump(scores, reasons, rule.category, rule.weight * min(hits, rule.cap), rule.why)

    # ---- whole-change shape ------------------------------------------------
    if meaningful:
        docs_only = all(is_doc(c) for c in meaningful)
        tests_only = all(is_test(c) for c in meaningful)
        configs_only = all(
            Path(c.path).name.lower() in CONFIG_NAMES or CI_PATH_RE.search(c.path.lower())
            for c in meaningful
        )
        if docs_only:
            _bump(scores, reasons, "scribble", 2.0, "only documentation changed")
        if tests_only:
            _bump(scores, reasons, "checkpoint", 2.0, "only tests changed")
        if configs_only:
            _bump(scores, reasons, "blueprint", 1.5, "only configuration changed")

        renames = [c for c in meaningful if c.status in ("R", "C")]
        if len(renames) >= 2:
            _bump(scores, reasons, "blueprint", 1.5, f"{len(renames)} files renamed/moved")

        code_changes = [c for c in meaningful if is_code(c) and not is_doc(c) and not is_test(c)]
        added_code = [c for c in code_changes if c.status == "A"]
        if len(code_changes) >= 2 and added_code and len(added_code) >= round(len(code_changes) * 0.6):
            _bump(scores, reasons, "whack", 0.8, "mostly new code files")

        # Tests that ship with new code belong to the feature, not to the
        # checkpoint category: weight the feature higher and the tests lower.
        added_tests = [c for c in meaningful if is_test(c) and c.status == "A"]
        if added_code and added_tests:
            _bump(scores, reasons, "whack", 1.5, "new code shipped with tests")
            scores["checkpoint"] = max(0.0, scores["checkpoint"] - 1.0)

    # ---- branch / hint evidence --------------------------------------------
    if branch:
        tokens = _branch_tokens(branch)
        for token, category, weight in BRANCH_HINTS:
            if token in tokens:
                _bump(scores, reasons, category, weight, f"branch name '{token}'")

    if hint:
        lowered = hint.lower()
        for keyword, (category, weight) in HINT_KEYWORDS.items():
            if re.search(rf"\b{re.escape(keyword)}", lowered):
                _bump(scores, reasons, category, weight, f"hint '{keyword}'")

    return scores, reasons


# --------------------------------------------------------------------------- #
# Description generation
# --------------------------------------------------------------------------- #


def _first(items: list[str]) -> str:
    return items[0] if items else ""


def _module_subject(focus: Focus) -> str:
    for path in focus.modified_files + focus.new_files:
        words = humanize(path).split()
        specific = [w for w in words if w not in GENERIC_STEMS]
        if specific:
            return " ".join(specific[-2:])
        if words:
            # e.g. ``api_client`` — generic words alone still describe a module.
            return " ".join(words[-2:])
    return ""


def _component_area(focus: Focus) -> str:
    if focus.components:
        area = humanize(focus.components[0])
        if area not in GENERIC_STEMS:
            return area
    for name in focus.css_classes:
        if name not in {"container", "wrapper", "row", "col", "box"}:
            return humanize(name)
    for path in focus.modified_files + focus.new_files:
        if is_ui(FileChange(path=path, status="M")):
            words = [w for w in humanize(path).split() if w not in GENERIC_STEMS]
            if words:
                return " ".join(words)
    return ""


def _doc_label(paths: list[str]) -> str:
    names = [Path(p).stem.lower() for p in paths]
    if "readme" in names:
        return "README"
    for name in names:
        for hint, label in DOC_NAME_HINTS:
            if hint in name:
                return label
    return "documentation"


def _test_area(paths: list[str]) -> str:
    for path in paths:
        stem = Path(path).stem.lower()
        stem = re.sub(r"^(test_|tests_|spec_)", "", stem)
        stem = re.sub(r"(_test|_spec|\.test|\.spec)$", "", stem)
        words = [w for w in humanize(stem).split() if w not in {"test", "tests", "spec", "api", "unit", "e2e"}]
        if words:
            return " ".join(words)
    return ""


def _ml_subject(focus: Focus) -> str:
    # 1. A symbol such as ``train_model`` or ``Predictor`` names the work best.
    for name in focus.symbols + focus.components:
        words = humanize(name).split()
        if not words:
            continue
        if words[0] in ML_VERB_MAP:
            return ML_VERB_MAP[words[0]]
        if any(term in " ".join(words) for term in ("model", "pipeline", "embedding", "agent", "prompt", "predictor")):
            return humanize(name)
    # 2. Fall back to ML vocabulary found in the diff.
    for term in focus.ml_terms:
        return ML_VERB_MAP.get(term, term)
    # 3. Finally, an ML-looking file name (``train.py`` -> training).
    for path in focus.new_files + focus.modified_files:
        if is_ml(FileChange(path=path, status="M")):
            words = [w for w in humanize(path).split() if w not in GENERIC_STEMS]
            if words:
                return ML_VERB_MAP.get(words[0], " ".join(words))
    return ""


def _covered(subject: str, existing: list[str]) -> bool:
    """True when ``subject`` adds nothing to an already chosen subject."""
    return any(subject == other or subject in other or other in subject for other in existing)


def describe(prefix: str, focus: Focus, changes: list[FileChange]) -> str:
    """Turn evidence into a short, human commit description (without prefix)."""
    if prefix == "whack":
        subjects: list[str] = []
        for name in focus.components[:2] + focus.symbols[:4]:
            subject = _symbol_subject(name)
            if subject.split(" ", 1)[0] in {"fix", "resolve", "repair", "handle", "update", "remove", "delete"}:
                continue
            if subject and not _covered(subject, subjects):
                subjects.append(subject)
        if not subjects:
            # Only use file names when no symbol describes the change.
            for path in focus.new_files[:2]:
                words = [w for w in humanize(path).split() if w not in GENERIC_STEMS]
                if words:
                    subject = " ".join(words)
                    if not _covered(subject, subjects):
                        subjects.append(subject)
        if subjects:
            text = " and ".join(subjects[:2])
            return f"add {text}"
        if focus.routes:
            return f"add {focus.routes[0]}"
        module = _module_subject(focus)
        return f"add {module} support" if module else "add new functionality"

    if prefix == "unbreak":
        term = _first(focus.bug_terms)
        module = _module_subject(focus)
        if term and module:
            return f"resolve {term} issue in {module}"
        if term:
            return f"resolve {term} issue"
        if module:
            return f"fix {module} handling"
        return "fix edge case handling"

    if prefix == "polish":
        area = _component_area(focus)
        if area:
            layout_words = ("dashboard", "page", "screen", "view", "layout", "home", "settings", "profile", "landing")
            suffix = "layout" if any(word in area for word in layout_words) else "styling"
            return f"improve {area} {suffix}"
        return "improve UI styling"

    if prefix == "brainwave":
        subject = _ml_subject(focus)
        if subject:
            if any(word in subject for word in ("pipeline", "model", "training", "inference", "evaluation")):
                if subject in ML_VERB_MAP.values():
                    return f"implement {subject} pipeline"
                return f"implement {subject}"
            return f"implement {subject} pipeline"
        return "implement ML pipeline"

    if prefix == "experiment":
        subject = ""
        for name in focus.symbols + focus.components:
            subject = _symbol_subject(name)
            if subject:
                break
        if not subject:
            subject = _module_subject(focus)
        return f"try {subject} prototype" if subject else "try new approach prototype"

    if prefix == "blueprint":
        area = _module_subject(focus)
        renames = [c for c in changes if c.status in ("R", "C")]
        if len(renames) >= 2:
            return f"restructure {area} modules" if area else "restructure project modules"
        return f"refactor {area}" if area else "refactor module structure"

    if prefix == "scribble":
        return f"update {_doc_label(focus.doc_files)}" if focus.doc_files else "update documentation"

    if prefix == "tune":
        area = _module_subject(focus)
        if area:
            return f"optimize {area} performance"
        return "optimize performance"

    if prefix == "checkpoint":
        area = _test_area(focus.test_files)
        return f"add tests for {area}" if area else "expand test coverage"

    return "update project files"


def sanitize_description(text: str, limit: int = 72) -> str:
    text = re.sub(r"\s+", " ", text).strip().rstrip(".")
    if text and text[0].isupper() and text[:2].upper() != text[:2]:
        text = text[0].lower() + text[1:]
    if len(text) > limit:
        cut = text[:limit].rsplit(" ", 1)[0].rstrip(",;:-")
        text = cut or text[:limit]
    return text


# --------------------------------------------------------------------------- #
# Public analysis object
# --------------------------------------------------------------------------- #


@dataclass
class Candidate:
    prefix: str
    score: float
    description: str
    reasons: list[str] = field(default_factory=list)

    @property
    def message(self) -> str:
        return f"{self.prefix}: {self.description}"

    @property
    def label(self) -> str:
        return label(self.prefix)


@dataclass
class Analysis:
    changes: list[FileChange]
    scores: dict[str, float]
    reasons: dict[str, list[str]]
    focus: Focus
    primary: str
    ambiguous: bool
    confidence: float
    candidates: list[Candidate]

    @property
    def secondary(self) -> list[str]:
        return [c.prefix for c in self.candidates[1:] if c.score > 0]

    @property
    def summary(self) -> str:
        return f"{self.primary} ({self.confidence:.0%})"


def analyze(
    changes: list[FileChange],
    diff_text: str,
    branch: str | None = None,
    hint: str | None = None,
) -> Analysis:
    scores, reasons = score_changes(changes, diff_text, branch=branch, hint=hint)
    ranked = sorted(PREFIXES, key=lambda p: (-scores[p], tie_rank(p)))
    top = scores[ranked[0]]
    second = scores[ranked[1]]

    if top <= 0:
        primary = "whack"
        confidence = 0.2
        ambiguous = False
    else:
        primary = ranked[0]
        confidence = min(0.97, top / (top + 0.6 * second + 0.35))
        ambiguous = second >= 0.75 * top and second > 0

    focus = extract_focus(changes, diff_text)
    candidate_prefixes = [p for p in ranked if scores[p] > 0][:3]
    if primary not in candidate_prefixes:
        candidate_prefixes.insert(0, primary)
    candidates = [
        Candidate(
            prefix=prefix,
            score=round(scores[prefix], 2),
            description=sanitize_description(describe(prefix, focus, changes)),
            reasons=reasons[prefix][:3],
        )
        for prefix in candidate_prefixes
    ]
    return Analysis(
        changes=changes,
        scores=scores,
        reasons=reasons,
        focus=focus,
        primary=primary,
        ambiguous=ambiguous,
        confidence=round(confidence, 2),
        candidates=candidates,
    )

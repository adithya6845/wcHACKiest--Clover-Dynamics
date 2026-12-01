"""Thin wrappers around the git CLI.

The rest of the toolkit never shells out to git directly: everything goes
through :func:`run_git` / :func:`collect_diff` so error handling and diff
parsing live in exactly one place.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

# Files whose diffs are noise for classification / README generation.
NOISE_SUFFIXES = (
    ".lock",
    ".min.js",
    ".min.css",
    ".map",
    ".snap",
    ".svg",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".ico",
    ".webp",
    ".pdf",
    ".zip",
    ".gz",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
    ".mp4",
    ".mp3",
    ".mov",
)
NOISE_NAMES = {
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "poetry.lock",
    "Pipfile.lock",
    "composer.lock",
    "Cargo.lock",
    "Gemfile.lock",
    "go.sum",
}
NOISE_DIRS = ("node_modules/", "dist/", "build/", ".venv/", "venv/", "vendor/")


class GitError(RuntimeError):
    """Raised when a git command fails."""


@dataclass
class FileChange:
    """One staged path."""

    path: str
    status: str  # A added, M modified, D deleted, R renamed, C copied, T type change
    old_path: str | None = None
    added: int = 0
    removed: int = 0
    binary: bool = False

    @property
    def ext(self) -> str:
        return Path(self.path).suffix.lower()

    @property
    def basename(self) -> str:
        return Path(self.path).name

    @property
    def stem(self) -> str:
        return Path(self.path).stem

    @property
    def is_noise(self) -> bool:
        lowered = self.path.lower()
        if lowered.endswith(NOISE_SUFFIXES) or self.basename in NOISE_NAMES:
            return True
        return any(part in lowered for part in NOISE_DIRS)


@dataclass
class Diff:
    text: str
    stats: dict[str, tuple[int, int, bool]] = field(default_factory=dict)


def run_git(*args: str, cwd: str | os.PathLike | None = None, check: bool = True) -> str:
    """Run git and return stdout as text."""
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except FileNotFoundError as exc:  # pragma: no cover - git missing
        raise GitError("git is not installed or not on PATH") from exc
    if check and proc.returncode != 0:
        raise GitError(proc.stderr.strip() or f"git {' '.join(args)} failed")
    return proc.stdout


def repo_root(cwd: str | os.PathLike | None = None) -> Path:
    return Path(run_git("rev-parse", "--show-toplevel", cwd=cwd).strip()).resolve()


def git_dir(root: Path) -> Path:
    out = run_git("rev-parse", "--absolute-git-dir", cwd=root).strip()
    return Path(out).resolve()


def current_branch(root: Path | None = None) -> str:
    out = run_git("rev-parse", "--abbrev-ref", "HEAD", cwd=root, check=False).strip()
    return out or "HEAD"


def head_message(root: Path | None = None) -> str:
    return run_git("log", "-1", "--pretty=%s", cwd=root, check=False).strip()


def staged_changes(root: Path | None = None) -> list[FileChange]:
    """Return the staged files, including rename detection."""
    out = run_git("diff", "--cached", "--name-status", "-M", "-z", cwd=root)
    tokens = out.split("\0")
    changes: list[FileChange] = []
    i = 0
    while i < len(tokens):
        status = tokens[i]
        if not status:
            i += 1
            continue
        code = status[0]
        if code in ("R", "C"):
            old_path, new_path = tokens[i + 1], tokens[i + 2]
            changes.append(FileChange(path=new_path, status=code, old_path=old_path))
            i += 3
        else:
            changes.append(FileChange(path=tokens[i + 1], status=code))
            i += 2
    return changes


def _is_noise_path(path: str) -> bool:
    lowered = path.lower()
    if lowered.endswith(NOISE_SUFFIXES) or Path(path).name in NOISE_NAMES:
        return True
    return any(part in lowered for part in NOISE_DIRS)


def collect_diff(root: Path | None = None, include_noise: bool = False) -> Diff:
    """Parse ``git diff --cached`` into text plus per-file line statistics.

    The text is filtered down to meaningful files so that classifiers and LLMs
    do not waste context on lock files, images or build output.
    """
    raw = run_git(
        "diff",
        "--cached",
        "-M",
        "--no-color",
        "--no-ext-diff",
        "--diff-algorithm=histogram",
        cwd=root,
    )
    kept: list[str] = []
    stats: dict[str, tuple[int, int, bool]] = {}
    block: list[str] = []
    current: str | None = None
    added = removed = 0
    binary = False

    def flush() -> None:
        nonlocal block, current, added, removed, binary
        if current is None:
            return
        if include_noise or not _is_noise_path(current):
            kept.extend(block)
            stats[current] = (added, removed, binary)
        block, current, added, removed, binary = [], None, 0, 0, False

    for line in raw.splitlines(keepends=True):
        if line.startswith("diff --git "):
            flush()
            # "diff --git a/x b/y" — y may contain spaces, so parse from " b/"
            try:
                after = line.rstrip("\n").split(" b/", 1)[1]
                current = after
            except IndexError:
                current = line.strip()
            block = [line]
            continue
        if current is None:
            continue
        block.append(line)
        if line.startswith("Binary files") or "GIT binary patch" in line:
            binary = True
        elif line.startswith("+++") or line.startswith("---"):
            continue
        elif line.startswith("+"):
            added += 1
        elif line.startswith("-"):
            removed += 1
    flush()
    return Diff(text="".join(kept), stats=stats)


def index_fingerprint(root: Path | None = None) -> str:
    """Hash of the staged patch — used to invalidate stale pending messages."""
    diff = run_git("diff", "--cached", "-M", "--no-color", cwd=root)
    return hashlib.sha256(diff.encode("utf-8", "replace")).hexdigest()


def has_staged_changes(root: Path | None = None) -> bool:
    return bool(run_git("diff", "--cached", "--name-only", cwd=root).strip())


def in_progress_operation(root: Path) -> str | None:
    """Detect merges, rebases, cherry-picks and reverts in progress."""
    gdir = git_dir(root)
    checks = {
        "merge": "MERGE_HEAD",
        "rebase": "rebase-merge",
        "rebase": "rebase-apply",
        "cherry-pick": "CHERRY_PICK_HEAD",
        "revert": "REVERT_HEAD",
    }
    for name, marker in checks.items():
        if (gdir / marker).exists():
            return name
    return None


def truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    head = text[: limit - 400]
    tail = text[-300:]
    return f"{head}\n... [{len(text) - limit + 100} characters omitted] ...\n{tail}"

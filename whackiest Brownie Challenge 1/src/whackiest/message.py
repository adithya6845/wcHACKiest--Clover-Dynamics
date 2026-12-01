"""Commit-message parsing, formatting and validation."""

from __future__ import annotations

import re

from .categories import PREFIXES
from .gitutils import FileChange
from .heuristics import Analysis

PREFIX_RE = re.compile(
    r"^(" + "|".join(PREFIXES) + r"):\s*(\S.*)$",
    re.IGNORECASE,
)

VERBS = {
    "A": "Add",
    "M": "Update",
    "D": "Remove",
    "R": "Rename",
    "C": "Copy",
    "T": "Change",
}


def _first_meaningful_line(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            return stripped
    return ""


def parse_message(text: str) -> tuple[str, str] | None:
    """Return ``(prefix, description)`` for a valid wHACKiest subject line."""
    match = PREFIX_RE.match(_first_meaningful_line(text))
    if not match:
        return None
    return match.group(1).lower(), match.group(2).strip()


def has_prefix(text: str) -> bool:
    return parse_message(text) is not None


def subject(text: str) -> str:
    return _first_meaningful_line(text)


def format_message(
    prefix: str,
    description: str,
    body: str | None = None,
    footer: str | None = None,
) -> str:
    parts = [f"{prefix}: {description.strip()}", ""]
    if body and body.strip():
        parts.append(body.strip())
        parts.append("")
    if footer and footer.strip():
        parts.append(footer.strip())
        parts.append("")
    return "\n".join(parts).rstrip() + "\n"


def build_body(
    changes: list[FileChange],
    analysis: Analysis | None = None,
    max_files: int = 8,
) -> str:
    """Bullet list describing what changed, one line per staged file."""
    meaningful = [c for c in changes if not c.is_noise]
    bullets: list[str] = []
    for change in meaningful[:max_files]:
        if change.status == "R" and change.old_path:
            bullets.append(f"- Rename {change.old_path} to {change.path}")
        elif change.status == "D":
            bullets.append(f"- Remove {change.path}")
        else:
            verb = VERBS.get(change.status, "Update")
            bullets.append(f"- {verb} {change.path}")
    remaining = len(meaningful) - max_files
    if remaining > 0:
        bullets.append(f"- ...and {remaining} more files")
    if analysis is not None and analysis.ambiguous:
        others = ", ".join(c.label for c in analysis.candidates[1:3])
        if others:
            bullets.append(f"- Also touches: {others}")
    return "\n".join(bullets)


def ensure_prefix(text: str, prefix: str) -> str:
    """Guarantee that ``text`` starts with a valid wHACKiest subject."""
    stripped = text.strip()
    if has_prefix(stripped):
        return stripped if stripped.endswith("\n") else stripped + "\n"
    first = _first_meaningful_line(stripped) or "update project files"
    rest = "\n".join(
        line for line in stripped.splitlines() if line.strip() != first.strip()
    ).strip()
    message = f"{prefix}: {first}"
    if rest:
        message += f"\n\n{rest}"
    return message.rstrip() + "\n"

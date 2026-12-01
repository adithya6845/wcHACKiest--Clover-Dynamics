"""High-level commit suggestion: heuristics first, LLM when available."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import llm, prompts
from .categories import BY_PREFIX, label
from .config import Config, load_config
from .gitutils import (
    FileChange,
    collect_diff,
    current_branch,
    has_staged_changes,
    staged_changes,
    truncate,
)
from .heuristics import Analysis, Candidate, analyze, sanitize_description
from .message import build_body, format_message


class NoStagedChanges(RuntimeError):
    pass


@dataclass
class Suggestion:
    prefix: str
    description: str
    body: str
    confidence: float
    source: str
    analysis: Analysis
    alternatives: list[Candidate] = field(default_factory=list)

    @property
    def message(self) -> str:
        return f"{self.prefix}: {self.description}"

    @property
    def full_message(self) -> str:
        return format_message(self.prefix, self.description, self.body)

    @property
    def label(self) -> str:
        return label(self.prefix)


def _debug(message: str) -> None:
    if os.environ.get("WHACKIEST_DEBUG"):
        print(f"whackiest[debug]: {message}", file=sys.stderr)


def _valid_description(text: str, fallback: str, limit: int) -> str:
    cleaned = sanitize_description(text or "", limit)
    return cleaned or fallback


def _llm_candidates(payload: dict, analysis: Analysis, limit: int) -> list[Candidate]:
    found: list[Candidate] = []
    for item in payload.get("alternatives") or []:
        if not isinstance(item, dict):
            continue
        prefix = str(item.get("prefix", "")).lower()
        if prefix not in BY_PREFIX:
            continue
        description = sanitize_description(str(item.get("description", "")), limit)
        if not description:
            continue
        found.append(
            Candidate(
                prefix=prefix,
                score=analysis.scores.get(prefix, 0.0),
                description=description,
                reasons=["suggested by model"],
            )
        )
    return found


def suggest(
    root: Path | str | None = None,
    cfg: Config | None = None,
    hint: str | None = None,
    use_llm: bool | None = None,
) -> Suggestion:
    """Classify the staged changes and build an editable commit message."""
    root_path = Path(root) if root else None
    cfg = cfg or load_config(root_path)

    if not has_staged_changes(root_path):
        raise NoStagedChanges("nothing staged — stage your changes with `git add` first")

    changes: list[FileChange] = staged_changes(root_path)
    diff = collect_diff(root_path)
    branch = current_branch(root_path)
    analysis = analyze(changes, diff.text, branch=branch, hint=hint)

    primary_candidate = analysis.candidates[0]
    body = build_body(changes, analysis) if cfg.commit.include_body else ""
    suggestion = Suggestion(
        prefix=primary_candidate.prefix,
        description=primary_candidate.description,
        body=body,
        confidence=analysis.confidence,
        source="heuristic",
        analysis=analysis,
        alternatives=[c for c in analysis.candidates[1:]],
    )

    llm_allowed = cfg.llm_enabled("commit") if use_llm is None else use_llm
    if not llm_allowed or not diff.text.strip():
        return suggestion

    model = cfg.model_for("commit")
    try:
        payload = llm.chat_json(
            prompts.COMMIT_SYSTEM,
            prompts.commit_user(
                files=[c.path for c in changes if not c.is_noise][:40],
                diff=truncate(diff.text, cfg.commit.max_diff_chars),
                candidates=[c.prefix for c in analysis.candidates],
                branch=branch,
                hint=hint or "",
            ),
            model=model,
            timeout=60.0,
            max_tokens=2000,
        )
        prefix = str(payload.get("prefix", "")).strip().lower()
        if prefix not in BY_PREFIX:
            raise llm.LLMError(f"model returned unknown prefix {prefix!r}")
        description = _valid_description(
            str(payload.get("description", "")),
            primary_candidate.description,
            cfg.commit.max_description,
        )
        llm_body = str(payload.get("body") or "").strip()
        if llm_body and not llm_body.startswith(("-", "*")):
            llm_body = "- " + llm_body.replace("\n", "\n- ")
        confidence = payload.get("confidence")
        try:
            confidence_value = max(0.05, min(0.97, float(confidence)))
        except (TypeError, ValueError):
            confidence_value = max(analysis.confidence, 0.6)

        alternatives = _llm_candidates(payload, analysis, cfg.commit.max_description)
        seen = {prefix}
        for candidate in analysis.candidates[1:]:
            if candidate.prefix not in seen:
                alternatives.append(candidate)
                seen.add(candidate.prefix)

        return Suggestion(
            prefix=prefix,
            description=description,
            body=llm_body or body,
            confidence=round(confidence_value, 2),
            source="llm",
            analysis=analysis,
            alternatives=alternatives[:3],
        )
    except llm.LLMError as exc:
        _debug(f"LLM classification failed, using heuristics: {exc}")
        return suggestion

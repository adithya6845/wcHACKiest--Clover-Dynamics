"""Git hook entry points.

Three hooks cooperate:

``pre-commit``
    Classifies the staged changes and (when a terminal is available) shows the
    interactive review where the developer accepts, edits, picks an alternative
    category or regenerates the message.  The approved message is stored for
    the next hook.

``prepare-commit-msg``
    Fills the commit message file with the approved suggestion (or a fresh
    classification when the pre-commit hook was skipped).  Because git opens the
    editor after this hook, the developer still sees the message and can edit
    or approve it.  When a message was supplied with ``-m``, a missing prefix is
    added (or the commit is rejected in strict mode).

``commit-msg``
    Final guard: guarantees the commit subject follows ``<prefix>: <text>``.

All hooks fail open: an unexpected error prints a warning and lets the commit
proceed, because a broken classifier must never block work.
"""

from __future__ import annotations

import sys
from pathlib import Path

from .categories import PREFIXES
from .classifier import NoStagedChanges, Suggestion, suggest
from .config import Config, load_config, skip_requested
from .gitutils import has_staged_changes, in_progress_operation, index_fingerprint, repo_root
from .message import ensure_prefix, has_prefix, subject
from .review import Terminal, review
from .state import clear_pending, load_pending, save_pending

HOOKS = ("pre-commit", "prepare-commit-msg", "commit-msg")


def _warn(message: str) -> None:
    print(f"whackiest: {message}", file=sys.stderr)


def _info(message: str) -> None:
    print(f"whackiest: {message}", file=sys.stderr)


def _interactive(cfg: Config) -> bool:
    if not cfg.commit.interactive:
        return False
    terminal = Terminal()
    available = terminal.available
    terminal.close()
    return available


def _read_message_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _write_message_file(path: Path, message: str) -> None:
    path.write_text(message if message.endswith("\n") else message + "\n", encoding="utf-8")


def _meaningful_lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.strip() and not line.strip().startswith("#")]


def _suggestion_with_message(suggestion: Suggestion, text: str) -> Suggestion:
    """Keep the developer's own words, but propose the classified prefix."""
    lines = _meaningful_lines(text)
    if not lines:
        return suggestion
    first = lines[0].strip()
    rest = "\n".join(lines[1:]).strip()
    return Suggestion(
        prefix=suggestion.prefix,
        description=first[:72],
        body=rest or suggestion.body,
        confidence=suggestion.confidence,
        source=suggestion.source,
        analysis=suggestion.analysis,
        alternatives=suggestion.alternatives,
    )


def _preview(suggestion: Suggestion) -> None:
    _info(f"suggested commit message: {suggestion.message}")
    if suggestion.body:
        for line in suggestion.body.splitlines()[:5]:
            print(f"           {line}", file=sys.stderr)


# --------------------------------------------------------------------------- #
# pre-commit
# --------------------------------------------------------------------------- #


def run_pre_commit(argv: list[str] | None = None) -> int:
    if skip_requested():
        return 0
    root = repo_root()
    cfg = load_config(root)
    if not cfg.commit.enabled:
        return 0
    if in_progress_operation(root) and not cfg.commit.handle_merges:
        return 0
    if not has_staged_changes(root):
        return 0

    suggestion = suggest(root, cfg)
    if _interactive(cfg):
        final = review(
            suggestion,
            regenerate=lambda hint: suggest(root, cfg, hint=hint or None),
        )
        if final is None:
            _warn("commit cancelled — no message approved")
            return 1
    else:
        final = suggestion.full_message
        _preview(suggestion)

    save_pending(root, final, index_fingerprint(root))
    return 0


# --------------------------------------------------------------------------- #
# prepare-commit-msg
# --------------------------------------------------------------------------- #


def run_prepare_commit_msg(argv: list[str]) -> int:
    if skip_requested() or not argv:
        return 0
    msg_file = Path(argv[0])
    source = argv[1] if len(argv) > 1 else ""
    root = repo_root()
    cfg = load_config(root)
    if not cfg.commit.enabled:
        return 0
    if source in ("merge", "squash") and not cfg.commit.handle_merges:
        return 0

    existing = _read_message_file(msg_file)
    if has_prefix(existing):
        clear_pending(root)
        return 0
    if not has_staged_changes(root):
        return 0

    fingerprint = index_fingerprint(root)
    pending = load_pending(root, fingerprint)

    # The message approved in the pre-commit hook wins when nothing was typed.
    if pending and not _meaningful_lines(existing):
        _write_message_file(msg_file, pending)
        clear_pending(root)
        return 0
    # pre-commit already showed the review menu for this diff: do not prompt
    # twice when a message was supplied with -m.
    if pending:
        prefix = pending.split(":", 1)[0].strip().lower()
        if prefix in PREFIXES:
            if cfg.commit.strict:
                _warn(
                    f"message must start with one of: {', '.join(PREFIXES)}. "
                    f"Suggested: `{prefix}: {_meaningful_lines(existing)[0][:72]}`"
                )
                return 1
            _write_message_file(msg_file, ensure_prefix(existing, prefix))
            _info(f"added prefix -> {subject(_read_message_file(msg_file))}")
            clear_pending(root)
            return 0

    suggestion = suggest(root, cfg)

    if _meaningful_lines(existing):
        # A message was supplied (usually `git commit -m`): add the prefix while
        # keeping the developer's wording.
        suggestion = _suggestion_with_message(suggestion, existing)
        if _interactive(cfg):
            final = review(
                suggestion,
                regenerate=lambda hint: suggest(root, cfg, hint=hint or None),
            )
            if final is None:
                _warn("commit cancelled — message needs a wHACKiest prefix")
                return 1
            _write_message_file(msg_file, final)
            clear_pending(root)
            return 0
        if cfg.commit.strict:
            _warn(
                f"message must start with one of: {', '.join(PREFIXES)}. "
                f"Suggested: `{suggestion.message}`"
            )
            return 1
        _write_message_file(msg_file, ensure_prefix(existing, suggestion.prefix))
        _info(f"added prefix -> {subject(_read_message_file(msg_file))}")
        clear_pending(root)
        return 0

    # No message yet: fill the suggestion so the editor opens with it.
    if _interactive(cfg):
        final = review(
            suggestion,
            regenerate=lambda hint: suggest(root, cfg, hint=hint or None),
        )
        if final is None:
            _warn("commit cancelled — no message approved")
            return 1
    else:
        final = pending or suggestion.full_message
        _preview(suggestion)

    _write_message_file(msg_file, final)
    clear_pending(root)
    return 0


# --------------------------------------------------------------------------- #
# commit-msg
# --------------------------------------------------------------------------- #


def run_commit_msg(argv: list[str]) -> int:
    if skip_requested() or not argv:
        return 0
    msg_file = Path(argv[0])
    root = repo_root()
    cfg = load_config(root)
    if not cfg.commit.enabled:
        return 0

    text = _read_message_file(msg_file)
    if has_prefix(text):
        return 0

    prefix = "whack"
    try:
        fingerprint = index_fingerprint(root)
        pending = load_pending(root, fingerprint)
        if pending and has_prefix(pending):
            prefix = pending.split(":", 1)[0].strip().lower()
        elif has_staged_changes(root):
            prefix = suggest(root, cfg).prefix
    except Exception:  # noqa: BLE001 - fall back to the safe default
        pass

    if cfg.commit.strict:
        _warn(
            f"invalid commit message: {subject(text)!r}. "
            f"Expected `<prefix>: <description>` with prefix in {', '.join(PREFIXES)}"
        )
        return 1

    fixed = ensure_prefix(text, prefix)
    _write_message_file(msg_file, fixed)
    _info(f"message fixed -> {subject(fixed)}")
    return 0


# --------------------------------------------------------------------------- #
# dispatcher
# --------------------------------------------------------------------------- #


def run_hook(name: str, argv: list[str]) -> int:
    handlers = {
        "pre-commit": lambda: run_pre_commit(argv),
        "prepare-commit-msg": lambda: run_prepare_commit_msg(argv),
        "commit-msg": lambda: run_commit_msg(argv),
    }
    handler = handlers.get(name)
    if handler is None:
        _warn(f"unknown hook {name!r} (expected one of {', '.join(HOOKS)})")
        return 0
    try:
        return handler()
    except NoStagedChanges:
        return 0
    except Exception as exc:  # noqa: BLE001 - hooks must fail open
        _warn(f"internal error in {name} hook ({exc}); allowing commit")
        return 0


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):  # pragma: no cover - exotic streams
            pass
    if len(sys.argv) < 2:
        _warn(f"usage: python -m whackiest.hooks <{'|'.join(HOOKS)}> [args...]")
        return 0
    return run_hook(sys.argv[1], sys.argv[2:])


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

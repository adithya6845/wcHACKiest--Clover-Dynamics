"""Persist the message approved in the pre-commit hook.

``pre-commit`` runs before ``prepare-commit-msg``, so the approved message is
written to ``.git/whackiest/pending.json`` together with a fingerprint of the
staged index.  ``prepare-commit-msg`` only reuses it when the fingerprint still
matches, which prevents a stale message from being applied to a different set
of changes.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from .gitutils import git_dir

MAX_AGE_SECONDS = 15 * 60


def _state_file(root: Path) -> Path:
    return git_dir(root) / "whackiest" / "pending.json"


def save_pending(root: Path, message: str, fingerprint: str) -> None:
    path = _state_file(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"message": message, "fingerprint": fingerprint, "created": time.time()}
    path.write_text(json.dumps(payload), encoding="utf-8")


def load_pending(root: Path, fingerprint: str) -> str | None:
    path = _state_file(root)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if payload.get("fingerprint") != fingerprint:
        return None
    if time.time() - float(payload.get("created", 0)) > MAX_AGE_SECONDS:
        return None
    message = payload.get("message")
    return message if isinstance(message, str) and message.strip() else None


def clear_pending(root: Path) -> None:
    _state_file(root).unlink(missing_ok=True)

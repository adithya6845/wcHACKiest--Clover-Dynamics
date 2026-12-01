"""Install and remove the whackiest git hooks.

No external tooling (pre-commit, husky, ...) is required: small POSIX shims are
written to ``.git/hooks`` that call this package with the interpreter that is
running right now, so hooks keep working even when the virtualenv is inactive.
Existing hooks are preserved and chained.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

from .gitutils import git_dir, repo_root

HOOK_NAMES = ("pre-commit", "prepare-commit-msg", "commit-msg")

_MARKER = "# whackiest-hook"


def _shim(name: str) -> str:
    python = Path(sys.executable).as_posix()
    package_parent = Path(__file__).resolve().parent.parent.as_posix()
    return f"""#!/bin/sh
{_MARKER}: {name} (installed by `whackiest install`)
# Remove with `whackiest uninstall`.
# Bypass once with WHACKIEST_SKIP=1 git commit ...
hook_dir=$(dirname "$0")
if [ -x "$hook_dir/{name}.whackiest-prev" ]; then
  "$hook_dir/{name}.whackiest-prev" "$@" || exit $?
fi
PYTHONPATH="{package_parent}${{PYTHONPATH:+:$PYTHONPATH}}"
export PYTHONPATH
PYTHONIOENCODING=utf-8
export PYTHONIOENCODING
exec "{python}" -m whackiest.hooks {name} "$@"
"""


def _is_ours(path: Path) -> bool:
    try:
        return _MARKER in path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def hooks_dir(root: Path | None = None) -> Path:
    return git_dir(root or repo_root()) / "hooks"


def install(
    root: Path | None = None,
    names: tuple[str, ...] = HOOK_NAMES,
    force: bool = False,
) -> list[str]:
    directory = hooks_dir(root)
    directory.mkdir(parents=True, exist_ok=True)
    installed: list[str] = []
    for name in names:
        target = directory / name
        backup = directory / f"{name}.whackiest-prev"
        if target.exists() and not _is_ours(target):
            if backup.exists() and not force:
                raise RuntimeError(
                    f"{backup} already exists; rerun with --force to replace it"
                )
            if not backup.exists():
                shutil.move(str(target), str(backup))
        target.write_text(_shim(name), encoding="utf-8")
        target.chmod(0o755)
        installed.append(str(target))
    return installed


def uninstall(root: Path | None = None, names: tuple[str, ...] = HOOK_NAMES) -> list[str]:
    directory = hooks_dir(root)
    removed: list[str] = []
    for name in names:
        target = directory / name
        backup = directory / f"{name}.whackiest-prev"
        if target.exists() and _is_ours(target):
            target.unlink()
            removed.append(str(target))
            if backup.exists():
                shutil.move(str(backup), str(target))
    return removed


def status(root: Path | None = None) -> dict[str, bool]:
    directory = hooks_dir(root)
    return {name: (directory / name).is_file() and _is_ours(directory / name) for name in HOOK_NAMES}

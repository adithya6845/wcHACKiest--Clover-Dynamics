"""Interactive review of a suggested commit message.

The developer always stays in control: they can accept, edit in their own
editor, pick an alternative category (useful for ambiguous changes), ask the
model to try again with a hint, or abort the commit.
"""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable

from .categories import BY_PREFIX, label
from .classifier import Suggestion
from .heuristics import Candidate, sanitize_description
from .message import ensure_prefix, has_prefix

WIDTH = 74


class Terminal:
    """Reads from the controlling terminal.

    Git redirects a hook's stdin, so ``sys.stdin.isatty()`` is False even in a
    real terminal.  ``/dev/tty`` (or ``CON`` on Windows) still points at the
    developer's terminal, which lets the review menu work from inside
    pre-commit.  When no terminal is available (CI, piped input) the terminal
    reports itself unavailable and hooks fall back to automatic suggestions.
    """

    def __init__(self) -> None:
        self._in = None
        self._out = None
        self._owned: list = []
        if sys.stdin.isatty() and sys.stdout.isatty():
            self._in, self._out = sys.stdin, sys.stdout
        else:
            candidates = ("CONIN$", "CON") if os.name == "nt" else ("/dev/tty",)
            for name in candidates:
                try:
                    in_stream = open(name, "r", encoding="utf-8", errors="replace")
                    if not in_stream.isatty():
                        in_stream.close()
                        continue
                    out_stream = open("CONOUT$" if os.name == "nt" else name, "w", encoding="utf-8")
                    self._in = in_stream
                    self._out = out_stream
                    self._owned = [self._in, self._out]
                    break
                except OSError:
                    self._in = self._out = None
        self.available = self._in is not None and self._out is not None

    def write(self, text: str) -> None:
        stream = self._out or sys.stdout
        stream.write(text)
        stream.flush()

    def ask(self, prompt: str) -> str:
        if not self.available:
            raise EOFError("no terminal")
        self.write(prompt)
        if os.name == "nt" and self._owned:
            try:
                import msvcrt

                chars: list[str] = []
                while True:
                    ch = msvcrt.getwch()
                    if ch in ("\r", "\n"):
                        self.write("\n")
                        return "".join(chars).strip()
                    if ch == "\x03":
                        raise KeyboardInterrupt
                    if ch in ("", "\x04", "\x1a", "\xff"):
                        raise EOFError("end of input")
                    if ch in ("\x08", "\x7f"):
                        if chars:
                            chars.pop()
                            self.write("\b \b")
                        continue
                    if ch in ("\x00", "\xe0"):
                        msvcrt.getwch()
                        continue
                    chars.append(ch)
                    self.write(ch)
            except (ImportError, OSError):
                pass
        line = self._in.readline()
        if not line:
            raise EOFError("end of input")
        return line.strip()

    def close(self) -> None:
        for stream in self._owned:
            try:
                stream.close()
            except OSError:  # pragma: no cover
                pass
        self._owned = []


def _color_enabled() -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    return sys.stdout.isatty()


class _Paint:
    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def __call__(self, text: str, code: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.enabled else text


paint = _Paint(_color_enabled())


def _bold(text: str) -> str:
    return paint(text, "1")


def _dim(text: str) -> str:
    return paint(text, "2")


def _green(text: str) -> str:
    return paint(text, "32")


def _yellow(text: str) -> str:
    return paint(text, "33")


def _cyan(text: str) -> str:
    return paint(text, "36")


def _wrap(text: str, width: int) -> list[str]:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        if current and len(current) + len(word) + 1 > width:
            lines.append(current)
            current = word
        else:
            current = f"{current} {word}".strip()
    if current:
        lines.append(current)
    return lines or [""]


def render_review(suggestion: Suggestion) -> str:
    analysis = suggestion.analysis
    files = [c for c in analysis.changes if not c.is_noise]
    out: list[str] = []
    out.append("")
    out.append("┌" + "─" * WIDTH + "┐")
    title = f" whackiest · {len(files)} staged file(s) · {suggestion.source} · confidence {suggestion.confidence:.0%} "
    out.append("│" + _bold(title).ljust(WIDTH + (len(_bold(title)) - len(title))) + "│")
    out.append("├" + "─" * WIDTH + "┤")

    category = BY_PREFIX.get(suggestion.prefix)
    purpose = category.purpose if category else ""
    out.append(f"│ {_green('Primary')}  {suggestion.prefix:<11} {purpose}")
    if suggestion.alternatives:
        others = ", ".join(f"{c.prefix} ({c.score:g})" for c in suggestion.alternatives[:3] if c.score > 0)
        if others:
            out.append(f"│ {_dim('Also')}     {others}")
    out.append("├" + "─" * WIDTH + "┤")
    out.append(f"│ {_bold('Suggested message')}")
    out.append("│")
    for line in suggestion.message.splitlines():
        out.append(f"│   {_cyan(line)}")
    if suggestion.body:
        out.append("│")
        for line in suggestion.body.splitlines()[:9]:
            out.append(f"│   {_dim(line)}")
    out.append("└" + "─" * WIDTH + "┘")
    return "\n".join(out)


def render_details(suggestion: Suggestion) -> str:
    analysis = suggestion.analysis
    out = ["", _bold("  Evidence by category")]
    ranked = sorted(analysis.scores.items(), key=lambda kv: -kv[1])
    for prefix, score in ranked:
        if score <= 0:
            continue
        reasons = ", ".join(analysis.reasons[prefix][:3])
        marker = "*" if prefix == suggestion.prefix else " "
        out.append(f"   {marker} {prefix:<11} {score:5.1f}  {_dim(reasons)}")
    if analysis.ambiguous:
        out.append(_yellow("   ! ambiguous: several categories are plausible — try [s]uggestions"))
    return "\n".join(out)


def _editor_command() -> list[str]:
    for var in ("GIT_EDITOR", "VISUAL", "EDITOR"):
        value = os.environ.get(var)
        if value:
            return shlex.split(value)
    return ["vi"]


def _edit(message: str) -> str | None:
    with tempfile.NamedTemporaryFile(
        "w+", suffix=".txt", prefix="whackiest-commit-", delete=False, encoding="utf-8"
    ) as handle:
        handle.write(message)
        path = Path(handle.name)
    command = _editor_command() + [str(path)]
    try:
        subprocess.call(command)
        edited = path.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"  could not open editor {command[0]!r}: {exc}")
        return None
    finally:
        path.unlink(missing_ok=True)
    if not edited.strip():
        return None
    return edited


def _with_candidate(suggestion: Suggestion, candidate: Candidate) -> Suggestion:
    body_lines = [
        line for line in suggestion.body.splitlines()
        if not line.strip().lower().startswith("- also touches:")
    ]
    others = [
        c.label for c in suggestion.analysis.candidates if c.prefix != candidate.prefix
    ][:2]
    if suggestion.analysis.ambiguous and others:
        body_lines.append("- Also touches: " + ", ".join(others))
    return Suggestion(
        prefix=candidate.prefix,
        description=sanitize_description(candidate.description),
        body="\n".join(body_lines),
        confidence=max(suggestion.confidence, 0.5),
        source=suggestion.source,
        analysis=suggestion.analysis,
        alternatives=[c for c in suggestion.analysis.candidates if c.prefix != candidate.prefix][:3],
    )


def _choose_alternative(suggestion: Suggestion, terminal: Terminal) -> Suggestion:
    options: list[Candidate] = [
        Candidate(
            prefix=suggestion.prefix,
            score=suggestion.analysis.scores.get(suggestion.prefix, 0.0),
            description=suggestion.description,
            reasons=[],
        )
    ] + [c for c in suggestion.alternatives if c.prefix != suggestion.prefix]

    print()
    for index, option in enumerate(options, start=1):
        marker = "*" if option.prefix == suggestion.prefix else " "
        print(f"  {marker} [{index}] {_cyan(option.prefix + ': ' + option.description)}")
    try:
        raw = terminal.ask("  choose a number (enter to keep current) > ")
    except EOFError:
        return suggestion
    if not raw:
        return suggestion
    try:
        chosen = options[int(raw) - 1]
    except (ValueError, IndexError):
        print("  invalid choice")
        return suggestion
    if chosen.prefix == suggestion.prefix and chosen.description == suggestion.description:
        return suggestion
    return _with_candidate(suggestion, chosen)


def review(
    suggestion: Suggestion,
    regenerate: Callable[[str], Suggestion] | None = None,
) -> str | None:
    """Run the review loop. Returns the approved message, or None to abort."""
    terminal = Terminal()
    if not terminal.available:
        return None
    current = suggestion
    try:
        while True:
            print(render_review(current))
            try:
                choice = terminal.ask(
                    f"  {_green('[a]')}ccept  {_green('[e]')}dit  {_green('[s]')}uggestions  "
                    f"{_green('[d]')}etails  {_green('[r]')}egenerate  {_green('[q]')}uit > "
                ).lower()
            except KeyboardInterrupt:
                print("\n  aborted")
                return None
            except EOFError:
                print("\n  (non-interactive console — auto-accepting suggestion)")
                return current.full_message

            if choice in ("", "a", "y", "yes", "accept"):
                return current.full_message

            if choice in ("q", "quit", "n", "no"):
                return None

            if choice in ("e", "edit"):
                edited = _edit(current.full_message)
                if edited is None:
                    continue
                if not has_prefix(edited):
                    print(_yellow("  the message must start with a wHACKiest prefix, e.g. `whack: add google login`"))
                    continue
                return ensure_prefix(edited, current.prefix)

            if choice in ("s", "suggest", "suggestions"):
                current = _choose_alternative(current, terminal)
                continue

            if choice in ("d", "details"):
                print(render_details(current))
                continue

            if choice in ("r", "regenerate"):
                if regenerate is None:
                    print("  regeneration is unavailable in this context")
                    continue
                try:
                    hint = terminal.ask("  describe the change in a few words (optional) > ")
                except EOFError:
                    continue
                try:
                    current = regenerate(hint)
                except Exception as exc:  # noqa: BLE001 - never break the hook
                    print(f"  could not regenerate: {exc}")
                continue

            print("  unknown choice — use a, e, s, d, r or q")
    finally:
        terminal.close()

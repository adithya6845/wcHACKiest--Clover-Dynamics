from __future__ import annotations

from whackiest.gitutils import FileChange
from whackiest.message import (
    build_body,
    ensure_prefix,
    format_message,
    has_prefix,
    parse_message,
)


def test_parse_valid_messages():
    assert parse_message("whack: add google login") == ("whack", "add google login")
    assert parse_message("\n\nscribble: update README\n") == ("scribble", "update README")
    assert parse_message("Unbreak: resolve timeout") == ("unbreak", "resolve timeout")


def test_parse_rejects_invalid_messages():
    assert parse_message("add google login") is None
    assert parse_message("feat: add google login") is None
    assert parse_message("whack:") is None
    assert parse_message("# comment only") is None


def test_has_prefix_ignores_comment_lines():
    text = "# Please enter the commit message\nwhack: add google login\n"
    assert has_prefix(text)


def test_format_message_includes_body():
    message = format_message("polish", "improve dashboard layout", "- Update src/App.tsx")
    assert message.startswith("polish: improve dashboard layout\n")
    assert "- Update src/App.tsx" in message
    assert message.endswith("\n")


def test_ensure_prefix_adds_missing_prefix_and_keeps_body():
    fixed = ensure_prefix("fix login crash\n\nMore detail here.", "unbreak")
    assert fixed.startswith("unbreak: fix login crash")
    assert "More detail here." in fixed


def test_ensure_prefix_leaves_valid_message_alone():
    assert ensure_prefix("tune: optimize search", "whack").startswith("tune: optimize search")


def test_build_body_lists_files_and_renames():
    changes = [
        FileChange("src/a.py", "A"),
        FileChange("src/b.py", "M"),
        FileChange("src/c.py", "D"),
        FileChange("src/new.py", "R", old_path="src/old.py"),
    ]
    body = build_body(changes)
    assert "- Add src/a.py" in body
    assert "- Update src/b.py" in body
    assert "- Remove src/c.py" in body
    assert "- Rename src/old.py to src/new.py" in body


def test_build_body_truncates_long_file_lists():
    changes = [FileChange(f"src/file_{i}.py", "M") for i in range(12)]
    body = build_body(changes, max_files=8)
    assert "...and 4 more files" in body

from __future__ import annotations

from whackiest.gitutils import FileChange
from whackiest.heuristics import analyze, sanitize_description


def diff(*added: str, removed: tuple[str, ...] = ()) -> str:
    lines = ["diff --git a/file b/file", "--- a/file", "+++ b/file", "@@ -1,1 +1,5 @@"]
    lines += [f"-{line}" for line in removed]
    lines += [f"+{line}" for line in added]
    return "\n".join(lines) + "\n"


def classify(
    changes: list[FileChange],
    text: str,
    branch: str = "main",
    hint: str | None = None,
    removed: tuple[str, ...] = (),
):
    if removed:
        text = text.rstrip("\n") + "\n" + "\n".join(f"-{line}" for line in removed) + "\n"
    return analyze(changes, text, branch=branch, hint=hint)


def test_new_feature_route_is_whack():
    analysis = classify(
        [FileChange("src/auth/google.py", "A")],
        diff(
            "@auth.post('/auth/google/callback')",
            "def google_callback():",
            "    return {'ok': True}",
        ),
    )
    assert analysis.primary == "whack"
    assert analysis.candidates[0].message.startswith("whack: add ")


def test_documentation_is_scribble():
    analysis = classify(
        [FileChange("README.md", "M")],
        diff("## Installation", "Run `pip install demo`."),
    )
    assert analysis.primary == "scribble"
    assert analysis.candidates[0].description == "update README"


def test_tests_are_checkpoint():
    analysis = classify(
        [FileChange("tests/test_billing.py", "A")],
        diff("def test_total():", "    assert total([1, 2]) == 3"),
    )
    assert analysis.primary == "checkpoint"
    assert "billing" in analysis.candidates[0].description


def test_ui_changes_are_polish():
    analysis = classify(
        [FileChange("src/components/DashboardCard.tsx", "A")],
        diff(
            "export const DashboardCard = () => (",
            "  <div className=\"dashboard-card\" style={{ padding: 16 }}>",
            "    <span>Title</span>",
            "  </div>",
            ");",
        ),
    )
    assert analysis.primary == "polish"
    assert "dashboard" in analysis.candidates[0].description


def test_ml_code_is_brainwave():
    analysis = classify(
        [FileChange("ml/train.py", "A")],
        diff(
            "import torch",
            "def train_model(dataset):",
            "    model = torch.nn.Linear(10, 1)",
            "    loss = model(dataset).sum()",
            "    loss.backward()",
        ),
    )
    assert analysis.primary == "brainwave"
    assert analysis.candidates[0].description == "implement training pipeline"


def test_caching_is_tune():
    analysis = classify(
        [FileChange("src/search.py", "M")],
        diff(
            "from functools import lru_cache",
            "@lru_cache(maxsize=1024)",
            "def search(query):",
            "    return [row for row in rows() if query in row]",
        ),
        removed=("def search(query):",),
    )
    assert analysis.primary == "tune"


def test_bug_fix_is_unbreak_and_names_the_bug():
    analysis = classify(
        [FileChange("src/api_client.py", "M")],
        diff(
            "    try:",
            "        return requests.get(url, timeout=5)",
            "    except requests.Timeout:",
            "        return None",
        ),
        removed=("    return requests.get(url)",),
    )
    assert analysis.primary == "unbreak"
    assert "timeout" in analysis.candidates[0].description


def test_renames_are_blueprint():
    changes = [
        FileChange("src/core/app.py", "R", old_path="src/app.py"),
        FileChange("src/core/config.py", "R", old_path="src/config.py"),
    ]
    analysis = classify(changes, diff())
    assert analysis.primary == "blueprint"


def test_feature_with_tests_stays_whack_and_flags_ambiguity():
    analysis = classify(
        [
            FileChange("src/payments.py", "A"),
            FileChange("tests/test_payments.py", "A"),
        ],
        diff(
            "def create_invoice(customer):",
            "    return {'customer': customer}",
            "def test_create_invoice():",
            "    assert create_invoice('a')",
        ),
    )
    assert analysis.primary == "whack"
    assert analysis.ambiguous
    assert "checkpoint" in [c.prefix for c in analysis.candidates]


def test_branch_name_influences_classification():
    analysis = classify(
        [FileChange("src/util.py", "M")],
        diff("def helper():", "    return 2"),
        branch="fix/login-timeout",
    )
    assert analysis.scores["unbreak"] >= 2.5


def test_hint_influences_classification():
    analysis = classify(
        [FileChange("src/util.py", "M")],
        diff("value = 2"),
        hint="improve performance of the dashboard",
    )
    assert analysis.scores["tune"] > 0


def test_empty_diff_falls_back_gracefully():
    analysis = classify([FileChange("data.json", "M")], "")
    assert analysis.primary in {"whack", "blueprint"}
    assert analysis.candidates[0].description


def test_sanitize_description_limits_length_and_periods():
    text = sanitize_description("Add a very long description " * 10, limit=40)
    assert len(text) <= 40
    assert not text.endswith(".")

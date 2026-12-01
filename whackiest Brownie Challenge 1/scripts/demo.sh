#!/usr/bin/env bash
# whackiest demo — creates a throwaway repository, installs the hooks and walks
# through the main classification scenarios. Nothing outside the temp directory
# is touched.
#
# Usage:
#   ./scripts/demo.sh            # non-interactive preview of suggestions
#   ./scripts/demo.sh commit     # end with a real commit (review menu if TTY)
set -euo pipefail

DEMO_DIR="${TMPDIR:-/tmp}/whackiest-demo"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

if ! command -v whackiest >/dev/null 2>&1; then
  echo "whackiest is not on PATH. Install it first:" >&2
  echo "  python -m venv .venv && . .venv/bin/activate && pip install -e \"$ROOT\"" >&2
  exit 1
fi

rm -rf "$DEMO_DIR"
mkdir -p "$DEMO_DIR"
cd "$DEMO_DIR"

git init -q -b main
git config user.email "demo@example.com"
git config user.name "whackiest demo"
git config commit.gpgsign false

echo "== repository: $DEMO_DIR"
whackiest install

stage () { git add -A >/dev/null; }
reset_scene () { git reset -q; git clean -fdq; mkdir -p src; }
suggest () {
  echo
  echo "-- $1"
  whackiest suggest --no-llm | head -1
}

# 1. New feature -------------------------------------------------------------
mkdir -p src/auth
cat > src/auth/google.py <<'PY'
from flask import Blueprint

auth = Blueprint("auth", __name__)


@auth.post("/auth/google/callback")
def google_callback():
    """Exchange the OAuth code for a session."""
    return {"ok": True}
PY
stage
suggest "new OAuth route (expected: whack)"

# 2. Bug fix -----------------------------------------------------------------
reset_scene
cat > src/api_client.py <<'PY'
import requests


def fetch_user(user_id):
    try:
        return requests.get(f"/users/{user_id}", timeout=5).json()
    except requests.Timeout:
        return None
PY
stage
suggest "timeout handling (expected: unbreak)"

# 3. UI polish ---------------------------------------------------------------
reset_scene
mkdir -p src/components
cat > src/components/DashboardCard.tsx <<'TSX'
export const DashboardCard = ({ title }) => (
  <div className="dashboard-card" style={{ padding: 16 }}>
    {title}
  </div>
);
TSX
cat > src/components/dashboard.css <<'CSS'
.dashboard-card { border-radius: 12px; box-shadow: 0 2px 8px #0002; }
CSS
stage
suggest "dashboard styling (expected: polish)"

# 4. ML pipeline -------------------------------------------------------------
reset_scene
mkdir -p ml
cat > ml/train.py <<'PY'
import torch


def train_model(dataset):
    model = torch.nn.Linear(10, 1)
    loss = model(dataset).sum()
    loss.backward()
    return model
PY
stage
suggest "training code (expected: brainwave)"

# 5. Tests -------------------------------------------------------------------
reset_scene
mkdir -p tests
cat > tests/test_billing.py <<'PY'
from billing import invoice_total


def test_invoice_total_sums_lines():
    assert invoice_total([1, 2]) == 3
PY
stage
suggest "tests (expected: checkpoint)"

# 6. Performance -------------------------------------------------------------
reset_scene
cat > src/search.py <<'PY'
from functools import lru_cache


@lru_cache(maxsize=1024)
def search_index(query):
    return [row for row in load_rows() if query in row]
PY
stage
suggest "caching (expected: tune)"

# 7. Documentation -----------------------------------------------------------
reset_scene
printf '# Demo project\n\n## Installation\n\nRun pip install demo.\n' > README.md
stage
suggest "documentation (expected: scribble)"

if [[ "${1:-}" == "commit" ]]; then
  echo
  echo "-- git commit (review menu when a terminal is attached)"
  git add -A
  git commit || true
  echo
  git log --oneline -1
else
  echo
  echo "Tip: run './scripts/demo.sh commit' to try the interactive review and real commit."
fi

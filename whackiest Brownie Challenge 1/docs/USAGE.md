# Using whackiest

This guide covers day-to-day usage, configuration and troubleshooting. For the
project overview start with the [README](../README.md).

## 1. Commit classification

### Install the hooks

```bash
pip install -e .
cd path/to/your/repo
whackiest install
```

Three hooks are written to `.git/hooks`:

| Hook | Responsibility |
| --- | --- |
| `pre-commit` | Classifies the staged diff, shows the review menu, stores the approved message. |
| `prepare-commit-msg` | Fills the message file (or adds a missing prefix to `-m` messages). |
| `commit-msg` | Final validation of the `<prefix>: <description>` format. |

Existing hooks are moved to `<hook>.whackiest-prev` and executed before
whackiest, so linters keep working. `whackiest uninstall` removes the shims and
restores the originals. `whackiest status` shows what is installed.

### The review menu

When a terminal is attached, `git commit` shows:

```text
┌──────────────────────────────────────────────────────────────────────────┐
│ whackiest · 3 staged file(s) · llm · confidence 88%                      │
├──────────────────────────────────────────────────────────────────────────┤
│ Primary  whack       New features                                        │
│ Also     polish (3.2), checkpoint (2.8)                                  │
├──────────────────────────────────────────────────────────────────────────┤
│ Suggested message                                                        │
│                                                                          │
│   whack: add google login                                                │
│                                                                          │
│   - Add src/auth/google.py                                               │
│   - Update src/pages/Login.tsx                                           │
│   - Also touches: UI/UX polish, Testing                                  │
└──────────────────────────────────────────────────────────────────────────┘
  [a]ccept  [e]dit  [s]uggestions  [d]etails  [r]egenerate  [q]uit >
```

| Key | Action |
| --- | --- |
| `a` / Enter | Accept the message and continue the commit. |
| `e` | Open `$GIT_EDITOR` (falls back to `$EDITOR`, then `vi`). |
| `s` | Pick another category — this is how ambiguous changes are handled. |
| `d` | Show the evidence (scores and reasons per category). |
| `r` | Re-classify with an optional hint, e.g. “refactor only, no behaviour change”. |
| `q` | Abort the commit. |

Because git redirects hook stdin, the menu reads from the controlling terminal
(`/dev/tty`, `CON` on Windows). In CI, IDEs without a TTY, or piped input the
suggestion is applied automatically instead of prompting.

### Messages supplied with `-m`

* `git commit -m "add google login"` → the hook proposes
  `whack: add google login` and rewrites the message (default mode).
* With `strict = true` the commit is rejected and the suggested message is
  printed; the developer must use a prefix.
* A message that already starts with one of the nine prefixes is never touched.

`pre-commit` runs before git knows about `-m`, so the review menu still appears
for those commits. Press `a` (or set `interactive = false` /
`WHACKIEST_INTERACTIVE=0`) when you already know the message.

### Non-interactive and one-off usage

```bash
whackiest suggest                 # print the suggested message
whackiest suggest --json          # machine-readable output for scripts/IDEs
whackiest suggest --hint "refactor auth module" --no-llm
whackiest explain                 # full evidence table for the staged diff
whackiest categories              # the nine prefixes
```

Bypass for one commit:

```bash
WHACKIEST_SKIP=1 git commit -m "wip"
git commit --no-verify -m "wip"
```

Other environment switches: `WHACKIEST_NO_LLM=1`, `WHACKIEST_INTERACTIVE=0`,
`WHACKIEST_STRICT=1`, `WHACKIEST_MODEL`, `WHACKIEST_DEBUG=1`.

### How classification works

1. **Path evidence** — docs, tests, UI files, notebooks/models, configs,
   renames, deleted files.
2. **Content evidence** — ~40 weighted rules over the added/removed lines:
   routes, error handling, CSS properties, ML libraries, cache decorators,
   abstractions, test assertions, experimental markers ...
3. **Context evidence** — branch name (`fix/...`, `feat/...`, `docs/...`),
   whole-change shape (docs-only, tests-only, new-code-with-tests) and an
   optional hint.
4. **Optional LLM pass** — when `OPENAI_API_KEY` is set the diff, file list and
   heuristic candidates are sent to a chat model that returns JSON
   (`prefix`, `description`, `body`, `confidence`, `alternatives`). If the call
   fails the heuristics are used, so the hook always works offline.

Ambiguity is never hidden: every category keeps its score, the second-best
categories are offered as alternatives, and the body notes what else the commit
touches.

### Description generation

Descriptions are built from what actually changed — routes, components,
functions, file names and bug vocabulary:

| Change | Generated subject |
| --- | --- |
| `@auth.post("/auth/google/callback")` | `whack: add google callback` |
| `def fix_timeout()` + `except Timeout` | `unbreak: resolve timeout issue in api client` |
| `DashboardCard.tsx` + CSS | `polish: improve dashboard card layout` |
| `train.py` + `torch` | `brainwave: implement training pipeline` |
| `@lru_cache` | `tune: optimize search performance` |
| `tests/test_billing.py` | `checkpoint: add tests for billing` |
| README changes | `scribble: update README` |

## 2. README generation

### Locally

```bash
export OPENAI_API_KEY=sk-...
whackiest readme                            # preview on stdout
whackiest readme --apply                    # write README.md
whackiest readme --problem docs/problem.md --apply
whackiest readme --no-llm --apply           # deterministic fallback
```

The generator reads the file tree, manifests (`package.json`,
`pyproject.toml`, `requirements.txt`, `go.mod`, `Cargo.toml`), tests, workflows,
Dockerfiles, the existing README and an optional problem statement. It detects
the project category (AI/ML, fintech, web app, dev tool, mobile, game, library)
and asks the model for a project-specific section plan.

### What gets preserved

* Content outside `<!-- whackiest:auto:start -->` / `<!-- whackiest:auto:end -->`
  is never touched.
* On the first run, sections such as Contributing, License, Acknowledgements
  and project-specific custom sections are copied to the end of the new README.
* The previous README is backed up to `.whackiest/README.previous.md`.

### GitHub Actions

1. Add the secret `OPENAI_API_KEY` (Settings → Secrets and variables → Actions).
2. Copy `.github/workflows/readme.yml` into your repository, or call the action
   directly:

```yaml
name: README
on:
  push:
    branches: [main]
    paths-ignore: [README.md]
permissions:
  contents: write
jobs:
  readme:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: your-org/whackiest@main
        with:
          openai_api_key: ${{ secrets.OPENAI_API_KEY }}
          problem_statement: PROBLEM_STATEMENT.md
```

The bundled workflow:

* runs on pushes to `main`/`master` (except README-only changes) and manually
  via “Run workflow”;
* skips commits that contain `[skip-readme]`;
* commits as `github-actions[bot]` only when the README actually changed;
* prints a notice and does nothing when the secret is missing.

### Category-aware documentation

| Project type | Sections the generator is instructed to produce |
| --- | --- |
| AI/ML | problem framing, models, datasets, training pipeline, evaluation metrics, inference, limitations |
| Fintech | financial use case, transaction/payment workflow, data model, security and compliance, integrations |
| Web app | features, architecture, installation, configuration, usage, deployment |
| Dev tool | installation, quick start, commands/API, configuration, integrations, examples |
| Mobile | features, platforms, setup, permissions, build/release |
| Game | gameplay, controls, mechanics, assets, build |

## 3. Configuration

Copy `.whackiest.toml.example` to `.whackiest.toml`. Everything is optional.

```toml
[commit]
interactive = true
strict = false
use_llm = "auto"        # auto | always | never
model = "gpt-4o-mini"

[readme]
problem_statement = "PROBLEM_STATEMENT.md"
output = "README.md"
```

Environment variables always win over the file.

## 4. Troubleshooting

| Symptom | Fix |
| --- | --- |
| `whackiest: command not found` after install | Activate the virtualenv you installed into, or use `python -m whackiest`. |
| Hook does nothing | Check `whackiest status`; run `whackiest install` inside the repository. |
| Menu never appears | No controlling terminal (CI, some IDE integrations) — set the message automatically instead, or commit from a terminal. |
| Commit rejected with “must start with …” | `strict = true` is enabled; use one of the nine prefixes or `WHACKIEST_SKIP=1`. |
| Wrong category | Press `s` in the review menu, use `--hint`, or improve branch naming. |
| LLM errors | The hook falls back to heuristics; run with `WHACKIEST_DEBUG=1` to see why. |
| README replaced too aggressively | Set `backup = true` (default) and review `.whackiest/README.previous.md`; content outside the markers is preserved. |

## 5. Extending

* Add categories in `src/whackiest/categories.py` (prefix, label, purpose) and
  a description template in `describe()`.
* Add detection rules in `ADDED_RULES` / `REMOVED_RULES` in
  `src/whackiest/heuristics.py`; each rule is a regex, category, weight and cap.
* Add path-based signals in `score_changes()`.
* The LLM prompts live in `src/whackiest/prompts.py`.

Run the tests after any change:

```bash
python -m pytest -q
```

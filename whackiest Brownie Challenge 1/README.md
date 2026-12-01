# whackiest

**Intelligent commit classification and personalized README generation for the wHACKiest convention.**

[![CI](https://github.com/whackiest/whackiest/actions/workflows/ci.yml/badge.svg)](https://github.com/whackiest/whackiest/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.9%2B-3776AB)
![Dependencies](https://img.shields.io/badge/dependencies-none-brightgreen)
![License](https://img.shields.io/badge/License-MIT-green)

`whackiest` is a small, dependency-free toolkit with two parts:

1. **Commit classification** — Git hooks that read the staged diff, decide which
   wHACKiest category the change belongs to, and propose a specific commit
   message that you can review, edit, swap for an alternative or regenerate
   before the commit is created.
2. **Personalized READMEs** — a generator (local command + reusable GitHub
   Action) that understands what a repository actually does from its contents
   and hackathon problem statement, then writes a project-specific README
   instead of a generic template.

Built for **wHACKiest — Brownie Challenge 1**.

```text
whack: add google login
unbreak: resolve API timeout issue
brainwave: implement prediction pipeline
polish: improve dashboard layout
scribble: update installation guide
```

---

## Table of contents

- [How it works](#how-it-works)
- [The nine categories](#the-nine-categories)
- [Quick start](#quick-start)
- [The review menu](#the-review-menu)
- [Personalized README generation](#personalized-readme-generation)
- [GitHub Actions](#github-actions)
- [Configuration](#configuration)
- [Project structure](#project-structure)
- [Development](#development)
- [FAQ](#faq)

---

## How it works

```mermaid
flowchart LR
    A[git add] --> B[pre-commit<br/>classify + review]
    B --> C[prepare-commit-msg<br/>fill or prefix message]
    C --> D[commit-msg<br/>validate format]
    D --> E[(commit)]

    F[git push] --> G[GitHub Action]
    G --> H[collect repo context<br/>+ problem statement]
    H --> I{API key?}
    I -->|yes| J[LLM section plan]
    I -->|no| K[deterministic fallback]
    J --> L[merge + preserve sections]
    K --> L
    L --> M[commit README]
```

**Classification** combines three independent passes, so it works without any
network access:

| Pass | What it looks at | Examples |
| --- | --- | --- |
| Path evidence | file types, directories, renames, deletions | `docs/`, `tests/`, `.tsx`, `models/`, `*.ipynb`, `Dockerfile` |
| Content evidence | ~40 weighted regex rules over added/removed lines | new routes, `try/except`, CSS properties, `torch` imports, `@lru_cache`, assertions, feature flags |
| Context evidence | branch name, whole-change shape, optional hint | `fix/login-timeout`, docs-only diff, new code shipped with tests |

When `OPENAI_API_KEY` is available, the diff, file list and heuristic candidates
are also sent to an OpenAI-compatible chat model for a second opinion. Every
category keeps its score, so ambiguous commits (for example a feature that also
touches styles and tests) are surfaced as alternatives rather than being forced
into one answer. Any LLM failure falls back to the heuristics — the hook never
blocks work because of the network.

## The nine categories

| Prefix | Purpose | Typical evidence |
| --- | --- | --- |
| `whack` | New features | new routes, components, exported modules |
| `unbreak` | Bug fixes | error handling, null guards, bug-fix wording, `fix_*` handlers |
| `polish` | UI/UX improvements | markup, CSS properties, accessibility attributes |
| `brainwave` | AI/ML implementations | ML libraries, training/inference code, notebooks |
| `experiment` | Experiments and prototypes | `experiments/`, `poc/`, feature flags, spikes |
| `blueprint` | Architecture and refactoring | renames, abstractions, dependency wiring, configs |
| `scribble` | Documentation | README, docs, changelogs |
| `tune` | Performance improvements | cache decorators, batching, async/streaming |
| `checkpoint` | Testing and validation | test files, assertions, fixtures |

Commit format: `<prefix>: <description>` — imperative, lowercase, specific,
at most 72 characters.

## Quick start

Requirements: Python 3.9+, Git 2.20+. No runtime dependencies (only `tomli` on
Python < 3.11).

```bash
cd whackiest                       # the folder you downloaded / cloned
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e .

# in the repository where you want the hooks
cd ../my-project
whackiest install
whackiest status
```

Now stage something and commit:

```bash
git add src/auth/google.py
git commit                          # review menu appears
git commit -m "add google login"    # prefix is added automatically
```

Useful commands:

```bash
whackiest suggest            # print the suggested message
whackiest suggest --json     # machine-readable output (IDE integrations)
whackiest explain            # full evidence table for the staged diff
whackiest categories         # list the prefixes
whackiest uninstall          # remove the hooks (previous hooks are restored)
```

Try it without touching your own repository:

```bash
bash scripts/demo.sh            # seven scenarios in a throwaway repo
bash scripts/demo.sh commit     # ...and an interactive commit at the end
```

Bypass for a single commit with `WHACKIEST_SKIP=1 git commit -m "wip"` or
`git commit --no-verify`.

## The review menu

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

- `a` — accept and continue the commit
- `e` — edit in `$GIT_EDITOR`
- `s` — choose another category (ambiguous changes)
- `d` — show scores and evidence per category
- `r` — re-classify with a hint such as “refactor only”
- `q` — abort

The menu reads from the controlling terminal, because Git redirects hook stdin;
in CI or IDEs without a TTY the suggestion is applied automatically. Messages
already starting with a prefix are never modified. With `strict = true`, commits
whose message lacks a prefix are rejected instead of fixed.

## Personalized README generation

```bash
export OPENAI_API_KEY=sk-...
whackiest readme                            # preview on stdout
whackiest readme --apply                    # write README.md
whackiest readme --problem docs/problem.md --apply
whackiest readme --no-llm --apply           # deterministic fallback
```

The generator:

- reads the file tree, `package.json`, `pyproject.toml`, `requirements.txt`,
  `go.mod`, `Cargo.toml`, tests, workflows, Dockerfiles, the existing README and
  an optional problem statement;
- detects the project category (AI/ML, fintech, web app, dev tool, mobile, game,
  library) and asks for sections that fit *that* type — models, datasets and
  evaluation metrics for AI/ML; payment flows and security for fintech;
  commands and integrations for developer tools;
- only claims features and commands supported by the repository contents;
- keeps generated content between
  `<!-- whackiest:auto:start -->` / `<!-- whackiest:auto:end -->` markers, so
  repeated runs are idempotent and hand-written content outside the markers is
  never touched;
- preserves Contributing, License, Acknowledgements and project-specific custom
  sections from the previous README;
- backs the previous README up to `.whackiest/README.previous.md`.

## GitHub Actions

Add the `OPENAI_API_KEY` repository secret, then copy
[`.github/workflows/readme.yml`](.github/workflows/readme.yml) or use the
composite action directly:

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

The bundled workflow runs on pushes to `main`/`master` and on demand, skips
commits containing `[skip-readme]`, commits as `github-actions[bot]` only when
the README changed, and prints a notice when the secret is missing.

Action inputs: `openai_api_key`, `problem_statement`, `model`, `output`,
`commit`, `commit_message`. The action commits with
`scribble: refresh project README` — a valid wHACKiest message.

## Configuration

Copy [`.whackiest.toml.example`](.whackiest.toml.example) to `.whackiest.toml`
in your repository. Everything is optional:

```toml
[commit]
interactive = true
strict = false          # true -> reject messages without a prefix
include_body = true
use_llm = "auto"        # auto | always | never
model = "gpt-4o-mini"
max_description = 72

[readme]
problem_statement = "PROBLEM_STATEMENT.md"
output = "README.md"
backup = true
preserve_headings = ["contributing", "license", "acknowledgements"]
```

Environment variables override the file: `WHACKIEST_NO_LLM`,
`WHACKIEST_INTERACTIVE`, `WHACKIEST_STRICT`, `WHACKIEST_SKIP`,
`WHACKIEST_MODEL`, `WHACKIEST_DEBUG`. The LLM client works with any
OpenAI-compatible endpoint via `OPENAI_BASE_URL`.

## Project structure

```text
whackiest/
├── action.yml                  # reusable composite GitHub Action
├── pyproject.toml
├── .whackiest.toml.example
├── src/whackiest/
│   ├── cli.py                  # argparse command line
│   ├── hooks.py                # pre-commit / prepare-commit-msg / commit-msg runtime
│   ├── installer.py            # writes and restores .git/hooks shims
│   ├── classifier.py           # heuristics + optional LLM merge
│   ├── heuristics.py           # scoring rules, focus extraction, descriptions
│   ├── categories.py           # the nine prefixes
│   ├── message.py              # formatting, validation, body building
│   ├── review.py               # terminal review menu
│   ├── readme.py               # context collection, rendering, preservation
│   ├── prompts.py              # LLM prompt templates
│   ├── llm.py                  # dependency-free OpenAI-compatible client
│   ├── state.py                # approved-message hand-off between hooks
│   ├── config.py               # .whackiest.toml + environment
│   └── gitutils.py             # git CLI wrappers and diff parsing
├── tests/                      # 41 unit and end-to-end tests
├── docs/USAGE.md               # detailed usage guide
└── scripts/demo.sh             # self-contained demo repository
```

## Development

```bash
pip install -e ".[dev]"
python -m pytest -q
```

The end-to-end tests create temporary repositories, install the hooks and run
real `git commit` commands — they cover automatic prefixing, the editor flow,
strict mode, bypassing, hook chaining and uninstall.

## FAQ

**Does it need an API key?** No. The heuristics run offline; the LLM is an
optional upgrade. The README generator has a deterministic fallback too.

**Does it work with existing hooks?** Yes — existing hooks are moved to
`<name>.whackiest-prev` and executed first. `whackiest uninstall` restores them.

**What about merge commits and rebases?** They are skipped by default (set
`handle_merges = true` to classify merges).

**Windows?** Yes, through Git for Windows: hooks are POSIX shims run by Git's
bundled shell, and the review menu opens `CON`.

**Can I use it in CI?** Yes — set `WHACKIEST_INTERACTIVE=0`; suggestions are
applied without prompting.

## License

MIT — see [LICENSE](LICENSE).

"""Command-line interface for whackiest."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__, hooks as hook_runtime, installer, readme as readme_mod
from .categories import CATEGORIES
from .classifier import NoStagedChanges, suggest
from .config import load_config
from .gitutils import GitError, collect_diff, current_branch, repo_root, staged_changes
from .heuristics import analyze


def _root() -> Path:
    return repo_root()


def cmd_suggest(args: argparse.Namespace) -> int:
    root = _root()
    cfg = load_config(root)
    try:
        suggestion = suggest(
            root,
            cfg,
            hint=args.hint,
            use_llm=False if args.no_llm else None,
        )
    except NoStagedChanges as exc:
        print(f"whackiest: {exc}", file=sys.stderr)
        return 1

    if args.json:
        payload = {
            "message": suggestion.message,
            "prefix": suggestion.prefix,
            "description": suggestion.description,
            "body": suggestion.body,
            "confidence": suggestion.confidence,
            "source": suggestion.source,
            "ambiguous": suggestion.analysis.ambiguous,
            "alternatives": [
                {"prefix": c.prefix, "description": c.description, "score": c.score}
                for c in suggestion.alternatives
            ],
        }
        print(json.dumps(payload, indent=2))
    else:
        print(suggestion.full_message, end="")
    return 0


def cmd_explain(args: argparse.Namespace) -> int:
    root = _root()
    changes = staged_changes(root)
    if not changes:
        print("whackiest: nothing staged", file=sys.stderr)
        return 1
    diff = collect_diff(root)
    analysis = analyze(changes, diff.text, branch=current_branch(root), hint=args.hint)

    print(f"branch: {current_branch(root)}")
    print(f"staged: {len(changes)} file(s)")
    for change in changes:
        print(f"  {change.status}  {change.path}")
    print("\nscores:")
    for prefix, score in sorted(analysis.scores.items(), key=lambda kv: -kv[1]):
        marker = "*" if prefix == analysis.primary else " "
        reasons = "; ".join(analysis.reasons[prefix][:3])
        print(f" {marker} {prefix:<11} {score:6.2f}  {reasons}")
    print(f"\nprimary: {analysis.primary}  confidence: {analysis.confidence:.0%}")
    if analysis.ambiguous:
        print("ambiguous: yes (alternatives offered in the review prompt)")
    print("\ncandidates:")
    for candidate in analysis.candidates:
        print(f"  {candidate.message}   [{candidate.score:g}]")
    return 0


def cmd_install(args: argparse.Namespace) -> int:
    names = tuple(args.hooks.split(",")) if args.hooks else installer.HOOK_NAMES
    unknown = [name for name in names if name not in installer.HOOK_NAMES]
    if unknown:
        print(f"whackiest: unknown hook(s): {', '.join(unknown)}", file=sys.stderr)
        return 1
    try:
        installed = installer.install(_root(), names=names, force=args.force)
    except (RuntimeError, GitError) as exc:
        print(f"whackiest: {exc}", file=sys.stderr)
        return 1
    for path in installed:
        print(f"installed {path}")
    print("done — stage changes and run `git commit` to see it in action")
    return 0


def cmd_uninstall(args: argparse.Namespace) -> int:
    removed = installer.uninstall(_root())
    for path in removed:
        print(f"removed {path}")
    if not removed:
        print("nothing to remove")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    status = installer.status(_root())
    for name, active in status.items():
        print(f"[{'x' if active else ' '}] {name}")
    return 0


def cmd_hook(args: argparse.Namespace) -> int:
    return hook_runtime.run_hook(args.name, args.args)


def cmd_readme(args: argparse.Namespace) -> int:
    try:
        root = _root()
    except GitError:
        root = Path.cwd()
    cfg = load_config(root)
    if args.model:
        cfg.readme.model = args.model
    try:
        content, meta, ctx = readme_mod.generate(
            root,
            cfg,
            problem=args.problem or "",
            use_llm=False if args.no_llm else None,
        )
    except GitError as exc:
        print(f"whackiest: {exc}", file=sys.stderr)
        return 1

    spec = meta["spec"]
    print(
        f"whackiest: {meta['source']} README for {spec['project_name']} "
        f"(category: {spec['category']}, {len(spec['sections'])} sections)",
        file=sys.stderr,
    )
    if args.apply:
        target = readme_mod.write_readme(root, content, cfg, output=args.output)
        print(f"updated {target}", file=sys.stderr)
    else:
        print(content, end="")
    return 0


def cmd_categories(args: argparse.Namespace) -> int:
    width = max(len(category.prefix) for category in CATEGORIES)
    for category in CATEGORIES:
        print(f"{category.prefix:<{width}}  {category.purpose}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="whackiest",
        description="Intelligent commit classification and personalized READMEs "
        "using the wHACKiest convention.",
        epilog="Examples:\n"
        "  whackiest install\n"
        "  whackiest suggest --hint 'add google login'\n"
        "  whackiest explain\n"
        "  whackiest readme --problem docs/problem_statement.md --apply\n",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"whackiest {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    suggest_parser = sub.add_parser("suggest", help="classify staged changes and print a commit message")
    suggest_parser.add_argument("--hint", help="extra context for the classifier")
    suggest_parser.add_argument("--json", action="store_true", help="machine-readable output")
    suggest_parser.add_argument("--no-llm", action="store_true", help="use heuristics only")
    suggest_parser.set_defaults(func=cmd_suggest)

    explain_parser = sub.add_parser("explain", help="show the evidence behind a classification")
    explain_parser.add_argument("--hint", help="extra context for the classifier")
    explain_parser.set_defaults(func=cmd_explain)

    install_parser = sub.add_parser("install", help="install git hooks in the current repository")
    install_parser.add_argument("--hooks", help="comma-separated hook names (default: all three)")
    install_parser.add_argument("--force", action="store_true", help="replace an existing backup hook")
    install_parser.set_defaults(func=cmd_install)

    sub.add_parser("uninstall", help="remove whackiest hooks").set_defaults(func=cmd_uninstall)
    sub.add_parser("status", help="show which hooks are installed").set_defaults(func=cmd_status)
    sub.add_parser("categories", help="list the wHACKiest prefixes").set_defaults(func=cmd_categories)

    hook_parser = sub.add_parser("hook", help="run a hook (used by the installed shims)")
    hook_parser.add_argument("name", choices=list(installer.HOOK_NAMES))
    hook_parser.add_argument("args", nargs=argparse.REMAINDER)
    hook_parser.set_defaults(func=cmd_hook)

    readme_parser = sub.add_parser("readme", help="generate a personalized README")
    readme_parser.add_argument("--problem", help="path to the hackathon problem statement")
    readme_parser.add_argument("--model", help="override the LLM model")
    readme_parser.add_argument("--no-llm", action="store_true", help="deterministic generator only")
    readme_parser.add_argument("--apply", action="store_true", help="write the README (default: print)")
    readme_parser.add_argument("--output", help="output file (default: README.md)")
    readme_parser.set_defaults(func=cmd_readme)
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):  # pragma: no cover - exotic streams
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except GitError as exc:
        print(f"whackiest: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

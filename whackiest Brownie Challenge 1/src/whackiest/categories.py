"""The nine wHACKiest commit categories.

Every category has a short prefix, a human label and the purpose described in
the challenge.  ``TIE_ORDER`` decides which category wins when two categories
receive exactly the same score: the more specific category beats the generic
``whack`` fallback.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Category:
    prefix: str
    label: str
    purpose: str


CATEGORIES: tuple[Category, ...] = (
    Category("whack", "New feature", "New features"),
    Category("unbreak", "Bug fix", "Bug fixes"),
    Category("polish", "UI/UX polish", "UI/UX improvements"),
    Category("brainwave", "AI/ML", "AI/ML implementations"),
    Category("experiment", "Experiment", "Experiments and prototypes"),
    Category("blueprint", "Architecture", "Architecture and refactoring"),
    Category("scribble", "Documentation", "Documentation"),
    Category("tune", "Performance", "Performance improvements"),
    Category("checkpoint", "Testing", "Testing and validation"),
)

PREFIXES: tuple[str, ...] = tuple(c.prefix for c in CATEGORIES)
BY_PREFIX: dict[str, Category] = {c.prefix: c for c in CATEGORIES}

# Used only to break exact score ties (index 0 wins first).
TIE_ORDER: tuple[str, ...] = (
    "unbreak",
    "checkpoint",
    "brainwave",
    "tune",
    "polish",
    "blueprint",
    "experiment",
    "scribble",
    "whack",
)

_TIE_RANK = {prefix: rank for rank, prefix in enumerate(TIE_ORDER)}


def tie_rank(prefix: str) -> int:
    """Lower is better."""
    return _TIE_RANK.get(prefix, len(TIE_ORDER))


def label(prefix: str) -> str:
    category = BY_PREFIX.get(prefix)
    return category.label if category else prefix


def is_prefix(value: str) -> bool:
    return value in BY_PREFIX

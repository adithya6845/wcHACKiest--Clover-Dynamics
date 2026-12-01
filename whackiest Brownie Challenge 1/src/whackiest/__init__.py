"""whackiest — make every commit count, make every repository unique.

A small, dependency-free toolkit with two parts:

* a commit-classification hook system (pre-commit / prepare-commit-msg /
  commit-msg) that understands staged changes and suggests a wHACKiest-style
  commit message that the developer can review, edit and approve;
* a personalized README generator that runs locally or from GitHub Actions.

The wHACKiest commit prefixes are:

    whack       new features
    unbreak     bug fixes
    polish      UI/UX improvements
    brainwave   AI/ML implementations
    experiment  experiments and prototypes
    blueprint   architecture and refactoring
    scribble    documentation
    tune        performance improvements
    checkpoint  testing and validation
"""

__version__ = "0.1.0"

__all__ = ["__version__"]

"""Filesystem locations Coda reads and writes."""

from __future__ import annotations

import os


def coda_home() -> str:
    """Returns Coda's state directory (CODA_HOME, default ~/.coda)."""
    return os.environ.get('CODA_HOME') or os.path.join(
        os.path.expanduser('~'), '.coda')


def ancestors(start: str) -> list[str]:
    """Returns `start` and its parent directories, nearest first.

    The walk stops at the first directory that contains `.git` (the root of
    the repository or worktree), so it never wanders above the project.
    """
    found = []
    current = os.path.abspath(start) if start else ''
    while current:
        found.append(current)
        if os.path.exists(os.path.join(current, '.git')):
            break
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return found


def project_root(start: str) -> str:
    """Returns the root of the project that contains `start`.

    This is the nearest ancestor holding `.git` (a folder, or the file a git
    worktree has), else `start` itself. An agent often works in a package
    folder of a monorepo, but a plan names files from the repository root.
    """
    ancestry = ancestors(start)
    if ancestry and os.path.exists(os.path.join(ancestry[-1], '.git')):
        return ancestry[-1]
    return os.path.abspath(start) if start else start


def find_up(start: str, name: str) -> str | None:
    """Returns the path of `name` in `start` or the nearest parent, or None."""
    for directory in ancestors(start):
        candidate = os.path.join(directory, name)
        if os.path.isfile(candidate):
            return candidate
    return None


def claude_dir() -> str:
    """Returns Claude Code's config directory (CODA_CLAUDE_DIR or ~/.claude)."""
    return os.environ.get('CODA_CLAUDE_DIR') or os.path.join(
        os.path.expanduser('~'), '.claude')

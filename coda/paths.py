"""Filesystem locations Coda reads and writes."""

from __future__ import annotations

import os


def coda_home() -> str:
    """Returns Coda's state directory (CODA_HOME, default ~/.coda)."""
    return os.environ.get('CODA_HOME') or os.path.join(
        os.path.expanduser('~'), '.coda')


def claude_dir() -> str:
    """Returns Claude Code's config directory (CODA_CLAUDE_DIR or ~/.claude)."""
    return os.environ.get('CODA_CLAUDE_DIR') or os.path.join(
        os.path.expanduser('~'), '.claude')

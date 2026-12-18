"""Reads the ticket set for a branch from a local issue tracker.

The tracker location is whatever the repository recorded for it. Coda looks
(in order) in `.coda.json` ("tracker"), `docs/agents/issue-tracker.md`,
`AGENTS.md` and `CLAUDE.md` for a line such as:

    Issue tracker: `.scratch/issues`

Assumption: only local-markdown trackers can be *searched*. A GitHub or other
remote tracker is reported by `coda doctor` as unsupported for branch-name
matching, because Coda makes no network calls. Tickets the session itself
named, wrote or displayed (a file under `.scratch/`, or the output of
`gh issue view`) are used whatever the tracker, via `load_files` and
`from_issues`.
"""

from __future__ import annotations

import json
import os
import re
import subprocess

_RECORD_FILES = ('docs/agents/issue-tracker.md', 'AGENTS.md', 'CLAUDE.md')
_TRACKER_LINE = re.compile(
    r'^\s*[-*]?\s*(?:issue\s+)?tracker(?:\s+(?:location|path|dir(?:ectory)?))?'
    r'\s*[:=]\s*`?([^`\n]+?)`?\s*$', re.IGNORECASE | re.MULTILINE)
# A finished ticket says so on its Status line, plainly or in bold
# (`Status: done`, `**Status:** delivered, superseded by 07`).
_CLOSED = re.compile(
    r'^\s*\**status\**\s*:\s*\**\s*'
    r'(?:closed|done|resolved|delivered|superseded|decided)\b',
    re.IGNORECASE | re.MULTILINE)
_CLOSED_ISSUE = re.compile(r'^\s*state\s*:\s*(?:closed|merged)\b',
                           re.IGNORECASE | re.MULTILINE)
_MAX_TICKETS = 50
_MAX_REFERENCED = 12


class Ticket:
    """One ticket file: where it is, and its text."""

    __slots__ = ('path', 'text')

    def __init__(self, path: str, text: str):
        self.path = path
        self.text = text


def find_tracker(root: str) -> tuple[str | None, str]:
    """Returns (tracker_path, note) for the repository at `root`.

    `tracker_path` is None when nothing is recorded or the tracker is not a
    local directory; `note` says why, for `coda doctor`.
    """
    recorded = _recorded_value(root)
    if recorded is None:
        return None, 'no tracker recorded'
    if re.match(r'^[a-z]+://|^github', recorded, re.IGNORECASE):
        return None, f'remote tracker {recorded!r} is not supported'
    path = os.path.normpath(os.path.join(root, os.path.expanduser(recorded)))
    if not os.path.isdir(path):
        return None, f'recorded tracker {recorded!r} is not a directory'
    return path, 'local markdown tracker'


def current_branch(root: str) -> str | None:
    """Returns the checked-out branch name, or None if unknown."""
    try:
        result = subprocess.run(
            ['git', 'symbolic-ref', '--short', 'HEAD'], cwd=root,
            capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    branch = result.stdout.strip()
    return branch if result.returncode == 0 and branch else None


def fetch_tickets(root: str, branch: str | None = None) -> list[Ticket]:
    """Returns open tickets that belong to `branch`.

    A ticket belongs to a branch if it has a `branch: <name>` line equal to
    the branch, or if its file path contains the branch name with '/'
    replaced by '-'. With no known branch, nothing matches.

    Args:
      root: The repository root.
      branch: The branch to fetch for. The checked-out branch if omitted.

    Returns:
      Up to 50 open tickets; empty on main/master or when no local tracker
      is recorded.
    """
    tracker, _ = find_tracker(root)
    branch = branch if branch is not None else current_branch(root)
    if tracker is None or not branch or branch in ('main', 'master'):
        return []
    slug = branch.replace('/', '-')
    tickets = []
    for directory, _, names in sorted(os.walk(tracker)):
        for name in sorted(names):
            if not name.endswith('.md'):
                continue
            path = os.path.join(directory, name)
            text = _read(path)
            if text is None or _CLOSED.search(text):
                continue
            declared = re.search(r'^\s*branch\s*:\s*(\S+)\s*$', text,
                                 re.IGNORECASE | re.MULTILINE)
            if (declared and declared.group(1) == branch) or (
                    slug in os.path.relpath(path, tracker)):
                tickets.append(Ticket(path, text))
    return tickets[:_MAX_TICKETS]


def load_files(paths: list[str]) -> list[Ticket]:
    """Reads ticket files a session was handed, skipping finished ones.

    Args:
      paths: Ticket file paths, most relevant first.

    Returns:
      The open tickets, at most 12. Unreadable files and tickets whose Status
      says they are done are left out.
    """
    tickets = []
    for path in paths:
        text = _read(path)
        if text is not None and not _CLOSED.search(text):
            tickets.append(Ticket(path, text))
    return tickets[:_MAX_REFERENCED]


def from_issues(issues: list[tuple[str, str]]) -> list[Ticket]:
    """Builds tickets from tracker issues whose text the session displayed.

    Coda makes no network calls: when an agent runs `gh issue view 12`, the
    issue's text is already in the session transcript, and that is what is
    used.

    Args:
      issues: (issue number, issue text) pairs.

    Returns:
      The open issues as tickets named `github#<number>`, at most 12.
    """
    return [Ticket(f'github#{number}', text) for number, text in issues
            if not _CLOSED_ISSUE.search(text)][:_MAX_REFERENCED]


def _recorded_value(root: str) -> str | None:
    config = _read(os.path.join(root, '.coda.json'))
    if config:
        try:
            value = json.loads(config).get('tracker')
        except (ValueError, AttributeError):
            value = None
        if isinstance(value, str) and value:
            return value
    for name in _RECORD_FILES:
        text = _read(os.path.join(root, name))
        match = _TRACKER_LINE.search(text) if text else None
        if match:
            return match.group(1).strip()
    return None


def _read(path: str) -> str | None:
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as source:
            return source.read()
    except OSError:
        return None

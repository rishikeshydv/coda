"""Finds the plan file a Claude Code session approved.

Binding heuristic (documented because it can be wrong):

0. **approved** - the session called `ExitPlanMode` and the user approved it.
   The plan text in that call is what was promised, so it is used directly
   (see `from_text`). Nothing binds while the session is still in plan mode.
1. **hint** - the transcript mentions a file inside the plans directory
   (plan mode writes one). The last mentioned file that still exists wins.
   Wrong if the agent merely read an unrelated old plan after approving its
   own.
2. **recency** - otherwise, the most recently modified plan file that was
   written after the session started (5 s of slack). If the session start is
   unknown, only plans modified in the last 12 hours qualify. Wrong when two
   sessions plan at about the same time, or when the plan was approved by
   editing an old file that was not touched during this session.
3. Otherwise there is no plan, and Coda stays inert.
"""

from __future__ import annotations

import hashlib
import json
import os
import time

_RECENCY_SLACK_SECONDS = 5
_UNKNOWN_START_WINDOW_SECONDS = 12 * 3600
_SETTINGS_FILES = ('settings.local.json', 'settings.json')


class PlanRef:
    """A plan file bound to a session.

    Attributes:
      path: Absolute path of the plan file.
      sha256: Hex digest of the file's bytes right now.
      mtime: Modification time (epoch seconds).
      binding: 'hint' or 'recency'; how the file was chosen.
      text: The file's text.
    """

    __slots__ = ('path', 'sha256', 'mtime', 'binding', 'text')

    def __init__(self, path: str, sha256: str, mtime: float, binding: str,
                 text: str):
        self.path = path
        self.sha256 = sha256
        self.mtime = mtime
        self.binding = binding
        self.text = text


def plans_directory(cwd: str, claude_dir: str) -> tuple[str, str]:
    """Returns (plans_dir, where_it_came_from).

    `plansDirectory` is read from <cwd>/.claude/settings.local.json,
    <cwd>/.claude/settings.json, then <claude_dir>/settings.json. A relative
    value is resolved against `cwd`. The default is <claude_dir>/plans.

    Args:
      cwd: The session's working directory (the project).
      claude_dir: Claude Code's own config directory (normally ~/.claude).

    Returns:
      The plans directory, and the settings file that named it or 'default'.
    """
    candidates = [os.path.join(cwd, '.claude', name)
                  for name in _SETTINGS_FILES if cwd]
    candidates.append(os.path.join(claude_dir, 'settings.json'))
    for settings_path in candidates:
        value = _read_setting(settings_path, 'plansDirectory')
        if value:
            expanded = os.path.expanduser(value)
            if not os.path.isabs(expanded):
                expanded = os.path.join(cwd, expanded)
            return os.path.normpath(expanded), settings_path
    return os.path.join(claude_dir, 'plans'), 'default'


def resolve_plan(plans_dir: str, hint: str | None,
                 session_start: float | None,
                 now: float | None = None) -> PlanRef | None:
    """Binds a session to a plan file, or returns None if there is none.

    Args:
      plans_dir: Where plan files live.
      hint: A plan path the session's transcript says it wrote, if any.
      session_start: When the session began (epoch seconds), if known.
      now: The current time; defaults to the real clock (for tests).

    Returns:
      The plan, bound by 'hint' if the hint still exists, else by 'recency'
      (the newest plan written during the session); None if neither applies.
    """
    if hint and os.path.isfile(hint):
        return _load(hint, 'hint')
    if not os.path.isdir(plans_dir):
        return None
    now = time.time() if now is None else now
    if session_start is not None:
        oldest_allowed = session_start - _RECENCY_SLACK_SECONDS
    else:
        oldest_allowed = now - _UNKNOWN_START_WINDOW_SECONDS
    newest = None
    for name in os.listdir(plans_dir):
        path = os.path.join(plans_dir, name)
        if not name.endswith('.md') or not os.path.isfile(path):
            continue
        mtime = os.path.getmtime(path)
        if mtime >= oldest_allowed and (newest is None or mtime > newest[0]):
            newest = (mtime, path)
    return _load(newest[1], 'recency') if newest else None


def changed_after_approval(previous: dict | None, plan: PlanRef) -> bool:
    """Returns True if the plan's content differs from its approved hash.

    Args:
      previous: The binding recorded the first time Coda saw this plan, as
        {'path', 'sha256', 'approved_at'}, or None if this is the first time.
      plan: The plan as it is now.
    """
    if not previous or previous.get('path') != plan.path:
        return False
    return previous.get('sha256') != plan.sha256


def from_text(path: str | None, text: str, binding: str) -> PlanRef:
    """Builds a plan from text the transcript recorded, not from a file.

    Used for the plan the user approved: the `ExitPlanMode` call carries the
    approved text, which is a more direct record of what was promised than a
    file that may have been touched since.

    Args:
      path: The file the plan was saved to, if known (for display and for
        telling plans apart).
      text: The plan text.
      binding: How the plan was chosen, e.g. 'approved'.

    Returns:
      The plan.
    """
    mtime = (os.path.getmtime(path)
             if path and os.path.isfile(path) else time.time())
    return PlanRef(path=os.path.abspath(path) if path else '(approved plan)',
                   sha256=hashlib.sha256(text.encode('utf-8')).hexdigest(),
                   mtime=mtime, binding=binding, text=text)


def _load(path: str, binding: str) -> PlanRef | None:
    try:
        with open(path, 'rb') as plan_file:
            data = plan_file.read()
        mtime = os.path.getmtime(path)
    except OSError:
        return None
    return PlanRef(path=os.path.abspath(path),
                   sha256=hashlib.sha256(data).hexdigest(), mtime=mtime,
                   binding=binding, text=data.decode('utf-8', 'replace'))


def _read_setting(path: str, key: str) -> str | None:
    try:
        with open(path, 'r', encoding='utf-8') as settings_file:
            value = json.load(settings_file).get(key)
    except (OSError, ValueError, AttributeError):
        return None
    return value if isinstance(value, str) else None

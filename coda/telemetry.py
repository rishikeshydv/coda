"""What Coda tells the person about itself.

Coda runs after every agent turn, and used to say nothing unless it blocked,
so a person could not tell whether it was working. Now each run ends in one
short line to the *person* (the host's `systemMessage`; the agent never sees
it): what Coda did and how it came out.

While the hook runs the host shows the spinner label from `statusMessage` in
the hook registration ("Coda: checking whether the work is done..."). A hook
cannot stream progress lines while it works, so that label plus the closing
line are the whole timeline.

This module imports only `json`, `os` and `coda.paths`: it is on the path of
every turn, including the ones where the agent claimed nothing, and must stay
cheap.

Setting `telemetry` (`.coda.json`, or `CODA_TELEMETRY`):

* `all` (default): a line after every turn, including "no completion claim".
* `claims`: a line only when Coda checked or tried to check a claim.
* `off`: no extra lines. A block or a release is still announced.
"""

from __future__ import annotations

import json
import os

from coda import paths

MODES = ('all', 'claims', 'off')
DEFAULT_MODE = 'all'
STATUS_MESSAGE = 'Coda: checking whether the work is done...'

IDLE = 'idle'    # A turn with no completion claim.
CLAIM = 'claim'  # A turn where the agent claimed to be done.


def mode(cwd: str) -> str:
    """Returns the telemetry mode: the environment, else `.coda.json`, else all.

    Args:
      cwd: The session's working directory.

    Returns:
      'all', 'claims' or 'off'. An invalid value is ignored, never an error.
    """
    value = os.environ.get('CODA_TELEMETRY')
    settings_path = paths.find_up(cwd, '.coda.json') if (
        value is None and cwd) else None
    if settings_path:
        try:
            with open(settings_path, 'r', encoding='utf-8') as settings:
                value = json.load(settings).get('telemetry')
        except (OSError, ValueError, AttributeError):
            value = None
    value = str(value).strip().lower() if value is not None else ''
    return value if value in MODES else DEFAULT_MODE


def wants(setting: str, kind: str) -> bool:
    """True if `setting` shows a line for a turn of `kind` (IDLE or CLAIM)."""
    if setting == 'all':
        return True
    return setting == 'claims' and kind == CLAIM


def message(line: str) -> str:
    """Returns the hook output that shows `line` to the person, only."""
    return json.dumps({'systemMessage': line})


def idle_line() -> str:
    """The line for a turn where the agent did not claim to be done."""
    return ("Coda: the agent didn't say it was done, so there was nothing to "
            'check.')


def nothing_to_check_line(reason: str) -> str:
    """The line for a claim with no approved plan or tickets to check."""
    if reason == 'planning':
        return ("Coda: you're still planning, so there's nothing to check "
                'yet. It will check once you approve a plan and the agent '
                'says it is done.')
    return ('Coda: the agent said it was done, but there is no approved plan '
            'or ticket for this session, so there was nothing to check it '
            'against.')


def released_line() -> str:
    """The line for a turn after Coda stopped checking this session."""
    return ('Coda: not checking, because it already stopped for this session '
            'after its round limit.')


def error_line() -> str:
    """The line for a check that failed inside Coda; the agent is unaffected."""
    return ('Coda hit an internal problem and skipped this check. The agent '
            "wasn't affected. Details are in errors.log in Coda's folder.")

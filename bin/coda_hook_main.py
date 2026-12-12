"""Entry point for the Coda Stop hook.

Milestone 0: read the hook payload from stdin and, when CODA_DEBUG=1, log it.
This file must stay stdlib-only and must not import the `coda` package; later
milestones import it lazily, only after the prefilter says there is work to do.
"""

from __future__ import annotations

import datetime
import json
import os
import pathlib
import sys

_MAX_PAYLOAD_BYTES = 1024 * 1024
_DEBUG_ENV = 'CODA_DEBUG'
_HOME_ENV = 'CODA_HOME'


def _log_path() -> pathlib.Path:
    """Returns the debug log location, honoring CODA_HOME."""
    home = os.environ.get(_HOME_ENV)
    base = pathlib.Path(home) if home else pathlib.Path.home() / '.coda'
    return base / 'debug.log'


def _write_debug_log(raw_payload: str) -> None:
    """Appends the received payload to the debug log as one JSON line."""
    path = _log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        payload = json.loads(raw_payload)
    except ValueError:
        payload = None
    entry = {
        'ts': datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'payload': payload,
        'raw': raw_payload if payload is None else None,
    }
    with path.open('a', encoding='utf-8') as log_file:
        log_file.write(json.dumps(entry) + '\n')


def main() -> int:
    """Runs the hook. Always returns 0 so Coda never blocks a session."""
    try:
        raw_payload = sys.stdin.read(_MAX_PAYLOAD_BYTES)
        if os.environ.get(_DEBUG_ENV) == '1':
            _write_debug_log(raw_payload)
    except Exception:  # pylint: disable=broad-except
        # Isolation boundary: Coda's own bugs must not reach the host.
        pass
    return 0


if __name__ == '__main__':
    sys.exit(main())

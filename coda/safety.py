"""Fail-open helpers: Coda's own bugs must never reach the host."""

from __future__ import annotations

import datetime
import os
import traceback

from coda import paths
from coda import session

_MAX_LOG_BYTES = 1024 * 1024


def log_error(session_id: str | None = None, context: str = '') -> None:
    """Appends the current exception's traceback to the session log.

    Goes to `<home>/sessions/<id>.log` when the session is known, otherwise
    to `<home>/errors.log`. Never raises, and never lets a log grow past
    about 1 MiB (it is truncated first).

    Args:
      session_id: The session the failure belongs to, if known.
      context: A short label for where it happened, written above the trace.
    """
    try:
        home = paths.coda_home()
        if session_id:
            path = session.SessionStore(home).log_path(session_id)
        else:
            path = os.path.join(home, 'errors.log')
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.exists(path) and os.path.getsize(path) > _MAX_LOG_BYTES:
            os.remove(path)
        stamp = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with open(path, 'a', encoding='utf-8') as log_file:
            log_file.write(f'--- {stamp} {context}\n')
            log_file.write(traceback.format_exc())
    except Exception:  # pylint: disable=broad-except
        pass  # Logging is best effort.

"""Per-session state, kept in Coda's own files.

Round counting lives here, not in the host's `stop_hook_active` flag, which
resets whenever the agent calls a tool. Each session has its own JSON file, so
two sessions in one repository never share a record; updates to one session's
file are serialized with a file lock and written atomically.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
import contextlib
import hashlib
import json
import os
import re
import time

try:
    import fcntl
except ImportError:  # Windows: no advisory locks; atomic replace still holds.
    fcntl = None


def new_record(session_id: str) -> dict:
    """Returns an empty session record."""
    now = time.time()
    return {
        'session_id': session_id,
        'created_at': now,
        'updated_at': now,
        'rounds': 0,           # Times the agent was sent back.
        'spent_seconds': 0.0,  # Time Coda's own checks have used.
        'plan': None,          # {'path', 'sha256', 'approved_at'}
        'punchlist_key': None,
        'punchlist': [],
        'last_verdicts': {},   # item id -> {'status', 'digest'}
        'last_unmet': [],      # texts of items unmet in the last round
        'cwd': '',
        'history': [],         # One entry per checked claim; last 20 kept.
        'judge_cache': {},     # Model opinions, keyed by criteria + diff.
        'last_advice': '',     # Fingerprint of the last model note shown.
        'released': False,
        'release_message_emitted': False,
    }


class SessionStore:
    """Reads and writes session records under `<home>/sessions`."""

    def __init__(self, home: str):
        self._dir = os.path.join(home, 'sessions')

    def path(self, session_id: str) -> str:
        """Returns the record file for `session_id` (a filesystem-safe name)."""
        safe = re.sub(r'[^A-Za-z0-9._-]', '_', session_id)[:80]
        digest = hashlib.sha1(session_id.encode('utf-8')).hexdigest()[:8]
        return os.path.join(self._dir, f'{safe}-{digest}.json')

    def log_path(self, session_id: str) -> str:
        """Returns the error-log file that sits beside the session record."""
        return self.path(session_id)[:-len('.json')] + '.log'

    def load(self, session_id: str) -> dict:
        """Returns the record, or a fresh one if missing or unreadable."""
        return self._read(self.path(session_id), session_id)

    def update(self, session_id: str,
               mutate: Callable[[dict], None]) -> dict:
        """Applies `mutate(record)` to the record under a lock and saves it.

        Args:
          session_id: Session to update.
          mutate: Callable that edits the record dict in place.

        Returns:
          The saved record.
        """
        path = self.path(session_id)
        os.makedirs(self._dir, exist_ok=True)
        with _locked(path + '.lock'):
            record = self._read(path, session_id)
            mutate(record)
            record['updated_at'] = time.time()
            _write_record(path, record)
        return record

    def _read(self, path: str, session_id: str) -> dict:
        try:
            with open(path, 'r', encoding='utf-8') as record_file:
                record = json.load(record_file)
        except (OSError, ValueError):
            return new_record(session_id)
        if not isinstance(record, dict) or record.get(
                'session_id') != session_id:
            return new_record(session_id)
        return {**new_record(session_id), **record}


def _write_record(path: str, record: dict) -> None:
    """Writes `record` to `path` atomically (temp file, fsync, rename)."""
    temp = f'{path}.{os.getpid()}.tmp'
    with open(temp, 'w', encoding='utf-8') as record_file:
        json.dump(record, record_file)
        record_file.flush()
        os.fsync(record_file.fileno())
    os.replace(temp, path)


@contextlib.contextmanager
def _locked(lock_path: str) -> Iterator[None]:
    """Holds an exclusive advisory lock on `lock_path` for the block."""
    if fcntl is None:
        yield
        return
    with open(lock_path, 'a+') as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file, fcntl.LOCK_UN)

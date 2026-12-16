"""Host adapter for Claude Code Stop hooks.

This is the only module allowed to read the agent's message or the session
transcript (invariant 3). Everything downstream receives a `StopEvent` and
nothing else.
"""

from __future__ import annotations

import json
import os
import re

_STOP_EVENT_NAME = 'Stop'
_TRANSCRIPT_TAIL_BYTES = 512 * 1024
_MAX_MESSAGE_CHARS = 100_000


class StopEvent:
    """A validated Stop event, independent of the host that produced it.

    A plain class rather than a dataclass: importing `dataclasses` pulls in
    `inspect` and costs about 15 ms on every stop, which the no-claim path
    cannot afford.

    Attributes:
      session_id: Host session identifier.
      cwd: Working directory of the session, or '' if the host omitted it.
      stop_hook_active: The host's own "already continued once" flag. Coda
        keeps its own round count and does not rely on this.
      last_message: Text of the agent's final message, possibly ''.
    """

    __slots__ = ('session_id', 'cwd', 'stop_hook_active', 'last_message',
                 'transcript_path')

    def __init__(self, session_id: str, cwd: str, stop_hook_active: bool,
                 last_message: str, transcript_path: str | None = None):
        self.transcript_path = transcript_path  # Adapter-private; not in ==.
        self.session_id = session_id
        self.cwd = cwd
        self.stop_hook_active = stop_hook_active
        self.last_message = last_message

    def _astuple(self) -> tuple:
        return (self.session_id, self.cwd, self.stop_hook_active,
                self.last_message)

    def __eq__(self, other: object) -> bool:
        return (isinstance(other, StopEvent)
                and self._astuple() == other._astuple())

    def __hash__(self) -> int:
        return hash(self._astuple())

    def __repr__(self) -> str:
        return ('StopEvent(session_id=%r, cwd=%r, stop_hook_active=%r, '
                'last_message=%r)' % self._astuple())


def parse_stop_event(raw: str) -> StopEvent | None:
    """Normalizes a raw Stop hook payload into a StopEvent.

    Args:
      raw: The JSON text the host wrote to the hook's stdin.

    Returns:
      A StopEvent, or None if the payload is not valid JSON, is not a Stop
      event, or has a field of the wrong type. Never raises.
    """
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        return None
    if not isinstance(payload, dict):
        return None

    session_id = payload.get('session_id')
    cwd = payload.get('cwd', '')
    stop_hook_active = payload.get('stop_hook_active', False)
    if not isinstance(session_id, str) or not session_id:
        return None
    if not isinstance(cwd, str) or not isinstance(stop_hook_active, bool):
        return None
    if payload.get('hook_event_name', _STOP_EVENT_NAME) != _STOP_EVENT_NAME:
        return None

    message = payload.get('last_assistant_message')
    if message is None:
        message = _read_last_assistant_text(payload.get('transcript_path'))
    elif not isinstance(message, str):
        return None

    return StopEvent(
        session_id=session_id,
        cwd=cwd,
        stop_hook_active=stop_hook_active,
        last_message=message[-_MAX_MESSAGE_CHARS:],
        transcript_path=(payload['transcript_path']
                         if isinstance(payload.get('transcript_path'), str)
                         else None),
    )


def _read_last_assistant_text(transcript_path: object) -> str:
    """Returns the last assistant text in a transcript, or '' if none.

    Older Claude Code versions do not put the final message in the Stop
    payload, so the adapter falls back to the tail of the JSONL transcript.
    """
    if not isinstance(transcript_path, str) or not transcript_path:
        return ''
    try:
        with open(transcript_path, 'rb') as transcript:
            size = transcript.seek(0, os.SEEK_END)
            start = max(0, size - _TRANSCRIPT_TAIL_BYTES)
            transcript.seek(start)
            tail = transcript.read().decode('utf-8', errors='replace')
    except OSError:
        return ''

    lines = tail.splitlines()
    if start > 0:
        lines = lines[1:]  # The first line is probably cut in half.
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        text = _assistant_text(entry)
        if text:
            return text
    return ''


def _assistant_text(entry: object) -> str:
    """Extracts the text blocks of one transcript entry, '' if not assistant."""
    if not isinstance(entry, dict) or entry.get('type') != 'assistant':
        return ''
    message = entry.get('message')
    content = message.get('content') if isinstance(message, dict) else None
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ''
    texts = [
        block['text'] for block in content
        if isinstance(block, dict) and block.get('type') == 'text'
        and isinstance(block.get('text'), str)
    ]
    return '\n'.join(texts).strip()


class Turn:
    """One finished agent turn found in a transcript.

    Attributes:
      text: The agent's final message of the turn.
      timestamp: Epoch seconds, or None if the entry had none.
      cwd: Working directory recorded on the entry, or ''.
    """

    __slots__ = ('text', 'timestamp', 'cwd')

    def __init__(self, text: str, timestamp: float | None, cwd: str):
        self.text = text
        self.timestamp = timestamp
        self.cwd = cwd


def read_turns(transcript_path: str) -> list:
    """Returns the final assistant message of every turn in a transcript.

    A turn ends where the next real user message begins (tool results are not
    user messages) or where the file ends. Subagent (sidechain) entries are
    ignored. Unreadable lines are skipped; an unreadable file gives [].
    """
    turns = []
    current = None  # (text, timestamp, cwd) of the latest assistant text.
    try:
        with open(transcript_path, 'r', encoding='utf-8',
                  errors='replace') as transcript:
            for line in transcript:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(entry, dict) or entry.get('isSidechain'):
                    continue
                kind = entry.get('type')
                if kind == 'assistant':
                    text = _assistant_text(entry)
                    if text:
                        current = (text, _parse_timestamp(
                            entry.get('timestamp')),
                            entry.get('cwd') if isinstance(
                                entry.get('cwd'), str) else '')
                elif kind == 'user' and _is_real_user_message(entry):
                    if current:
                        turns.append(Turn(*current))
                    current = None
    except OSError:
        return []
    if current:
        turns.append(Turn(*current))
    return turns


def _is_real_user_message(entry: dict) -> bool:
    message = entry.get('message')
    content = message.get('content') if isinstance(message, dict) else None
    if isinstance(content, str):
        return True
    if isinstance(content, list):
        return not any(isinstance(block, dict)
                       and block.get('type') == 'tool_result'
                       for block in content)
    return False


_MAX_HINT_SCAN_BYTES = 64 * 1024 * 1024


def session_started_at(event: StopEvent) -> float | None:
    """Returns the session's start time (epoch seconds) from the transcript.

    Uses the timestamp on the first transcript entry that has one. Returns
    None if the transcript is missing or carries no timestamps.
    """
    if not event.transcript_path:
        return None
    try:
        with open(event.transcript_path, 'r', encoding='utf-8',
                  errors='replace') as transcript:
            for _, line in zip(range(50), transcript):
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if isinstance(entry, dict):
                    parsed = _parse_timestamp(entry.get('timestamp'))
                    if parsed is not None:
                        return parsed
    except OSError:
        return None
    return None


def plan_hint(event: StopEvent, plans_dir: str) -> str | None:
    """Returns the last plan file the transcript mentions inside `plans_dir`.

    Plan mode writes the plan under the plans directory, and the tool call
    that writes it (Write, Edit, MultiEdit or ExitPlanMode) shows its path in
    the transcript. The last such path that still exists is the best evidence
    of which plan this session approved. Merely reading a plan does not count.

    Args:
      event: The Stop event whose transcript to read.
      plans_dir: The plans directory to look inside.

    Returns:
      The plan path, or None if the session never wrote one.
    """
    if not event.transcript_path or not plans_dir:
        return None
    prefix = plans_dir.rstrip('/')
    pattern = re.compile(re.escape(prefix) + r'/[A-Za-z0-9._ -]+\.md')
    found = None
    scanned = 0
    try:
        with open(event.transcript_path, 'r', encoding='utf-8',
                  errors='replace') as transcript:
            for line in transcript:
                scanned += len(line)
                if scanned > _MAX_HINT_SCAN_BYTES:
                    break
                if prefix not in line:
                    continue
                for written in _plan_writes(line):
                    for match in pattern.finditer(written):
                        if os.path.isfile(match.group(0)):
                            found = match.group(0)
    except OSError:
        return None
    return found


_PLAN_WRITING_TOOLS = frozenset({'Write', 'Edit', 'MultiEdit', 'ExitPlanMode'})


def _plan_writes(line: str) -> list:
    """Returns text of tool calls in one transcript line that write a plan.

    Only the assistant creating or editing a file (or calling ExitPlanMode)
    counts. A session that merely *read* a plan, which happens whenever it is
    pointed at an old one, must not be bound to it.
    """
    try:
        entry = json.loads(line)
    except ValueError:
        return []
    if not isinstance(entry, dict) or entry.get('type') != 'assistant':
        return []
    message = entry.get('message')
    content = message.get('content') if isinstance(message, dict) else None
    if not isinstance(content, list):
        return []
    return [json.dumps(block.get('input'), ensure_ascii=False)
            for block in content
            if isinstance(block, dict) and block.get('type') == 'tool_use'
            and block.get('name') in _PLAN_WRITING_TOOLS]


def _parse_timestamp(stamp: object) -> float | None:
    if not isinstance(stamp, str):
        return None
    import datetime
    try:
        parsed = datetime.datetime.fromisoformat(stamp.replace('Z', '+00:00'))
    except ValueError:
        return None
    return parsed.timestamp()

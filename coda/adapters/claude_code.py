"""Host adapter for Claude Code Stop hooks (and Codex, which sends the
same Stop fields).

This is the only module allowed to read the agent's message or the session
transcript (invariant 3). Everything downstream receives a `StopEvent` and
nothing else.
"""

from __future__ import annotations

import json
import os
import re

from coda import paths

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
      permission_mode: The host's permission mode when it stopped ('plan'
        while the session is still planning), or None if not reported.
    """

    __slots__ = ('session_id', 'cwd', 'stop_hook_active', 'last_message',
                 'transcript_path', 'permission_mode')

    def __init__(self, session_id: str, cwd: str, stop_hook_active: bool,
                 last_message: str, transcript_path: str | None = None,
                 permission_mode: str | None = None):
        self.transcript_path = transcript_path  # Adapter-private; not in ==.
        self.permission_mode = permission_mode  # Adapter-private; not in ==.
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
        permission_mode=(payload['permission_mode']
                         if isinstance(payload.get('permission_mode'), str)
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


_PLAN_MODE = 'plan'
_APPROVED_MARKER = 'User has approved your plan'


class PlanSignals:
    """What a session's transcript says about its plan.

    Attributes:
      hint: The last plan file the session wrote inside the plans directory
        that still exists, or None.
      planning: True while the session is still in plan mode. A plan written
        in plan mode is a proposal, not a promise, until the user approves it.
      approved_text: The text of the plan the user approved (from the
        `ExitPlanMode` call), or None if no plan was approved.
      approved_path: The file that plan was saved to, or None.
    """

    __slots__ = ('hint', 'planning', 'approved_text', 'approved_path')

    def __init__(self, hint: str | None = None, planning: bool = False,
                 approved_text: str | None = None,
                 approved_path: str | None = None):
        self.hint = hint
        self.planning = planning
        self.approved_text = approved_text
        self.approved_path = approved_path


def read_plan_signals(event: StopEvent, plans_dir: str) -> PlanSignals:
    """Reads the plan-related facts out of the session transcript, in one pass.

    Plan mode writes the plan under the plans directory (Write, Edit or
    MultiEdit), and `ExitPlanMode` presents it. The transcript records the
    permission mode, so a session that is still planning is visible, and a
    tool result saying the user approved the plan marks the moment it became
    a promise. Merely reading a plan does not count as writing it.

    Args:
      event: The Stop event whose transcript to read.
      plans_dir: The plans directory to look inside.

    Returns:
      The signals; all empty if there is no transcript or it cannot be read.
    """
    signals = PlanSignals()
    if not event.transcript_path:
        return signals
    prefix = plans_dir.rstrip('/') if plans_dir else ''
    pattern = (re.compile(re.escape(prefix) + r'/[A-Za-z0-9._ -]+\.md')
               if prefix else None)
    mode = None
    pending = None  # (text, path) of the latest ExitPlanMode call.
    scanned = 0
    try:
        with open(event.transcript_path, 'r', encoding='utf-8',
                  errors='replace') as transcript:
            for line in transcript:
                scanned += len(line)
                if scanned > _MAX_HINT_SCAN_BYTES:
                    break
                if '"permissionMode"' in line:
                    mode = _permission_mode(line) or mode
                if '"ExitPlanMode"' in line:
                    pending = _exit_plan_call(line) or pending
                if pending and _APPROVED_MARKER in line and _approves(line):
                    signals.approved_text, signals.approved_path = pending
                if pattern and prefix in line:
                    for written in _plan_writes(line):
                        for match in pattern.finditer(written):
                            if os.path.isfile(match.group(0)):
                                signals.hint = match.group(0)
    except OSError:
        return PlanSignals()
    signals.planning = mode == _PLAN_MODE
    return signals


_TICKET_TOKEN = r'[^\s"\'`()\[\]<>]'
_TICKET_FILE = re.compile(_TICKET_TOKEN + r'*\.scratch/' + _TICKET_TOKEN
                          + r'+?\.md')
_TICKET_DIR = re.compile(
    r'(?<![\w.-])((?:' + _TICKET_TOKEN + r'*/)?\.scratch/[A-Za-z0-9._-]+)'
    r'(?:/issues)?/?(?=[\s"\'`,;:)\]]|$)')
_GH_ISSUE_VIEW = re.compile(r'\bgh\s+issue\s+view\s+#?(\d+)')
_MAX_TICKET_REFS = 12
_MAX_READ_FALLBACK = 10
_MAX_ISSUE_CHARS = 20_000


class TicketRefs:
    """The tickets a session was handed, as its transcript shows them.

    Attributes:
      files: Existing ticket files, most relevant first: those the user named
        or the session wrote, else (when few) those it read.
      issues: (number, text) of tracker issues the session displayed with
        `gh issue view`; the text comes from the transcript, not the network.
    """

    __slots__ = ('files', 'issues')

    def __init__(self, files: list[str] | None = None,
                 issues: list[tuple[str, str]] | None = None):
        self.files = files or []
        self.issues = issues or []


def read_ticket_refs(event: StopEvent) -> TicketRefs:
    """Finds the tickets this session was working from.

    Tickets made by a ticket skill are files under `.scratch/`, or issues on a
    tracker. Nothing records which ones a session is implementing, so this
    takes the ones the person named in a message, the ones the session wrote
    in this session, and (only if neither exists) the few it read. A session
    that browsed many tickets is not bound to all of them.

    Args:
      event: The Stop event whose transcript to read.

    Returns:
      The references; empty if there is no transcript or none were found.
    """
    refs = TicketRefs()
    if not event.transcript_path:
        return refs
    cwd = event.cwd or ''
    named, written, read, issues = [], [], [], []
    issue_calls = {}  # tool_use id -> issue number
    scanned = 0
    try:
        with open(event.transcript_path, 'r', encoding='utf-8',
                  errors='replace') as transcript:
            for line in transcript:
                scanned += len(line)
                if scanned > _MAX_HINT_SCAN_BYTES:
                    break
                if not ('.scratch/' in line or 'issue view' in line
                        or (issue_calls and '"tool_result"' in line)):
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                _collect_ticket_refs(entry, cwd, named, written, read,
                                     issues, issue_calls)
    except OSError:
        return TicketRefs()
    files = _unique(named + written)
    if not files and len(_unique(read)) <= _MAX_READ_FALLBACK:
        files = _unique(read)
    refs.files = files[:_MAX_TICKET_REFS]
    refs.issues = issues[:_MAX_TICKET_REFS]
    return refs


def _collect_ticket_refs(entry: object, cwd: str, named: list,
                         written: list, read: list, issues: list,
                         issue_calls: dict) -> None:
    """Adds the ticket references found in one transcript record."""
    if not isinstance(entry, dict):
        return
    message = entry.get('message')
    content = message.get('content') if isinstance(message, dict) else None
    payload = entry.get('payload')
    if (entry.get('type') == 'response_item' and isinstance(payload, dict)
            and payload.get('type') == 'message'
            and payload.get('role') == 'user'):
        # A Codex session file: user text is in `input_text` blocks.
        for block in payload.get('content') or []:
            if isinstance(block, dict) and block.get('type') == 'input_text':
                _ticket_paths(str(block.get('text', '')), cwd, named)
        return
    if entry.get('type') == 'user':
        blocks = ([{'type': 'text', 'text': content}]
                  if isinstance(content, str) else content)
        for block in blocks if isinstance(blocks, list) else []:
            if not isinstance(block, dict):
                continue
            if block.get('type') == 'text':
                _ticket_paths(str(block.get('text', '')), cwd, named)
            elif block.get('type') == 'tool_result':
                number = issue_calls.get(block.get('tool_use_id'))
                if number is not None:
                    issues.append((number, _result_text(block)))
    elif entry.get('type') == 'assistant' and isinstance(content, list):
        for block in content:
            if not isinstance(block, dict) or block.get('type') != 'tool_use':
                continue
            call_input = block.get('input')
            call_input = call_input if isinstance(call_input, dict) else {}
            name = block.get('name')
            target = (written if name in ('Write', 'Edit', 'MultiEdit')
                      else read if name == 'Read' else None)
            if target is not None:
                _ticket_paths(str(call_input.get('file_path', '')), cwd,
                              target)
            elif name == 'Bash':
                found = _GH_ISSUE_VIEW.search(
                    str(call_input.get('command', '')))
                if found:
                    issue_calls[block.get('id')] = found.group(1)


def _ticket_paths(text: str, cwd: str, found: list) -> None:
    """Appends existing ticket files named in `text` (files or directories)."""
    for match in _TICKET_FILE.finditer(text):
        path = _existing(match.group(0), cwd, os.path.isfile)
        if path:
            found.append(path)
    for match in _TICKET_DIR.finditer(text):
        folder = _existing(match.group(1), cwd, os.path.isdir)
        if not folder:
            continue
        if os.path.isdir(os.path.join(folder, 'issues')):
            folder = os.path.join(folder, 'issues')
        found.extend(os.path.join(folder, name)
                     for name in sorted(os.listdir(folder))
                     if name.endswith('.md'))


def _existing(raw: str, cwd: str, exists) -> str | None:
    """Resolves a ticket path from the agent's folder or a parent of it."""
    path = os.path.expanduser(raw)
    if os.path.isabs(path):
        path = os.path.normpath(path)
        return path if exists(path) else None
    for directory in paths.ancestors(cwd) if cwd else []:
        candidate = os.path.normpath(os.path.join(directory, path))
        if exists(candidate):
            return candidate
    return None


def _result_text(block: dict) -> str:
    """Returns the text of a tool_result block, capped."""
    content = block.get('content')
    if isinstance(content, list):
        content = '\n'.join(str(part.get('text', '')) for part in content
                            if isinstance(part, dict))
    return str(content or '')[:_MAX_ISSUE_CHARS]


def _unique(paths: list) -> list:
    return list(dict.fromkeys(paths))


def _permission_mode(line: str) -> str | None:
    """Returns the permission mode a transcript record carries, if any."""
    try:
        entry = json.loads(line)
    except ValueError:
        return None
    mode = entry.get('permissionMode') if isinstance(entry, dict) else None
    return mode if isinstance(mode, str) else None


def _exit_plan_call(line: str) -> tuple[str, str | None] | None:
    """Returns (plan text, plan file path) from an ExitPlanMode tool call."""
    for block in _content_blocks(line, 'assistant'):
        if block.get('type') == 'tool_use' and (
                block.get('name') == 'ExitPlanMode'):
            call_input = block.get('input')
            if isinstance(call_input, dict) and isinstance(
                    call_input.get('plan'), str):
                path = call_input.get('planFilePath')
                return (call_input['plan'],
                        path if isinstance(path, str) else None)
    return None


def _approves(line: str) -> bool:
    """True if this record is the tool result that approves a plan."""
    for block in _content_blocks(line, 'user'):
        if block.get('type') == 'tool_result' and _APPROVED_MARKER in (
                json.dumps(block.get('content'), ensure_ascii=False)):
            return True
    return False


def _content_blocks(line: str, role: str) -> list[dict]:
    """Returns the content blocks of a transcript record of type `role`."""
    try:
        entry = json.loads(line)
    except ValueError:
        return []
    if not isinstance(entry, dict) or entry.get('type') != role:
        return []
    message = entry.get('message')
    content = message.get('content') if isinstance(message, dict) else None
    if not isinstance(content, list):
        return []
    return [block for block in content if isinstance(block, dict)]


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

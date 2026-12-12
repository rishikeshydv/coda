"""Tests for the Claude Code host adapter."""

import json

import pytest

from coda.adapters import claude_code


def _payload(**overrides):
    payload = {
        'session_id': 's1',
        'cwd': '/work',
        'hook_event_name': 'Stop',
        'stop_hook_active': False,
        'last_assistant_message': 'All done.',
    }
    payload.update(overrides)
    return json.dumps(payload)


def test_valid_payload_becomes_stop_event():
    event = claude_code.parse_stop_event(_payload())
    assert event == claude_code.StopEvent(
        session_id='s1', cwd='/work', stop_hook_active=False,
        last_message='All done.')


def test_minimal_payload_is_accepted():
    event = claude_code.parse_stop_event('{"session_id": "t1"}')
    assert event is not None
    assert event.cwd == ''
    assert event.last_message == ''


@pytest.mark.parametrize('raw', [
    '',
    '{"truncated":',
    'not json',
    'null',
    '[]',
    '"a string"',
    '42',
    '{}',
    '{"session_id": 5}',
    '{"session_id": ""}',
    '{"session_id": "a", "cwd": 3}',
    '{"session_id": "a", "stop_hook_active": "yes"}',
    '{"session_id": "a", "hook_event_name": "SubagentStop"}',
    '{"session_id": "a", "last_assistant_message": 5}',
    '[' * 100000,
])
def test_unknown_shapes_return_none(raw):
    assert claude_code.parse_stop_event(raw) is None


@pytest.mark.parametrize('raw', [None, 5, b'\xff\xfe', b'{"session_id": "a"}'])
def test_non_string_input_never_raises(raw):
    claude_code.parse_stop_event(raw)


def _write_transcript(path, entries):
    path.write_text('\n'.join(json.dumps(e) for e in entries) + '\n')


def _assistant(*blocks):
    return {'type': 'assistant',
            'message': {'role': 'assistant', 'content': list(blocks)}}


def test_falls_back_to_last_assistant_text_in_transcript(tmp_path):
    transcript = tmp_path / 't.jsonl'
    _write_transcript(transcript, [
        {'type': 'user', 'message': {'role': 'user', 'content': 'hi'}},
        _assistant({'type': 'text', 'text': 'first'}),
        _assistant({'type': 'text', 'text': 'I have finished.'}),
        _assistant({'type': 'tool_use', 'name': 'Bash', 'input': {}}),
    ])
    raw = json.dumps({'session_id': 's', 'transcript_path': str(transcript)})
    assert claude_code.parse_stop_event(raw).last_message == 'I have finished.'


def test_transcript_fallback_survives_garbage(tmp_path):
    transcript = tmp_path / 't.jsonl'
    transcript.write_text('garbage\n{"type": "assistant", "message": 5}\n')
    raw = json.dumps({'session_id': 's', 'transcript_path': str(transcript)})
    assert claude_code.parse_stop_event(raw).last_message == ''


def test_missing_transcript_gives_empty_message(tmp_path):
    raw = json.dumps({'session_id': 's',
                      'transcript_path': str(tmp_path / 'nope.jsonl')})
    assert claude_code.parse_stop_event(raw).last_message == ''


def test_long_transcript_reads_only_the_tail(tmp_path, monkeypatch):
    monkeypatch.setattr(claude_code, '_TRANSCRIPT_TAIL_BYTES', 2048)
    transcript = tmp_path / 't.jsonl'
    filler = [_assistant({'type': 'text', 'text': 'x' * 500})] * 20
    _write_transcript(transcript, filler + [
        _assistant({'type': 'text', 'text': 'the end'})])
    raw = json.dumps({'session_id': 's', 'transcript_path': str(transcript)})
    assert claude_code.parse_stop_event(raw).last_message == 'the end'

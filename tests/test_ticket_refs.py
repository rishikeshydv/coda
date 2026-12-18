"""Tests for finding the tickets a session was actually handed."""

import json
import types

import pytest

from coda.adapters import claude_code
from coda.plan import resolver
from coda.plan.sources import tickets as ticket_source

_OPEN = ('# 01: Do a thing\n\n**Blocked by:** None\n\n'
         '**Status:** ready-for-agent\n\n- [ ] The thing works\n')


def _user(text):
    return {'type': 'user', 'message': {'content': text}}


def _tool(name, **call_input):
    return {'type': 'assistant', 'message': {'content': [
        {'type': 'tool_use', 'id': 'toolu_' + name, 'name': name,
         'input': call_input}]}}


def _result(tool_use_id, text):
    return {'type': 'user', 'message': {'content': [
        {'type': 'tool_result', 'tool_use_id': tool_use_id,
         'content': text}]}}


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv('CODA_CLAUDE_DIR', str(tmp_path / 'claude'))
    repo = tmp_path / 'repo'
    issues = repo / '.scratch' / 'feat' / 'issues'
    issues.mkdir(parents=True)
    for number in ('01-first', '02-second', '03-third'):
        (issues / f'{number}.md').write_text(_OPEN)

    def event(records):
        transcript = tmp_path / 't.jsonl'
        transcript.write_text(
            '\n'.join(json.dumps(r) for r in records) + '\n')
        return claude_code.StopEvent('s1', str(repo), False, '',
                                     str(transcript))

    return types.SimpleNamespace(repo=repo, issues=issues, event=event)


def _names(refs):
    return [path.rsplit('/', 1)[1] for path in refs.files]


def test_a_ticket_the_person_named_is_the_one_bound(world):
    event = world.event([_user('/implement .scratch/feat/issues/02-second.md')])
    assert _names(claude_code.read_ticket_refs(event)) == ['02-second.md']


def test_an_absolute_path_works_too(world):
    event = world.event([_user(f'do {world.issues}/03-third.md please')])
    assert _names(claude_code.read_ticket_refs(event)) == ['03-third.md']


def test_naming_the_feature_folder_binds_all_its_tickets(world):
    event = world.event([_user('implement everything in .scratch/feat')])
    assert _names(claude_code.read_ticket_refs(event)) == [
        '01-first.md', '02-second.md', '03-third.md']


def test_tickets_written_in_the_session_are_bound(world):
    path = str(world.issues / '01-first.md')
    event = world.event([_tool('Write', file_path=path)])
    assert _names(claude_code.read_ticket_refs(event)) == ['01-first.md']


def test_a_few_tickets_that_were_only_read_are_used_as_a_fallback(world):
    event = world.event([
        _tool('Read', file_path=str(world.issues / '01-first.md'))])
    assert _names(claude_code.read_ticket_refs(event)) == ['01-first.md']


def test_a_session_that_browsed_many_tickets_is_not_bound_to_them(world):
    for number in range(11):
        (world.issues / f'{number + 10}-extra.md').write_text(_OPEN)
    records = [_tool('Read', file_path=str(path))
               for path in sorted(world.issues.glob('*.md'))]
    assert claude_code.read_ticket_refs(world.event(records)).files == []


def test_naming_a_ticket_beats_having_read_others(world):
    event = world.event([
        _tool('Read', file_path=str(world.issues / '01-first.md')),
        _user('work on .scratch/feat/issues/03-third.md')])
    assert _names(claude_code.read_ticket_refs(event)) == ['03-third.md']


def test_a_path_that_does_not_exist_is_ignored(world):
    event = world.event([_user('see .scratch/feat/issues/99-nope.md')])
    assert claude_code.read_ticket_refs(event).files == []


def test_text_inside_a_tool_result_is_not_a_mention(world):
    event = world.event([_result(
        'toolu_x', 'ls says .scratch/feat/issues/01-first.md')])
    assert claude_code.read_ticket_refs(event).files == []


def test_issue_text_comes_from_the_transcript_not_the_network(world):
    event = world.event([
        _tool('Bash', command='gh issue view 12 --comments'),
        _result('toolu_Bash', 'title:\tX\nstate:\tOPEN\n\n- [ ] It works')])
    refs = claude_code.read_ticket_refs(event)
    assert [number for number, _ in refs.issues] == ['12']
    tickets = ticket_source.from_issues(refs.issues)
    assert tickets[0].path == 'github#12'
    assert 'It works' in tickets[0].text


def test_a_closed_issue_is_not_a_ticket():
    assert ticket_source.from_issues(
        [('7', 'title:\tX\nstate:\tCLOSED\n\nbody')]) == []


@pytest.mark.parametrize('status', [
    'Status: done', '**Status:** done', '**Status:** delivered',
    '**Status:** delivered, superseded by 07', 'Status: Resolved',
    '**Status:** decided'])
def test_finished_tickets_are_not_open(tmp_path, status):
    path = tmp_path / 't.md'
    path.write_text(f'# T\n\n{status}\n\n- [ ] x\n')
    assert ticket_source.load_files([str(path)]) == []


def test_a_ready_ticket_is_open(world):
    assert len(ticket_source.load_files(
        [str(world.issues / '01-first.md')])) == 1


def test_the_resolver_uses_the_tickets_the_session_was_handed(world):
    event = world.event([_user('implement .scratch/feat/issues/02-second.md')])
    resolution = resolver.resolve(event)
    assert [t.path.rsplit('/', 1)[1] for t in resolution.tickets] == [
        '02-second.md']
    assert not resolution.empty

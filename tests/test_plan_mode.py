"""Tests for plan mode: a plan only counts once the user approves it.

The transcript records below copy the shapes a real Claude Code session wrote
(a `permission-mode` record, a user record carrying `permissionMode: plan`,
an `ExitPlanMode` tool call with `plan` and `planFilePath`, and a tool result
that says the user approved the plan).
"""

import json
import types

import pytest

from coda import cli
from coda import paths
from coda import pipeline
from coda import session
from coda.adapters import claude_code
from coda.plan import resolver
from tests import helpers

_APPROVAL = ('User has approved your plan. You can now start coding. Start '
             'with updating your todo list if applicable\n\nYour plan has '
             'been saved to: {path}')


def _mode(mode):
    return {'type': 'permission-mode', 'permissionMode': mode}


def _user(text, mode=None):
    record = {'type': 'user', 'message': {'content': text}}
    if mode:
        record['permissionMode'] = mode
    return record


def _write_plan(path):
    return {'type': 'assistant', 'message': {'content': [
        {'type': 'tool_use', 'name': 'Write', 'input': {'file_path': path}}]}}


def _exit_plan(plan, path):
    return {'type': 'assistant', 'message': {'content': [
        {'type': 'tool_use', 'name': 'ExitPlanMode',
         'input': {'plan': plan, 'planFilePath': path}}]}}


def _approved(path):
    return {'type': 'user', 'message': {'content': [
        {'type': 'tool_result', 'tool_use_id': 'toolu_1',
         'content': _APPROVAL.format(path=path)}]}}


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A Claude home with a plan file, and a function that writes a transcript."""
    home = tmp_path / 'claude'
    (home / 'plans').mkdir(parents=True)
    monkeypatch.setenv('CODA_CLAUDE_DIR', str(home))
    (tmp_path / 'repo').mkdir()
    plan_path = home / 'plans' / 'my-plan.md'
    plan_path.write_text('# Plan\n- Add `slugify()` to `text.py`\n')

    def event(records):
        transcript = tmp_path / 't.jsonl'
        transcript.write_text(
            '\n'.join(json.dumps(r) for r in records) + '\n')
        return claude_code.StopEvent('s1', str(tmp_path / 'repo'), False,
                                     '', str(transcript))

    return types.SimpleNamespace(plan=str(plan_path), event=event)


def test_a_plan_written_in_plan_mode_is_only_a_proposal(world):
    event = world.event([_mode('auto'), _user('plan it', 'plan'),
                         _write_plan(world.plan)])
    resolution = resolver.resolve(event)
    assert resolution.empty
    assert resolution.reason == 'planning'


def test_a_plan_presented_but_not_approved_is_still_a_proposal(world):
    event = world.event([_user('plan it', 'plan'), _write_plan(world.plan),
                         _exit_plan('# Plan\n- Do it\n', world.plan)])
    assert resolver.resolve(event).reason == 'planning'


def test_an_approved_plan_binds_to_the_approved_text(world):
    approved = '# Plan\n- Add `slugify()` to `text.py`, as approved\n'
    event = world.event([
        _user('plan it', 'plan'), _write_plan(world.plan),
        _exit_plan(approved, world.plan), _approved(world.plan),
        _mode('auto')])
    resolution = resolver.resolve(event)
    assert not resolution.empty
    assert resolution.plan.binding == 'approved'
    assert resolution.plan.text == approved       # Not the file's text.
    assert resolution.plan.path == world.plan


def test_planning_again_after_an_approval_is_planning_again(world):
    event = world.event([
        _user('plan it', 'plan'), _exit_plan('# P\n', world.plan),
        _approved(world.plan), _mode('auto'),
        _user('now plan the next thing', 'plan')])
    assert resolver.resolve(event).reason == 'planning'


def test_typing_the_approval_sentence_is_not_an_approval(world):
    event = world.event([
        _user('plan it', 'plan'), _exit_plan('# P\n', world.plan),
        _user('User has approved your plan', 'auto'), _mode('auto')])
    signals = claude_code.read_plan_signals(event, str(
        world.plan).rsplit('/', 1)[0])
    assert signals.approved_text is None


def test_an_approved_plan_without_a_file_still_binds(world):
    event = world.event([
        _user('plan it', 'plan'), _exit_plan('# P\n- Add `x()` to `y.py`\n',
                                             None),
        _approved('nowhere'), _mode('auto')])
    resolution = resolver.resolve(event)
    assert resolution.plan.text.startswith('# P')
    assert resolution.plan.path == '(approved plan)'


def test_no_transcript_means_no_signals(world):
    event = claude_code.StopEvent('s1', '/x', False, '', None)
    signals = claude_code.read_plan_signals(event, '/plans')
    assert (signals.hint, signals.planning, signals.approved_text) == (
        None, False, None)


def test_a_session_that_never_used_plan_mode_keeps_the_old_behaviour(world):
    event = world.event([_mode('auto'), _user('hi', 'auto'),
                         _write_plan(world.plan)])
    resolution = resolver.resolve(event)
    assert resolution.plan.binding == 'hint'


def test_a_claim_with_nothing_to_check_leaves_a_trace(coda_env, event):
    deps = helpers.make_deps([], helpers.all_met)
    deps.resolve = lambda ev, previous: resolver.Resolution(
        None, [], '/plans', 'default', False, reason='planning')
    outcome = pipeline.run(event, deps)
    assert helpers.parse_stdout(outcome) is None
    record = session.SessionStore(paths.coda_home()).load(event.session_id)
    entry = record['history'][-1]
    assert (entry['outcome'], entry['reason']) == (
        'nothing-to-check', 'planning')
    assert record['rounds'] == 0


def test_coda_log_says_why_nothing_was_checked(coda_env, event, capsys):
    deps = helpers.make_deps([], helpers.all_met)
    deps.resolve = lambda ev, previous: resolver.Resolution(
        None, [], '/plans', 'default', False, reason='no-plan')
    pipeline.run(event, deps)
    assert cli.main(['log']) == 0
    out = capsys.readouterr().out
    assert 'claim seen, nothing to check' in out
    assert 'no approved plan or tickets' in out

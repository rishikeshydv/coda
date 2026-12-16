"""Tests for the safety envelope: caps, release, fail-open."""

import os
import subprocess
import time

import pytest

from coda import config as config_module
from coda import model
from coda import paths
from coda import pipeline
from coda import report
from coda import session
from tests import helpers

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_loop_is_capped_and_release_message_is_emitted_exactly_once(
        coda_env, event):
    deps = helpers.make_deps(helpers.make_items('add retry'), helpers.always_unmet)
    outcomes = [pipeline.run(event, deps) for _ in range(6)]
    decisions = [helpers.parse_stdout(o) for o in outcomes]

    for round_number in range(3):  # Rounds 1-3 send the agent back.
        assert decisions[round_number]['decision'] == 'block'
    assert 'decision' not in decisions[3]  # Round 4 releases the turn.
    assert 'add retry' in decisions[3]['systemMessage']
    assert decisions[4] is None and decisions[5] is None  # Then silence.
    messages = [d for d in decisions if d and 'decision' not in d]
    assert len(messages) == 1
    assert all(o.exit_code == 0 for o in outcomes)


def test_release_is_one_line(coda_env, event):
    deps = helpers.make_deps(helpers.make_items('a', 'b', 'c'), helpers.always_unmet)
    outcomes = [pipeline.run(event, deps) for _ in range(4)]
    line = helpers.parse_stdout(outcomes[3])['systemMessage']
    assert '\n' not in line
    assert all(text in line for text in ('a', 'b', 'c'))


def test_max_rounds_is_configurable(coda_env, event, monkeypatch):
    monkeypatch.setenv('CODA_MAX_ROUNDS', '1')
    deps = helpers.make_deps(helpers.make_items('x'), helpers.always_unmet)
    first, second = (pipeline.run(event, deps) for _ in range(2))
    assert helpers.parse_stdout(first)['decision'] == 'block'
    assert 'decision' not in helpers.parse_stdout(second)


def test_wall_clock_budget_releases_the_turn(coda_env, event, monkeypatch):
    monkeypatch.setenv('CODA_BUDGET_SECONDS', '0.5')

    def sleepy(items, context):
        time.sleep(0.3)
        return helpers.always_unmet(items, context)

    deps = helpers.make_deps(helpers.make_items('slow thing'), sleepy)
    first = pipeline.run(event, deps)
    second = pipeline.run(event, deps)
    assert helpers.parse_stdout(first)['decision'] == 'block'
    released = helpers.parse_stdout(second)
    assert 'decision' not in released
    assert 'time budget' in released['systemMessage']
    assert pipeline.run(event, deps).stdout == ''


def test_budget_exhausted_before_a_round_releases_without_running(
        coda_env, event, monkeypatch):
    monkeypatch.setenv('CODA_BUDGET_SECONDS', '0.5')
    store = session.SessionStore(paths.coda_home())
    store.update(event.session_id, lambda r: r.update(
        spent_seconds=5.0, last_unmet=['left over']))
    calls = []

    def engine(items, context):
        calls.append(1)
        return helpers.always_unmet(items, context)

    outcome = pipeline.run(event, helpers.make_deps(helpers.make_items('x'), engine))
    assert calls == []
    assert 'left over' in helpers.parse_stdout(outcome)['systemMessage']


def test_success_after_fix_is_silent_and_stays_silent(coda_env, event):
    state = {'fixed': False}

    def engine(items, context):
        return (helpers.all_met if state['fixed'] else helpers.always_unmet)(items, context)

    deps = helpers.make_deps(helpers.make_items('x'), engine)
    assert helpers.parse_stdout(pipeline.run(event, deps))['decision'] == 'block'
    state['fixed'] = True
    assert pipeline.run(event, deps).stdout == ''


def test_no_plan_is_silent(coda_env, event):
    from coda.plan import resolver
    empty = resolver.Resolution(None, [], '/plans', 'default', False)
    deps = pipeline.Deps(resolve=lambda e, p: empty)
    assert pipeline.run(event, deps).stdout == ''


@pytest.mark.parametrize('stage', [
    'config.load', 'store.load', 'resolve', 'extract', 'engine', 'report',
    'store.update', 'json.dumps',
])
def test_chaos_exception_at_every_boundary_exits_zero_and_is_logged(
        stage, coda_env, event, monkeypatch):
    marker = f'boom-{stage}'

    def boom(*args, **kwargs):
        raise RuntimeError(marker)

    deps = helpers.make_deps(helpers.make_items('x'), helpers.always_unmet)
    if stage == 'config.load':
        monkeypatch.setattr(config_module, 'load', boom)
    elif stage == 'store.load':
        monkeypatch.setattr(session.SessionStore, 'load', boom)
    elif stage == 'store.update':
        monkeypatch.setattr(session.SessionStore, 'update', boom)
    elif stage == 'report':
        monkeypatch.setattr(report, 'Report', boom)
    elif stage == 'json.dumps':
        monkeypatch.setattr(pipeline.json, 'dumps', boom)
    else:
        setattr(deps, stage, boom)

    outcome = pipeline.run(event, deps)

    assert outcome.exit_code == 0
    assert outcome.stdout == ''
    log = session.SessionStore(paths.coda_home()).log_path(event.session_id)
    with open(log) as log_file:
        text = log_file.read()
    assert marker in text and 'Traceback' in text


def test_exit2_mode_uses_stderr_and_code_2(coda_env, event, monkeypatch):
    monkeypatch.setenv('CODA_BLOCK_MODE', 'exit2')
    outcome = pipeline.run(event, helpers.make_deps(helpers.make_items('x'), helpers.always_unmet))
    assert outcome.exit_code == 2
    assert 'x' in outcome.stderr
    assert outcome.stdout == ''


def _hook(env_extra, stdin='{}', path=None):
    env = {**os.environ, **env_extra}
    if path:
        env['PATH'] = path
    return subprocess.run(
        [os.path.join(_ROOT, 'bin', 'coda-hook')], input=stdin, text=True,
        env=env, capture_output=True, timeout=30, check=False)


def test_python_interpreter_error_code_2_never_blocks(tmp_path):
    shim = tmp_path / 'shim'
    shim.mkdir()
    fake = shim / 'python3'
    fake.write_text('#!/bin/sh\nexit 2\n')
    fake.chmod(0o755)
    result = _hook({}, path=f'{shim}:/usr/bin:/bin')
    assert result.returncode == 0


def test_unusable_state_directory_still_exits_zero(tmp_path):
    blocker = tmp_path / 'file'
    blocker.write_text('x')
    payload = ('{"session_id": "s", "cwd": "%s", "last_assistant_message": '
               '"All done."}' % tmp_path)
    result = _hook({'CODA_HOME': str(blocker)}, stdin=payload)
    assert result.returncode == 0
    assert result.stdout == ''

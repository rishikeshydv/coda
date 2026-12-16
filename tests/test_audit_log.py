"""Tests for the per-session audit trail and `coda log`."""

import json
import os

from coda import cli
from coda import paths
from coda import pipeline
from coda import session
from tests import helpers


def _record(event):
    return session.SessionStore(paths.coda_home()).load(event.session_id)


def test_every_checked_claim_leaves_an_audit_entry(coda_env, event):
    deps = helpers.make_deps(helpers.make_items('add a', 'add b'), helpers.always_unmet)
    for _ in range(4):
        pipeline.run(event, deps)
    history = _record(event)['history']
    assert [h['outcome'] for h in history] == [
        'block', 'block', 'block', 'release']
    first = history[0]
    assert first['items'] == 2 and first['counts'] == {'unmet': 2}
    assert first['binding'] == 'hint'
    assert [b['id'] for b in first['blockers']] == ['p1', 'p2']
    assert first['blockers'][0]['observed'] == 'still missing'
    assert _record(event)['cwd'] == event.cwd


def test_a_successful_claim_is_recorded_as_silent(coda_env, event):
    pipeline.run(event, helpers.make_deps(helpers.make_items('x'), helpers.all_met))
    [entry] = _record(event)['history']
    assert entry['outcome'] == 'silent' and entry['blockers'] == []


def test_history_is_bounded(coda_env, event, monkeypatch):
    monkeypatch.setattr(pipeline, '_MAX_HISTORY', 3)
    deps = helpers.make_deps(helpers.make_items('x'), helpers.all_met)
    for _ in range(7):
        pipeline.run(event, deps)
    assert len(_record(event)['history']) == 3


def test_log_command_tells_the_story(coda_env, event, capsys):
    state = {'fixed': False}

    def engine(items, context):
        return (helpers.all_met if state['fixed'] else helpers.always_unmet)(items, context)

    deps = helpers.make_deps(helpers.make_items('add the thing'), engine)
    pipeline.run(event, deps)
    state['fixed'] = True
    pipeline.run(event, deps)
    assert cli.main(['log']) == 0
    out = capsys.readouterr().out
    assert 'session sess-1' in out
    assert 'found by: hint' in out
    assert 'claim -> BLOCK' in out and 'claim -> SILENT' in out
    assert '[p1] add the thing' in out
    assert 'still missing' in out


def test_log_command_with_no_sessions(coda_env, capsys):
    assert cli.main(['log']) == 0
    assert 'No sessions recorded' in capsys.readouterr().out


def test_log_command_skips_a_corrupt_record(coda_env, capsys):
    directory = os.path.join(paths.coda_home(), 'sessions')
    os.makedirs(directory)
    with open(os.path.join(directory, 'bad.json'), 'w') as bad:
        bad.write('{nope')
    assert cli.main(['log']) == 0


def test_old_records_without_history_still_load(coda_env, event):
    store = session.SessionStore(paths.coda_home())
    store.update(event.session_id, lambda r: r.pop('history'))
    assert store.load(event.session_id)['history'] == []
    assert json.dumps(store.load(event.session_id))

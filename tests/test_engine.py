"""Tests for the check engine and the `coda check` command."""

import os
import subprocess
import threading
import time
import types

from coda import checkers
from coda import config as config_module
from coda import engine
from coda import model

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _item(item_id, *kinds, confidence='explicit'):
    return model.PunchlistItem(item_id, f'text {item_id}', f'p.md:{item_id}',
                         confidence, [model.Check(k, {}) for k in kinds])


def _ctx(deadline=None, check_timeout=30.0):
    config = config_module.Config()
    config.check_timeout = check_timeout
    return model.CheckContext(root='.', config=config, deadline=deadline)


def _stub(monkeypatch, **behaviours):
    """Replaces checker modules with stubs: kind -> fn(check, item, ctx)."""
    modules = {kind: types.SimpleNamespace(check=fn)
               for kind, fn in behaviours.items()}
    monkeypatch.setattr(checkers, 'load', lambda kind: modules.get(kind))


def test_item_without_checks_is_uncheckable():
    item = model.PunchlistItem('p1', 'x', 'p.md:1', uncheckable_reason='vague')
    [verdict] = engine.run_checks([item], _ctx())
    assert (verdict.status, verdict.observed) == ('uncheckable', 'vague')


def test_one_crashing_checker_does_not_affect_the_others(monkeypatch,
                                                         tmp_path):
    monkeypatch.setenv('CODA_HOME', str(tmp_path))

    def boom(check, item, ctx):
        raise RuntimeError('kaboom')

    _stub(monkeypatch, artifact=lambda c, i, x: ('met', 'fine'),
          execution=boom, reachability=lambda c, i, x: ('unmet', 'dead'))
    verdicts = engine.run_checks(
        [_item('p1', 'artifact'), _item('p2', 'execution'),
         _item('p3', 'reachability')], _ctx())
    assert [v.status for v in verdicts] == ['met', 'error', 'unmet']
    assert 'kaboom' in verdicts[1].observed


def test_a_raising_checker_is_error_never_unmet(monkeypatch, tmp_path):
    monkeypatch.setenv('CODA_HOME', str(tmp_path))
    _stub(monkeypatch, artifact=lambda c, i, x: 1 / 0)
    [verdict] = engine.run_checks([_item('p1', 'artifact')], _ctx())
    assert verdict.status == 'error'


def test_a_timed_out_checker_is_error_and_does_not_hold_up_the_run(
        monkeypatch):
    _stub(monkeypatch, execution=lambda c, i, x: time.sleep(5) or ('met', ''),
          artifact=lambda c, i, x: ('met', 'quick'))
    start = time.monotonic()
    verdicts = engine.run_checks(
        [_item('p1', 'execution'), _item('p2', 'artifact')],
        _ctx(check_timeout=0.2))
    assert time.monotonic() - start < 2
    assert [v.status for v in verdicts] == ['error', 'met']
    assert 'timed out' in verdicts[0].observed


def test_checks_past_the_deadline_are_error(monkeypatch):
    _stub(monkeypatch, artifact=lambda c, i, x: ('met', ''))
    [verdict] = engine.run_checks([_item('p1', 'artifact')],
                                  _ctx(deadline=time.monotonic() - 1))
    assert verdict.status == 'error'
    assert 'budget' in verdict.observed


def test_cheapest_checks_start_first(monkeypatch):
    started = []
    lock = threading.Lock()

    def make(kind):
        def run(check, item, ctx):
            with lock:
                started.append(kind)
            return 'met', ''
        return run

    _stub(monkeypatch, **{k: make(k) for k in checkers.COST_ORDER})
    engine.run_checks([_item('p1', 'sensitivity'), _item('p2', 'execution'),
                       _item('p3', 'reachability'), _item('p4', 'artifact')],
                      _ctx())
    assert started == ['artifact', 'reachability', 'execution', 'sensitivity']


def test_checks_run_in_parallel(monkeypatch):
    _stub(monkeypatch, artifact=lambda c, i, x: time.sleep(0.3) or
          ('met', ''))
    start = time.monotonic()
    engine.run_checks([_item(f'p{n}', 'artifact') for n in range(4)], _ctx())
    assert time.monotonic() - start < 0.9


def test_unmet_beats_met_and_uncheckable_does_not_dilute_met(monkeypatch):
    _stub(monkeypatch, artifact=lambda c, i, x: ('met', 'exists'),
          reachability=lambda c, i, x: ('unmet', 'no callers'),
          sensitivity=lambda c, i, x: ('uncheckable', 'disabled'))
    verdicts = engine.run_checks(
        [_item('p1', 'artifact', 'reachability', 'sensitivity'),
         _item('p2', 'artifact', 'sensitivity')], _ctx())
    assert verdicts[0].status == 'unmet'
    assert 'no callers' in verdicts[0].observed
    assert verdicts[1].status == 'met'


def _advisory_item(item_id='p1'):
    return model.PunchlistItem(item_id, f'text {item_id}', 'p.md:1', 'explicit', [
        model.Check('artifact', {}),
        model.Check('reachability', {'advisory': True})])


def test_an_advisory_finding_never_makes_an_item_unmet(monkeypatch):
    _stub(monkeypatch, artifact=lambda c, i, x: ('met', 'exists'),
          reachability=lambda c, i, x: ('unmet', 'no callers'))
    [verdict] = engine.run_checks([_advisory_item()], _ctx())
    assert verdict.status == 'advisory'
    assert 'no callers' in verdict.observed
    assert 'does not block' in verdict.observed


def test_a_real_failure_still_beats_an_advisory_one(monkeypatch):
    _stub(monkeypatch, artifact=lambda c, i, x: ('unmet', 'file missing'),
          reachability=lambda c, i, x: ('unmet', 'no callers'))
    [verdict] = engine.run_checks([_advisory_item()], _ctx())
    assert verdict.status == 'unmet'
    assert 'file missing' in verdict.observed


def test_an_advisory_check_that_passes_leaves_the_item_met(monkeypatch):
    _stub(monkeypatch, artifact=lambda c, i, x: ('met', 'exists'),
          reachability=lambda c, i, x: ('met', 'used in a.py'))
    [verdict] = engine.run_checks([_advisory_item()], _ctx())
    assert verdict.status == 'met'


def test_strict_reachability_turns_the_advisory_back_into_a_block(monkeypatch):
    _stub(monkeypatch, artifact=lambda c, i, x: ('met', 'exists'),
          reachability=lambda c, i, x: ('unmet', 'no callers'))
    context = _ctx()
    context.config.strict_reachability = True
    [verdict] = engine.run_checks([_advisory_item()], context)
    assert verdict.status == 'unmet'


def test_unknown_checker_kind_is_uncheckable():
    [verdict] = engine.run_checks([_item('p1', 'telepathy')], _ctx())
    assert verdict.status == 'uncheckable'


def test_invalid_status_from_a_checker_is_an_error(monkeypatch, tmp_path):
    monkeypatch.setenv('CODA_HOME', str(tmp_path))
    _stub(monkeypatch, artifact=lambda c, i, x: ('banana', ''))
    [verdict] = engine.run_checks([_item('p1', 'artifact')], _ctx())
    assert verdict.status == 'error'


def test_coda_check_runs_the_pipeline_without_a_stop_event(tmp_path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / 'present.py').write_text('def here():\n    pass\n')
    plan = tmp_path / 'plan.md'
    plan.write_text('## Steps\n- Create `present.py`\n- Create `absent.py`\n')
    result = subprocess.run(
        [os.path.join(_ROOT, 'bin', 'coda'), 'check', '--cwd', str(repo),
         '--plan', str(plan)],
        capture_output=True, text=True, timeout=30, check=False)
    assert result.returncode == 1, result.stderr
    assert '[met] p1' in result.stdout
    assert '[unmet] p2' in result.stdout
    assert 'absent.py does not exist' in result.stdout
    assert '1 blocking item(s).' in result.stdout


def test_coda_check_with_nothing_to_resolve(tmp_path):
    env = {**os.environ, 'CODA_CLAUDE_DIR': str(tmp_path / 'claude')}
    result = subprocess.run(
        [os.path.join(_ROOT, 'bin', 'coda'), 'check', '--cwd',
         str(tmp_path)],
        capture_output=True, text=True, timeout=30, check=False, env=env)
    assert result.returncode == 0
    assert 'Nothing to check' in result.stdout

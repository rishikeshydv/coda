"""Tests for shadow mode: check everything, record it, change nothing."""

import json
import os
import subprocess
import time

import pytest

from coda import cli
from coda import config as config_module
from coda import paths
from coda import pipeline
from coda import session
from tests import e2e_driver
from tests import helpers

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _record(event):
    return session.SessionStore(paths.coda_home()).load(event.session_id)


@pytest.fixture
def shadow(monkeypatch):
    monkeypatch.setenv('CODA_MODE', 'shadow')


# --- configuration ----------------------------------------------------------

def test_enforce_is_the_default(tmp_path):
    assert config_module.load(str(tmp_path)).mode == 'enforce'


def test_mode_comes_from_the_settings_file_and_env_overrides_it(
        tmp_path, monkeypatch):
    (tmp_path / '.coda.json').write_text('{"mode": "shadow"}')
    assert config_module.load(str(tmp_path)).mode == 'shadow'
    monkeypatch.setenv('CODA_MODE', 'enforce')
    assert config_module.load(str(tmp_path)).mode == 'enforce'


@pytest.mark.parametrize('bad', ['', 'observe', 'SHADOW', 'off', '1'])
def test_an_invalid_mode_is_ignored_not_fatal(tmp_path, monkeypatch, bad):
    monkeypatch.setenv('CODA_MODE', bad)
    assert config_module.load(str(tmp_path)).mode == 'enforce'


# --- what shadow mode does --------------------------------------------------

def test_a_shadow_claim_says_nothing_and_blocks_nothing(coda_env, event,
                                                        shadow):
    outcome = pipeline.run(event, helpers.make_deps(helpers.make_items('add a', 'add b'),
                                            helpers.always_unmet))
    assert (outcome.stdout, outcome.stderr, outcome.exit_code) == ('', '', 0)


def test_a_shadow_claim_is_recorded_as_would_block(coda_env, event, shadow):
    pipeline.run(event, helpers.make_deps(helpers.make_items('add a', 'add b'), helpers.always_unmet))
    [entry] = _record(event)['history']
    assert entry['outcome'] == 'shadow-block'
    assert entry['mode'] == 'shadow'
    assert [b['id'] for b in entry['blockers']] == ['p1', 'p2']
    assert entry['blockers'][0]['observed'] == 'still missing'


def test_shadow_leaves_every_counter_alone(coda_env, event, shadow):
    deps = helpers.make_deps(helpers.make_items('add a'), helpers.always_unmet)
    for _ in range(6):
        pipeline.run(event, deps)
    record = _record(event)
    assert record['rounds'] == 0
    assert record['spent_seconds'] == 0
    assert record['released'] is False
    assert record['release_message_emitted'] is False
    assert record['last_unmet'] == [] and record['last_verdicts'] == {}


def test_shadow_never_releases_and_never_prints_a_release_line(
        coda_env, event, shadow):
    deps = helpers.make_deps(helpers.make_items('add a'), helpers.always_unmet)
    outputs = [pipeline.run(event, deps).stdout for _ in range(10)]
    assert outputs == [''] * 10
    assert all(e['outcome'] == 'shadow-block'
               for e in _record(event)['history'])


def test_shadow_does_not_consume_the_budget(coda_env, event, shadow,
                                            monkeypatch):
    monkeypatch.setenv('CODA_BUDGET_SECONDS', '0.2')

    def sleepy(items, context):
        time.sleep(0.3)
        return helpers.always_unmet(items, context)

    deps = helpers.make_deps(helpers.make_items('slow'), sleepy)
    for _ in range(3):
        assert pipeline.run(event, deps).stdout == ''
    assert _record(event)['spent_seconds'] == 0
    assert len(_record(event)['history']) == 3


def test_a_shadow_claim_with_everything_met_is_silent(coda_env, event, shadow):
    pipeline.run(event, helpers.make_deps(helpers.make_items('x'), helpers.all_met))
    [entry] = _record(event)['history']
    assert entry['outcome'] == 'silent' and entry['mode'] == 'shadow'


def test_shadow_respects_exit2_mode_by_still_saying_nothing(
        coda_env, event, shadow, monkeypatch):
    monkeypatch.setenv('CODA_BLOCK_MODE', 'exit2')
    outcome = pipeline.run(event, helpers.make_deps(helpers.make_items('x'), helpers.always_unmet))
    assert (outcome.stderr, outcome.exit_code) == ('', 0)


def test_a_failure_inside_shadow_mode_still_exits_zero(coda_env, event,
                                                       shadow):
    def boom(items, context):
        raise RuntimeError('engine exploded')

    outcome = pipeline.run(event, helpers.make_deps(helpers.make_items('x'), boom))
    assert (outcome.stdout, outcome.exit_code) == ('', 0)


# --- switching modes --------------------------------------------------------

def test_switching_from_shadow_to_enforce_starts_from_round_zero(
        coda_env, event, monkeypatch):
    deps = helpers.make_deps(helpers.make_items('add a'), helpers.always_unmet)
    monkeypatch.setenv('CODA_MODE', 'shadow')
    for _ in range(5):
        pipeline.run(event, deps)
    monkeypatch.delenv('CODA_MODE')
    first = pipeline.run(event, deps)
    assert helpers.parse_stdout(first)['decision'] == 'block'
    assert _record(event)['rounds'] == 1


def test_shadow_keeps_recording_after_an_enforce_release(
        coda_env, event, monkeypatch):
    deps = helpers.make_deps(helpers.make_items('add a'), helpers.always_unmet)
    for _ in range(4):
        pipeline.run(event, deps)  # Enforce: three blocks, then a release.
    assert _record(event)['released'] is True
    monkeypatch.setenv('CODA_MODE', 'shadow')
    assert pipeline.run(event, deps).stdout == ''
    assert _record(event)['history'][-1]['outcome'] == 'shadow-block'


# --- through the real hook, and what the person reads -----------------------

def test_the_real_hook_is_silent_in_shadow_mode(tmp_path):
    scenario = e2e_driver.Scenario(str(tmp_path))  # Nothing is built yet.
    result = scenario.stop(env={'CODA_MODE': 'shadow'})
    assert (result.returncode, result.stdout, result.stderr) == (0, '', '')
    enforced = scenario.stop(env={'CODA_MODE': 'enforce'})
    assert json.loads(enforced.stdout)['decision'] == 'block'


def test_coda_log_reports_shadow_sessions_in_plain_terms(tmp_path):
    scenario = e2e_driver.Scenario(str(tmp_path))
    scenario.stop(env={'CODA_MODE': 'shadow'})
    scenario.stop(env={'CODA_MODE': 'shadow'})
    result = subprocess.run(
        [os.path.join(_ROOT, 'bin', 'coda'), 'log', '--home', scenario.home],
        capture_output=True, text=True, timeout=30, check=False)
    assert result.returncode == 0, result.stderr
    assert 'nothing was sent to the agent' in result.stdout
    assert 'would have blocked 2 of 2 checked claims' in result.stdout
    assert 'would BLOCK (shadow)' in result.stdout
    assert 'sent back' not in result.stdout  # No rounds line in shadow.


def test_coda_doctor_shows_the_mode(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv('CODA_CLAUDE_DIR', str(tmp_path / 'claude'))
    assert cli.main(['doctor', '--cwd', str(tmp_path)]) == 0
    assert 'mode:            enforce' in capsys.readouterr().out
    monkeypatch.setenv('CODA_MODE', 'shadow')
    assert cli.main(['doctor', '--cwd', str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert 'mode:            shadow' in out
    assert 'never blocks or prints' in out

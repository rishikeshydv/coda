"""Tests for what Coda tells the person about itself, one line per turn."""

import json
import os
import subprocess

import pytest

from coda import cli
from coda import model
from coda import pipeline
from coda import session
from coda import telemetry
from coda.adapters import cursor
from coda.plan import resolver
from tests import helpers

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_HOOK = os.path.join(_ROOT, 'bin', 'coda-hook')


def _says(outcome):
    """The line shown to the person, or None if nothing was shown."""
    parsed = helpers.parse_stdout(outcome)
    if parsed is None:
        return None
    assert list(parsed) == ['systemMessage']   # Never a block, never extra.
    return parsed['systemMessage']


def _mixed(items, context):
    """An engine with one met, one uncheckable and one advisory verdict."""
    return [model.Verdict('p1', 'met', 'ok', 'artifact'),
            model.Verdict('p2', 'uncheckable', '', ''),
            model.Verdict('p3', 'advisory', 'note', 'reachability')]


# --- the setting ------------------------------------------------------------

def test_the_default_is_a_line_after_every_turn(tmp_path, monkeypatch):
    monkeypatch.delenv('CODA_TELEMETRY')
    assert telemetry.mode(str(tmp_path)) == 'all'


def test_the_environment_beats_the_settings_file(tmp_path, monkeypatch):
    (tmp_path / '.coda.json').write_text('{"telemetry": "claims"}')
    monkeypatch.delenv('CODA_TELEMETRY')
    assert telemetry.mode(str(tmp_path)) == 'claims'
    monkeypatch.setenv('CODA_TELEMETRY', 'OFF')
    assert telemetry.mode(str(tmp_path)) == 'off'


@pytest.mark.parametrize('bad', ['loud', '', '1', 'true'])
def test_an_invalid_value_falls_back_to_the_default(tmp_path, monkeypatch,
                                                    bad):
    monkeypatch.setenv('CODA_TELEMETRY', bad)
    assert telemetry.mode(str(tmp_path)) == 'all'


def test_a_corrupt_settings_file_is_ignored(tmp_path, monkeypatch):
    (tmp_path / '.coda.json').write_text('{not json')
    monkeypatch.delenv('CODA_TELEMETRY')
    assert telemetry.mode(str(tmp_path)) == 'all'


@pytest.mark.parametrize('setting, kind, shown', [
    ('all', telemetry.IDLE, True), ('all', telemetry.CLAIM, True),
    ('claims', telemetry.IDLE, False), ('claims', telemetry.CLAIM, True),
    ('off', telemetry.IDLE, False), ('off', telemetry.CLAIM, False)])
def test_which_turns_show_a_line(setting, kind, shown):
    assert telemetry.wants(setting, kind) is shown


# --- the words --------------------------------------------------------------

def test_the_result_line_says_what_was_checked_and_how_long():
    assert telemetry.checked_line(4, 0, 0, 0.42) == (
        'Coda: checked 4 items, all met in 0.4s.')
    assert telemetry.checked_line(1, 2, 1, 1.0) == (
        'Coda: checked 1 item, all met (2 could not be checked; 1 with a '
        'note) in 1.0s.')


def test_a_claim_where_nothing_could_be_verified_says_so():
    line = telemetry.checked_line(0, 3, 0, 0.1)
    assert 'nothing could be verified' in line and '3 could not' in line


def test_every_line_starts_with_coda_so_it_is_recognisable():
    for line in (telemetry.idle_line(), telemetry.released_line(),
                 telemetry.error_line(),
                 telemetry.nothing_to_check_line('planning'),
                 telemetry.nothing_to_check_line('no-plan'),
                 telemetry.checked_line(1, 0, 0, 0.0)):
        assert line.startswith('Coda: ')


# --- through the pipeline ---------------------------------------------------

@pytest.fixture
def loud(monkeypatch):
    monkeypatch.setenv('CODA_TELEMETRY', 'all')


def test_a_checked_claim_that_passes_says_so(coda_env, event, loud):
    deps = helpers.make_deps(helpers.make_items('a', 'b'), helpers.all_met)
    line = _says(pipeline.run(event, deps))
    assert line.startswith('Coda: checked 2 items, all met')


def test_counts_cover_met_uncheckable_and_noted_items(coda_env, event, loud):
    deps = helpers.make_deps(helpers.make_items('a', 'b', 'c'), _mixed)
    line = _says(pipeline.run(event, deps))
    assert 'checked 1 item, all met' in line
    assert '1 could not be checked' in line and '1 with a note' in line


def test_claims_mode_shows_a_checked_claim_and_off_does_not(
        coda_env, event, monkeypatch):
    deps = helpers.make_deps(helpers.make_items('a'), helpers.all_met)
    monkeypatch.setenv('CODA_TELEMETRY', 'claims')
    assert _says(pipeline.run(event, deps)).startswith('Coda: checked 1 item')
    monkeypatch.setenv('CODA_TELEMETRY', 'off')
    assert _says(pipeline.run(event, deps)) is None


@pytest.mark.parametrize('reason, fragment', [
    ('planning', 'still in plan mode'), ('no-plan', 'no approved plan')])
def test_a_claim_with_nothing_to_check_says_why(coda_env, event, loud, reason,
                                                fragment):
    deps = helpers.make_deps([], helpers.all_met)
    deps.resolve = lambda ev, previous: resolver.Resolution(
        None, [], '/plans', 'default', False, reason=reason)
    assert fragment in _says(pipeline.run(event, deps))


def test_a_block_is_unchanged_and_carries_no_result_line(coda_env, event,
                                                         loud):
    deps = helpers.make_deps(helpers.make_items('Add `x()` to `y.py`'),
                             helpers.always_unmet)
    out = helpers.parse_stdout(pipeline.run(event, deps))
    assert out['decision'] == 'block'
    assert out['systemMessage'].startswith('Coda sent the agent back')


def test_a_session_that_already_released_says_so(coda_env, event, loud,
                                                 monkeypatch):
    monkeypatch.setenv('CODA_MAX_ROUNDS', '1')
    deps = helpers.make_deps(helpers.make_items('Add `x()` to `y.py`'),
                             helpers.always_unmet)
    pipeline.run(event, deps)          # Round 1: block.
    pipeline.run(event, deps)          # Over the cap: release.
    assert 'already stopped' in _says(pipeline.run(event, deps))


def test_an_internal_error_is_announced_and_never_blocks(coda_env, event,
                                                         loud):
    def boom(items, context):
        raise RuntimeError('bug')

    deps = helpers.make_deps(helpers.make_items('a'), boom)
    line = _says(pipeline.run(event, deps))
    assert 'internal problem' in line and 'agent was not affected' in line


def test_an_internal_error_stays_quiet_when_telemetry_is_off(
        coda_env, event, monkeypatch):
    monkeypatch.setenv('CODA_TELEMETRY', 'off')

    def boom(items, context):
        raise RuntimeError('bug')

    deps = helpers.make_deps(helpers.make_items('a'), boom)
    assert _says(pipeline.run(event, deps)) is None


@pytest.mark.parametrize('setting', ['all', 'claims', 'off'])
def test_shadow_mode_stays_silent_in_every_setting(coda_env, event,
                                                   monkeypatch, setting):
    monkeypatch.setenv('CODA_MODE', 'shadow')
    monkeypatch.setenv('CODA_TELEMETRY', setting)
    deps = helpers.make_deps(helpers.make_items('a'), helpers.all_met)
    assert _says(pipeline.run(event, deps)) is None
    deps.resolve = lambda ev, previous: resolver.Resolution(
        None, [], '/plans', 'default', False, reason='no-plan')
    assert _says(pipeline.run(event, deps)) is None


def test_a_model_note_joins_the_result_line_and_is_not_repeated(
        coda_env, event, loud):
    items = helpers.make_items('Reports are named well',
                               confidence='derived')

    def judge(its, verdicts, context, cache):
        return [model.Verdict(v.item_id, 'advisory',
                              'model opinion (it can be wrong): no', 'judge')
                for v in verdicts]

    def deps():
        built = helpers.make_deps(items, helpers.all_met)
        built.judge = judge
        return built

    first = _says(pipeline.run(event, deps()))
    assert first.startswith('Coda: checked') and "model's opinion" in first
    second = _says(pipeline.run(event, deps()))
    assert second.startswith('Coda: checked')
    assert "model's opinion" not in second


# --- the hook entry point ---------------------------------------------------

def _stop(tmp_path, message, **env):
    payload = json.dumps({'session_id': 's', 'cwd': str(tmp_path),
                          'hook_event_name': 'Stop',
                          'last_assistant_message': message})
    return subprocess.run(
        [_HOOK], input=payload, text=True, capture_output=True, timeout=60,
        check=False, env={**os.environ, 'CODA_HOME': str(tmp_path / 'home'),
                          **env})


def test_a_turn_with_no_claim_still_says_coda_ran(tmp_path):
    result = _stop(tmp_path, 'Working on it.', CODA_TELEMETRY='all')
    assert result.returncode == 0 and result.stderr == ''
    assert json.loads(result.stdout) == {
        'systemMessage': telemetry.idle_line()}


@pytest.mark.parametrize('setting', ['claims', 'off'])
def test_a_turn_with_no_claim_is_silent_in_quieter_modes(tmp_path, setting):
    result = _stop(tmp_path, 'Working on it.', CODA_TELEMETRY=setting)
    assert (result.returncode, result.stdout, result.stderr) == (0, '', '')


def test_the_project_file_can_turn_the_idle_line_off(tmp_path):
    (tmp_path / '.coda.json').write_text('{"telemetry": "off"}')
    env = {k: v for k, v in os.environ.items() if k != 'CODA_TELEMETRY'}
    payload = json.dumps({'session_id': 's', 'cwd': str(tmp_path),
                          'last_assistant_message': 'Working on it.'})
    result = subprocess.run([_HOOK], input=payload, text=True,
                            capture_output=True, timeout=60, check=False,
                            env={**env, 'CODA_HOME': str(tmp_path / 'home')})
    assert result.stdout == ''


def test_a_claim_through_the_launcher_ends_in_a_line(tmp_path):
    result = _stop(tmp_path, "I've fixed it. All tests pass.",
                   CODA_TELEMETRY='all')
    assert result.returncode == 0
    assert 'no approved plan or tickets' in json.loads(
        result.stdout)['systemMessage']


# --- registration and doctor ------------------------------------------------

def test_the_plugin_hook_has_a_spinner_label():
    path = os.path.join(_ROOT, 'hooks', 'hooks.json')
    with open(path, encoding='utf-8') as hooks_file:
        handler = json.load(hooks_file)['hooks']['Stop'][0]['hooks'][0]
    assert handler['statusMessage'] == telemetry.STATUS_MESSAGE
    assert handler['statusMessage'].startswith('Coda')


def test_other_hosts_get_the_same_label(tmp_path):
    cursor.install(str(tmp_path), '/opt/coda/bin/coda-hook')
    data = json.loads((tmp_path / '.claude' / 'settings.json').read_text())
    assert data['hooks']['Stop'][0]['hooks'][0]['statusMessage'] == (
        telemetry.STATUS_MESSAGE)


def test_doctor_shows_the_telemetry_setting(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv('CODA_CLAUDE_DIR', str(tmp_path / 'claude'))
    monkeypatch.setenv('CODA_TELEMETRY', 'claims')
    assert cli.main(['doctor', '--cwd', str(tmp_path)]) == 0
    assert 'telemetry:       claims' in capsys.readouterr().out


def test_coda_log_is_not_disturbed(coda_env, event, loud, capsys):
    deps = helpers.make_deps(helpers.make_items('a'), helpers.all_met)
    pipeline.run(event, deps)
    record = session.SessionStore(
        os.environ['CODA_HOME']).load(event.session_id)
    assert record['history'][-1]['outcome'] == 'silent'

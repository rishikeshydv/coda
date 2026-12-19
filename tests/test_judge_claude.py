"""Tests for asking the person's own Claude Code (`claude -p`) to judge.

No test runs the real `claude` command: `subprocess.run` is replaced, so these
check exactly what Coda would run and how it reads the answer.
"""

import json
import os
import subprocess
import types

import pytest

from coda import cli
from coda import config as config_module
from coda import judge
from coda import model
from coda import pipeline
from tests import helpers

_BODY = {'model': 'claude-haiku-5-5', 'max_tokens': 800,
         'system': 'You are a reviewer.',
         'messages': [{'role': 'user', 'content': 'Criteria: p1: x\n<diff>d'}]}


def _reply(*results):
    return {'content': [{'type': 'text',
                         'text': json.dumps({'results': list(results)})}]}


@pytest.fixture
def fake_claude(monkeypatch):
    """Replaces subprocess.run; records the call and returns what is queued."""
    calls = []
    queued = {'stdout': json.dumps({'result': 'ok', 'is_error': False}),
              'returncode': 0, 'raises': None}

    def run(argv, **kwargs):
        calls.append(types.SimpleNamespace(argv=argv, **kwargs))
        if queued['raises']:
            raise queued['raises']
        return types.SimpleNamespace(stdout=queued['stdout'], stderr='',
                                     returncode=queued['returncode'])

    monkeypatch.setattr(judge.subprocess, 'run', run)
    return types.SimpleNamespace(calls=calls, queued=queued)


# --- the setting ------------------------------------------------------------

@pytest.mark.parametrize('value, expected', [
    ('auto', 'auto'), ('claude', 'claude'), ('API', 'api'), ('off', 'off'),
    (True, 'auto'), ('true', 'auto'), (False, 'off'), ('false', 'off'),
    ('0', 'off'), ('', 'off'), ('banana', 'auto'), (None, 'off')])
def test_the_setting_is_normalised(value, expected):
    assert judge.setting(value) == expected


def test_the_judge_is_on_by_default():
    assert config_module.Config().judge == 'auto'


# --- choosing how to ask ----------------------------------------------------

def _which(found):
    return lambda name: '/usr/local/bin/claude' if found else None


def test_auto_uses_the_persons_own_claude_when_it_is_installed(
        tmp_path, monkeypatch):
    monkeypatch.setattr(judge.shutil, 'which', _which(True))
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-ant-x')   # Even with a key.
    assert judge.resolve('auto', str(tmp_path)) == 'claude'


def test_auto_falls_back_to_the_api_when_claude_is_missing(tmp_path,
                                                           monkeypatch):
    monkeypatch.setattr(judge.shutil, 'which', _which(False))
    assert judge.resolve('auto', str(tmp_path)) is None
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-ant-x')
    assert judge.resolve('auto', str(tmp_path)) == 'api'


@pytest.mark.parametrize('claude_installed, key, setting, expected', [
    (True, True, 'claude', 'claude'), (False, True, 'claude', None),
    (True, True, 'api', 'api'), (True, False, 'api', None),
    (True, True, 'off', None), (False, False, 'auto', None)])
def test_an_explicit_choice_is_respected(tmp_path, monkeypatch,
                                         claude_installed, key, setting,
                                         expected):
    monkeypatch.setattr(judge.shutil, 'which', _which(claude_installed))
    if key:
        monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-ant-x')
    assert judge.resolve(setting, str(tmp_path)) == expected


def test_a_nested_run_never_judges(tmp_path, monkeypatch):
    monkeypatch.setattr(judge.shutil, 'which', _which(True))
    monkeypatch.setenv(judge.GUARD_ENV, '1')
    assert judge.resolve('auto', str(tmp_path)) is None


def test_doctor_says_what_the_judge_will_do(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(judge.shutil, 'which', _which(True))
    monkeypatch.setenv('CODA_JUDGE', 'auto')
    assert cli.main(['doctor', '--cwd', str(tmp_path)]) == 0
    assert 'asks Claude Code, using your login' in capsys.readouterr().out
    monkeypatch.setenv('CODA_JUDGE', 'off')
    cli.main(['doctor', '--cwd', str(tmp_path)])
    assert 'judge:           off' in capsys.readouterr().out


# --- exactly what is run ----------------------------------------------------

def test_the_nested_run_is_slim_guarded_and_keeps_the_diff_off_the_command_line(
        fake_claude, tmp_path):
    fake_claude.queued['stdout'] = json.dumps(
        {'result': 'the answer', 'is_error': False})
    reply = judge._claude_transport(_BODY, '', 30.0)
    call = fake_claude.calls[0]
    argv = call.argv
    assert argv[:2] == ['claude', '-p']
    assert argv[argv.index('--model') + 1] == 'claude-haiku-5-5'
    assert argv[argv.index('--tools') + 1] == ''              # No tools.
    for flag in ('--disable-slash-commands', '--strict-mcp-config',
                 '--no-session-persistence'):
        assert flag in argv
    assert argv[argv.index('--setting-sources') + 1] == 'project'
    assert argv[argv.index('--system-prompt') + 1] == 'You are a reviewer.'
    assert json.loads(argv[argv.index('--settings') + 1]) == {
        'disableAllHooks': True}
    assert '--max-budget-usd' in argv
    assert call.input == _BODY['messages'][0]['content']       # On stdin...
    assert not any('<diff>' in part for part in argv)          # ...not argv.
    assert call.env[judge.GUARD_ENV] == '1'                    # Guarded.
    assert call.timeout == 30.0
    assert os.path.basename(call.cwd) == 'coda-judge'          # Empty folder.
    assert reply == {'content': [{'type': 'text', 'text': 'the answer'}]}


def test_the_run_does_not_start_in_the_project(fake_claude, tmp_path):
    judge._claude_transport(_BODY, '', 30.0)
    assert not fake_claude.calls[0].cwd.startswith(str(tmp_path))


@pytest.mark.parametrize('failure, fragment', [
    (subprocess.TimeoutExpired('claude', 30), 'timed out'),
    (FileNotFoundError('claude'), 'could not be started'),
])
def test_a_command_that_cannot_run_is_a_clear_error(fake_claude, failure,
                                                    fragment):
    fake_claude.queued['raises'] = failure
    with pytest.raises(RuntimeError, match=fragment):
        judge._claude_transport(_BODY, '', 5.0)


def test_a_reported_error_is_surfaced(fake_claude):
    fake_claude.queued['stdout'] = json.dumps(
        {'result': 'Not logged in. Please run /login', 'is_error': True})
    with pytest.raises(RuntimeError, match='Not logged in'):
        judge._claude_transport(_BODY, '', 5.0)


def test_garbage_output_is_a_clear_error(fake_claude):
    fake_claude.queued['stdout'] = 'not json'
    fake_claude.queued['returncode'] = 1
    with pytest.raises(RuntimeError, match='without a reply'):
        judge._claude_transport(_BODY, '', 5.0)


# --- through run(): opinions and plain-language notes ------------------------

def _context(root):
    config = config_module.Config()
    config.judge = 'claude'
    return model.CheckContext(root=str(root), config=config)


@pytest.fixture
def repo(coda_env):
    """A git repository with an uncommitted change (see test_judge)."""
    root = coda_env / 'repo'
    for args in (['init', '-q'], ['config', 'user.email', 'a@b.c'],
                 ['config', 'user.name', 'T']):
        subprocess.run(['git', *args], cwd=root, check=True,
                       capture_output=True)
    (root / 'a.py').write_text('X = 1\n')
    subprocess.run(['git', 'add', '.'], cwd=root, check=True,
                   capture_output=True)
    subprocess.run(['git', 'commit', '-q', '-m', 'i'], cwd=root, check=True,
                   capture_output=True)
    (root / 'a.py').write_text('X = 2\n')
    return root


def _criteria(n=3):
    items = [model.PunchlistItem(f'p{i}', f'Behaviour {i}', 'p.md:1')
             for i in range(1, n + 1)]
    verdicts = [model.Verdict(f'p{i}', 'uncheckable') for i in range(1, n + 1)]
    return items, verdicts


def test_every_reviewed_criterion_carries_the_models_read(repo, monkeypatch):
    monkeypatch.setattr(judge.shutil, 'which', _which(True))
    items, verdicts = _criteria()

    def post(body, key, timeout):
        return _reply({'id': 'p1', 'verdict': 'met', 'reason': 'seen'},
                      {'id': 'p2', 'verdict': 'unmet', 'reason': 'not seen'},
                      {'id': 'p3', 'verdict': 'unclear', 'reason': '?'})

    result = judge.run(items, verdicts, _context(repo), post=post)
    by_id = {v.item_id: v for v in result}
    assert [by_id[f'p{i}'].opinion for i in (1, 2, 3)] == [
        'met', 'unmet', 'unclear']
    assert [by_id[f'p{i}'].status for i in (1, 2, 3)] == [
        'uncheckable', 'advisory', 'uncheckable']   # Only unmet is flagged.
    assert all(v.check_kind == 'judge' for v in result)
    assert all('model opinion (it can be wrong)' in v.observed
               for v in result)


def test_an_opinion_never_makes_a_verdict_blocking(repo, monkeypatch):
    monkeypatch.setattr(judge.shutil, 'which', _which(True))
    items, verdicts = _criteria(1)
    result = judge.run(items, verdicts, _context(repo), post=lambda *a: _reply(
        {'id': 'p1', 'verdict': 'unmet', 'reason': 'x'}))
    assert result[0].status == 'advisory'          # Never 'unmet'.


@pytest.mark.parametrize('error, fragment', [
    ('claude reported an error: Not logged in', "you're not logged in"),
    ('claude timed out', 'it timed out'),
    ('claude could not be started', "it couldn't be started"),
    ('something odd', 'details are in errors.log'),
])
def test_a_failure_becomes_a_plain_sentence_for_the_person(
        repo, monkeypatch, error, fragment):
    monkeypatch.setattr(judge.shutil, 'which', _which(True))
    items, verdicts = _criteria(1)

    def post(*_):
        raise RuntimeError(error)

    context = _context(repo)
    result = judge.run(items, verdicts, context, post=post)
    assert result == verdicts                       # Nothing changed.
    assert len(context.notes) == 1
    assert context.notes[0].startswith("Coda couldn't ask Claude")
    assert fragment in context.notes[0]


def test_nothing_is_asked_when_there_is_nothing_to_judge(repo, monkeypatch):
    monkeypatch.setattr(judge.shutil, 'which', _which(True))

    def post(*_):
        raise AssertionError('asked with nothing to ask')

    items = [model.PunchlistItem('p1', 'Add `x()`', 'p.md:1',
                                 checks=[model.Check('artifact', {})])]
    verdicts = [model.Verdict('p1', 'met')]
    context = _context(repo)
    assert judge.run(items, verdicts, context, post=post) == verdicts
    assert context.notes == []


def test_more_criteria_than_the_cap_are_not_all_sent(repo, monkeypatch):
    monkeypatch.setattr(judge.shutil, 'which', _which(True))
    items, verdicts = _criteria(judge.MAX_CRITERIA + 5)
    sent = []

    def post(body, key, timeout):
        sent.append(body['messages'][0]['content'])
        return _reply()

    judge.run(items, verdicts, _context(repo), post=post)
    assert f'p{judge.MAX_CRITERIA}:' in sent[0]
    assert f'p{judge.MAX_CRITERIA + 1}:' not in sent[0]


# --- the recursion guard ----------------------------------------------------

_HOOK = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), 'bin', 'coda-hook')


def test_the_hook_does_nothing_inside_coda_own_nested_run(tmp_path):
    payload = json.dumps({
        'session_id': 's', 'cwd': str(tmp_path), 'hook_event_name': 'Stop',
        'last_assistant_message': "I've fixed it. All tests pass."})
    result = subprocess.run(
        [_HOOK], input=payload, text=True, capture_output=True, timeout=60,
        check=False, env={**os.environ, 'CODA_NESTED': '1',
                          'CODA_TELEMETRY': 'all',
                          'CODA_HOME': str(tmp_path / 'home'),
                          'CODA_CLAUDE_DIR': str(tmp_path / 'claude')})
    assert (result.returncode, result.stdout, result.stderr) == (0, '', '')
    assert not (tmp_path / 'home').exists()          # Not even a record.


# --- end to end through the pipeline ---------------------------------------

def test_the_summary_shows_what_claude_thought(repo, coda_env, event,
                                               monkeypatch):
    monkeypatch.setattr(judge.shutil, 'which', _which(True))
    monkeypatch.setenv('CODA_TELEMETRY', 'all')
    monkeypatch.setenv('CODA_JUDGE', 'claude')
    items = helpers.make_items('Behaviour one', 'Behaviour two',
                               confidence='derived')
    deps = helpers.make_deps(items, helpers.all_met)
    deps.judge = lambda its, vs, ctx, cache: judge.run(
        its, [model.Verdict(v.item_id, 'uncheckable') for v in vs], ctx,
        cache, post=lambda *a: _reply(
            {'id': 'p1', 'verdict': 'met', 'reason': 'ok'},
            {'id': 'p2', 'verdict': 'unmet', 'reason': 'created_at is never '
                                                       'set'}))
    event.cwd = str(repo)
    message = helpers.parse_stdout(pipeline.run(event, deps))['systemMessage']
    assert 'Claude read the changes for 2 descriptive items: 1 looks done.' in (
        message)
    assert "Doesn't look done: Behaviour two (created_at is never set)" in (
        message)
    assert 'decision' not in message


def test_if_claude_cannot_be_asked_the_person_is_told_why(
        repo, coda_env, event, monkeypatch):
    monkeypatch.setattr(judge.shutil, 'which', _which(True))
    monkeypatch.setenv('CODA_TELEMETRY', 'all')
    monkeypatch.setenv('CODA_JUDGE', 'claude')
    items = helpers.make_items('Behaviour one', confidence='derived')
    deps = helpers.make_deps(items, helpers.all_met)

    def post(*_):
        raise RuntimeError('claude reported an error: Not logged in')

    deps.judge = lambda its, vs, ctx, cache: judge.run(
        its, [model.Verdict(v.item_id, 'uncheckable') for v in vs], ctx,
        cache, post=post)
    event.cwd = str(repo)
    message = helpers.parse_stdout(pipeline.run(event, deps))['systemMessage']
    assert "Coda couldn't ask Claude to read the changes (you're not logged " \
           'in).' in message

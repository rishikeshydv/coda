"""Tests for the advisory model judge. No test touches the network."""

import json
import subprocess

import pytest

from coda import cli
from coda import config as config_module
from coda import diff
from coda import judge
from coda import model
from coda import paths
from coda import pipeline
from coda import report as report_module
from coda import session
from tests import helpers

_KEY = 'sk-ant-test-key-do-not-log'


def _reply(*results):
    return {'content': [{'type': 'text',
                         'text': json.dumps({'results': list(results)})}]}


def _git(root, *args):
    subprocess.run(['git', *args], cwd=root, check=True,
                   capture_output=True, text=True)


@pytest.fixture
def repo(coda_env):
    """A git repository with one committed file and an uncommitted change."""
    root = coda_env / 'repo'
    _git(root, 'init', '-q')
    _git(root, 'config', 'user.email', 'a@b.c')
    _git(root, 'config', 'user.name', 'T')
    (root / 'report.py').write_text('NAME = "old"\n')
    _git(root, 'add', '.')
    _git(root, 'commit', '-q', '-m', 'init')
    (root / 'report.py').write_text('NAME = "new"\n')
    return root


def _context(root, **settings):
    config = config_module.Config()
    config.judge = 'api'      # Explicit: `auto` would find the real `claude`.
    for name, value in settings.items():
        setattr(config, name, value)
    return model.CheckContext(root=str(root), config=config)


def _criterion():
    return model.PunchlistItem('p1', 'Reports are named by what they are',
                               'p.md:1')


def _uncheckable():
    return [model.Verdict('p1', 'uncheckable', 'no check', '')]


# --- the key ----------------------------------------------------------------

def test_parse_env_reads_plain_quoted_and_exported_lines():
    text = ('# comment\n\nA=1\nB="two"\nexport C=\'three\'\nbad line\n'
            'D = spaced \n')
    assert judge.parse_env(text) == {'A': '1', 'B': 'two', 'C': 'three',
                                     'D': 'spaced'}


def test_the_environment_beats_a_dotenv_file(coda_env, monkeypatch):
    (coda_env / 'repo' / '.env').write_text('ANTHROPIC_API_KEY=from-file\n')
    monkeypatch.setenv('ANTHROPIC_API_KEY', _KEY)
    assert judge.api_key(str(coda_env / 'repo')) == _KEY


def test_the_project_dotenv_is_used_then_codas_home(coda_env):
    assert judge.api_key(str(coda_env / 'repo')) is None
    home = coda_env / 'home'
    home.mkdir(exist_ok=True)
    (home / '.env').write_text('ANTHROPIC_API_KEY=from-home\n')
    assert judge.api_key(str(coda_env / 'repo')) == 'from-home'
    (coda_env / 'repo' / '.env').write_text('ANTHROPIC_API_KEY=from-project\n')
    assert judge.api_key(str(coda_env / 'repo')) == 'from-project'


# --- reading the reply ------------------------------------------------------

def test_a_valid_reply_is_parsed():
    reply = _reply({'id': 'p1', 'verdict': 'unmet', 'reason': 'no rename'})
    assert judge.parse_reply(reply, ['p1']) == {
        'p1': {'verdict': 'unmet', 'reason': 'no rename'}}


def test_json_wrapped_in_chatter_is_still_read():
    body = json.dumps(
        {'results': [{'id': 'p1', 'verdict': 'met', 'reason': 'ok'}]})
    reply = {'content': [{'type': 'text',
                          'text': f'Sure!\n```json\n{body}\n```'}]}
    assert judge.parse_reply(reply, ['p1'])['p1']['verdict'] == 'met'


@pytest.mark.parametrize('reply', [
    {}, {'content': []}, {'content': [{'type': 'text', 'text': 'no json'}]},
    {'content': [{'type': 'text', 'text': '{not json}'}]},
    _reply({'id': 'zzz', 'verdict': 'unmet', 'reason': 'x'}),   # Unknown id.
    _reply({'id': 'p1', 'verdict': 'maybe', 'reason': 'x'}),    # Bad verdict.
    _reply('not a dict'),
])
def test_anything_malformed_is_dropped_not_guessed(reply):
    assert judge.parse_reply(reply, ['p1']) == {}


# --- running it -------------------------------------------------------------

def test_an_unmet_opinion_becomes_an_advisory_verdict_never_a_blocker(
        repo, monkeypatch):
    monkeypatch.setenv('ANTHROPIC_API_KEY', _KEY)
    sent = []

    def post(body, key, timeout):
        sent.append((body, key, timeout))
        return _reply({'id': 'p1', 'verdict': 'unmet',
                       'reason': 'the report is still called x'})

    verdicts = judge.run([_criterion()], _uncheckable(), _context(repo),
                         post=post)
    assert [v.status for v in verdicts] == ['advisory']
    assert verdicts[0].check_kind == 'judge'
    assert 'model opinion' in verdicts[0].observed
    assert 'can be wrong' in verdicts[0].observed
    content = sent[0][0]['messages'][0]['content']
    assert 'Reports are named by what they are' in content
    assert 'NAME = "new"' in content                # The diff was sent.
    assert _KEY not in json.dumps(sent[0][0])       # The key is not in it.
    assert sent[0][2] <= judge.CALL_TIMEOUT_SECONDS


def test_met_and_unclear_opinions_leave_the_verdict_alone(repo, monkeypatch):
    monkeypatch.setenv('ANTHROPIC_API_KEY', _KEY)
    for verdict in ('met', 'unclear'):
        def post(body, key, timeout, verdict=verdict):
            return _reply({'id': 'p1', 'verdict': verdict, 'reason': 'x'})

        result = judge.run([_criterion()], _uncheckable(), _context(repo),
                           post=post)
        assert [v.status for v in result] == ['uncheckable']


def test_the_judge_never_produces_a_blocking_status(repo, monkeypatch):
    monkeypatch.setenv('ANTHROPIC_API_KEY', _KEY)
    for verdict in ('met', 'unmet', 'unclear'):
        def post(body, key, timeout, verdict=verdict):
            return _reply({'id': 'p1', 'verdict': verdict, 'reason': 'x'})

        result = judge.run([_criterion()], _uncheckable(), _context(repo),
                           post=post)
        assert all(v.status in ('uncheckable', 'advisory') for v in result)


def test_it_does_nothing_when_off(repo, monkeypatch):
    monkeypatch.setenv('ANTHROPIC_API_KEY', _KEY)

    def post(*_):
        raise AssertionError('called while off')

    result = judge.run([_criterion()], _uncheckable(),
                       _context(repo, judge=False), post=post)
    assert result == _uncheckable()


def test_it_does_nothing_without_a_key(repo):
    def post(*_):
        raise AssertionError('called without a key')

    assert judge.run([_criterion()], _uncheckable(), _context(repo),
                     post=post) == _uncheckable()


def test_it_only_asks_about_criteria_nothing_else_checked(repo, monkeypatch):
    monkeypatch.setenv('ANTHROPIC_API_KEY', _KEY)
    checked = model.PunchlistItem('p2', 'Add `x()` to `y.py`', 'p.md:2',
                                  checks=[model.Check('artifact', {})])
    items = [_criterion(), checked]
    verdicts = [model.Verdict('p1', 'uncheckable', '', ''),
                model.Verdict('p2', 'unmet', 'missing', 'artifact')]
    asked = []

    def post(body, key, timeout):
        asked.append(json.dumps(body))
        return _reply()

    judge.run(items, verdicts, _context(repo), post=post)
    assert 'p1:' in asked[0] and 'p2:' not in asked[0]


def test_nothing_is_asked_when_there_is_no_diff(coda_env, monkeypatch):
    monkeypatch.setenv('ANTHROPIC_API_KEY', _KEY)
    root = coda_env / 'repo'
    _git(root, 'init', '-q')

    def post(*_):
        raise AssertionError('asked about an empty diff')

    assert judge.run([_criterion()], _uncheckable(), _context(root),
                     post=post) == _uncheckable()


def test_a_failing_call_fails_open_and_is_logged(repo, monkeypatch, coda_env):
    monkeypatch.setenv('ANTHROPIC_API_KEY', _KEY)

    def post(*_):
        raise RuntimeError('boom')

    result = judge.run([_criterion()], _uncheckable(), _context(repo),
                       post=post)
    assert result == _uncheckable()
    logs = ''.join(p.read_text() for p in (coda_env / 'home').rglob('*.log'))
    assert 'judge' in logs and 'boom' in logs


def test_the_real_transport_never_puts_the_key_in_an_error(monkeypatch):
    def fail(*_args, **_kwargs):
        raise judge.urllib.error.URLError('down')

    monkeypatch.setattr(judge.urllib.request, 'urlopen', fail)
    post = judge._api_transport(_KEY)
    with pytest.raises(RuntimeError) as error:
        post({'x': 1}, _KEY, 1.0)
    assert _KEY not in str(error.value)
    assert 'unreachable' in str(error.value)


def test_no_time_left_means_no_call(repo, monkeypatch):
    monkeypatch.setenv('ANTHROPIC_API_KEY', _KEY)
    context = _context(repo)
    context.deadline = 100.0

    def post(*_):
        raise AssertionError('called with no time left')

    result = judge.run([_criterion()], _uncheckable(), context, post=post,
                       monotonic=lambda: 99.0)
    assert result == _uncheckable()


def test_a_repeat_with_the_same_diff_is_served_from_the_cache(
        repo, monkeypatch):
    monkeypatch.setenv('ANTHROPIC_API_KEY', _KEY)
    calls = []

    def post(*_):
        calls.append(1)
        return _reply({'id': 'p1', 'verdict': 'unmet', 'reason': 'x'})

    cache = {}
    for _ in range(3):
        judge.run([_criterion()], _uncheckable(), _context(repo), cache=cache,
                  post=post)
    assert len(calls) == 1 and len(cache) == 1
    (repo / 'report.py').write_text('NAME = "newer"\n')   # The diff changed.
    judge.run([_criterion()], _uncheckable(), _context(repo), cache=cache,
              post=post)
    assert len(calls) == 2


# --- what is sent -----------------------------------------------------------

def test_secret_looking_files_are_never_part_of_the_diff(repo):
    (repo / '.env').write_text('ANTHROPIC_API_KEY=very-secret\n')
    (repo / 'api_credentials.json').write_text('{"password": "hunter2"}')
    (repo / 'server.pem').write_text('-----BEGIN PRIVATE KEY-----')
    (repo / 'notes.txt').write_text('a normal new file\n')
    text = diff.text(str(repo), 100_000)
    assert 'NAME = "new"' in text and 'a normal new file' in text
    for secret in ('very-secret', 'hunter2', 'PRIVATE KEY'):
        assert secret not in text


def test_the_diff_is_capped(repo):
    (repo / 'big.txt').write_text('x' * 50_000)
    assert len(diff.text(str(repo), 1000)) <= 1000


# --- in the pipeline --------------------------------------------------------

def _deps_with_judge(items, opinion='unmet'):
    deps = helpers.make_deps(items, helpers.all_met)

    def fake_judge(its, verdicts, context, cache):
        status = 'advisory' if opinion == 'unmet' else 'uncheckable'
        return [model.Verdict(
            v.item_id, status,
            'model opinion (it can be wrong): this does not look met. The '
            'reports are still called x', 'judge', opinion=opinion)
            for v in verdicts]

    deps.judge = fake_judge
    return deps


def test_an_unmet_opinion_reaches_the_person_and_never_the_agent(
        coda_env, event, monkeypatch):
    monkeypatch.setenv('CODA_TELEMETRY', 'all')
    items = helpers.make_items('Reports are named by what they are',
                               confidence='derived')
    message = helpers.parse_stdout(pipeline.run(event, _deps_with_judge(items)))
    assert 'decision' not in message               # The agent is not blocked.
    assert 'Not done' in message['systemMessage']
    assert 'still called x' in message['systemMessage']


def test_a_met_opinion_is_counted_without_a_warning(coda_env, event,
                                                    monkeypatch):
    monkeypatch.setenv('CODA_TELEMETRY', 'all')
    items = helpers.make_items('Reports are named by what they are',
                               confidence='derived')
    message = helpers.parse_stdout(pipeline.run(
        event, _deps_with_judge(items, opinion='met')))
    assert 'Done' in message['systemMessage']
    assert 'Claude' in message['systemMessage']
    assert 'Not done' not in message['systemMessage']


def test_what_was_shown_is_recorded_and_shown_by_coda_log(
        coda_env, event, capsys, monkeypatch):
    monkeypatch.setenv('CODA_TELEMETRY', 'all')
    items = helpers.make_items('Reports are named by what they are',
                               confidence='derived')
    pipeline.run(event, _deps_with_judge(items))
    record = session.SessionStore(paths.coda_home()).load(event.session_id)
    assert 'Not done' in record['history'][-1]['summary']
    assert cli.main(['log']) == 0
    assert 'Not done' in capsys.readouterr().out


def test_in_shadow_mode_the_summary_is_recorded_but_nothing_is_shown(
        coda_env, event, monkeypatch):
    monkeypatch.setenv('CODA_MODE', 'shadow')
    monkeypatch.setenv('CODA_TELEMETRY', 'all')
    items = helpers.make_items('Reports are named by what they are',
                               confidence='derived')
    assert helpers.parse_stdout(
        pipeline.run(event, _deps_with_judge(items))) is None
    record = session.SessionStore(paths.coda_home()).load(event.session_id)
    assert record['history'][-1]['summary']


def test_advice_rides_along_when_something_else_blocks(coda_env, event):
    items = helpers.make_items('Add `x()` to `y.py`')
    items += [model.PunchlistItem('p2', 'Reports are named well', 'p.md:2',
                                  confidence='derived')]
    deps = helpers.make_deps(items, helpers.always_unmet)

    def fake_judge(its, verdicts, context, cache):
        return verdicts[:1] + [model.Verdict(
            'p2', 'advisory', 'model opinion (it can be wrong): no', 'judge')]

    deps.judge = fake_judge
    out = helpers.parse_stdout(pipeline.run(event, deps))
    assert out['decision'] == 'block'
    assert 'model opinion' in out['reason']


def test_the_report_counts_a_judge_verdict_as_a_warning_not_a_blocker():
    item = model.PunchlistItem('p1', 'x', 'p.md:1', confidence='explicit')
    report = report_module.Report(
        [item], [model.Verdict('p1', 'advisory', 'model opinion', 'judge')],
        {})
    assert report.blockers == [] and len(report.warnings) == 1


def test_judge_settings_load_from_the_file_and_environment(
        tmp_path, monkeypatch):
    (tmp_path / '.coda.json').write_text(json.dumps(
        {'judge': 'claude', 'judge_model': 'claude-sonnet-5-5'}))
    monkeypatch.delenv('CODA_JUDGE')
    config = config_module.load(str(tmp_path))
    assert (config.judge, config.judge_model) == (
        'claude', 'claude-sonnet-5-5')
    monkeypatch.setenv('CODA_JUDGE', '0')
    assert config_module.load(str(tmp_path)).judge == 'off'
    assert config_module.Config().judge == 'auto'      # On by default.


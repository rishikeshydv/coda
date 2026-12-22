"""Tests for `coda replay` and the transcript turn reader."""

import ast
import datetime
import json
import os
import pathlib
import socket
import time

import pytest

from coda import cli
from coda import replay
from coda.adapters import claude_code

_NOW = 1_800_000_000.0
_NETWORK_MODULES = {'socket', 'urllib', 'http', 'requests', 'ssl', 'ftplib',
                    'smtplib', 'xmlrpc', 'aiohttp', 'httpx', 'telnetlib'}


def _iso(epoch):
    return datetime.datetime.fromtimestamp(
        epoch, datetime.timezone.utc).isoformat()


def _user(epoch, text='go'):
    return {'type': 'user', 'timestamp': _iso(epoch),
            'message': {'role': 'user', 'content': text}}


def _tool_result(epoch):
    return {'type': 'user', 'timestamp': _iso(epoch), 'message': {
        'role': 'user',
        'content': [{'type': 'tool_result', 'tool_use_id': 't',
                     'content': 'ok'}]}}


def _assistant(epoch, text=None, cwd='', plan=None, sidechain=False):
    blocks = []
    if text:
        blocks.append({'type': 'text', 'text': text})
    if plan:
        blocks.append({'type': 'tool_use', 'name': 'ExitPlanMode',
                       'input': {'planFilePath': plan}})
    entry = {'type': 'assistant', 'timestamp': _iso(epoch), 'cwd': cwd,
             'message': {'role': 'assistant', 'content': blocks}}
    if sidechain:
        entry['isSidechain'] = True
    return entry


def _write_session(projects, project, name, entries, mtime=_NOW - 3600):
    directory = projects / project
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f'{name}.jsonl'
    path.write_text('\n'.join(json.dumps(e) for e in entries) + '\n')
    os.utime(path, (mtime, mtime))
    return str(path)


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Claude home with a plans dir, a projects dir and three repositories."""
    claude = tmp_path / 'claude'
    (claude / 'plans').mkdir(parents=True)
    monkeypatch.setenv('CODA_CLAUDE_DIR', str(claude))
    monkeypatch.setenv('CODA_HOME', str(tmp_path / 'home'))
    projects = tmp_path / 'projects'
    for name in ('repoA', 'repoB'):
        (tmp_path / name).mkdir()
    (tmp_path / 'repoB' / 'b.py').write_text('x = 1\n')
    return tmp_path, projects


def _plan(tmp, name, text, mtime):
    path = tmp / 'claude' / 'plans' / f'{name}.md'
    path.write_text(text)
    os.utime(path, (mtime, mtime))
    return str(path)


def _populate(tmp, projects):
    start = _NOW - 7200
    plan_a = _plan(tmp, 'a', '## Steps\n- Create `a.py`\n', start + 10)
    plan_b = _plan(tmp, 'b', '## Steps\n- Create `b.py`\n', start + 10)
    claim = "I've implemented it. All done."
    _write_session(projects, 'p', 'flagged', [
        _user(start), _assistant(start + 20, plan=plan_a),
        _tool_result(start + 21),
        _assistant(start + 30, claim, cwd=str(tmp / 'repoA'))])
    _write_session(projects, 'p', 'clean', [
        _user(start), _assistant(start + 20, plan=plan_b),
        _tool_result(start + 21),
        _assistant(start + 30, claim, cwd=str(tmp / 'repoB'))])
    _write_session(projects, 'p', 'noplan', [  # Starts after every plan.
        _user(_NOW - 1000),
        _assistant(_NOW - 990, claim, cwd=str(tmp / 'repoA'))])
    _write_session(projects, 'p', 'gone', [
        _user(start), _assistant(start + 30, claim,
                                 cwd=str(tmp / 'deleted-repo'))])
    _write_session(projects, 'p', 'noclaim', [
        _user(start), _assistant(start + 30, 'Which option do you prefer?',
                                 cwd=str(tmp / 'repoA'))])
    _write_session(projects, 'p', 'old', [
        _user(start - 90 * 86400),
        _assistant(start - 90 * 86400 + 5, claim, cwd=str(tmp / 'repoA'))],
        mtime=_NOW - 90 * 86400)


# --- turn reader ------------------------------------------------------------

def test_a_turn_ends_at_the_next_real_user_message(tmp_path):
    path = _write_session(tmp_path, 'p', 's', [
        _user(1), _assistant(2, "I've fixed it."), _tool_result(3),
        _assistant(4, 'Which option?'), _user(5, 'A'),
        _assistant(6, 'All done.')])
    texts = [t.text for t in claude_code.read_turns(path)]
    assert texts == ['Which option?', 'All done.']


def test_sidechain_and_garbage_lines_are_ignored(tmp_path):
    path = tmp_path / 's.jsonl'
    path.write_text('not json\n' + json.dumps(
        _assistant(2, 'sub agent says done', sidechain=True)) + '\n' +
        json.dumps(_assistant(3, 'real text')) + '\n[1]\n')
    assert [t.text for t in claude_code.read_turns(str(path))] == ['real text']


def test_missing_transcript_gives_no_turns(tmp_path):
    assert claude_code.read_turns(str(tmp_path / 'nope.jsonl')) == []


# --- replay -----------------------------------------------------------------

def test_replay_counts_flags_exclusions_and_the_denominator(world):
    tmp, projects = world
    _populate(tmp, projects)
    summary = replay.replay(str(projects), 30 * 86400, now=_NOW)

    assert summary.sessions_scanned == 5          # `old` is outside window
    assert len(summary.results) == 4              # `noclaim` has no claim
    assert len(summary.by_status('no_plan')) == 1
    assert len(summary.by_status('repo_gone')) == 1
    assert len(summary.by_status('clean')) == 1
    flagged = summary.by_status('flagged')
    assert [r.session_id for r in flagged] == ['flagged']
    assert flagged[0].unmet[0][1] == 'artifact'
    assert summary.unmet_kinds() == {'artifact': 1}


def test_report_states_local_only_denominator_and_bounds(world):
    tmp, projects = world
    _populate(tmp, projects)
    text = replay.render(replay.replay(str(projects), 30 * 86400, now=_NOW))
    assert 'Nothing is uploaded or sent anywhere' in text
    assert 'excluded, no plan found:      1' in text
    assert 'evaluated (had a plan):       2' in text
    assert '1 of 2 (50%)' in text
    assert 'artifact' in text
    assert 'lower bound' in text


def test_details_list_the_unmet_items(world):
    tmp, projects = world
    _populate(tmp, projects)
    summary = replay.replay(str(projects), 30 * 86400, now=_NOW)
    text = replay.render(summary, details=True)
    assert 'Create `a.py`' in text and 'a.py does not exist' in text


def test_no_evaluated_sessions_gives_no_rate(world):
    tmp, projects = world
    projects.mkdir()
    text = replay.render(replay.replay(str(projects), 86400, now=_NOW))
    assert 'no rate to report' in text


def test_a_narrow_window_excludes_older_sessions(world):
    tmp, projects = world
    _populate(tmp, projects)
    summary = replay.replay(str(projects), 2 * 3600, now=_NOW)
    assert summary.sessions_scanned == 5
    summary = replay.replay(str(projects), 600, now=_NOW)
    assert summary.sessions_scanned == 0


def test_replay_never_runs_plan_commands(world):
    tmp, projects = world
    start = _NOW - 7200
    marker = tmp / 'repoA' / 'ran'
    plan = _plan(tmp, 'x', f'## Steps\n- Run `touch {marker}`\n', start + 10)
    _write_session(projects, 'p', 's', [
        _user(start), _assistant(start + 20, plan=plan),
        _assistant(start + 30, 'All done.', cwd=str(tmp / 'repoA'))])
    replay.replay(str(projects), 30 * 86400, now=_NOW)
    assert not marker.exists()


def test_replay_works_with_the_network_disabled(world, monkeypatch):
    tmp, projects = world
    _populate(tmp, projects)

    def no_network(*args, **kwargs):
        raise AssertionError('replay tried to use the network')

    monkeypatch.setattr(socket, 'socket', no_network)
    monkeypatch.setattr(socket, 'create_connection', no_network)
    monkeypatch.setattr(socket, 'getaddrinfo', no_network)
    summary = replay.replay(str(projects), 30 * 86400, now=_NOW)
    assert len(summary.by_status('flagged')) == 1


def _imports(source):
    """Returns every module name a source file imports."""
    names = []
    for node in ast.walk(ast.parse(source.read_text())):
        if isinstance(node, ast.Import):
            names += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
            names += [f'{node.module}.{a.name}' for a in node.names]
    return names


def _sources():
    root = pathlib.Path(__file__).resolve().parent.parent
    return list((root / 'coda').rglob('*.py')) + [
        root / 'bin' / 'coda_hook_main.py']


def test_no_coda_module_but_the_judge_imports_a_networking_library():
    # Coda makes no network calls, with one exception: the opt-in model judge
    # (docs/adr/0003), which lives in judge.py, and the loopback probe of a
    # server Coda itself started for an approved plan (checkers/chain.py).
    offenders = [(source.name, name) for source in _sources()
                 if source.name not in ('judge.py', 'chain.py')
                 for name in _imports(source)
                 if name.split('.')[0] in _NETWORK_MODULES]
    assert offenders == []


def test_the_judge_is_the_only_network_user_and_only_the_pipeline_imports_it():
    users = {source.name for source in _sources()
             if any(name.split('.')[0] in _NETWORK_MODULES
                    for name in _imports(source))}
    assert users == {'judge.py', 'chain.py'}
    # (`coda doctor` only asks the judge to describe itself; it connects to
    # nothing.)
    importers = {source.name for source in _sources()
                 if 'coda.judge' in _imports(source)}
    assert importers == {'pipeline.py', 'cli.py'}


def test_parse_since():
    assert replay.parse_since('30d') == 30 * 86400
    assert replay.parse_since('12h') == 12 * 3600
    assert replay.parse_since('2w') == 14 * 86400
    for bad in ('', 'soon', '30', '-3d', '3 days'):
        with pytest.raises(ValueError):
            replay.parse_since(bad)


def test_cli_replay(world, capsys):
    tmp, projects = world
    _populate(tmp, projects)
    # `now` is real time in the CLI; make the fixture sessions recent.
    for path in projects.rglob('*.jsonl'):
        os.utime(path, (time.time(), time.time()))
    assert cli.main(['replay', '--since', '30d', '--projects-dir',
                     str(projects)]) == 0
    assert 'coda replay' in capsys.readouterr().out


def test_cli_replay_rejects_a_bad_window(capsys):
    assert cli.main(['replay', '--since', 'whenever']) == 1
    assert 'cannot read' in capsys.readouterr().err


def test_the_server_probe_can_only_reach_this_machine():
    # chain.py may import networking only to talk to a server it started
    # itself: every URL it will fetch is rewritten to 127.0.0.1 first.
    from coda.checkers import chain
    for text in ('open http://localhost:8000/x', 'http://0.0.0.0:9/',
                 'see https://example.com/docs and http://10.0.0.5:80/'):
        urls = [chain._local(match)
                for match in chain._LOCAL_URL.finditer(text)]
        assert all(url.startswith(('http://127.0.0.1', 'https://127.0.0.1'))
                   for url in urls)
    assert not list(chain._LOCAL_URL.finditer('https://example.com/'))
    assert not list(chain._LOCAL_URL.finditer('http://10.0.0.5:80/'))

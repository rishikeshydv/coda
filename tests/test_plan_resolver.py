"""Tests for plan and ticket resolution."""

import json
import os
import subprocess
import sys

import pytest

from coda.adapters import claude_code
from coda.plan import resolver
from coda.plan.sources import plan_file
from coda.plan.sources import tickets as ticket_source


def _write(path, text='# plan\n', mtime=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return str(path)


def _transcript(path, start, mentions=()):
    lines = [json.dumps({'type': 'user', 'timestamp': _iso(start),
                         'message': {'content': 'hi'}})]
    for mention in mentions:
        lines.append(json.dumps({'type': 'assistant', 'message': {
            'content': [{'type': 'tool_use', 'name': 'Write',
                         'input': {'file_path': mention}}]
        }}))
    path.write_text('\n'.join(lines) + '\n')
    return str(path)


def _iso(epoch):
    import datetime
    return datetime.datetime.fromtimestamp(
        epoch, datetime.timezone.utc).isoformat()


def _event(tmp_path, transcript=None, cwd=None):
    return claude_code.StopEvent('s1', cwd or str(tmp_path / 'repo'), False,
                                 '', transcript)


@pytest.fixture
def claude_home(tmp_path, monkeypatch):
    home = tmp_path / 'claude'
    home.mkdir()
    monkeypatch.setenv('CODA_CLAUDE_DIR', str(home))
    (tmp_path / 'repo').mkdir()
    return home


def test_no_plans_directory_resolves_to_nothing(tmp_path, claude_home):
    resolution = resolver.resolve(_event(tmp_path))
    assert resolution.empty
    assert resolution.plan is None


def test_empty_plans_directory_resolves_to_nothing(tmp_path, claude_home):
    (claude_home / 'plans').mkdir()
    assert resolver.resolve(_event(tmp_path)).empty


def test_several_plans_of_different_ages_picks_newest_in_session(
        tmp_path, claude_home):
    start = 1_700_000_000
    plans = claude_home / 'plans'
    _write(plans / 'ancient.md', mtime=start - 86400)
    _write(plans / 'older.md', mtime=start + 10)
    newest = _write(plans / 'newest.md', mtime=start + 500)
    transcript = _transcript(tmp_path / 't.jsonl', start)
    plan = resolver.resolve(_event(tmp_path, transcript)).plan
    assert plan.path == newest
    assert plan.binding == 'recency'


def test_plan_from_before_the_session_is_not_bound(tmp_path, claude_home):
    start = 1_700_000_000
    _write(claude_home / 'plans' / 'other-session.md', mtime=start - 3600)
    transcript = _transcript(tmp_path / 't.jsonl', start)
    assert resolver.resolve(_event(tmp_path, transcript)).empty


def test_transcript_hint_beats_recency(tmp_path, claude_home):
    start = 1_700_000_000
    plans = claude_home / 'plans'
    mine = _write(plans / 'mine.md', mtime=start + 10)
    _write(plans / 'someone-elses.md', mtime=start + 900)
    transcript = _transcript(tmp_path / 't.jsonl', start, [mine])
    plan = resolver.resolve(_event(tmp_path, transcript)).plan
    assert plan.path == mine
    assert plan.binding == 'hint'


def test_reading_a_plan_does_not_bind_the_session_to_it(tmp_path,
                                                         claude_home):
    start = 1_700_000_000
    plans = claude_home / 'plans'
    mine = _write(plans / 'mine.md', mtime=start + 10)
    other = _write(plans / 'other.md', mtime=start - 99999)
    lines = [json.dumps({'type': 'user', 'timestamp': _iso(start),
                         'message': {'content': 'hi'}})]
    for name, path in (('Write', mine), ('Read', other)):
        lines.append(json.dumps({'type': 'assistant', 'message': {'content': [
            {'type': 'tool_use', 'name': name, 'input': {'file_path': path}}
        ]}}))
    transcript = tmp_path / 't.jsonl'
    transcript.write_text('\n'.join(lines) + '\n')
    plan = resolver.resolve(_event(tmp_path, str(transcript))).plan
    assert plan.path == mine and plan.binding == 'hint'


def test_a_plan_only_ever_read_is_not_a_hint(tmp_path, claude_home):
    start = 1_700_000_000
    other = _write(claude_home / 'plans' / 'other.md', mtime=start - 99999)
    transcript = tmp_path / 't.jsonl'
    transcript.write_text(
        json.dumps({'type': 'user', 'timestamp': _iso(start),
                    'message': {'content': 'hi'}}) + '\n' +
        json.dumps({'type': 'assistant', 'message': {'content': [
            {'type': 'tool_use', 'name': 'Read',
             'input': {'file_path': other}}]}}) + '\n')
    assert resolver.resolve(_event(tmp_path, str(transcript))).empty


def test_hint_to_a_deleted_file_falls_back(tmp_path, claude_home):
    start = 1_700_000_000
    gone = str(claude_home / 'plans' / 'gone.md')
    real = _write(claude_home / 'plans' / 'real.md', mtime=start + 5)
    transcript = _transcript(tmp_path / 't.jsonl', start, [gone])
    assert resolver.resolve(_event(tmp_path, transcript)).plan.path == real


def test_plans_directory_setting_is_honored(tmp_path, claude_home):
    repo = tmp_path / 'repo'
    (repo / '.claude').mkdir()
    (repo / '.claude' / 'settings.json').write_text(
        json.dumps({'plansDirectory': 'my-plans'}))
    start = 1_700_000_000
    mine = _write(repo / 'my-plans' / 'p.md', mtime=start + 1)
    _write(claude_home / 'plans' / 'default.md', mtime=start + 2)
    transcript = _transcript(tmp_path / 't.jsonl', start)
    resolution = resolver.resolve(_event(tmp_path, transcript))
    assert resolution.plan.path == mine
    assert resolution.plans_dir_source.endswith('settings.json')


def test_local_settings_beat_shared_settings(tmp_path, claude_home):
    repo = tmp_path / 'repo'
    (repo / '.claude').mkdir()
    (repo / '.claude' / 'settings.json').write_text(
        json.dumps({'plansDirectory': 'shared'}))
    (repo / '.claude' / 'settings.local.json').write_text(
        json.dumps({'plansDirectory': 'local'}))
    plans_dir, _ = plan_file.plans_directory(str(repo), str(claude_home))
    assert plans_dir == str(repo / 'local')


def test_corrupt_settings_fall_back_to_default(tmp_path, claude_home):
    repo = tmp_path / 'repo'
    (repo / '.claude').mkdir()
    (repo / '.claude' / 'settings.json').write_text('{not json')
    plans_dir, source = plan_file.plans_directory(str(repo), str(claude_home))
    assert plans_dir == str(claude_home / 'plans')
    assert source == 'default'


def test_edit_after_approval_is_reported(tmp_path, claude_home):
    start = 1_700_000_000
    path = _write(claude_home / 'plans' / 'p.md', 'v1\n', start + 1)
    transcript = _transcript(tmp_path / 't.jsonl', start)
    first = resolver.resolve(_event(tmp_path, transcript))
    assert not first.changed_after_approval
    approved = {'path': first.plan.path, 'sha256': first.plan.sha256,
                'approved_at': first.plan.mtime}

    _write(claude_home / 'plans' / 'p.md', 'v2 edited\n', start + 100)
    second = resolver.resolve(_event(tmp_path, transcript), approved)
    assert second.plan.path == path
    assert second.changed_after_approval
    assert second.plan.sha256 != approved['sha256']


def test_unchanged_plan_is_not_reported_as_edited(tmp_path, claude_home):
    start = 1_700_000_000
    _write(claude_home / 'plans' / 'p.md', 'v1\n', start + 1)
    transcript = _transcript(tmp_path / 't.jsonl', start)
    first = resolver.resolve(_event(tmp_path, transcript))
    approved = {'path': first.plan.path, 'sha256': first.plan.sha256}
    again = resolver.resolve(_event(tmp_path, transcript), approved)
    assert not again.changed_after_approval


def test_unknown_session_start_only_considers_recent_plans(
        tmp_path, claude_home):
    old = _write(claude_home / 'plans' / 'old.md',
                 mtime=os.path.getmtime(str(tmp_path)) - 30 * 3600)
    assert plan_file.resolve_plan(
        str(claude_home / 'plans'), None, None) is None
    assert old


def _git(repo, *args):
    subprocess.run(['git', *args], cwd=repo, check=True, capture_output=True)


def _tracker_repo(tmp_path, branch='feature/retry'):
    repo = tmp_path / 'repo'
    repo.mkdir(exist_ok=True)
    _git(repo, 'init', '-q')
    _git(repo, 'checkout', '-q', '-b', branch)
    (repo / 'CLAUDE.md').write_text('# Repo\n\nIssue tracker: `.scratch`\n')
    return repo


def test_tickets_for_the_branch_are_fetched(tmp_path, claude_home):
    repo = _tracker_repo(tmp_path)
    _write(repo / '.scratch' / 'feature-retry' / '01.md', '# one\n')
    _write(repo / '.scratch' / 'declared.md', 'branch: feature/retry\n# two\n')
    _write(repo / '.scratch' / 'other' / '02.md', '# unrelated\n')
    _write(repo / '.scratch' / 'feature-retry' / '03.md',
           'status: closed\n# done already\n')
    found = ticket_source.fetch_tickets(str(repo))
    names = sorted(os.path.basename(t.path) for t in found)
    assert names == ['01.md', 'declared.md']
    assert not resolver.resolve(_event(tmp_path, cwd=str(repo))).empty


def test_main_branch_has_no_ticket_set(tmp_path, claude_home):
    repo = _tracker_repo(tmp_path, branch='main')
    _write(repo / '.scratch' / 'main' / '01.md', '# one\n')
    assert ticket_source.fetch_tickets(str(repo)) == []


def test_remote_tracker_is_reported_unsupported(tmp_path):
    repo = tmp_path / 'r'
    repo.mkdir()
    (repo / 'AGENTS.md').write_text('Issue tracker: github.com/acme/app\n')
    path, note = ticket_source.find_tracker(str(repo))
    assert path is None
    assert 'not supported' in note


def test_tracker_recorded_in_coda_json(tmp_path):
    repo = tmp_path / 'r'
    (repo / 'issues').mkdir(parents=True)
    (repo / '.coda.json').write_text(json.dumps({'tracker': 'issues'}))
    assert ticket_source.find_tracker(str(repo))[0] == str(repo / 'issues')


def test_doctor_reports_resolution(tmp_path, claude_home):
    start = 1_700_000_000
    _write(claude_home / 'plans' / 'p.md', mtime=start + 1)
    transcript = _transcript(tmp_path / 't.jsonl', start)
    env = {**os.environ, 'CODA_CLAUDE_DIR': str(claude_home),
           'CODA_HOME': str(tmp_path / 'home')}
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    result = subprocess.run(
        [os.path.join(root, 'bin', 'coda'), 'doctor', '--cwd',
         str(tmp_path / 'repo'), '--transcript', transcript],
        env=env, capture_output=True, text=True, timeout=30, check=False)
    assert result.returncode == 0, result.stderr
    assert 'plans directory:' in result.stdout
    assert 'p.md' in result.stdout
    assert 'would check this session' in result.stdout


def test_doctor_says_nothing_to_check_without_a_plan(tmp_path, claude_home):
    env = {**os.environ, 'CODA_CLAUDE_DIR': str(claude_home)}
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    result = subprocess.run(
        [sys.executable, '-m', 'coda', 'doctor', '--cwd',
         str(tmp_path / 'repo')],
        env={**env, 'PYTHONPATH': root}, capture_output=True, text=True,
        timeout=30, check=False)
    assert 'stays silent' in result.stdout

"""Tests for the Codex side of Coda.

The payload below uses the Stop fields from Codex's hooks documentation
(developers.openai.com/codex/hooks). It has not been captured from a running
Codex, which needs the person to trust the hook first.
"""

import json
import os
import subprocess

import pytest

from coda import cli
from coda.adapters import claude_code
from coda.adapters import codex
from coda.plan import resolver

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_HOOK = os.path.join(_ROOT, 'bin', 'coda-hook')


def _payload(**overrides):
    payload = {
        'session_id': 'thr_123', 'transcript_path': None, 'cwd': '/work',
        'hook_event_name': 'Stop', 'model': 'gpt-x', 'turn_id': 'turn_1',
        'stop_hook_active': False, 'permission_mode': 'default',
        'last_assistant_message': "I've finished the work. All tests pass."}
    payload.update(overrides)
    return json.dumps(payload)


def test_a_codex_stop_payload_is_parsed_with_its_permission_mode():
    event = claude_code.parse_stop_event(_payload(permission_mode='plan'))
    assert event.session_id == 'thr_123'
    assert event.last_message.startswith("I've finished")
    assert event.permission_mode == 'plan'


def test_a_missing_permission_mode_is_none():
    payload = json.loads(_payload())
    del payload['permission_mode']
    assert claude_code.parse_stop_event(
        json.dumps(payload)).permission_mode is None


def test_a_session_in_plan_mode_has_nothing_to_check(coda_env):
    event = claude_code.StopEvent('s', str(coda_env / 'repo'), False, 'done',
                                  None, 'plan')
    resolution = resolver.resolve(event)
    assert resolution.empty and resolution.reason == 'planning'


def test_a_codex_session_file_user_message_names_a_ticket(coda_env):
    repo = coda_env / 'repo'
    issues = repo / '.scratch' / 'feat' / 'issues'
    issues.mkdir(parents=True)
    ticket = issues / '01-first.md'
    ticket.write_text('# 01\n\n**Status:** ready-for-agent\n\n- [ ] x\n')
    rollout = coda_env / 'rollout.jsonl'
    rollout.write_text(json.dumps({
        'type': 'response_item',
        'payload': {'type': 'message', 'role': 'user', 'content': [
            {'type': 'input_text',
             'text': 'implement .scratch/feat/issues/01-first.md'}]}}) + '\n')
    event = claude_code.StopEvent('s', str(repo), False, '', str(rollout))
    assert claude_code.read_ticket_refs(event).files == [str(ticket)]


def test_an_assistant_message_in_a_codex_file_is_not_a_mention(coda_env):
    repo = coda_env / 'repo'
    (repo / '.scratch' / 'f' / 'issues').mkdir(parents=True)
    (repo / '.scratch' / 'f' / 'issues' / '01-a.md').write_text('# t\n')
    rollout = coda_env / 'rollout.jsonl'
    rollout.write_text(json.dumps({
        'type': 'response_item',
        'payload': {'type': 'message', 'role': 'assistant', 'content': [
            {'type': 'output_text',
             'text': 'see .scratch/f/issues/01-a.md'}]}}) + '\n')
    event = claude_code.StopEvent('s', str(repo), False, '', str(rollout))
    assert claude_code.read_ticket_refs(event).files == []


# --- registering the hook ---------------------------------------------------

def test_the_hook_is_written_in_codexs_documented_format(tmp_path):
    path = tmp_path / 'hooks.json'
    assert codex.install(str(path), '/opt/coda/bin/coda-hook') is True
    data = json.loads(path.read_text())
    handler = data['hooks']['Stop'][0]['hooks'][0]
    assert handler == {
        'type': 'command', 'command': '/opt/coda/bin/coda-hook',
        'timeout': 1800,
        'statusMessage': 'Coda: checking whether the work is done...'}
    assert 'matcher' not in data['hooks']['Stop'][0]   # Stop has no matcher.


def test_installing_twice_changes_nothing_and_keeps_other_hooks(tmp_path):
    path = tmp_path / 'hooks.json'
    path.write_text(json.dumps({'hooks': {'Stop': [{'hooks': [
        {'type': 'command', 'command': '/other/hook'}]}],
        'PreToolUse': [{'matcher': 'Bash', 'hooks': []}]}}))
    assert codex.install(str(path), '/opt/coda/bin/coda-hook') is True
    assert codex.install(str(path), '/opt/coda/bin/coda-hook') is False
    data = json.loads(path.read_text())
    commands = [h['command'] for g in data['hooks']['Stop']
                for h in g['hooks']]
    assert commands == ['/other/hook', '/opt/coda/bin/coda-hook']
    assert 'PreToolUse' in data['hooks']


def test_uninstall_removes_only_codas_entry(tmp_path):
    path = tmp_path / 'hooks.json'
    path.write_text(json.dumps({'hooks': {'Stop': [{'hooks': [
        {'type': 'command', 'command': '/other/hook'}]}]}}))
    codex.install(str(path), '/opt/coda/bin/coda-hook')
    assert codex.uninstall(str(path)) is True
    data = json.loads(path.read_text())
    assert data['hooks']['Stop'][0]['hooks'][0]['command'] == '/other/hook'
    assert codex.uninstall(str(path)) is False


def test_a_file_that_is_only_codas_is_removed_entirely(tmp_path):
    path = tmp_path / 'hooks.json'
    codex.install(str(path), '/opt/coda/bin/coda-hook')
    assert codex.uninstall(str(path)) is True
    assert not path.exists()


def test_a_corrupt_hooks_file_is_refused_not_overwritten(tmp_path):
    path = tmp_path / 'hooks.json'
    path.write_text('{not json')
    with pytest.raises(codex.SettingsError):
        codex.install(str(path), '/opt/coda/bin/coda-hook')
    assert path.read_text() == '{not json'


def test_the_hooks_path_follows_codex_home_and_the_project(tmp_path,
                                                           monkeypatch):
    monkeypatch.setenv('CODEX_HOME', str(tmp_path / 'ch'))
    assert codex.hooks_path() == str(tmp_path / 'ch' / 'hooks.json')
    assert codex.hooks_path('/proj') == '/proj/.codex/hooks.json'


def test_cli_installs_for_codex_and_says_to_trust_it(tmp_path, capsys):
    assert cli.main(['install', '--host', 'codex',
                     '--project', str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert str(tmp_path / '.codex' / 'hooks.json') in out
    assert '/hooks' in out and 'does not bypass' in out
    assert cli.main(['uninstall', '--host', 'codex',
                     '--project', str(tmp_path)]) == 0
    assert not (tmp_path / '.codex' / 'hooks.json').exists()


def test_cli_installs_in_the_user_level_file(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv('CODEX_HOME', str(tmp_path / 'ch'))
    assert cli.main(['install', '--host', 'codex', '--user']) == 0
    assert (tmp_path / 'ch' / 'hooks.json').exists()
    capsys.readouterr()


def test_cursor_install_is_unchanged(tmp_path, capsys):
    assert cli.main(['install', '--project', str(tmp_path)]) == 0
    assert (tmp_path / '.claude' / 'settings.json').exists()
    assert 'Codex' not in capsys.readouterr().out


# --- through the real launcher ----------------------------------------------

def test_a_codex_payload_in_plan_mode_goes_through_the_launcher_silently(
        tmp_path):
    home = tmp_path / 'home'
    repo = tmp_path / 'repo'
    repo.mkdir()
    env = {**os.environ, 'CODA_HOME': str(home),
           'CODA_CLAUDE_DIR': str(tmp_path / 'claude')}
    result = subprocess.run(
        [_HOOK], input=_payload(cwd=str(repo), permission_mode='plan'),
        env=env, capture_output=True, text=True, timeout=60, check=False)
    assert result.returncode == 0 and result.stdout == ''
    log = subprocess.run([os.path.join(_ROOT, 'bin', 'coda'), 'log',
                          '--home', str(home)], capture_output=True,
                         text=True, timeout=60, check=False)
    assert 'nothing to check' in log.stdout
    assert 'plan mode' in log.stdout

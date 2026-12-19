"""Tests for packaging, the Cursor adapter, uninstall and a clean install."""

import json
import os
import pathlib
import shutil
import subprocess
import sys

import pytest

from coda import cli
from coda.adapters import cursor

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_PLUGIN_FILES = ('bin', 'coda', 'hooks', '.claude-plugin')


# --- Cursor adapter ---------------------------------------------------------

def _settings(project):
    return json.loads((project / '.claude' / 'settings.json').read_text())


def test_install_creates_settings_with_the_stop_hook(tmp_path):
    assert cursor.install(str(tmp_path), '/opt/coda/bin/coda-hook') is True
    stop = _settings(tmp_path)['hooks']['Stop']
    assert stop[0]['hooks'][0]['command'] == '/opt/coda/bin/coda-hook'


def test_install_is_idempotent(tmp_path):
    cursor.install(str(tmp_path), '/opt/coda/bin/coda-hook')
    assert cursor.install(str(tmp_path), '/opt/coda/bin/coda-hook') is False
    assert len(_settings(tmp_path)['hooks']['Stop']) == 1


def test_install_preserves_everything_else(tmp_path):
    (tmp_path / '.claude').mkdir()
    (tmp_path / '.claude' / 'settings.json').write_text(json.dumps({
        'model': 'x', 'hooks': {
            'Stop': [{'hooks': [{'type': 'command', 'command': 'notify'}]}],
            'PreToolUse': [{'matcher': 'Bash', 'hooks': []}]}}))
    cursor.install(str(tmp_path), '/opt/coda/bin/coda-hook')
    settings = _settings(tmp_path)
    assert settings['model'] == 'x'
    assert 'PreToolUse' in settings['hooks']
    commands = [h['command'] for e in settings['hooks']['Stop']
                for h in e['hooks']]
    assert commands == ['notify', '/opt/coda/bin/coda-hook']


def test_uninstall_removes_only_coda(tmp_path):
    (tmp_path / '.claude').mkdir()
    (tmp_path / '.claude' / 'settings.json').write_text(json.dumps({
        'model': 'x', 'hooks': {
            'Stop': [{'hooks': [{'type': 'command', 'command': 'notify'}]}]}}))
    cursor.install(str(tmp_path), '/opt/coda/bin/coda-hook')
    assert cursor.uninstall(str(tmp_path)) is True
    settings = _settings(tmp_path)
    assert settings['model'] == 'x'
    commands = [h['command'] for e in settings['hooks']['Stop']
                for h in e['hooks']]
    assert commands == ['notify']


def test_uninstall_leaves_no_file_behind_when_coda_made_it(tmp_path):
    cursor.install(str(tmp_path), '/opt/coda/bin/coda-hook')
    assert cursor.uninstall(str(tmp_path)) is True
    assert not (tmp_path / '.claude' / 'settings.json').exists()
    assert cursor.uninstall(str(tmp_path)) is False


def test_an_unparseable_settings_file_is_never_touched(tmp_path):
    (tmp_path / '.claude').mkdir()
    path = tmp_path / '.claude' / 'settings.json'
    path.write_text('{ this is not json')
    with pytest.raises(cursor.SettingsError):
        cursor.install(str(tmp_path), '/opt/coda/bin/coda-hook')
    with pytest.raises(cursor.SettingsError):
        cursor.uninstall(str(tmp_path))
    assert path.read_text() == '{ this is not json'


def test_cli_install_and_uninstall(tmp_path, capsys):
    assert cli.main(['install', '--project', str(tmp_path)]) == 0
    assert 'Registered' in capsys.readouterr().out
    hook = _settings(tmp_path)['hooks']['Stop'][0]['hooks'][0]['command']
    assert os.access(hook, os.X_OK)
    assert cli.main(['install', '--project', str(tmp_path)]) == 0
    assert 'Already registered' in capsys.readouterr().out
    assert cli.main(['uninstall', '--project', str(tmp_path)]) == 0
    assert not (tmp_path / '.claude' / 'settings.json').exists()


def test_cli_install_refuses_a_broken_settings_file(tmp_path, capsys):
    (tmp_path / '.claude').mkdir()
    (tmp_path / '.claude' / 'settings.json').write_text('nope')
    assert cli.main(['install', '--project', str(tmp_path)]) == 1
    assert 'cannot read' in capsys.readouterr().err


# --- uninstall leaves no state ---------------------------------------------

def test_purge_needs_confirmation_then_removes_state(tmp_path, monkeypatch,
                                                      capsys):
    home = tmp_path / 'home'
    (home / 'sessions').mkdir(parents=True)
    (home / 'sessions' / 'x.json').write_text('{}')
    monkeypatch.setenv('CODA_HOME', str(home))
    assert cli.main(['purge']) == 1
    assert home.exists()
    assert cli.main(['purge', '--yes']) == 0
    assert not home.exists()
    assert cli.main(['purge', '--yes']) == 0  # Already gone is fine.


# --- manifests --------------------------------------------------------------

def test_plugin_manifests_are_consistent():
    plugin = json.loads((_ROOT / '.claude-plugin' / 'plugin.json').read_text())
    market = json.loads(
        (_ROOT / '.claude-plugin' / 'marketplace.json').read_text())
    hooks = json.loads((_ROOT / 'hooks' / 'hooks.json').read_text())
    assert plugin['name'] == market['plugins'][0]['name'] == 'coda'
    command = hooks['hooks']['Stop'][0]['hooks'][0]['command']
    assert '${CLAUDE_PLUGIN_ROOT}/bin/coda-hook' in command
    assert os.access(_ROOT / 'bin' / 'coda-hook', os.X_OK)
    assert 'hooks' not in plugin  # hooks/hooks.json loads automatically.


@pytest.mark.skipif(shutil.which('claude') is None,
                    reason='claude CLI not installed')
def test_claude_plugin_validate_passes():
    result = subprocess.run(['claude', 'plugin', 'validate', str(_ROOT)],
                            capture_output=True, text=True, timeout=120,
                            check=False)
    assert result.returncode == 0, result.stdout + result.stderr


# --- clean-install proxy ----------------------------------------------------

@pytest.fixture
def installed(tmp_path):
    """A copy of only the plugin's files, as an installer would place them."""
    target = tmp_path / 'plugin-cache' / 'coda'
    target.mkdir(parents=True)
    for name in _PLUGIN_FILES:
        source = _ROOT / name
        shutil.copytree(source, target / name,
                        ignore=shutil.ignore_patterns('__pycache__'))
    return target


def _bare_env(tmp_path):
    """No inherited PATH tricks, no PYTHON* variables, a fresh HOME."""
    home = tmp_path / 'fresh-home'
    home.mkdir(exist_ok=True)
    return {'PATH': '/usr/bin:/bin', 'HOME': str(home)}


def test_hook_runs_from_a_bare_install(installed, tmp_path):
    payload = json.dumps({'session_id': 's', 'cwd': str(tmp_path),
                          'last_assistant_message': "I've fixed it."})
    result = subprocess.run([str(installed / 'bin' / 'coda-hook')],
                            input=payload, text=True, capture_output=True,
                            env=_bare_env(tmp_path), timeout=60, check=False)
    assert (result.returncode, result.stderr) == (0, '')
    # A claim with no plan: Coda says so to the person, as valid hook JSON.
    output = json.loads(result.stdout)
    assert list(output) == ['systemMessage']
    assert 'no approved plan or tickets' in output['systemMessage']


def test_coda_doctor_runs_from_a_bare_install(installed, tmp_path):
    result = subprocess.run(
        [str(installed / 'bin' / 'coda'), 'doctor', '--cwd', str(tmp_path)],
        capture_output=True, text=True, env=_bare_env(tmp_path), timeout=60,
        check=False)
    assert result.returncode == 0, result.stderr
    assert 'plans directory:' in result.stdout


def test_every_module_imports_with_the_standard_library_only(installed):
    modules = sorted(
        str(p.relative_to(installed))[:-3].replace(os.sep, '.')
        for p in (installed / 'coda').rglob('*.py')
        if p.name not in ('__main__.py',))
    modules = [m[:-9] if m.endswith('.__init__') else m for m in modules]
    code = 'import importlib\n' + ''.join(
        f'importlib.import_module({m!r})\n' for m in modules)
    result = subprocess.run(
        [sys.executable, '-I', '-S', '-c', code], cwd=str(installed),
        capture_output=True, text=True, timeout=60, check=False,
        env={'PATH': '/usr/bin:/bin', 'PYTHONPATH': str(installed)})
    # -I ignores PYTHONPATH, so import from the plugin directory explicitly.
    result = subprocess.run(
        [sys.executable, '-S', '-c',
         f'import sys; sys.path.insert(0, {str(installed)!r})\n' + code],
        capture_output=True, text=True, timeout=60, check=False,
        env={'PATH': '/usr/bin:/bin'})
    assert result.returncode == 0, result.stderr


def test_hook_state_lives_only_under_coda_home(installed, tmp_path):
    state = tmp_path / 'state'
    plan_dir = tmp_path / 'claude' / 'plans'
    plan_dir.mkdir(parents=True)
    (plan_dir / 'p.md').write_text('## Steps\n- Create `x.py`\n')
    repo = tmp_path / 'repo'
    repo.mkdir()
    payload = json.dumps({'session_id': 's', 'cwd': str(repo),
                          'last_assistant_message': 'All done.'})
    env = {**_bare_env(tmp_path), 'CODA_HOME': str(state),
           'CODA_CLAUDE_DIR': str(tmp_path / 'claude')}
    subprocess.run([str(installed / 'bin' / 'coda-hook')], input=payload,
                   text=True, capture_output=True, env=env, timeout=60,
                   check=False)
    assert list(repo.iterdir()) == []           # Nothing written to the repo.
    assert (state / 'sessions').is_dir()
    shutil.rmtree(state)                         # `coda purge` equivalent.
    assert not state.exists()

"""Tests for the Milestone 0 launcher (bin/coda-hook)."""

import json
import os
import pathlib
import subprocess
import sys

import pytest

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_LAUNCHER = _ROOT / 'bin' / 'coda-hook'
_MAIN = _ROOT / 'bin' / 'coda_hook_main.py'
_FIXTURE = _ROOT / 'tests' / 'fixtures' / 'stop_payload.json'


def _run(stdin, tmp_path, debug=False):
    env = {**os.environ, 'CODA_HOME': str(tmp_path)}
    env.pop('CODA_DEBUG', None)
    if debug:
        env['CODA_DEBUG'] = '1'
    return subprocess.run(
        [str(_LAUNCHER)], input=stdin, text=True, env=env,
        capture_output=True, timeout=30, check=False)


def test_fixture_is_valid_json():
    assert json.loads(_FIXTURE.read_text())['hook_event_name'] == 'Stop'


def test_launcher_is_executable():
    assert os.access(_LAUNCHER, os.X_OK)


@pytest.mark.parametrize('stdin', [
    '{"session_id":"t1","stop_hook_active":false}',
    '',
    '{"truncated":',
    'not json at all',
    '[1, 2, 3]',
])
def test_exits_zero_on_any_input(stdin, tmp_path):
    result = _run(stdin, tmp_path)
    assert result.returncode == 0
    assert result.stdout == ''


def test_silent_and_no_log_without_debug(tmp_path):
    result = _run(_FIXTURE.read_text(), tmp_path)
    assert result.returncode == 0
    assert not (tmp_path / 'debug.log').exists()


def test_debug_writes_payload_to_log(tmp_path):
    result = _run(_FIXTURE.read_text(), tmp_path, debug=True)
    assert result.returncode == 0
    lines = (tmp_path / 'debug.log').read_text().splitlines()
    assert json.loads(lines[-1])['payload']['session_id'] == 't1'


def test_debug_logs_malformed_payload_raw(tmp_path):
    _run('{"truncated":', tmp_path, debug=True)
    entry = json.loads((tmp_path / 'debug.log').read_text().splitlines()[-1])
    assert entry['payload'] is None
    assert entry['raw'] == '{"truncated":'


def test_unwritable_log_still_exits_zero(tmp_path):
    blocker = tmp_path / 'file'
    blocker.write_text('x')
    result = _run('{}', blocker, debug=True)
    assert result.returncode == 0


def test_launcher_does_not_import_coda_package():
    result = subprocess.run(
        [sys.executable, '-I', '-X', 'importtime', str(_MAIN)],
        input='{}', text=True, capture_output=True, timeout=30, check=False)
    imported = [line for line in result.stderr.splitlines()
                if line.rstrip().endswith('coda')
                or '| coda.' in line]
    assert result.returncode == 0
    assert imported == []

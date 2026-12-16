"""Tests for the hook launcher (bin/coda-hook) and its entry point."""

import json
import os
import pathlib
import statistics
import subprocess
import sys
import time

import pytest

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_LAUNCHER = _ROOT / 'bin' / 'coda-hook'
_MAIN = _ROOT / 'bin' / 'coda_hook_main.py'
_FIXTURE = _ROOT / 'tests' / 'fixtures' / 'stop_payload.json'


def _payload(message):
    return json.dumps({
        'session_id': 't1',
        'cwd': '/tmp',
        'hook_event_name': 'Stop',
        'stop_hook_active': False,
        'last_assistant_message': message,
    })


def _run(stdin, tmp_path, debug=False, env_extra=None):
    env = {**os.environ, 'CODA_HOME': str(tmp_path),
           'CODA_CLAUDE_DIR': str(tmp_path / 'no-claude-dir'),
           **(env_extra or {})}
    env.pop('CODA_DEBUG', None)
    if debug:
        env['CODA_DEBUG'] = '1'
    return subprocess.run(
        [str(_LAUNCHER)], input=stdin, text=True, env=env,
        capture_output=True, timeout=30, check=False)


def _log_entries(tmp_path, kind):
    lines = (tmp_path / 'debug.log').read_text().splitlines()
    entries = [json.loads(line) for line in lines]
    return [entry for entry in entries if entry['kind'] == kind]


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
    '{"session_id": 5}',
    '{"session_id": "t1", "last_assistant_message": 7}',
    _payload('I\'ve fixed it. All tests pass.'),
    _payload('Which option do you prefer?'),
])
def test_exits_zero_and_silent_on_any_input(stdin, tmp_path):
    result = _run(stdin, tmp_path)
    assert result.returncode == 0
    assert result.stdout == ''
    assert result.stderr == ''


def test_no_log_without_debug(tmp_path):
    _run(_FIXTURE.read_text(), tmp_path)
    assert not (tmp_path / 'debug.log').exists()


def test_debug_writes_payload_to_log(tmp_path):
    _run(_FIXTURE.read_text(), tmp_path, debug=True)
    entry = _log_entries(tmp_path, 'payload')[-1]
    assert entry['payload']['session_id'] == 't1'


def test_debug_logs_malformed_payload_raw(tmp_path):
    _run('{"truncated":', tmp_path, debug=True)
    entry = _log_entries(tmp_path, 'payload')[-1]
    assert entry['payload'] is None
    assert entry['raw'] == '{"truncated":'
    assert _log_entries(tmp_path, 'adapter')[-1]['event'] is None


def test_debug_logs_no_claim_decision(tmp_path):
    _run(_payload('Which option do you prefer?'), tmp_path, debug=True)
    entry = _log_entries(tmp_path, 'prefilter')[-1]
    assert entry['claimed'] is False
    assert entry['matches'] == []


def test_debug_logs_claim_decision_with_matches(tmp_path):
    _run(_payload('I\'ve fixed the bug.'), tmp_path, debug=True)
    entry = _log_entries(tmp_path, 'prefilter')[-1]
    assert entry['claimed'] is True
    assert entry['session_id'] == 't1'
    assert entry['matches'] == ['first_person: I\'ve fixed']


def test_unwritable_log_still_exits_zero(tmp_path):
    blocker = tmp_path / 'file'
    blocker.write_text('x')
    result = _run('{}', blocker, debug=True)
    assert result.returncode == 0


def test_internal_error_is_logged_and_exits_zero(tmp_path):
    broken_root = tmp_path / 'plugin'
    (broken_root / 'bin').mkdir(parents=True)
    (broken_root / 'bin' / 'coda_hook_main.py').write_text(
        _MAIN.read_text())  # No `coda` package beside it: import fails.
    env = {**os.environ, 'CODA_HOME': str(tmp_path / 'home'),
           'CODA_DEBUG': '1'}
    result = subprocess.run(
        [sys.executable, '-I', str(broken_root / 'bin' / 'coda_hook_main.py')],
        input='{}', text=True, env=env, capture_output=True, timeout=30,
        check=False)
    assert result.returncode == 0
    errors = _log_entries(tmp_path / 'home', 'error')
    assert 'ModuleNotFoundError' in errors[-1]['traceback']


def test_old_interpreter_falls_through_to_the_next_candidate(tmp_path):
    shim_dir = tmp_path / 'shims'
    shim_dir.mkdir()
    old = shim_dir / 'python3'
    old.write_text('#!/bin/sh\nexit 77\n')
    old.chmod(0o755)
    new = shim_dir / 'python'
    new.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    new.chmod(0o755)
    path = f'{shim_dir}{os.pathsep}/usr/bin{os.pathsep}/bin'
    result = _run(_payload('I\'ve fixed it.'), tmp_path, debug=True,
                  env_extra={'PATH': path})
    assert result.returncode == 0
    assert _log_entries(tmp_path, 'prefilter')[-1]['claimed'] is True


def test_no_interpreter_at_all_exits_zero(tmp_path):
    shim_dir = tmp_path / 'empty'
    shim_dir.mkdir()
    result = _run('{}', tmp_path, env_extra={'PATH': str(shim_dir)})
    assert result.returncode == 0


def test_no_claim_stop_imports_no_later_stage_modules():
    code = (
        'import runpy, sys, io\n'
        f'sys.stdin = io.StringIO({_payload("Which option?")!r})\n'
        f'ns = runpy.run_path({str(_MAIN)!r}, run_name="not_main")\n'
        'assert ns["main"]() == 0\n'
        'late = [m for m in sys.modules if m.startswith(("coda.plan", '
        '"coda.extract", "coda.checkers", "coda.engine", "coda.report"))]\n'
        'assert not late, late\n'
        'assert "coda.prefilter" in sys.modules\n')
    result = subprocess.run([sys.executable, '-I', '-c', code],
                            capture_output=True, text=True, timeout=30,
                            check=False)
    assert result.returncode == 0, result.stderr


def test_no_claim_stop_median_wall_time_under_80ms(tmp_path):
    stdin = _payload('Which option do you prefer?')
    def median_ms(command, runs=15):
        durations = []
        for _ in range(runs):
            start = time.perf_counter()
            if command is None:
                _run(stdin, tmp_path)
            else:
                subprocess.run(command, capture_output=True, check=False)
            durations.append((time.perf_counter() - start) * 1000)
        return statistics.median(durations)

    bare = [sys.executable, '-I', '-S', '-c', 'pass']
    # Best of three batches, to ride out a busy machine.
    hook = min(median_ms(None) for _ in range(3))
    floor = min(median_ms(bare) for _ in range(3))
    print(f'\nno-claim stop: median={hook:.0f}ms, bare python start='
          f'{floor:.0f}ms, overhead={hook - floor:.0f}ms, '
          f'load={os.getloadavg()[0]:.1f}')
    # Wall-clock limits are meaningless on a shared or loaded machine, so the
    # hard limit is opt-in: CODA_ENFORCE_TIMING=1 on a quiet machine or CI.
    if os.environ.get('CODA_ENFORCE_TIMING') == '1':
        assert hook < 80

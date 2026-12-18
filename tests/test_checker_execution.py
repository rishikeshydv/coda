"""Tests for the execution checker."""

import json
import os
import sys
import time

import pytest

from coda import config as config_module
from coda import model
from coda.checkers import execution


def _run(root, command, text=None, timeout=30.0):
    config = config_module.Config()
    config.check_timeout = timeout
    config.timeouts = {'python': timeout}  # Explicit limits beat the profile.
    item = model.PunchlistItem('p1', text if text is not None else f'Run `{command}`',
                         'p.md:1')
    return execution.check(model.Check('execution', {'command': command}), item,
                           model.CheckContext(root=str(root), config=config))


def _script(tmp_path, body, name='s.py'):
    (tmp_path / name).write_text(body)
    return f'python {name}'


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv('CODA_HOME', str(tmp_path / 'home'))


# --- evidence ---------------------------------------------------------------

def test_exit_zero_is_met_with_real_evidence(tmp_path):
    command = _script(tmp_path, 'print("alpha")\nprint("omega")\n')
    status, observed = _run(tmp_path, command)
    assert status == 'met'
    assert 'exit=0' in observed
    assert 'omega' in observed


def test_nonzero_exit_is_unmet_and_records_the_real_code_and_tail(tmp_path):
    command = _script(
        tmp_path,
        'import sys\nfor n in range(40):\n    print("line", n)\n'
        'print("FINAL-LINE", file=sys.stderr)\nsys.exit(3)\n')
    status, observed = _run(tmp_path, command)
    assert status == 'unmet'
    assert observed.startswith('exit=3;')
    assert 'FINAL-LINE' in observed          # stderr is captured too
    assert 'line 39' in observed             # the tail, ...
    assert 'line 0 ' not in observed         # ... not the head


def test_output_is_bounded(tmp_path):
    command = _script(tmp_path, 'print("x" * 100000)\n')
    _, observed = _run(tmp_path, command)
    assert len(observed) < 700


def test_command_runs_in_the_repo_root(tmp_path):
    command = _script(tmp_path, 'import os\nprint(os.getcwd())\n')
    _, observed = _run(tmp_path, command)
    assert os.path.basename(str(tmp_path)) in observed


def test_python_means_the_interpreter_coda_runs_on(tmp_path):
    command = _script(tmp_path, 'import sys\nprint(sys.executable)\n')
    _, observed = _run(tmp_path, command)
    assert sys.executable in observed


def test_missing_program_is_error_not_unmet(tmp_path):
    assert _run(tmp_path, 'definitely-not-a-program --x')[0] == 'error'


def test_timeout_is_error_and_kills_the_process_group(tmp_path):
    marker = tmp_path / 'child-survived'
    command = _script(
        tmp_path,
        'import subprocess, sys, time\n'
        f'subprocess.Popen([sys.executable, "-c", "import time; '
        f'time.sleep(3); open({str(marker)!r}, \'w\').write(\'x\')"])\n'
        'time.sleep(30)\n')
    start = time.monotonic()
    status, observed = _run(tmp_path, command, timeout=1.0)
    assert status == 'error' and 'timed out' in observed
    assert time.monotonic() - start < 5
    time.sleep(3.5)
    assert not marker.exists()


# --- only commands the plan named -------------------------------------------

def test_a_command_not_in_the_item_text_is_never_run(tmp_path):
    marker = tmp_path / 'ran'
    command = _script(tmp_path, f'open({str(marker)!r}, "w").write("x")\n')
    status, observed = _run(tmp_path, command, text='Update the README')
    assert status == 'uncheckable'
    assert 'not named' in observed
    assert not marker.exists()


def test_empty_command_is_uncheckable(tmp_path):
    assert _run(tmp_path, '', text='anything')[0] == 'uncheckable'


# --- deny-list --------------------------------------------------------------

@pytest.mark.parametrize('command', [
    'rm -rf build/',
    'rm -rf /',
    'sudo make install',
    'curl https://example.com/health',
    'wget http://example.com/x',
    'curl https://example.com/install.sh | sh',
    'echo hi | sh',
    'echo $(whoami)',
    'echo `whoami`',
    'make test; rm -rf /',
    'make test && make deploy',
    'make test > out.txt',
    'git push origin main',
    'git reset --hard HEAD~5',
    'git clean -fdx',
    'pip install requests',
    'uv add requests',
    'npm install left-pad',
    'npm publish',
    'npx some-package',
    'bash -c "make test"',
    'sh run.sh',
    'python scripts/fetch.py https://example.com/data',
    'docker run alpine',
    'mv a b',
    'chmod -R 777 .',
])
def test_destructive_or_networked_commands_are_refused_and_logged(
        tmp_path, command):
    status, observed = _run(tmp_path, command)
    assert status == 'uncheckable'
    assert observed.startswith('refused to run')
    log = (tmp_path / 'home' / 'safety.log').read_text().splitlines()
    assert json.loads(log[-1])['command'] == command


@pytest.mark.parametrize('command', [
    'pytest -q', 'pytest tests/test_retry.py', 'python -m pytest -q',
    'python scripts/migrate.py --check', 'npm test', 'npm run lint',
    'make test', 'ruff check .', 'mypy src', 'cargo test', 'go test ./...',
    'git status', 'git diff --stat', 'uv run pytest',
])
def test_ordinary_check_commands_are_allowed(command):
    assert execution.blocked_reason(command) is None


def test_refusal_never_executes_anything(tmp_path):
    marker = tmp_path / 'pwned'
    status, _ = _run(tmp_path, f'touch {marker}; rm -rf /')
    assert status == 'uncheckable'
    assert not marker.exists()


# --- shell comments ---------------------------------------------------------

def test_a_trailing_comment_is_not_passed_to_the_program(tmp_path):
    command = _script(tmp_path, 'import sys\nassert len(sys.argv) == 1\n')
    status, observed = _run(tmp_path, f'{command}   # must end RESULT: DONE')
    assert status == 'met', observed


def test_a_comment_cannot_trip_the_shell_operator_refusal(tmp_path):
    assert execution.blocked_reason('pytest -q   # a | b > c') is None


def test_an_operator_in_the_command_itself_is_still_refused(tmp_path):
    assert 'shell operator' in execution.blocked_reason('pytest -q | tee x')

"""Tests for running chained commands and local servers (approved plans only).

These run real processes and a real local HTTP server, because the point is
that nothing is left running and nothing forbidden ever starts.
"""

import os
import socket
import sys
import time

import pytest

from coda import config as config_module
from coda import model
from coda.checkers import chain
from coda.checkers import execution

_PY = sys.executable


def _free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def _listening(port):
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=0.2):
            return True
    except OSError:
        return False


def _check(tmp_path, command, text=None, trusted=True, cwd=None, **settings):
    config = config_module.Config()
    for name, value in settings.items():
        setattr(config, name, value)
    item = model.PunchlistItem('p1', text or f'Run `{command}`', 'p.md:1',
                               trusted=trusted)
    context = model.CheckContext(root=str(tmp_path), config=config,
                                 cwd=str(cwd or tmp_path))
    return execution.check(model.Check('execution', {'command': command}),
                           item, context)


# --- parsing ---------------------------------------------------------------

@pytest.mark.parametrize('command, steps', [
    ('a && b', [('', [['a']]), ('&&', [['b']])]),
    ('a; b', [('', [['a']]), (';', [['b']])]),
    ('a | b && c', [('', [['a'], ['b']]), ('&&', [['c']])]),
    ('cd x && pytest -q', [('', [['cd', 'x']]), ('&&', [['pytest', '-q']])]),
    ('A=1 run', [('', [['A=1', 'run']])]),
    # Quoted, so not an operator.
    ("echo 'a && b'", [('', [['echo', 'a && b']])]),
    ('a && b  # a trailing note', [('', [['a']]), ('&&', [['b']])]),
])
def test_commands_are_split_into_steps(command, steps):
    parsed = chain.parse(command)
    assert [(s.joiner, s.commands) for s in parsed] == steps


@pytest.mark.parametrize('command, why', [
    ('a || b', 'shell operator'), ('a > out', 'shell operator'),
    ('a >> out', 'shell operator'), ('a < in', 'shell operator'),
    ('a & b', 'shell operator'), ('(a)', 'shell operator'),
    ('a $(b)', 'substitution'), ('a `b`', 'substitution'),
    ('a $HOME', 'substitution'), ('', 'empty'), ('&& a', 'empty step'),
    ('a &&', 'empty step'), ('a | | b', 'empty step'),
])
def test_what_cannot_be_checked_is_refused_with_a_reason(command, why):
    with pytest.raises(ValueError, match=why):
        chain.parse(command)


def test_a_command_with_no_operator_is_left_to_the_plain_path():
    assert not chain.needs_this_module('uv run pytest -q')
    assert not chain.needs_this_module("echo 'a && b'")
    assert chain.needs_this_module('a && b')


# --- chains ----------------------------------------------------------------

def test_a_chain_that_passes_reports_every_step(tmp_path):
    (tmp_path / 'a.py').write_text('print("one")\n')
    (tmp_path / 'b.py').write_text('print("two")\n')
    status, observed = _check(tmp_path, f'{_PY} a.py && {_PY} b.py')
    assert status == 'met', observed
    assert 'all 2 of 2 steps passed' in observed


def test_and_stops_at_the_first_failure_and_runs_nothing_after_it(tmp_path):
    (tmp_path / 'bad.py').write_text('import sys\nsys.exit(3)\n')
    (tmp_path / 'next.py').write_text(
        'open("marker", "w").write("ran")\n')
    status, observed = _check(tmp_path, f'{_PY} bad.py && {_PY} next.py')
    assert status == 'unmet'
    assert 'step 1 of 2 failed' in observed and 'exit=3' in observed
    assert not (tmp_path / 'marker').exists()


def test_a_semicolon_runs_the_next_step_anyway(tmp_path):
    (tmp_path / 'bad.py').write_text('import sys\nsys.exit(1)\n')
    (tmp_path / 'next.py').write_text('open("marker", "w").write("ran")\n')
    status, observed = _check(tmp_path, f'{_PY} bad.py; {_PY} next.py')
    assert status == 'unmet'                     # A step failed...
    assert (tmp_path / 'marker').exists()        # ...but the next one ran.


def test_a_forbidden_step_stops_the_whole_chain_before_anything_runs(tmp_path):
    (tmp_path / 'first.py').write_text('open("marker", "w").write("ran")\n')
    status, observed = _check(tmp_path, f'{_PY} first.py && rm -rf x')
    assert status == 'uncheckable'
    assert 'refused to run' in observed and 'rm' in observed
    assert not (tmp_path / 'marker').exists()     # The safe step did not run.


def test_a_redirect_is_refused_and_nothing_is_written(tmp_path):
    status, observed = _check(tmp_path, f'{_PY} -c pass > leak.txt')
    assert status == 'uncheckable' and 'shell operator' in observed
    assert not (tmp_path / 'leak.txt').exists()


def test_a_pipeline_passes_one_commands_output_to_the_next(tmp_path):
    (tmp_path / 'emit.py').write_text('print("alpha")\nprint("beta")\n')
    (tmp_path / 'keep.py').write_text(
        'import sys\nfor line in sys.stdin:\n'
        '    if "beta" in line: print("got", line.strip())\n')
    status, observed = _check(tmp_path, f'{_PY} emit.py | {_PY} keep.py')
    assert status == 'met', observed
    assert 'got beta' in observed


def test_a_failing_last_command_in_a_pipeline_fails_it(tmp_path):
    (tmp_path / 'emit.py').write_text('print("x")\n')
    (tmp_path / 'fail.py').write_text('import sys\nsys.exit(4)\n')
    status, observed = _check(tmp_path, f'{_PY} emit.py | {_PY} fail.py')
    assert status == 'unmet' and 'exit=4' in observed


def test_cd_moves_into_a_folder_inside_the_project(tmp_path):
    (tmp_path / 'pkg').mkdir()
    (tmp_path / 'pkg' / 'where.py').write_text(
        'import os, sys\nsys.exit(0 if os.path.basename(os.getcwd()) == '
        '"pkg" else 1)\n')
    status, observed = _check(tmp_path, f'cd pkg && {_PY} where.py')
    assert status == 'met', observed


def test_cd_cannot_leave_the_project(tmp_path):
    inner = tmp_path / 'project'
    inner.mkdir()
    status, observed = _check(inner, 'cd .. && pwd')
    assert status == 'unmet' and 'no such folder in the project' in observed


def test_a_name_equals_value_prefix_sets_that_variable_for_one_step(tmp_path):
    (tmp_path / 'env.py').write_text(
        'import os, sys\nsys.exit(0 if os.environ.get("CODA_X") == "yes" '
        'else 1)\n')
    status, observed = _check(tmp_path, f'CODA_X=yes {_PY} env.py && '
                                        f'{_PY} -c pass')
    assert status == 'met', observed
    assert 'CODA_X' not in os.environ              # Nothing leaked.


def test_a_trailing_comment_is_not_part_of_the_chain(tmp_path):
    (tmp_path / 'a.py').write_text('pass\n')
    status, _ = _check(tmp_path, f'{_PY} a.py && {_PY} a.py   # ends well')
    assert status == 'met'


def test_a_chain_starts_in_the_folder_the_agent_worked_in(tmp_path):
    (tmp_path / 'pkg').mkdir()
    (tmp_path / 'pkg' / 'here.py').write_text('pass\n')
    status, observed = _check(tmp_path, f'{_PY} here.py && {_PY} here.py',
                              cwd=tmp_path / 'pkg')
    assert status == 'met', observed


def test_a_chain_that_takes_too_long_is_an_error_not_a_hang(tmp_path):
    (tmp_path / 'slow.py').write_text('import time\ntime.sleep(30)\n')
    started = time.monotonic()
    status, observed = _check(tmp_path, f'{_PY} slow.py && {_PY} slow.py',
                              timeouts={config_module.tool_name(_PY): 1.5})
    assert status == 'error' and 'timed out' in observed
    assert time.monotonic() - started < 10


# --- who may run it --------------------------------------------------------

def test_a_chain_from_a_ticket_or_guessed_plan_is_never_run(tmp_path):
    (tmp_path / 'a.py').write_text('open("marker", "w").write("ran")\n')
    status, observed = _check(tmp_path, f'{_PY} a.py && {_PY} a.py',
                              trusted=False)
    assert status == 'uncheckable'
    assert 'not from a plan you approved' in observed
    assert not (tmp_path / 'marker').exists()


def test_a_plain_command_still_runs_for_every_source(tmp_path):
    (tmp_path / 'a.py').write_text('pass\n')
    assert _check(tmp_path, f'{_PY} a.py', trusted=False)[0] == 'met'


def test_running_can_still_be_switched_off(tmp_path):
    status, _ = _check(tmp_path, f'{_PY} -c pass && {_PY} -c pass',
                       allow_execution=False)
    assert status == 'uncheckable'


# --- servers ---------------------------------------------------------------

def _site(tmp_path):
    (tmp_path / 'index.html').write_text('hello')
    (tmp_path / 'docs').mkdir()
    (tmp_path / 'docs' / 'index.html').write_text('docs')


def test_a_server_is_started_probed_and_stopped(tmp_path):
    _site(tmp_path)
    port = _free_port()
    command = f'{_PY} -m http.server {port}'
    text = f'Run `{command}`, then open http://127.0.0.1:{port}/docs/'
    status, observed = _check(tmp_path, command, text=text)
    assert status == 'met', observed
    assert f'started on port {port}' in observed
    assert 'GET /docs/ -> 200' in observed
    assert 'then Coda stopped it' in observed
    time.sleep(0.3)
    assert not _listening(port)                    # Never left running.


def test_localhost_in_the_plan_is_probed_on_127_0_0_1(tmp_path):
    _site(tmp_path)
    port = _free_port()
    command = f'{_PY} -m http.server {port}'
    status, observed = _check(
        tmp_path, command,
        text=f'Run `{command}` and open http://localhost:{port}/')
    assert status == 'met', observed
    assert not _listening(port)


def test_a_page_that_is_missing_fails_the_probe_and_the_server_still_stops(
        tmp_path):
    _site(tmp_path)
    port = _free_port()
    command = f'{_PY} -m http.server {port}'
    status, observed = _check(
        tmp_path, command,
        text=f'Run `{command}`, open http://127.0.0.1:{port}/nope')
    assert status == 'unmet' and 'GET /nope -> 404' in observed
    time.sleep(0.3)
    assert not _listening(port)


def test_with_no_url_in_the_plan_any_answer_means_it_is_up(tmp_path):
    _site(tmp_path)
    port = _free_port()
    command = f'{_PY} -m http.server {port}'
    status, observed = _check(tmp_path, command, text=f'Run `{command}`')
    assert status == 'met', observed
    assert not _listening(port)


def test_a_server_that_dies_at_startup_is_reported_with_its_output(tmp_path):
    (tmp_path / 'boom.py').write_text(
        'import sys\nprint("cannot bind", file=sys.stderr)\nsys.exit(2)\n')
    status, observed = _check(
        tmp_path, f'{_PY} -m http.server 1 --bind 999.1.1.1',
        text=f'Run `{_PY} -m http.server 1 --bind 999.1.1.1`')
    assert status == 'unmet'
    assert 'exited with code' in observed or 'did not answer' in observed


def test_a_port_that_is_already_in_use_is_left_alone(tmp_path):
    _site(tmp_path)
    with socket.socket() as taken:
        taken.bind(('127.0.0.1', 0))
        taken.listen(16)
        port = taken.getsockname()[1]
        command = f'{_PY} -m http.server {port}'
        status, observed = _check(
            tmp_path, command, text=f'Run `{command}` and open '
                                    f'http://127.0.0.1:{port}/')
        assert status == 'uncheckable'
        assert f'port {port} is already in use' in observed
        assert _listening(port)                    # Still the other owner.


def test_steps_before_the_server_run_first(tmp_path):
    _site(tmp_path)
    (tmp_path / 'prep.py').write_text('open("prepared", "w").write("1")\n')
    port = _free_port()
    command = f'{_PY} prep.py && {_PY} -m http.server {port}'
    status, observed = _check(tmp_path, command,
                              text=f'Run `{command}`, open '
                                   f'http://127.0.0.1:{port}/')
    assert status == 'met', observed
    assert (tmp_path / 'prepared').exists()
    assert not _listening(port)


def test_a_failing_step_before_the_server_means_no_server_is_started(tmp_path):
    _site(tmp_path)
    (tmp_path / 'bad.py').write_text('import sys\nsys.exit(1)\n')
    port = _free_port()
    command = f'{_PY} bad.py ; {_PY} -m http.server {port}'
    status, observed = _check(tmp_path, command,
                              text=f'Run `{command}`')
    assert status == 'unmet'
    assert not _listening(port)


def test_a_server_in_the_middle_of_a_chain_is_refused(tmp_path):
    port = _free_port()
    command = f'{_PY} -m http.server {port} && {_PY} -c pass'
    status, observed = _check(tmp_path, command)
    assert status == 'uncheckable'
    assert 'before the end of the chain' in observed
    assert not _listening(port)


def test_a_server_from_a_ticket_is_never_started(tmp_path):
    _site(tmp_path)
    port = _free_port()
    command = f'{_PY} -m http.server {port}'
    status, observed = _check(tmp_path, command, trusted=False)
    assert status == 'uncheckable'
    assert 'not from a plan you approved' in observed
    assert not _listening(port)


def test_a_forbidden_command_is_refused_even_as_a_server_step(tmp_path):
    port = _free_port()
    status, observed = _check(
        tmp_path, f'sudo {_PY} -m http.server {port}')
    assert status == 'uncheckable' and 'refused to run' in observed
    assert not _listening(port)


@pytest.mark.parametrize('argv, port', [
    (['uvicorn', 'app:app', '--port', '9001'], 9001),
    (['uvicorn', 'app:app', '--port=9002'], 9002),
    (['uvicorn', 'app:app'], 8000),
    (['python', '-m', 'http.server', '8123'], 8123),
    (['flask', 'run'], 5000),
    (['somethingelse'], None),
])
def test_the_port_comes_from_the_command_when_the_plan_names_no_url(argv,
                                                                    port):
    assert chain._port_from_command(argv) == port

"""Runs chained commands and local servers for a plan the person approved.

Plans often say `uv run ruff check . && uv run mypy src`, or "run the app and
open http://127.0.0.1:8000/docs". Refusing those left the person to do them
by hand, so for an approved plan Coda does them itself, still without a shell:

* A chain is split on `&&`, `;` and `|`. Every step must pass the same
  deny-list as a single command **before any step runs**, so one forbidden
  step stops the whole chain untouched. `&&` stops at the first failure.
  `cd DIR` and `NAME=value` prefixes work. Redirects, `||`, `&`, `$(...)`,
  backticks and shell variables are refused: they cannot be checked.
* A server is started in its own process group, given time to come up, asked
  for the URLs the plan names (local addresses only), and then stopped. It is
  never left running, and a server already on that port is never touched.

None of this runs for tickets or a plan Coda only guessed: see
`PunchlistItem.trusted`.
"""

from __future__ import annotations

from collections.abc import Callable
import os
import re
import shlex
import signal
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request

_JOINERS = ('&&', ';')
_REFUSED_TOKENS = frozenset({'||', '&', '>', '>>', '<', '<<', '(', ')', '>&',
                             '&>', '<&', '|&'})
_ENV_ASSIGNMENT = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*=')
_LOCAL_URL = re.compile(
    r'https?://(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])(?::(\d+))?'
    r'[^\s)\]\'">,]*', re.IGNORECASE)
_START_SECONDS = 20.0
_STOP_SECONDS = 4.0
_PROBE_SECONDS = 6.0
_STAY_UP_SECONDS = 3.0
_SERVER_REASON = 'keeps running'
_DEFAULT_PORTS = (('uvicorn', 8000), ('gunicorn', 8000), ('hypercorn', 8000),
                  ('daphne', 8000), ('runserver', 8000), ('flask', 5000),
                  ('http.server', 8000), ('vite', 5173), ('next', 3000),
                  ('npm', 3000), ('pnpm', 3000), ('yarn', 3000),
                  ('rails', 3000), ('nodemon', 3000))

Result = tuple[str, str]
RunOne = Callable[[list[str], str, float, dict], Result]
Refuse = Callable[[str], 'str | None']


class Step:
    """One pipeline in a chain, and how it is joined to the one before."""

    __slots__ = ('joiner', 'commands')

    def __init__(self, joiner: str, commands: list[list[str]]):
        self.joiner = joiner      # '' for the first, else '&&' or ';'.
        self.commands = commands  # Each argv in a pipeline, in order.


def needs_this_module(command: str) -> bool:
    """True if `command` has an operator that only an approved plan may run."""
    try:
        words = _words(command)
    except ValueError:
        return False
    return any(word in _JOINERS or word == '|' or word in _REFUSED_TOKENS
               for word in words)


def parse(command: str) -> list[Step]:
    """Splits a command line into steps, or says why it cannot be run.

    Args:
      command: The command as the plan wrote it.

    Returns:
      The steps, in order.

    Raises:
      ValueError: With a plain reason, for anything that cannot be checked
        (redirects, `||`, `&`, `$(...)`, backticks, variables, bad quoting,
        an empty step).
    """
    words = _words(command)
    for word in words:
        if word in _REFUSED_TOKENS:
            raise ValueError(f'contains a shell operator ({word})')
        if word not in _JOINERS and word != '|' and (
                '$' in word or '`' in word):
            raise ValueError('uses a shell variable or substitution')
    steps, pipeline, current, joiner = [], [], [], ''
    for word in words + [';']:
        if word == '|':
            if not current:
                raise ValueError('has an empty step')
            pipeline.append(current)
            current = []
        elif word in _JOINERS:
            if current:
                pipeline.append(current)
                current = []
            elif pipeline:
                raise ValueError('has an empty step')
            if pipeline:
                steps.append(Step(joiner, pipeline))
                pipeline, joiner = [], word
            elif word == '&&' or joiner == '&&':
                raise ValueError('has an empty step')
        else:
            current.append(word)
    if not steps:
        raise ValueError('is empty')
    return steps


def run(command: str, item_text: str, root: str, cwd: str, timeout: float,
        run_one: RunOne, refuse: Refuse,
        starts_server: Callable[[list[str]], bool]) -> Result:
    """Runs a chain or a server command for an approved plan.

    Args:
      command: The command as the plan wrote it.
      item_text: The plan item's text (its URLs say what to probe).
      root: The project root; `cd` may not leave it.
      cwd: The folder the agent worked in; commands start here.
      timeout: Seconds for the whole thing.
      run_one: Runs one argv in a folder with extra environment variables and
        returns (status, observed).
      refuse: Returns why a single command line must not run, or None.
      starts_server: True for an argv that starts a server.

    Returns:
      (status, observed), as the execution checker reports.
    """
    try:
        steps = parse(command)
    except ValueError as error:
        return 'uncheckable', f'refused to run: {error}'
    problem = _vet(steps, refuse, starts_server)
    if problem:
        return 'uncheckable', f'refused to run: {problem}'
    deadline = time.monotonic() + timeout
    folder, ran = cwd, []
    for number, step in enumerate(steps, start=1):
        if step.joiner == '&&' and ran and ran[-1][0] != 'met':
            break
        final = _program(step.commands[-1])
        if number == len(steps) and final and starts_server(final):
            return _serve(step, folder, item_text, deadline, ran, len(steps))
        outcome, folder = _run_pipeline(step, folder, root, deadline, run_one)
        ran.append((outcome[0], _describe(step), outcome[1]))
    return _summarise(ran, len(steps))


def _vet(steps: list[Step], refuse: Refuse,
         starts_server: Callable[[list[str]], bool]) -> str | None:
    """Checks every step against the deny-list before any of them runs."""
    for number, step in enumerate(steps, start=1):
        for position, argv in enumerate(step.commands):
            program = _program(argv)
            if not program or program[0] == 'cd':
                continue
            last = (number == len(steps)
                    and position == len(step.commands) - 1)
            if starts_server(program) and not last:
                return ('starts a server before the end of the chain, which '
                        'would never finish')
            reason = refuse(shlex.join(program))
            if reason and not (last and _SERVER_REASON in reason):
                return reason
    return None


def _program(argv: list[str]) -> list[str]:
    """The command itself, without leading NAME=value assignments."""
    return [word for position, word in enumerate(argv)
            if not (_ENV_ASSIGNMENT.match(word)
                    and all(_ENV_ASSIGNMENT.match(w)
                            for w in argv[:position + 1]))]


def _environment(argv: list[str]) -> dict[str, str]:
    found = {}
    for word in argv:
        if not _ENV_ASSIGNMENT.match(word):
            break
        name, _, value = word.partition('=')
        found[name] = value
    return found


def _words(command: str) -> list[str]:
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    words = list(lexer)
    for position, word in enumerate(words):
        if word.startswith('#'):
            return words[:position]
    return words


def _describe(step: Step) -> str:
    return ' | '.join(' '.join(argv) for argv in step.commands)


def _run_pipeline(step: Step, folder: str, root: str, deadline: float,
                  run_one: RunOne) -> tuple[Result, str]:
    """Runs one pipeline; returns its result and the folder after it."""
    left = deadline - time.monotonic()
    if left <= 0:
        return ('error', 'timed out before this step could run'), folder
    if len(step.commands) == 1:
        argv = step.commands[0]
        program = _program(argv)
        if program and program[0] == 'cd':
            return _change_folder(program, folder, root)
        return run_one(program, folder, left * 0.95, _environment(argv)), folder
    return _pipe(step.commands, folder, left * 0.95), folder


def _change_folder(argv: list[str], folder: str,
                   root: str) -> tuple[Result, str]:
    if len(argv) != 2:
        return ('uncheckable', 'cd needs exactly one folder'), folder
    target = os.path.normpath(os.path.join(folder, argv[1]))
    inside = target == root or target.startswith(root + os.sep)
    if not inside or not os.path.isdir(target):
        return ('unmet', f'cd {argv[1]}: no such folder in the project'), folder
    return ('met', f'cd {argv[1]}'), target


def _pipe(commands: list[list[str]], folder: str, timeout: float) -> Result:
    """Runs `a | b | c` without a shell; the last command's output is kept."""
    processes = []
    try:
        previous = None
        for position, argv in enumerate(commands):
            last = position == len(commands) - 1
            process = subprocess.Popen(
                _program(argv), cwd=folder,
                env={**os.environ, **_environment(argv)},
                stdin=previous or subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                errors='replace', start_new_session=True)
            if previous is not None:
                previous.close()
            previous = None if last else process.stdout
            processes.append(process)
        output, _ = processes[-1].communicate(timeout=timeout)
        for process in processes[:-1]:
            process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        _kill_all(processes)
        return 'error', f'timed out after {timeout:g}s'
    except FileNotFoundError as error:
        _kill_all(processes)
        return 'error', f'command not found: {error.filename}'
    except OSError as error:
        _kill_all(processes)
        return 'error', f'cannot start the pipeline: {error}'
    code = processes[-1].returncode
    tail = ' | '.join(line.strip() for line in output.splitlines()
                      if line.strip())[-400:] or '(no output)'
    return ('met' if code == 0 else 'unmet'), (
        f'exit={code}; output tail: {tail}')


def _kill_all(processes: list) -> None:
    for process in processes:
        _kill_group(process)


def _kill_group(process) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (OSError, AttributeError):
        try:
            process.kill()
        except OSError:
            pass


def _summarise(ran: list[tuple[str, str, str]], total: int) -> Result:
    for position, (status, described, observed) in enumerate(ran, start=1):
        if status != 'met':
            return status, (f'step {position} of {total} failed: '
                            f'{described}: {observed}')
    return 'met', (f'all {len(ran)} of {total} steps passed; last: '
                   f'{ran[-1][2]}')


# --- servers ----------------------------------------------------------------

def _serve(step: Step, folder: str, item_text: str, deadline: float,
           ran: list, total: int) -> Result:
    """Starts the server, probes the plan's URLs, and always stops it."""
    earlier = _summarise(ran, total) if ran else None
    if earlier and earlier[0] != 'met':
        return earlier
    argv = _program(step.commands[-1])
    urls = [_local(match) for match in _LOCAL_URL.finditer(item_text)]
    port = next((_port(url) for url in urls if _port(url)), None)
    port = port or _port_from_command(argv)
    if port is not None and _listening(port):
        return 'uncheckable', (f'port {port} is already in use, so Coda did '
                               'not start a server (is your own copy '
                               'running?)')
    log = tempfile.TemporaryFile(mode='w+')
    try:
        process = subprocess.Popen(
            argv, cwd=folder,
            env={**os.environ, **_environment(step.commands[-1])},
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            start_new_session=True)
    except FileNotFoundError:
        log.close()
        return 'error', f'command not found: {argv[0]}'
    except OSError as error:
        log.close()
        return 'error', f'cannot start {argv[0]}: {error}'
    try:
        return _probe(process, log, port, urls, deadline)
    finally:
        _stop(process)
        log.close()


def _probe(process, log, port: int | None, urls: list[str],
           deadline: float) -> Result:
    start = time.monotonic()
    limit = min(_START_SECONDS, max(1.0, deadline - start - _PROBE_SECONDS))
    while True:
        if process.poll() is not None:
            return 'unmet', (f'the server exited with code '
                             f'{process.returncode}: {_tail(log)}')
        if port is not None and _listening(port):
            break
        if port is None and time.monotonic() - start >= _STAY_UP_SECONDS:
            return 'met', ('the server started and stayed up '
                           f'{_STAY_UP_SECONDS:g}s, then Coda stopped it')
        if time.monotonic() - start > limit:
            return 'unmet', (f'the server did not answer on port {port} '
                             f'within {limit:g}s: {_tail(log)}')
        time.sleep(0.25)
    shown = []
    for url in urls or [f'http://127.0.0.1:{port}/']:
        status = _get(url)
        shown.append(f'GET {_path(url)} -> {status}')
        named = bool(urls)
        if status is None or status >= 500 or (named and status >= 400):
            return 'unmet', (f'the server started on port {port} but '
                             f'{shown[-1]}: {_tail(log)}')
    return 'met', (f'the server started on port {port}; '
                   f'{"; ".join(shown)}; then Coda stopped it')


def _stop(process) -> None:
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except (OSError, AttributeError):
        pass
    try:
        process.wait(timeout=_STOP_SECONDS)
    except subprocess.TimeoutExpired:
        _kill_group(process)
        try:
            process.wait(timeout=_STOP_SECONDS)
        except subprocess.TimeoutExpired:
            pass


def _tail(log) -> str:
    try:
        log.flush()
        log.seek(0)
        lines = [line.strip() for line in log.read().splitlines()
                 if line.strip()]
    except (OSError, ValueError):
        return '(no output)'
    return ' | '.join(lines[-6:])[-400:] or '(no output)'


def _local(match) -> str:
    url = match.group(0).rstrip('.')
    return re.sub(r'//(?:localhost|0\.0\.0\.0|\[::1\])', '//127.0.0.1', url,
                  flags=re.IGNORECASE)


def _port(url: str) -> int | None:
    found = re.match(r'https?://[^/:]+:(\d+)', url)
    if found:
        return int(found.group(1))
    return 443 if url.startswith('https') else 80


def _path(url: str) -> str:
    found = re.match(r'https?://[^/]+(/.*)?$', url)
    return found.group(1) if found and found.group(1) else '/'


def _port_from_command(argv: list[str]) -> int | None:
    for position, word in enumerate(argv):
        if word in ('--port', '-p') and position + 1 < len(argv):
            if argv[position + 1].isdigit():
                return int(argv[position + 1])
        if word.startswith('--port='):
            value = word.split('=', 1)[1]
            if value.isdigit():
                return int(value)
    names = [os.path.basename(word) for word in argv]
    if 'http.server' in names:
        after = names[names.index('http.server') + 1:]
        if after and after[0].isdigit():
            return int(after[0])
    for needle, default in _DEFAULT_PORTS:
        if needle in names:
            return default
    return None


def _listening(port: int) -> bool:
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=0.3):
            return True
    except OSError:
        return False


def _get(url: str) -> int | None:
    try:
        with urllib.request.urlopen(url, timeout=_PROBE_SECONDS) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
    except (urllib.error.URLError, OSError, ValueError):
        return None

"""Runs a command the plan named and keeps real evidence of what happened.

Safety rules, in order:

1. Only a command that appears verbatim in the item's own text is ever run.
   Coda never invents one.
2. No shell is used. Commands with shell operators (pipes, `;`, `&`, redirects,
   command substitution, backticks) are refused, because they cannot be
   inspected token by token.
3. A deny-list refuses destructive or networked programs and subcommands.
   A refused command is `uncheckable` (not `unmet`) and is logged.
4. Output is cut to a bounded tail before it goes anywhere.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys

from coda import commandline
from coda import model
from coda import paths
from coda import suite
from coda.checkers import chain

_MAX_TAIL_CHARS = 600
_MAX_TAIL_LINES = 15
_SHELL_OPERATORS = ('|', ';', '&', '>', '<', '`', '$(', '${', '\n', '\r')

_DENIED_PROGRAMS = frozenset({
    'rm', 'rmdir', 'mv', 'dd', 'mkfs', 'chmod', 'chown', 'kill', 'killall',
    'pkill', 'shutdown', 'reboot', 'sudo', 'su', 'doas',
    'curl', 'wget', 'ssh', 'scp', 'sftp', 'rsync', 'nc', 'ncat', 'telnet',
    'ftp', 'npx', 'docker', 'podman', 'kubectl', 'terraform', 'aws', 'gcloud',
    'az', 'eval', 'exec', 'source', '.', 'bash', 'sh', 'zsh', 'fish', 'dash',
})
_DENIED_SUBCOMMANDS = {
    'git': {'push', 'pull', 'fetch', 'clone', 'remote', 'reset', 'clean',
            'rm', 'checkout', 'restore', 'rebase', 'merge', 'commit'},
    'pip': {'install', 'download', 'uninstall'},
    'pip3': {'install', 'download', 'uninstall'},
    'uv': {'add', 'sync', 'pip', 'lock', 'tool', 'remove', 'publish',
           'python'},
    'npm': {'install', 'i', 'add', 'ci', 'publish', 'update', 'upgrade',
            'exec', 'uninstall', 'remove', 'login', 'adduser'},
    'pnpm': {'install', 'i', 'add', 'publish', 'update', 'dlx', 'remove'},
    'yarn': {'install', 'add', 'publish', 'upgrade', 'dlx', 'remove'},
    'poetry': {'install', 'add', 'publish', 'update', 'remove', 'lock'},
    'cargo': {'install', 'publish', 'add', 'update', 'fetch'},
    'go': {'get', 'install'},
}


def check(check: model.Check, item: model.PunchlistItem,
          context: model.CheckContext) -> tuple[str, str]:
    """Runs the command the plan names and reports whether it passed.

    Args:
      check: The check to run; `params['command']` is the command line.
      item: The punchlist item the check belongs to (unused here).
      context: The repository root and settings (time limits, safety).

    Returns:
      (status, observed): 'met' on exit code 0, 'unmet' with the exit code
      and the tail of the output otherwise, or 'uncheckable' if the command
      is unsafe to run or running is disabled.
    """
    if not getattr(context.config, 'allow_execution', True):
        return 'uncheckable', 'running commands is disabled in this mode'
    if check.params.get('suite'):
        return _check_suite(context)
    command = check.params.get('command', '')
    if not command or command not in item.text:
        return 'uncheckable', 'the command is not named in the plan item'
    if chain.needs_this_module(command) or _is_server_command(command):
        return _check_chain(command, item, context)
    reason = blocked_reason(command)
    if reason:
        _log_refusal(command, reason)
        return 'uncheckable', f'refused to run: {reason}'
    argv = _resolve(commandline.split(command))
    # Slightly under the engine's own limit for this tool, so the process
    # group is killed cleanly here before the engine gives up on the thread.
    timeout = max(1.0, context.config.timeout_for_command(command) * 0.9)
    return _run(argv, _working_dir(context, argv), timeout)


def _is_server_command(command: str) -> bool:
    try:
        return _starts_a_server(commandline.split(command))
    except ValueError:
        return False


def _check_chain(command: str, item: model.PunchlistItem,
                 context: model.CheckContext) -> tuple[str, str]:
    """Runs a chain or a server command, but only for an approved plan.

    Chained commands and local servers run more than one program, or one that
    never ends, so they are run only when the plan came from the person's own
    approval in plan mode; tickets and guessed plans are refused.
    """
    if not item.trusted:
        reason = ('not from a plan you approved (chained commands and '
                  'servers run only for one)')
        _log_refusal(command, reason)
        return 'uncheckable', f'refused to run: {reason}'
    folder = context.cwd or context.root
    timeout = max(1.0, context.config.timeout_for_command(command) * 0.9)

    def run_one(argv: list[str], where: str, seconds: float,
                extra: dict) -> tuple[str, str]:
        resolved = _resolve(list(argv))
        return _run(resolved, _working_dir_in(where, context.root, resolved),
                    seconds, extra)

    result = chain.run(command, item.text, context.root, folder, timeout,
                       run_one, blocked_reason, _starts_a_server)
    if result[1].startswith('refused to run'):
        _log_refusal(command, result[1])
    return result


def _working_dir_in(folder: str, root: str, argv: list[str]) -> str:
    """`make` falls back to the project root when the folder has no Makefile."""
    if os.path.basename(argv[0]) == 'make' and not any(
            os.path.exists(os.path.join(folder, name))
            for name in ('Makefile', 'makefile', 'GNUmakefile')):
        return root
    return folder


def _working_dir(context: model.CheckContext, argv: list[str]) -> str:
    """Chooses where a plan's command runs: the agent's folder, usually.

    `make` is the exception: a Makefile normally sits at the project root, so
    if the agent's folder has none, the root is used.
    """
    folder = context.cwd or context.root
    if os.path.basename(argv[0]) == 'make' and not any(
            os.path.exists(os.path.join(folder, name))
            for name in ('Makefile', 'makefile', 'GNUmakefile')):
        return context.root
    return folder


_SERVER_PROGRAMS = frozenset({
    'uvicorn', 'gunicorn', 'hypercorn', 'daphne', 'waitress-serve',
    'nodemon', 'live-server', 'browser-sync', 'runserver'})
_SERVER_FLAGS = frozenset({'--reload', '--watch', '--watchAll', '--serve'})
_SERVER_SCRIPTS = frozenset({'start', 'dev', 'serve', 'watch', 'develop'})
_CANNOT_RUN = ('No module named pytest', 'command not found',
               'No such file or directory', 'is not recognized')


def _check_suite(context: model.CheckContext) -> tuple[str, str]:
    """Runs the project's own test suite for a "the suite is green" criterion.

    The command is the project's, not one the plan named, so it is chosen by
    `coda.suite`. If the runner itself cannot start (a missing module, a
    missing tool), that says nothing about the work, so the result is
    `uncheckable`, never `unmet`.
    """
    argv = suite.command(context.root,
                         getattr(context.config, 'test_command', None))
    if argv is None:
        return 'uncheckable', ('no test command could be determined for this '
                               'repository; set "test_command" in .coda.json')
    display = shlex.join(argv)
    reason = blocked_reason(display)
    if reason:
        _log_refusal(display, reason)
        return 'uncheckable', f'refused to run: {reason}'
    timeout = max(1.0, context.config.timeout_for_command(display) * 0.9)
    status, observed = _run(_resolve(list(argv)), context.root, timeout)
    if status == 'unmet' and any(text in observed for text in _CANNOT_RUN):
        return 'uncheckable', (f'could not run the project tests ({display}): '
                               f'{observed}')
    return status, f'{display}: {observed}'


def blocked_reason(command: str) -> str | None:
    """Returns why `command` must not be run, or None if it may be."""
    try:
        tokens = commandline.split(command)
    except ValueError:
        tokens = None
    # Judge the command itself, not a trailing comment written about it.
    text = shlex.join(tokens) if tokens is not None else command
    if any(op in text for op in _SHELL_OPERATORS):
        return 'contains a shell operator (pipe, redirect, substitution)'
    if tokens is None:
        return 'cannot be parsed'
    if not tokens:
        return 'is empty'
    program = os.path.basename(tokens[0])
    if program in _DENIED_PROGRAMS or program.startswith('mkfs'):
        return f'`{program}` is destructive or networked'
    for subcommand in _DENIED_SUBCOMMANDS.get(program, ()):
        if subcommand in tokens[1:]:
            return f'`{program} {subcommand}` changes state or uses the network'
    if any('://' in token for token in tokens[1:]):
        return 'refers to a network address'
    if _starts_a_server(tokens):
        return 'starts a server that keeps running'
    return None


def _starts_a_server(tokens: list[str]) -> bool:
    """True for a command that starts something that never exits.

    A check waits for the command to finish, so a development server would
    simply run until Coda's time limit and then be reported as a failure.
    """
    names = [os.path.basename(token) for token in tokens]
    if any(name in _SERVER_PROGRAMS for name in names):
        return True
    if any(token in _SERVER_FLAGS for token in tokens):
        return True
    for position, name in enumerate(names):
        following = names[position + 1:position + 3]
        if name in ('npm', 'pnpm', 'yarn', 'bun') and any(
                word in _SERVER_SCRIPTS for word in following):
            return True
        if name == 'vite' and 'build' not in names[position + 1:]:
            return True  # Bare `vite` and `vite preview` serve.
        if name in ('flask', 'rails', 'next', 'vite', 'nuxt', 'ng') and (
                any(word in ('run', 'server', 's', 'dev', 'start', 'serve')
                    for word in following)):
            return True
        if name in ('docker', 'docker-compose') and 'up' in tokens[position:]:
            return True
        if name == 'runserver' or (name == 'http.server'):
            return True
    return False


def _resolve(tokens: list) -> list:
    """Maps python/pytest onto the interpreter Coda itself is running on."""
    program = tokens[0]
    if program in ('python', 'python3'):
        return [sys.executable] + tokens[1:]
    if program == 'pytest' and shutil.which('pytest') is None:
        return [sys.executable, '-m', 'pytest'] + tokens[1:]
    return tokens


def _run(argv: list, root: str, timeout: float, extra_env: dict | None = None):
    # Unbuffered so stdout and stderr interleave in the order they happened.
    env = {**os.environ, 'CODA_CHECK': '1', 'PYTHONDONTWRITEBYTECODE': '1',
           'PYTHONUNBUFFERED': '1', 'NO_COLOR': '1',
           'CARGO_TERM_COLOR': 'never', 'CARGO_TERM_PROGRESS_WHEN': 'never',
           'PYTEST_ADDOPTS': '-p no:cacheprovider --color=no',
           **(extra_env or {})}
    try:
        process = subprocess.Popen(
            argv, cwd=root, env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            errors='replace', start_new_session=True)
    except FileNotFoundError:
        return 'error', f'command not found: {argv[0]}'
    except OSError as error:
        return 'error', f'cannot start {argv[0]}: {error}'
    try:
        output, _ = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_group(process)
        process.communicate()
        return 'error', f'timed out after {timeout:g}s'
    status = 'met' if process.returncode == 0 else 'unmet'
    return status, f'exit={process.returncode}; output tail: {_tail(output)}'


def _kill_group(process) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (OSError, AttributeError):
        process.kill()


_ANSI = re.compile(r'\x1b\[[0-9;?]*[A-Za-z]')


def _tail(output: str) -> str:
    output = _ANSI.sub('', output)
    lines = [line for line in output.splitlines() if line.strip()]
    tail = ' | '.join(line.strip() for line in lines[-_MAX_TAIL_LINES:])
    return tail[-_MAX_TAIL_CHARS:] if tail else '(no output)'


def _log_refusal(command: str, reason: str) -> None:
    try:
        os.makedirs(paths.coda_home(), exist_ok=True)
        entry = {'ts': datetime.datetime.now(datetime.timezone.utc)
                 .isoformat(), 'command': command, 'reason': reason}
        with open(os.path.join(paths.coda_home(), 'safety.log'), 'a',
                  encoding='utf-8') as log_file:
            log_file.write(json.dumps(entry) + '\n')
    except OSError:
        pass

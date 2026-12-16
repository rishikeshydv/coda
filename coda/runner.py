"""Runs a coding agent on a task until Coda's checks say it is finished.

`coda run TASK.md` is the loop around everything else in Coda: it starts an
agent on the task, checks the repository against the task's checklist when the
agent stops, and starts the agent again with only the items still unmet,
until every item is met or the attempt limit is reached.

This is separate from the Stop hook. The hook sits inside one agent session
and answers "done" claims; this loop sits outside, so it works with any agent
that can be started from a command line, and it cannot be talked out of
checking.

Nothing here reads what the agent said. The only evidence is the repository.
"""

from __future__ import annotations

from collections.abc import Callable
import dataclasses
import os
import subprocess
import time

from coda import config as config_module
from coda import engine
from coda import model
from coda import paths
from coda.extract import extractor

DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_ATTEMPT_TIMEOUT = 1800.0
_OBSERVED_LIMIT = 400
_CLAUDE_TOOLS = 'Read,Edit,Write,Glob,Grep,Bash'


@dataclasses.dataclass
class LaunchResult:
    """What happened when the agent process ran.

    Attributes:
      exit_code: The process exit code, or None if it timed out or never
        started.
      seconds: Wall-clock time the process ran.
      output: Everything the agent printed (stdout and stderr together).
      problem: Why it did not run normally ('timed out', 'not found'...), or
        an empty string.
    """

    exit_code: int | None
    seconds: float
    output: str
    problem: str = ''


Launcher = Callable[[list[str], str, float], LaunchResult]


@dataclasses.dataclass
class Evaluation:
    """The repository checked against the task.

    Attributes:
      items: The task's punchlist.
      unmet: Items that are explicitly asked for and not true yet, with the
        evidence.
      errors: Items a checker could not decide (failed or timed out).
      met: How many items are confirmed.
    """

    items: list[model.PunchlistItem]
    unmet: list[tuple[model.PunchlistItem, model.Verdict]]
    errors: list[tuple[model.PunchlistItem, model.Verdict]]
    met: int

    @property
    def complete(self) -> bool:
        """True when nothing is unmet and nothing is undecided."""
        return not self.unmet and not self.errors


@dataclasses.dataclass
class Attempt:
    """One launch of the agent and the check that followed it."""

    number: int
    launch: LaunchResult
    evaluation: Evaluation | None


@dataclasses.dataclass
class RunResult:
    """The outcome of `run_task`.

    Attributes:
      status: 'complete' (every item met), 'incomplete' (attempts used up with
        items still unmet), 'agent-failed' (the agent could not be run), or
        'nothing-to-check' (the task has no checkable line).
      attempts: Every launch, in order.
      final: The last evaluation, or None if none was made.
    """

    status: str
    attempts: list[Attempt]
    final: Evaluation | None


def claude_command(prompt: str, budget_usd: float | None = None) -> list[str]:
    """Builds the command that runs Claude Code headless on `prompt`.

    Edits are accepted and the standard tools are allowed without prompting,
    because nobody is there to answer. That means the agent can run shell
    commands in the target directory: point this at a scratch copy or a
    branch, never at a repository you cannot afford to change.

    Args:
      prompt: The instruction for the agent.
      budget_usd: Spend cap per attempt, passed to Claude Code, or None.

    Returns:
      The argument list.
    """
    argv = ['claude', '-p', prompt, '--permission-mode', 'acceptEdits',
            '--allowedTools', _CLAUDE_TOOLS]
    if budget_usd is not None:
        argv += ['--max-budget-usd', f'{budget_usd:g}']
    return argv


def custom_command(template: list[str], prompt: str) -> list[str]:
    """Builds the command for any other agent: `template` plus the prompt.

    Args:
      template: The agent's command and fixed flags, already split.
      prompt: The instruction, appended as the last argument.

    Returns:
      The argument list.
    """
    return [*template, prompt]


def build_prompt(task_path: str, cwd: str,
                 unmet: list[tuple[model.PunchlistItem,
                                   model.Verdict]]) -> str:
    """Writes the instruction for one attempt.

    Args:
      task_path: Path of the task file, as the agent should open it.
      cwd: The directory the agent must confine its work to.
      unmet: Items still not done after the previous attempt (empty on the
        first attempt).

    Returns:
      The prompt text.
    """
    lines = [
        f'Do the task in {task_path} completely.',
        f'Work only inside {cwd}. If you cannot write there, stop and say '
        'so in your final message. Do not do the work in any other directory.',
        'Read AGENTS.md first if it exists. Do every line under "Done looks '
        'like". Do nothing listed under "Do not". Anything under "Needs a '
        'person" is not yours to decide: say what you assumed in your final '
        'message. Stop only when every "Done looks like" line is true in the '
        'repository, not merely when the tests pass.',
    ]
    if unmet:
        lines.append('')
        lines.append('A check of the repository after your last attempt found '
                     'these still not done:')
        for number, (item, verdict) in enumerate(unmet, start=1):
            lines.append(f'{number}. [{item.id}] {item.text}')
            if verdict.observed:
                lines.append(
                    f'   Observed: {verdict.observed[:_OBSERVED_LIMIT]}')
        lines.append('Finish exactly these. Do not redo work that is done.')
    return '\n'.join(lines)


def evaluate(items: list[model.PunchlistItem],
             context: model.CheckContext) -> Evaluation:
    """Checks the repository against a task's items.

    Args:
      items: The task's punchlist.
      context: Where to check and with which settings.

    Returns:
      Which items are met, unmet or undecided. Only items the task asks for
      explicitly (named file, symbol or command) count as unmet; inferred
      ones never hold a task open.
    """
    by_id = {v.item_id: v for v in engine.run_checks(items, context)}
    unmet, errors, met = [], [], 0
    for item in items:
        verdict = by_id[item.id]
        if verdict.status == 'met':
            met += 1
        elif verdict.status == 'unmet' and item.confidence == 'explicit':
            unmet.append((item, verdict))
        elif verdict.status == 'error':
            errors.append((item, verdict))
    return Evaluation(items, unmet, errors, met)


def subprocess_launcher(argv: list[str], cwd: str,
                        timeout: float) -> LaunchResult:
    """Runs `argv` in `cwd`, capturing its output, with a time limit.

    Args:
      argv: The command and its arguments.
      cwd: Directory to run in.
      timeout: Seconds before the process is killed.

    Returns:
      What happened. A missing command or a timeout is reported in `problem`,
      never raised.
    """
    started = time.monotonic()
    try:
        done = subprocess.run(
            argv, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, errors='replace', timeout=timeout, check=False)
    except FileNotFoundError:
        return LaunchResult(None, 0.0, '', f'command not found: {argv[0]}')
    except subprocess.TimeoutExpired as expired:
        partial = expired.stdout or ''
        if isinstance(partial, bytes):
            partial = partial.decode('utf-8', 'replace')
        return LaunchResult(None, time.monotonic() - started, partial,
                            f'timed out after {timeout:g}s')
    return LaunchResult(done.returncode, time.monotonic() - started,
                        done.stdout or '')


def load_task(task_path: str) -> list[model.PunchlistItem]:
    """Reads a task file and extracts its punchlist.

    Raises:
      OSError: If the file cannot be read.
    """
    with open(task_path, 'r', encoding='utf-8') as task_file:
        text = task_file.read()
    return extractor.Extractor().extract(text, task_path)


def run_task(
        task_path: str, cwd: str,
        make_command: Callable[[str], list[str]],
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        attempt_timeout: float = DEFAULT_ATTEMPT_TIMEOUT,
        launch: Launcher = subprocess_launcher,
        on_event: Callable[[str], None] | None = None) -> RunResult:
    """Runs an agent on a task until the checks pass or attempts run out.

    Args:
      task_path: The task file (inside `cwd`, or absolute).
      cwd: The repository the agent works in.
      make_command: Builds the agent command from a prompt.
      max_attempts: Most times the agent is started.
      attempt_timeout: Seconds one attempt may run.
      launch: Starts a process; replaced in tests.
      on_event: Called with a one-line progress message, if given.

    Returns:
      The outcome. Never raises for an agent that fails or times out; that is
      an attempt that changed nothing, and the next check shows it.
    """
    say = on_event or (lambda message: None)
    items = load_task(task_path)
    shown_path = display_path(task_path, cwd)
    if not any(item.checks for item in items):
        return RunResult('nothing-to-check', [], None)

    config = config_module.load(cwd)
    context = model.CheckContext(root=cwd, config=config)
    say('checking the starting state')
    evaluation = evaluate(items, context)
    if evaluation.complete:
        return RunResult('complete', [], evaluation)

    attempts: list[Attempt] = []
    for number in range(1, max_attempts + 1):
        # The first prompt is just the task; only a retry says what was missed.
        prompt = build_prompt(shown_path, os.path.abspath(cwd),
                              evaluation.unmet if attempts else [])
        say(f'attempt {number}/{max_attempts}: starting the agent '
            f'({len(evaluation.unmet)} item(s) to do)')
        result = launch(make_command(prompt), cwd, attempt_timeout)
        if result.problem.startswith('command not found'):
            attempts.append(Attempt(number, result, None))
            return RunResult('agent-failed', attempts, evaluation)
        say(f'attempt {number}: agent stopped after {result.seconds:.0f}s'
            f'{" (" + result.problem + ")" if result.problem else ""}; '
            'checking the repository')
        evaluation = evaluate(items, context)
        attempts.append(Attempt(number, result, evaluation))
        if evaluation.complete:
            return RunResult('complete', attempts, evaluation)
    return RunResult('incomplete', attempts, evaluation)


def unwritable_reason(cwd: str) -> str | None:
    """Says why an agent cannot work in `cwd`, or None if it can.

    Claude Code treats its own configuration directory as sensitive and blocks
    writes there. An agent that cannot write to its directory tends to find
    somewhere it can, which may be the real repository the copy came from.

    Args:
      cwd: The directory the agent would work in.

    Returns:
      A one-line reason, or None.
    """
    full = os.path.realpath(cwd)
    claude_dir = os.path.realpath(paths.claude_dir())
    if full == claude_dir or full.startswith(claude_dir + os.sep):
        return (f'{cwd} is inside {claude_dir}, where Claude Code blocks '
                'writes; the agent would work somewhere else. Use a scratch '
                'copy outside that folder.')
    if not os.path.isdir(full):
        return f'{cwd} is not a directory'
    return None


def display_path(task_path: str, cwd: str) -> str:
    """Returns the task path as the agent should open it from `cwd`."""
    full = os.path.abspath(task_path)
    relative = os.path.relpath(full, os.path.abspath(cwd))
    return full if relative.startswith('..') else relative


def save_logs(result: RunResult, name: str) -> str:
    """Writes each attempt's output under Coda's state directory.

    Args:
      result: A finished run.
      name: A label for the run, used in the folder name.

    Returns:
      The folder the logs were written to.
    """
    folder = os.path.join(paths.coda_home(), 'runs',
                          f'{time.strftime("%Y%m%d-%H%M%S")}-{name}')
    os.makedirs(folder, exist_ok=True)
    for attempt in result.attempts:
        log_path = os.path.join(folder, f'attempt-{attempt.number}.log')
        with open(log_path, 'w', encoding='utf-8') as log_file:
            log_file.write(attempt.launch.output)
    return folder


def summary(result: RunResult) -> str:
    """Formats a run's outcome as a short plain-text report.

    Args:
      result: A finished run.

    Returns:
      The report, one line per unmet item and per attempt.
    """
    lines = []
    final = result.final
    if result.status == 'nothing-to-check':
        return ('Nothing to run: no line in the task names a file, function '
                'or command Coda can check. Rewrite the "Done looks like" '
                'lines (see tasks/README.md).')
    if result.status == 'agent-failed':
        problem = result.attempts[-1].launch.problem
        return f'Could not start the agent: {problem}'
    if result.status == 'complete':
        used = len(result.attempts)
        how = ('already true before any attempt' if not used
               else f'after {used} attempt(s)')
        lines.append(f'Complete: all {final.met} checked item(s) are met, '
                     f'{how}.')
    else:
        lines.append(f'Incomplete after {len(result.attempts)} attempt(s): '
                     f'{final.met} met, {len(final.unmet)} unmet, '
                     f'{len(final.errors)} undecided.')
        for item, verdict in final.unmet:
            lines.append(f'  unmet [{item.id}] {item.text}')
            if verdict.observed:
                lines.append(f'      {verdict.observed[:_OBSERVED_LIMIT]}')
        for item, verdict in final.errors:
            lines.append(f'  undecided [{item.id}] {item.text}')
            lines.append(f'      {verdict.observed[:_OBSERVED_LIMIT]}')
    for attempt in result.attempts:
        status = attempt.launch.problem or f'exit {attempt.launch.exit_code}'
        lines.append(f'  attempt {attempt.number}: {status}, '
                     f'{attempt.launch.seconds:.0f}s')
    return '\n'.join(lines)

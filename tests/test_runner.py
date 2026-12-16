"""Tests for `coda run`: the loop that runs an agent until checks pass."""

import pathlib

import pytest

from coda import cli
from coda import runner

_TASK = (
    '# Task\n\n## Done looks like\n'
    '- Create `alpha.md`\n'
    '- Create `beta.md`\n'
    '\n## Do not\n- Touch `gamma.md`\n')


@pytest.fixture
def repo(coda_env):
    root = coda_env / 'repo'
    (root / 'task.md').write_text(_TASK)
    return root


class FakeAgent:
    """A launcher that 'does work' by writing the files in `plan`, one list
    of files per attempt, and remembers the prompts it was given."""

    def __init__(self, repo, plan):
        self.repo = repo
        self.plan = list(plan)
        self.prompts = []

    def __call__(self, argv, cwd, timeout):
        self.prompts.append(argv[-1])
        for name in self.plan.pop(0) if self.plan else []:
            (self.repo / name).write_text('done\n')
        return runner.LaunchResult(0, 0.1, 'agent output')


def _run(repo, agent, **kwargs):
    return runner.run_task(
        str(repo / 'task.md'), str(repo),
        lambda prompt: ['fake-agent', prompt], launch=agent, **kwargs)


def test_completes_when_the_agent_finishes_everything(repo):
    agent = FakeAgent(repo, [['alpha.md', 'beta.md']])
    result = _run(repo, agent)
    assert result.status == 'complete'
    assert len(result.attempts) == 1
    assert 'still not done' not in agent.prompts[0]
    assert 'task.md' in agent.prompts[0]


def test_the_retry_prompt_lists_only_what_is_still_unmet(repo):
    agent = FakeAgent(repo, [['alpha.md'], ['beta.md']])
    result = _run(repo, agent)
    assert result.status == 'complete'
    assert len(result.attempts) == 2
    assert 'Create `beta.md`' in agent.prompts[1]
    assert 'Create `alpha.md`' not in agent.prompts[1]
    assert 'still not done' in agent.prompts[1]


def test_stops_as_incomplete_when_attempts_run_out(repo):
    agent = FakeAgent(repo, [[], [], []])
    result = _run(repo, agent, max_attempts=2)
    assert result.status == 'incomplete'
    assert len(result.attempts) == 2
    assert len(result.final.unmet) == 2
    assert 'Incomplete after 2 attempt(s)' in runner.summary(result)


def test_never_starts_the_agent_if_the_work_is_already_true(repo):
    (repo / 'alpha.md').write_text('x\n')
    (repo / 'beta.md').write_text('x\n')
    agent = FakeAgent(repo, [])
    result = _run(repo, agent)
    assert result.status == 'complete'
    assert agent.prompts == []
    assert 'already true' in runner.summary(result)


def test_refuses_a_task_with_nothing_checkable(repo):
    (repo / 'task.md').write_text(
        '# Task\n\n## Done looks like\n- Make it better\n- Be fast\n')
    agent = FakeAgent(repo, [])
    result = _run(repo, agent)
    assert result.status == 'nothing-to-check'
    assert agent.prompts == []
    assert 'tasks/README.md' in runner.summary(result)


def test_a_missing_agent_command_is_reported_not_retried(repo):
    def missing(argv, cwd, timeout):
        return runner.LaunchResult(None, 0.0, '',
                                   f'command not found: {argv[0]}')

    result = _run(repo, missing)
    assert result.status == 'agent-failed'
    assert len(result.attempts) == 1
    assert 'fake-agent' in runner.summary(result)


def test_a_timed_out_attempt_is_checked_and_can_still_complete(repo):
    calls = []

    def slow_then_fast(argv, cwd, timeout):
        calls.append(1)
        if len(calls) == 1:
            (repo / 'alpha.md').write_text('x\n')
            (repo / 'beta.md').write_text('x\n')
            return runner.LaunchResult(None, 5.0, 'partial', 'timed out')
        return runner.LaunchResult(0, 0.1, '')

    result = _run(repo, slow_then_fast)
    assert result.status == 'complete'
    assert result.attempts[0].launch.problem == 'timed out'


def test_the_real_launcher_reports_a_missing_command(tmp_path):
    result = runner.subprocess_launcher(
        ['definitely-not-a-real-agent-xyz', 'hi'], str(tmp_path), 5)
    assert result.exit_code is None
    assert result.problem.startswith('command not found')


def test_the_real_launcher_enforces_the_time_limit(tmp_path):
    result = runner.subprocess_launcher(
        ['python3', '-c', 'import time; time.sleep(30)'], str(tmp_path), 0.5)
    assert result.exit_code is None
    assert 'timed out' in result.problem


def test_claude_command_allows_tools_and_caps_spend():
    argv = runner.claude_command('do it', budget_usd=2.5)
    assert argv[:3] == ['claude', '-p', 'do it']
    assert '--permission-mode' in argv
    assert argv[argv.index('--max-budget-usd') + 1] == '2.5'
    assert '--max-budget-usd' not in runner.claude_command('do it')


def test_any_other_agent_gets_the_prompt_as_its_last_argument():
    assert runner.custom_command(['aider', '--yes'], 'do it') == [
        'aider', '--yes', 'do it']


def test_logs_are_written_per_attempt(repo, coda_env):
    result = _run(repo, FakeAgent(repo, [[], ['alpha.md', 'beta.md']]))
    folder = pathlib.Path(runner.save_logs(result, 'test'))
    assert coda_env / 'home' in folder.parents
    assert len(list(folder.glob('*.log'))) == 2


def test_cli_dry_run_prints_the_command_and_runs_nothing(repo, capsys):
    code = cli.main(['run', str(repo / 'task.md'), '--cwd', str(repo),
                     '--dry-run', '--budget-usd', '3'])
    out = capsys.readouterr().out
    assert code == 0
    assert out.startswith('claude -p')
    assert 'task.md' in out and '--max-budget-usd 3' in out


def test_cli_reports_a_missing_task_file(repo, capsys):
    code = cli.main(['run', str(repo / 'nope.md'), '--cwd', str(repo)])
    assert code == 1
    assert 'no such task file' in capsys.readouterr().err


def test_cli_exit_codes_follow_the_outcome(repo):
    # A real process as the agent: one that creates the files, then one that
    # does nothing.
    script = ("import pathlib; [pathlib.Path(n).write_text('x') "
              "for n in ('alpha.md', 'beta.md')]")
    code = cli.main(['run', str(repo / 'task.md'), '--cwd', str(repo),
                     '--agent-cmd', f'python3 -c "{script}" ignored',
                     '--max-attempts', '1'])
    assert code == 0
    (repo / 'alpha.md').unlink()
    code = cli.main(['run', str(repo / 'task.md'), '--cwd', str(repo),
                     '--agent-cmd', 'true', '--max-attempts', '1'])
    assert code == 1


def test_every_prompt_confines_the_agent_to_its_directory(repo):
    agent = FakeAgent(repo, [[], ['alpha.md', 'beta.md']])
    _run(repo, agent)
    for prompt in agent.prompts:
        assert f'Work only inside {repo}' in prompt
        assert 'Do not do the work in any other directory' in prompt


def test_a_directory_inside_claudes_config_folder_is_refused(coda_env, capsys):
    work = coda_env / 'claude' / 'jobs' / 'copy'
    work.mkdir(parents=True)
    (work / 'task.md').write_text(_TASK)
    code = cli.main(['run', str(work / 'task.md'), '--cwd', str(work)])
    assert code == 1
    assert 'where Claude Code blocks writes' in capsys.readouterr().err


def test_a_normal_directory_is_accepted(repo):
    assert runner.unwritable_reason(str(repo)) is None
    assert 'not a directory' in runner.unwritable_reason(str(repo / 'nope'))

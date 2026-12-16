"""Tests for checking a task file against the repository."""

import pytest

from coda import taskcheck
from scripts import verify

_TASK = (
    '# Task\n\n## Done looks like\n'
    '- Create `alpha.md`\n'
    '- Create `beta.md`\n'
    '- Keep it readable\n'
    '\n## Do not\n- Touch `gamma.md`\n')


@pytest.fixture
def repo(coda_env):
    root = coda_env / 'repo'
    (root / 'task.md').write_text(_TASK)
    return root


def _evaluate(repo):
    items = taskcheck.load_task(str(repo / 'task.md'))
    return taskcheck.evaluate(items, str(repo))


def test_a_task_with_missing_files_is_not_done(repo):
    evaluation = _evaluate(repo)
    assert not evaluation.done
    assert [item.id for item, _ in evaluation.unmet] == ['p1', 'p2']
    text = taskcheck.report(evaluation)
    assert 'UNMET [p1] Create `alpha.md`' in text
    assert text.splitlines()[-1].startswith('RESULT: NOT DONE')


def test_partial_progress_lists_only_what_is_left(repo):
    (repo / 'alpha.md').write_text('x\n')
    evaluation = _evaluate(repo)
    assert evaluation.met == 1
    assert [item.id for item, _ in evaluation.unmet] == ['p2']


def test_a_finished_task_is_done_and_prose_lines_do_not_hold_it_open(repo):
    (repo / 'alpha.md').write_text('x\n')
    (repo / 'beta.md').write_text('x\n')
    evaluation = _evaluate(repo)
    assert evaluation.done
    assert [item.text for item in evaluation.unchecked] == ['Keep it readable']
    text = taskcheck.report(evaluation)
    assert 'NOT CHECKABLE [p3] Keep it readable' in text
    assert text.splitlines()[-1] == 'RESULT: DONE'


def test_prohibitions_are_not_checked(repo):
    evaluation = _evaluate(repo)
    assert all('gamma.md' not in item.text for item in evaluation.items)


def test_a_task_with_nothing_checkable_can_never_be_done(repo):
    (repo / 'task.md').write_text(
        '# Task\n\n## Done looks like\n- Make it better\n- Be fast\n')
    evaluation = _evaluate(repo)
    assert not evaluation.done
    text = taskcheck.report(evaluation)
    assert 'cannot be checked' in text
    assert 'tasks/README.md' in text


def test_an_undecided_check_blocks_done(repo, monkeypatch):
    (repo / 'alpha.md').write_text('x\n')
    (repo / 'beta.md').write_text('x\n')
    items = taskcheck.load_task(str(repo / 'task.md'))

    def broken(items, context):
        return [taskcheck.model.Verdict(item.id, 'error', 'boom', 'artifact')
                for item in items]

    monkeypatch.setattr(taskcheck.engine, 'run_checks', broken)
    evaluation = taskcheck.evaluate(items, str(repo))
    assert not evaluation.done
    assert 'UNDECIDED' in taskcheck.report(evaluation)


def test_verify_check_task_gives_one_result_line_and_a_verdict(repo):
    done, text = verify.check_task(str(repo), str(repo / 'task.md'))
    assert not done
    assert 'RESULT:' not in text
    (repo / 'alpha.md').write_text('x\n')
    (repo / 'beta.md').write_text('x\n')
    done, text = verify.check_task(str(repo), str(repo / 'task.md'))
    assert done


def test_verify_reports_an_unreadable_task_file(repo):
    done, text = verify.check_task(str(repo), str(repo / 'missing.md'))
    assert not done
    assert 'cannot read the task file' in text


def test_verify_does_not_recurse_when_a_task_line_runs_it(monkeypatch, capsys):
    monkeypatch.setenv('CODA_VERIFY_ACTIVE', '1')
    assert verify.main([]) == 0
    assert 'already running inside a verify' in capsys.readouterr().out

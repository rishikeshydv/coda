"""Tests for the "the suite is green" criterion and the command it runs."""

import json

import pytest

from coda import config as config_module
from coda import model
from coda import suite
from coda.checkers import execution
from coda.extract import rules


def _checks(text):
    return rules.extract(f'- {text}\n', 'p.md')[0]


@pytest.mark.parametrize('text', [
    'The whole suite is green and no printed line changes',
    'The test suite passes',
    'All tests pass',
    'All the tests are green',
    'Existing tests still pass',
    'Tests pass',
    'The full suite stays green',
])
def test_criteria_that_say_the_tests_must_pass_get_a_suite_check(text):
    item = _checks(text)
    assert [c.params for c in item.checks] == [{'suite': 'tests'}]
    assert item.confidence == 'explicit'


@pytest.mark.parametrize('text', [
    'The `test_slugify` test passes',          # One named test, not the suite.
    'Make the suite faster',                    # Not a claim that it passes.
    'The report is named by what it is',        # Unrelated prose.
    'Add a green button to the page',
])
def test_other_criteria_do_not(text):
    assert not any(c.params.get('suite') for c in _checks(text).checks)


def test_a_command_the_plan_names_wins_over_the_suite_check():
    item = _checks('Run `pytest -q` and the suite is green')
    assert [c.params for c in item.checks] == [{'command': 'pytest -q'}]


# --- choosing the command ---------------------------------------------------

def test_a_configured_command_always_wins(tmp_path):
    (tmp_path / 'Makefile').write_text('test:\n\ttrue\n')
    assert suite.command(str(tmp_path), ['npm', 'run', 'ci']) == [
        'npm', 'run', 'ci']


def test_a_make_test_target_is_the_projects_own_convention(tmp_path):
    (tmp_path / 'Makefile').write_text('lint:\n\ttrue\n\ntest: a b\n\ttrue\n')
    (tmp_path / 'Cargo.toml').write_text('[package]\n')
    assert suite.command(str(tmp_path)) == ['make', 'test']


def test_a_makefile_without_a_test_target_is_ignored(tmp_path):
    (tmp_path / 'Makefile').write_text('build:\n\ttrue\n')
    (tmp_path / 'Cargo.toml').write_text('[package]\n')
    assert suite.command(str(tmp_path)) == ['cargo', 'test']


def test_python_prefers_the_projects_virtualenv(tmp_path):
    (tmp_path / 'pyproject.toml').write_text('[project]\nname="x"\n')
    (tmp_path / 'tests').mkdir()
    interpreter = tmp_path / '.venv' / 'bin' / 'python'
    interpreter.parent.mkdir(parents=True)
    interpreter.write_text('')
    assert suite.command(str(tmp_path)) == [str(interpreter), '-m', 'pytest',
                                            '-q']


def test_python_without_a_venv_uses_python3(tmp_path):
    (tmp_path / 'pyproject.toml').write_text('[project]\nname="x"\n')
    (tmp_path / 'tests').mkdir()
    assert suite.command(str(tmp_path)) == ['python3', '-m', 'pytest', '-q']


def test_python_with_no_sign_of_pytest_has_no_command(tmp_path):
    (tmp_path / 'pyproject.toml').write_text('[project]\nname="x"\n')
    assert suite.command(str(tmp_path)) is None


def test_go_and_typescript_defaults(tmp_path):
    go = tmp_path / 'go'
    go.mkdir()
    (go / 'go.mod').write_text('module x\n')
    assert suite.command(str(go)) == ['go', 'test', './...']
    web = tmp_path / 'web'
    web.mkdir()
    (web / 'package.json').write_text(json.dumps({'scripts': {'test': 'x'}}))
    assert suite.command(str(web)) == ['npm', 'test']
    (web / 'package.json').write_text(json.dumps({'scripts': {}}))
    assert suite.command(str(web)) is None


def test_an_empty_repository_has_no_command(tmp_path):
    assert suite.command(str(tmp_path)) is None


# --- running it -------------------------------------------------------------

def _run(tmp_path, argv, **settings):
    config = config_module.Config()
    config.test_command = argv
    for name, value in settings.items():
        setattr(config, name, value)
    item = model.PunchlistItem('p1', 'The suite is green', 'p.md:1')
    return execution.check(model.Check('execution', {'suite': 'tests'}), item,
                           model.CheckContext(root=str(tmp_path),
                                              config=config))


def _script(tmp_path, body):
    (tmp_path / 'runner.py').write_text(body)
    return ['python3', 'runner.py']


def test_a_passing_suite_is_met(tmp_path):
    status, observed = _run(tmp_path, _script(tmp_path, 'print("ok")\n'))
    assert status == 'met'
    assert 'python3 runner.py' in observed


def test_a_failing_suite_is_unmet_with_evidence(tmp_path):
    status, observed = _run(tmp_path, _script(
        tmp_path, 'import sys\nprint("3 failed")\nsys.exit(1)\n'))
    assert status == 'unmet'
    assert '3 failed' in observed


def test_a_runner_that_cannot_start_is_uncheckable_not_unmet(tmp_path):
    status, observed = _run(tmp_path, _script(
        tmp_path,
        'import sys\nprint("No module named pytest")\nsys.exit(1)\n'))
    assert status == 'uncheckable'
    assert 'could not run the project tests' in observed


def test_no_command_means_uncheckable(tmp_path):
    config = config_module.Config()
    item = model.PunchlistItem('p1', 'The suite is green', 'p.md:1')
    status, observed = execution.check(
        model.Check('execution', {'suite': 'tests'}), item,
        model.CheckContext(root=str(tmp_path), config=config))
    assert status == 'uncheckable'
    assert 'test_command' in observed


def test_running_can_be_switched_off(tmp_path):
    status, _ = _run(tmp_path, _script(tmp_path, 'pass\n'),
                     allow_execution=False)
    assert status == 'uncheckable'


def test_a_destructive_configured_command_is_still_refused(tmp_path):
    status, observed = _run(tmp_path, ['rm', '-rf', 'x'])
    assert status == 'uncheckable'
    assert 'refused to run' in observed


def test_a_small_pytest_project_without_build_files_is_recognised(tmp_path):
    # The shape of a real scratch project: `pytest.ini` and a tests folder, but
    # no pyproject.toml, setup.py or requirements.txt. It was reported as "no
    # test command" and the "suite is green" item was silently skipped.
    (tmp_path / 'pytest.ini').write_text('[pytest]\n')
    (tmp_path / 'tests').mkdir()
    assert suite.command(str(tmp_path)) == ['python3', '-m', 'pytest', '-q']


def test_test_files_alone_are_enough_to_recognise_pytest(tmp_path):
    (tmp_path / 'tests').mkdir()
    (tmp_path / 'tests' / 'test_a.py').write_text('def test_a(): pass\n')
    assert suite.command(str(tmp_path)) == ['python3', '-m', 'pytest', '-q']


def test_an_unrelated_tests_folder_is_not_taken_for_pytest(tmp_path):
    (tmp_path / 'tests').mkdir()
    (tmp_path / 'tests' / 'fixture.json').write_text('{}')
    assert suite.command(str(tmp_path)) is None

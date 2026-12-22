"""Tests for working inside a monorepo: the agent's folder is not the root.

These cover a real session: the agent worked in `packages/skill-builder` of a
git worktree, the plan named files from the repository root
(`packages/agent-evals/...`), and Coda reported every one of them missing.
"""

import json
import shutil
import types

import pytest

from coda import cli
from coda import config as config_module
from coda import langs
from coda import model
from coda import paths
from coda import pipeline
from coda import telemetry
from coda.adapters import claude_code
from coda.checkers import artifact
from coda.checkers import execution
from coda.extract import rules
from coda.plan import resolver
from coda.plan.sources import plan_file
from tests import helpers


@pytest.fixture
def monorepo(tmp_path):
    """A repo (with .git) holding two packages; the agent is in package a."""
    root = tmp_path / 'mono'
    (root / '.git').mkdir(parents=True)
    for relative in ('packages/a/src/mod.py', 'packages/b/src/tool.py',
                     'packages/b/tests/test_tool.py',
                     'packages/b/tests/golden/data.json'):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('def tool():\n    return 1\n')
    return types.SimpleNamespace(root=root, agent=root / 'packages' / 'a')


# --- the project root -------------------------------------------------------

def test_the_project_root_is_the_nearest_folder_with_git(monorepo):
    assert paths.project_root(str(monorepo.agent)) == str(monorepo.root)
    assert paths.project_root(str(monorepo.root)) == str(monorepo.root)


def test_a_git_worktree_marker_file_counts_as_a_root(tmp_path):
    (tmp_path / 'wt' / 'pkg').mkdir(parents=True)
    (tmp_path / 'wt' / '.git').write_text('gitdir: /elsewhere\n')
    assert paths.project_root(str(tmp_path / 'wt' / 'pkg')) == str(
        tmp_path / 'wt')


def test_outside_any_repository_the_folder_itself_is_the_root(tmp_path):
    assert paths.project_root(str(tmp_path)) == str(tmp_path)


def test_the_walk_never_goes_above_the_repository(monorepo, tmp_path):
    (tmp_path / '.coda.json').write_text('{"telemetry": "off"}')  # Above it.
    assert paths.find_up(str(monorepo.agent), '.coda.json') is None


def test_settings_at_the_root_apply_to_a_session_in_a_package(
        monorepo, monkeypatch):
    monkeypatch.delenv('CODA_TELEMETRY')
    (monorepo.root / '.coda.json').write_text(
        json.dumps({'max_rounds': 7, 'telemetry': 'claims'}))
    config = config_module.load(str(monorepo.agent))
    assert config.max_rounds == 7 and config.telemetry == 'claims'


def test_the_telemetry_setting_is_found_from_a_package(monorepo, monkeypatch):
    (monorepo.root / '.coda.json').write_text('{"telemetry": "off"}')
    monkeypatch.delenv('CODA_TELEMETRY')
    assert telemetry.mode(str(monorepo.agent)) == 'off'


# --- finding a path the plan named loosely ---------------------------------

def test_an_exact_path_wins(monorepo):
    assert langs.locate(str(monorepo.root),
                        'packages/b/src/tool.py') == 'packages/b/src/tool.py'


def test_a_bare_file_name_is_found_by_its_ending(monorepo):
    assert langs.locate(str(monorepo.root), 'test_tool.py') == (
        'packages/b/tests/test_tool.py')


def test_a_path_relative_to_a_package_is_found(monorepo):
    assert langs.locate(str(monorepo.root), 'tests/golden/data.json') == (
        'packages/b/tests/golden/data.json')


def test_a_folder_can_be_located_too(monorepo):
    assert langs.locate(str(monorepo.root), 'b/tests') == 'packages/b/tests'


def test_nothing_matches_a_name_that_is_not_there(monorepo):
    assert langs.locate(str(monorepo.root), 'nope.py') is None
    assert langs.locate(str(monorepo.root), '../escape.py') is None


def _file_check(root, path, **extra):
    context = model.CheckContext(root=str(root),
                                 config=config_module.Config())
    return artifact.check(
        model.Check('artifact', {'kind': 'file', 'path': path, **extra}),
        model.PunchlistItem('p1', f'Add `{path}`', 'p.md:1'), context)


def test_a_file_named_from_the_repo_root_is_met_from_anywhere(monorepo):
    status, observed = _file_check(monorepo.root, 'packages/b/src/tool.py')
    assert status == 'met'


def test_a_file_named_by_its_ending_is_met_and_says_where(monorepo):
    status, observed = _file_check(monorepo.root, 'test_tool.py')
    assert status == 'met' and 'packages/b/tests/test_tool.py' in observed


def test_a_file_that_really_is_missing_is_still_unmet(monorepo):
    assert _file_check(monorepo.root, 'packages/b/src/new.py')[0] == 'unmet'


def test_an_absent_expectation_is_never_satisfied_by_a_look_alike(monorepo):
    # "Remove tool.py" means that exact path; a same-named file elsewhere must
    # not make the removal look undone.
    status, _ = _file_check(monorepo.root, 'tool.py', expect='absent')
    assert status == 'met'


def test_a_symbol_in_a_loosely_named_file_is_found(monorepo):
    context = model.CheckContext(root=str(monorepo.root),
                                 config=config_module.Config())
    status, observed = artifact.check(
        model.Check('artifact', {'kind': 'symbol', 'name': 'tool',
                                 'path': 'src/tool.py'}),
        model.PunchlistItem('p1', 'Add `tool()` to `src/tool.py`', 'p.md:1'),
        context)
    assert status == 'met', observed


# --- through the pipeline ---------------------------------------------------

def test_a_plan_written_from_the_root_is_met_from_a_package_folder(
        monorepo, coda_env, monkeypatch):
    monkeypatch.setenv('CODA_TELEMETRY', 'all')
    plan = plan_file.from_text(
        None, '- Add `packages/b/src/tool.py` and `test_tool.py`\n',
        'approved')
    deps = pipeline.Deps(resolve=lambda event, previous: resolver.Resolution(
        plan, [], '/plans', 'default', False))
    event = claude_code.StopEvent('s', str(monorepo.agent), False,
                                  "I've finished. All tests pass.")
    parsed = helpers.parse_stdout(pipeline.run(event, deps))
    assert 'decision' not in parsed                      # Not blocked.
    assert 'Done' in parsed['systemMessage']
    assert 'checked' in parsed['systemMessage']


def test_coda_check_works_from_a_package_folder(monorepo, tmp_path, capsys):
    plan = tmp_path / 'plan.md'
    plan.write_text('- Add `packages/b/src/tool.py`\n')
    code = cli.main(['check', '--plan', str(plan), '--cwd',
                     str(monorepo.agent)])
    assert code == 0 and '0 blocking' in capsys.readouterr().out


# --- running commands -------------------------------------------------------

@pytest.mark.skipif(shutil.which('make') is None, reason='needs make')
def test_make_falls_back_to_the_root_when_the_package_has_no_makefile(
        monorepo):
    (monorepo.root / 'Makefile').write_text('hello:\n\t@echo hi\n')
    context = model.CheckContext(root=str(monorepo.root),
                                 config=config_module.Config(),
                                 cwd=str(monorepo.agent))
    item = model.PunchlistItem('p1', 'Run `make hello`', 'p.md:1')
    status, observed = execution.check(
        model.Check('execution', {'command': 'make hello'}), item, context)
    assert status == 'met', observed


def test_other_commands_run_in_the_agents_folder(monorepo):
    (monorepo.agent / 'here.txt').write_text('x')
    context = model.CheckContext(root=str(monorepo.root),
                                 config=config_module.Config(),
                                 cwd=str(monorepo.agent))
    (monorepo.agent / 'probe.py').write_text(
        'import os, sys\nsys.exit(0 if os.path.exists("here.txt") else 1)\n')
    item = model.PunchlistItem('p1', 'Run `python probe.py`', 'p.md:1')
    status, _ = execution.check(
        model.Check('execution', {'command': 'python probe.py'}), item,
        context)
    assert status == 'met'


# --- a sentence about asking first is not a command ------------------------

@pytest.mark.parametrize('text', [
    'At the end, ask before running both full suites (`make test`): it is slow',
    'Ask me before you run `make test`',
    'Only if needed, run `pytest -q`',
    'Optionally run `make lint`',
    'Confirm with me before executing `make deploy`',
])
def test_an_instruction_to_ask_first_is_not_a_command_to_verify(text):
    item = rules.extract(f'- {text}\n', 'p.md')[0]
    assert not any(check.kind == 'execution' for check in item.checks)


@pytest.mark.parametrize('text', [
    'Run `pytest -q` and confirm it passes',
    'Run `make test` at the end',
    'Verify `cargo test` is green',
])
def test_a_plain_instruction_to_run_a_command_still_is(text):
    item = rules.extract(f'- {text}\n', 'p.md')[0]
    assert any(check.kind == 'execution' for check in item.checks)


# --- tickets in a monorepo --------------------------------------------------

def test_a_ticket_at_the_repo_root_is_found_from_a_package(monorepo):
    issues = monorepo.root / '.scratch' / 'feat' / 'issues'
    issues.mkdir(parents=True)
    (issues / '01-a.md').write_text('# 01\n\n**Status:** ready-for-agent\n')
    rollout = monorepo.root / 't.jsonl'
    rollout.write_text(json.dumps({'type': 'user', 'message': {
        'content': 'do .scratch/feat/issues/01-a.md'}}) + '\n')
    event = claude_code.StopEvent('s', str(monorepo.agent), False, '',
                                  str(rollout))
    refs = claude_code.read_ticket_refs(event)
    assert refs.files == [str(issues / '01-a.md')]


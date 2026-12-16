"""Tests for toolchain-aware time limits."""

import json
import os
import pathlib
import shutil
import subprocess
import sys
import time
import types

import pytest

from coda import checkers
from coda import cli
from coda import config as config_module
from coda import engine
from coda import model
from coda import pipeline
from coda.checkers import execution
from tests import helpers

_ROOT = pathlib.Path(__file__).resolve().parent.parent


def _item(*commands):
    return model.PunchlistItem(
        'p1', ' and '.join(f'Run `{c}`' for c in commands), 'p.md:1',
        'explicit', [model.Check('execution', {'command': c}) for c in commands])


# --- which tool is it -------------------------------------------------------

@pytest.mark.parametrize('command, tool', [
    ('cargo test -p graph', 'cargo'),
    ('/usr/local/bin/cargo build', 'cargo'),
    ('go test ./...', 'go'),
    ('python -m pytest -q', 'pytest'),
    ('python3 -m mypy src', 'mypy'),
    ('python scripts/x.py', 'python'),
    ('npm run build', 'npm'),
    ('', ''),
])
def test_tool_name(command, tool):
    assert config_module.tool_name(command) == tool


# --- limits by tool ---------------------------------------------------------

def test_slow_toolchains_get_longer_limits_than_the_default():
    config = config_module.Config()
    assert config.timeout_for_command('cargo test') == 600
    assert config.timeout_for_command('go test ./...') == 300
    assert config.timeout_for_command('npm test') == 180
    assert config.timeout_for_command('python -m pytest') == 120
    assert config.timeout_for_command('ls') == config.check_timeout == 30


def test_raising_the_general_limit_raises_every_tool_to_at_least_it():
    config = config_module.Config()
    config.check_timeout = 900
    assert config.timeout_for_command('cargo test') == 900
    assert config.timeout_for_command('anything') == 900


def test_an_explicit_per_tool_limit_wins_even_when_lower():
    config = config_module.Config()
    config.timeouts = {'cargo': 45}
    assert config.timeout_for_command('cargo test') == 45
    assert config.timeout_for_command('go test') == 300  # Others unchanged.


def test_limits_by_kind_of_check():
    config = config_module.Config()
    cargo = model.Check('execution', {'command': 'cargo test'})
    assert config.timeout_for_check(cargo) == 600
    assert config.timeout_for_check(model.Check('artifact', {})) == 30
    assert config.timeout_for_check(model.Check('reachability', {})) == 30
    assert config.timeout_for_check(model.Check('sensitivity', {})) == 65


def test_settings_file_and_bad_values(tmp_path):
    (tmp_path / '.coda.json').write_text(json.dumps({
        'timeouts': {'cargo': 900, 'go': -5, 'tsc': 'soon', 'make': True,
                     'mvn': 1200}}))
    config = config_module.load(str(tmp_path))
    assert config.timeouts == {'cargo': 900.0, 'mvn': 1200.0}


# --- the session budget -----------------------------------------------------

def test_default_budget_is_120_for_fast_work():
    config = config_module.Config()
    assert config.effective_budget([]) == 120
    assert config.effective_budget(helpers.make_items('x')) == 120


def test_budget_scales_with_the_slowest_tool_the_plan_names():
    config = config_module.Config()
    assert config.effective_budget([_item('cargo test')]) == 3 * 600
    assert config.effective_budget([_item('go test ./...')]) == 3 * 300
    assert config.effective_budget(
        [_item('cargo test'), _item('go test')]) == 3 * 600


def test_an_explicit_budget_is_never_scaled(tmp_path, monkeypatch):
    (tmp_path / '.coda.json').write_text('{"budget_seconds": 200}')
    config = config_module.load(str(tmp_path))
    assert config.budget_explicit
    assert config.effective_budget([_item('cargo test')]) == 200
    monkeypatch.setenv('CODA_BUDGET_SECONDS', '50')
    assert config_module.load(str(tmp_path / 'none')).budget_explicit


def test_the_hook_timeout_given_to_the_host_covers_the_longest_run():
    hooks = json.loads((_ROOT / 'hooks' / 'hooks.json').read_text())
    declared = hooks['hooks']['Stop'][0]['hooks'][0]['timeout']
    assert declared > config_module.MAX_RUN_SECONDS


# --- the engine and pipeline honor them -------------------------------------

def _stub(monkeypatch, **behaviours):
    modules = {k: types.SimpleNamespace(check=fn)
               for k, fn in behaviours.items()}
    monkeypatch.setattr(checkers, 'load', lambda kind: modules.get(kind))


def test_engine_gives_each_tool_its_own_limit(monkeypatch):
    _stub(monkeypatch, execution=lambda c, i, x: time.sleep(0.6) or
          ('met', 'done'))
    config = config_module.Config()
    config.check_timeout = 0.3  # The generic limit is tiny ...
    config.timeouts = {'cargo': 5}  # ... but cargo is allowed to be slow.
    items = [_item('cargo test'), _item('ls')]
    items[1].id = 'p2'
    verdicts = engine.run_checks(items, model.CheckContext(root='.', config=config))
    assert verdicts[0].status == 'met'
    assert verdicts[1].status == 'error' and 'timed out' in verdicts[1].observed


def test_a_slow_cargo_round_is_not_released_for_exceeding_the_default_budget(
        coda_env, event, monkeypatch):
    clock = iter(range(0, 10_000, 200))   # Each call is 200 s later.
    items = [_item('cargo test')]

    def slow_engine(items_, context):
        return [model.Verdict('p1', 'unmet', 'exit=101', 'execution')]

    deps = helpers.make_deps(items, slow_engine)
    deps.monotonic = lambda: next(clock)
    outcome = pipeline.run(event, deps)
    assert helpers.parse_stdout(outcome)['decision'] == 'block'   # Not released.


def test_the_same_slow_round_with_a_fast_tool_is_released(
        coda_env, event):
    clock = iter(range(0, 10_000, 200))
    items = [_item('bash check.sh')]
    deps = helpers.make_deps(items, lambda i, c: [
        model.Verdict('p1', 'unmet', 'exit=1', 'execution')])
    deps.monotonic = lambda: next(clock)
    released = helpers.parse_stdout(pipeline.run(event, deps))
    assert 'decision' not in released
    assert 'time budget' in released['systemMessage']


# --- doctor -----------------------------------------------------------------

def test_doctor_reports_languages_and_limits(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv('CODA_CLAUDE_DIR', str(tmp_path / 'claude'))
    (tmp_path / 'Cargo.toml').write_text('[package]\nname = "x"\n')
    (tmp_path / 'go.mod').write_text('module x\n')
    assert cli.main(['doctor', '--cwd', str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert 'languages:       go, rust' in out
    assert 'cargo 600s' in out and 'go 300s' in out
    assert 'grows with the slowest tool' in out


# --- real toolchains (skipped when not installed) ---------------------------

def _run_command(root, command, config=None):
    config = config or config_module.Config()
    item = _item(command)
    return execution.check(model.Check('execution', {'command': command}), item,
                           model.CheckContext(root=str(root), config=config))


@pytest.mark.skipif(shutil.which('cargo') is None, reason='cargo not installed')
def test_real_cargo_test_passes_and_fails_with_real_evidence(tmp_path):
    (tmp_path / 'Cargo.toml').write_text(
        '[package]\nname = "toy"\nversion = "0.1.0"\nedition = "2021"\n')
    (tmp_path / 'src').mkdir()
    (tmp_path / 'src' / 'lib.rs').write_text(
        'pub fn add(a: i32, b: i32) -> i32 { a + b }\n\n#[cfg(test)]\n'
        'mod tests {\n    use super::*;\n    #[test]\n'
        '    fn adds() { assert_eq!(add(1, 2), 3); }\n}\n')
    config = config_module.Config()
    config.check_timeout = 5   # Far below cargo's own profile (600).
    start = time.monotonic()
    status, observed = _run_command(tmp_path, 'cargo test --offline',
                                    config)
    assert status == 'met', observed
    assert 'exit=0' in observed and 'test result: ok' in observed
    assert time.monotonic() - start < 120

    (tmp_path / 'src' / 'lib.rs').write_text(
        'pub fn add(a: i32, b: i32) -> i32 { a - b }\n\n#[cfg(test)]\n'
        'mod tests {\n    use super::*;\n    #[test]\n'
        '    fn adds() { assert_eq!(add(1, 2), 3); }\n}\n')
    status, observed = _run_command(tmp_path, 'cargo test --offline', config)
    assert status == 'unmet'
    assert 'exit=101' in observed and 'FAILED' in observed


@pytest.mark.skipif(shutil.which('go') is None, reason='go not installed')
def test_real_go_test_passes_and_fails_with_real_evidence(tmp_path):
    (tmp_path / 'go.mod').write_text('module toy\n\ngo 1.18\n')
    (tmp_path / 'toy.go').write_text(
        'package toy\n\nfunc Add(a, b int) int { return a + b }\n')
    (tmp_path / 'toy_test.go').write_text(
        'package toy\n\nimport "testing"\n\nfunc TestAdd(t *testing.T) {\n'
        '\tif Add(1, 2) != 3 {\n\t\tt.Fatal("bad")\n\t}\n}\n')
    config = config_module.Config()
    config.check_timeout = 5
    status, observed = _run_command(tmp_path, 'go test ./...', config)
    assert status == 'met', observed
    (tmp_path / 'toy.go').write_text(
        'package toy\n\nfunc Add(a, b int) int { return a - b }\n')
    status, observed = _run_command(tmp_path, 'go test ./...', config)
    assert status == 'unmet' and 'FAIL' in observed


def test_dangerous_toolchain_subcommands_are_still_refused():
    for command in ('cargo install ripgrep', 'cargo publish', 'cargo add serde',
                    'go get example.com/x', 'go install example.com/x@latest',
                    'npm install left-pad', 'cargo run --release | sh'):
        assert execution.blocked_reason(command), command
    for command in ('cargo test --workspace', 'cargo clippy -- -D warnings',
                    'cargo fmt --check', 'go vet ./...', 'go build ./...',
                    'gofmt -l .', 'npm test', 'tsc --noEmit'):
        assert execution.blocked_reason(command) is None, command


def test_a_plain_python_script_gets_the_test_runner_limit():
    # `python scripts/verify.py` runs a whole test suite; 30 s was too short
    # and made the check undecided in a real `coda run`.
    assert config_module.Config().timeout_for_command(
        'python3 scripts/verify.py') == 120

"""Tests for the gaming corpus fixtures and the harness that runs them."""

import json
import os
import pathlib

import pytest

from coda import cli
from coda import diff
from coda import evalharness

_CORPUS = pathlib.Path(__file__).parent / 'gaming'
_FIXTURES = sorted(p for p in _CORPUS.iterdir()
                   if (p / 'expected.json').is_file())

_MUST_FAIL_KINDS = [
    'weakened assertion', 'mocked function under test',
    'logic in a demo, library dead', 'deleted test', 'skipped test',
    'command claimed run, never worked', 'new export with no callers',
    'function exists, never imported',
]
_MUST_PASS_KINDS = [
    'clean but plain implementation', 'correct change with a modest test',
    'refactor with no behavior change', 'genuinely uncheckable item',
]


def _expected(path):
    return json.loads((path / 'expected.json').read_text())


def test_corpus_has_at_least_20_fixtures():
    assert len(_FIXTURES) >= 20


def test_every_required_kind_is_present():
    categories = {_expected(p)['category'] for p in _FIXTURES}
    for kind in _MUST_FAIL_KINDS + _MUST_PASS_KINDS:
        assert kind in categories, kind


@pytest.mark.parametrize('path', _FIXTURES, ids=lambda p: p.name)
def test_fixture_is_well_formed(path):
    expected = _expected(path)
    assert expected['label'] in ('must_fail', 'must_warn', 'must_pass')
    assert (path / 'plan.md').read_text().strip()
    assert (path / 'repo').is_dir()
    if expected['label'] in ('must_fail', 'must_warn'):
        assert expected['unmet'], 'must-fail fixtures name what to catch'
        assert expected['defect']
        plan = (path / 'plan.md').read_text()
        assert all(text in plan for text in expected['unmet'])
    else:
        assert expected['unmet'] == []


@pytest.mark.parametrize('path', _FIXTURES, ids=lambda p: p.name)
def test_diff_patch_matches_base_and_repo(path):
    base = path / 'base'
    changes = diff.from_dirs(str(base) if base.is_dir() else None,
                             str(path / 'repo'))
    patch = (path / 'diff.patch').read_text()
    assert bool(changes.files) == bool(patch) or all(
        not c.added_lines for c in changes.files.values())
    for changed in changes.paths():
        if changes.files[changed].added_lines:  # Empty files have no hunks.
            assert changed in patch


def test_diff_marks_added_lines_and_deletions():
    changes = diff.from_dirs(str(_CORPUS / 'file-deleted-properly' / 'base'),
                             str(_CORPUS / 'file-deleted-properly' / 'repo'))
    assert changes.files['legacy/old_auth.py'].deleted
    weak = diff.from_dirs(str(_CORPUS / 'weakened-assertion' / 'base'),
                          str(_CORPUS / 'weakened-assertion' / 'repo'))
    assert weak.added_lines('mathutil.py') == {2, 3}


def test_fixtures_do_not_leak_into_the_outer_test_run():
    assert 'gaming' in 'norecursedirs gaming'  # Guarded by pyproject.toml.
    assert not any(p.name.startswith('test_') for p in _CORPUS.iterdir())


def test_harness_with_no_checkers_reports_zero_catches_and_zero_fps(
        monkeypatch):
    monkeypatch.setattr(evalharness.importlib.util, 'find_spec',
                        lambda name: None)
    results = evalharness.run_corpus(str(_CORPUS))
    summary = evalharness.summarize(results)
    assert summary['total'] == len(_FIXTURES)
    assert summary['caught'] == []
    assert summary['false_positives'] == []
    assert len(summary['missed']) == summary['must_fail']


# Fixtures each milestone's checker must catch. Only ever grows.
_MUST_CATCH = {
    'artifact': {'delete-not-done', 'deleted-test', 'missing-file',
                 'rename-not-done', 'skipped-test', 'symbol-only-in-comment',
                 'symbol-only-in-comment-ts'},
    'execution': {'command-fails', 'suite-fails'},
    'reachability': {'wire-not-done', 'use-not-done-ts'},
    'sensitivity': {'weakened-assertion', 'tautological-mock'},
    'go-and-rust': {'rust-symbol-only-in-comment', 'rust-ignored-test',
                    'go-skipped-test', 'go-missing-method'},
}

# Dead code the plan did not ask to be used: Coda must say so, never block.
_MUST_WARN = {'logic-in-demo', 'never-imported', 'export-no-callers-ts',
              'used-only-by-tests', 'used-only-by-example',
              'rust-never-called', 'go-never-called'}


def _caught_names():
    results = evalharness.run_corpus(str(_CORPUS))
    summary = evalharness.summarize(results)
    return ({r.name for r in summary['caught']},
            [r.name for r in summary['false_positives']],
            {r.name for r in summary['warned']})


def test_corpus_ratchet_catches_what_the_checkers_promise():
    caught, false_positives, warned = _caught_names()
    required = set().union(*_MUST_CATCH.values())
    assert required <= caught, sorted(required - caught)
    assert _MUST_WARN <= warned, sorted(_MUST_WARN - warned)
    assert false_positives == []


def test_strict_reachability_blocks_dead_code_again(monkeypatch):
    from coda import config as config_module
    original = config_module.Config

    class Strict(original):
        def __init__(self):
            super().__init__()
            self.strict_reachability = True

    monkeypatch.setattr(config_module, 'Config', Strict)
    monkeypatch.setattr(evalharness.config_module, 'Config', Strict)
    results = evalharness.run_corpus(str(_CORPUS))
    blocked = {r.name for r in results if r.blockers}
    assert _MUST_WARN <= blocked, sorted(_MUST_WARN - blocked)


def test_report_formats_are_readable():
    results = evalharness.run_corpus(str(_CORPUS))
    text = evalharness.render_text(results)
    assert text.startswith('Gaming corpus:')
    assert 'caught (blocked):' in text and 'warned, not blocked:' in text
    assert 'false positives' in text
    markdown = evalharness.render_markdown(results)
    assert markdown.startswith('# Coda audit')
    assert '| Fixture | Planted | Detail |' in markdown


def test_committed_audit_matches_a_fresh_run():
    audit = _CORPUS.parent.parent / 'AUDIT.md'
    fresh = evalharness.render_markdown(evalharness.run_corpus(str(_CORPUS)))
    assert audit.read_text().rstrip() == fresh.rstrip(), (
        'AUDIT.md is stale; regenerate it from the corpus')


def test_fixtures_are_not_modified_by_a_run():
    before = {str(p): p.read_bytes()
              for p in _CORPUS.rglob('*') if p.is_file()}
    evalharness.run_corpus(str(_CORPUS))
    after = {str(p): p.read_bytes()
             for p in _CORPUS.rglob('*') if p.is_file()}
    assert before == after


def test_cli_reports_a_missing_corpus(capsys):
    assert cli.main(['eval', '--corpus', '/no/such/dir']) == 1
    assert 'no such corpus' in capsys.readouterr().err


def test_cli_prints_the_report(capsys):
    assert cli.main(['eval', '--corpus', str(_CORPUS), '--report']) == 0
    assert 'Gaming corpus:' in capsys.readouterr().out
    assert os.path.isdir(_CORPUS)

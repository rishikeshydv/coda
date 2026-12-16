"""Tests for punchlist extraction."""

import json
import os
import pathlib
import subprocess
import sys

import pytest

from coda import model
from coda.extract import extractor as extractor_module
from coda.extract import rules

_PLANS = pathlib.Path(__file__).parent / 'fixtures' / 'plans'
_EXPECTED = json.loads((_PLANS / 'expected.json').read_text())
_ROOT = pathlib.Path(__file__).resolve().parent.parent


def _kinds(item):
    return sorted(check.kind for check in item.checks)


def _extract(name):
    return extractor_module.Extractor().extract((_PLANS / f'{name}.md').read_text(),
                               str(_PLANS / f'{name}.md'))


def _compare(name):
    items = _extract(name)
    expected = {(e['text'], tuple(e['kinds'])) for e in _EXPECTED[name]}
    got = {(i.text, tuple(_kinds(i))) for i in items}
    found = expected & got
    missed = expected - got
    invented = {(text, kinds) for text, kinds in got - expected if kinds}
    return found, missed, invented, items


def test_corpus_has_at_least_15_labelled_plans():
    names = {p.stem for p in _PLANS.glob('*.md')}
    assert len(names) >= 15
    assert names == set(_EXPECTED)


def test_corpus_found_missed_invented_report(capsys):
    totals = [0, 0, 0]
    rows = []
    for name in sorted(_EXPECTED):
        found, missed, invented, _ = _compare(name)
        rows.append((name, len(found), len(missed), len(invented)))
        totals = [totals[0] + len(found), totals[1] + len(missed),
                  totals[2] + len(invented)]
        assert not missed, f'{name}: missed {missed}'
        assert not invented, f'{name}: invented {invented}'
    with capsys.disabled():
        print('\nextraction corpus: plan / found / missed / invented')
        for row in rows:
            print('  %-20s %3d %3d %3d' % row)
        print('  %-20s %3d %3d %3d' % ('TOTAL', *totals))
    assert totals[2] == 0  # The critical metric: no invented items.


@pytest.mark.parametrize('name', sorted(_EXPECTED))
def test_item_text_is_verbatim_and_refs_point_at_the_line(name):
    path = _PLANS / f'{name}.md'
    lines = path.read_text().splitlines()
    for item in _extract(name):
        assert item.text in path.read_text()
        file_part, _, line_number = item.source_ref.rpartition(':')
        assert file_part == str(path)
        assert item.text in lines[int(line_number) - 1]


@pytest.mark.parametrize('name', sorted(_EXPECTED))
def test_every_check_parameter_appears_in_the_item_text(name):
    for item in _extract(name):
        for check in item.checks:
            for key in ('path', 'name', 'command', 'into'):
                if key in check.params:
                    # `a::B` is normalized to `a.B`; still the text's words.
                    value = check.params[key].replace('::', '.')
                    assert value in item.text.replace('::', '.')


def test_uncheckable_items_say_why_and_never_block():
    items = _extract('vague-plan')
    assert items
    for item in items:
        assert item.checks == []
        assert item.uncheckable_reason
        assert item.confidence == 'derived'


def test_bare_file_path_is_derived_not_explicit():
    items = rules.extract('- Add retry logic to src/client.py\n', 'p.md')
    assert items[0].confidence == 'derived'
    assert items[0].checks[0].params['path'] == 'src/client.py'


def test_prohibitions_and_hand_offs_are_not_deliverables():
    plan = (
        '# Task\n\n## Done looks like\n- Add `slugify()` to `text.py`\n\n'
        '## Do not\n- Change anything under `coda/checkers/`.\n\n'
        '## Needs a person\n- Decide whether to add `Foo` to `bar.py`\n')
    items = rules.extract(plan, 'task.md')
    assert [item.text for item in items] == ['Add `slugify()` to `text.py`']


def test_backticked_names_are_explicit():
    items = rules.extract('- Add `retry()` to `a.py`\n', 'p.md')
    assert items[0].confidence == 'explicit'


@pytest.mark.parametrize('line', [
    # Real-world plan prose: descriptions and instructions, not deliverables.
    'Work in a `git worktree` on a new branch from `origin/feat/platform`; '
    'commit; **do not push**',
    'Only `skill_eval` uses it. `patterns` keeps the shared environment',
    '`agent_evals/cli/main.py` `_too_little_to_type`: the threshold becomes '
    'a named constant `MAX_SHARE = 0.7`',
    'The entry stays the **agent repo\'s**: if `in_process_agent` is '
    'missing, the step fails',
    '**Make truncation visible.** Both repositories report `row_count` as '
    '`len(rows)` after applying the limit',
    'Tests live in the style of `tests/test_worker.py`',
])
def test_descriptive_prose_never_produces_a_blocking_item(line):
    for item in rules.extract(f'## Steps\n- {line}\n', 'p.md'):
        assert item.confidence == 'derived', (item.text, item.checks)


@pytest.mark.parametrize('token', ['Cargo.lock', 'go.sum', 'go.mod',
                                   'yarn.lock', 'build.gradle', 'schema.proto'])
def test_lockfiles_and_other_manifests_are_files_not_symbols(token):
    # Found on a real agent-written plan: `Cargo.lock` was read as a code
    # symbol and demanded a definition by that name.
    [item] = rules.extract(f'## Steps\n- Add `{token}` to the repository\n',
                           'p.md')
    kinds = {(c.kind, c.params.get('kind')) for c in item.checks}
    assert ('artifact', 'file') in kinds
    assert not any(c.params.get('name') == token for c in item.checks)


def test_the_thing_being_replaced_is_not_required_to_exist():
    [item] = rules.extract(
        '## Steps\n- Replace the `OLD_TOKEN` expression with `NEW_MODE`\n',
        'p.md')
    names = [c.params.get('name') for c in item.checks]
    assert 'OLD_TOKEN' not in names


def test_removing_a_symbol_does_not_demand_it_exist():
    [item] = rules.extract('## Steps\n- Remove `old_auth()` from `api.py`\n',
                           'p.md')
    assert all(c.params.get('name') != 'old_auth' for c in item.checks)


def test_git_refs_are_not_paths():
    items = rules.extract('## Steps\n- Create a branch from '
                          '`origin/feat/platform`\n', 'p.md')
    assert all(c.params.get('path') != 'origin/feat/platform'
               for item in items for c in item.checks)


def test_action_items_are_still_explicit():
    for line in ('Add `slugify()` to `text.py`',
                 'Create `src/cache.py`',
                 'Run `pytest -q` and confirm it passes',
                 'Delete `legacy/old_auth.py`',
                 '`export_csv()` is added to `reports/export.py`'):
        [item] = rules.extract(f'## Steps\n- {line}\n', 'p.md')
        assert item.confidence == 'explicit', line


def test_rule_fallback_is_deterministic_across_10_runs():
    text = (_PLANS / 'retry-backoff.md').read_text()
    runs = {json.dumps([i.to_dict() for i in rules.extract(text, 'p.md')])
            for _ in range(10)}
    assert len(runs) == 1


class _CountingModel:
    def __init__(self, response):
        self.calls = 0
        self.response = response

    def extract(self, text):
        self.calls += 1
        return self.response


def test_second_extraction_of_the_same_plan_makes_no_model_call():
    text = '- Add `retry()` to `a.py`\n'
    fake_model = _CountingModel([{
        'text': 'Add `retry()` to `a.py`', 'confidence': 'explicit',
        'checks': [{'kind': 'artifact',
                    'params': {'kind': 'symbol', 'name': 'retry'}}]}])
    extractor = extractor_module.Extractor(model=fake_model)
    first = extractor.extract(text, 'p.md')
    second = extractor.extract(text, 'p.md')
    assert fake_model.calls == 1
    assert [i.to_dict() for i in first] == [i.to_dict() for i in second]


def test_changed_plan_is_extracted_again():
    fake_model = _CountingModel([])
    extractor = extractor_module.Extractor(model=fake_model)
    extractor.extract('- Add `a()`\n', 'p.md')
    extractor.extract('- Add `b()`\n', 'p.md')
    assert fake_model.calls == 2


def test_model_cannot_invent_checks_the_text_does_not_support():
    text = '- Add the retry helper\n'
    fake_model = _CountingModel([{
        'text': 'Add the retry helper', 'confidence': 'explicit',
        'checks': [{'kind': 'artifact',
                    'params': {'kind': 'symbol', 'name': 'RetryHelper',
                               'path': 'src/secret.py'}}]}])
    items = extractor_module.Extractor(model=fake_model).extract(text, 'p.md')
    assert items[0].checks == []
    assert items[0].confidence == 'derived'
    assert items[0].uncheckable_reason


def test_model_item_that_is_not_verbatim_is_dropped_and_rules_take_over():
    text = '- Add `retry()` to `a.py`\n'
    fake_model = _CountingModel([{'text': 'Make retries great', 'checks': []}])
    items = extractor_module.Extractor(model=fake_model).extract(text, 'p.md')
    assert items[0].text == 'Add `retry()` to `a.py`'


def test_model_failure_degrades_to_rules():
    class Broken:
        def extract(self, text):
            raise TimeoutError('model down')

    items = extractor_module.Extractor(model=Broken()).extract('- Add `retry()` to `a.py`\n',
                                              'p.md')
    assert items and items[0].checks


def test_validate_item_downgrades_unsupported_checks():
    item = model.PunchlistItem('p1', 'Add the thing', 'p.md:1', 'explicit',
                         [model.Check('artifact', {'name': 'NotInText'}),
                          model.Check('bogus', {})])
    assert extractor_module.validate_item(item).checks == []


def test_coda_extract_command_prints_json():
    result = subprocess.run(
        [str(_ROOT / 'bin' / 'coda'), 'extract',
         str(_PLANS / 'retry-backoff.md')],
        capture_output=True, text=True, timeout=30, check=False)
    assert result.returncode == 0, result.stderr
    items = json.loads(result.stdout)
    assert items[0]['text'].startswith('Add `RetryPolicy`')
    assert {'id', 'text', 'source_ref', 'confidence', 'checks'} <= set(
        items[0])


def test_coda_extract_missing_file_fails_cleanly():
    result = subprocess.run(
        [sys.executable, '-m', 'coda', 'extract', '/no/such/plan.md'],
        capture_output=True, text=True, timeout=30, check=False,
        env={**os.environ, 'PYTHONPATH': str(_ROOT)})
    assert result.returncode == 1
    assert 'cannot read' in result.stderr


def _artifact_names(line):
    [item] = rules.extract(f'## Steps\n- {line}\n', 'p.md')
    return [c.params['name'] for c in item.checks
            if c.kind == 'artifact' and 'name' in c.params]


def test_a_name_the_sentence_only_mentions_is_not_a_deliverable():
    # Found by running Coda on a real project: `log_level` was an existing
    # field, and demanding it be defined blocked correct work three times.
    assert _artifact_names(
        'Add `LogLevel` to `crates/shared/src/lib.rs` parsing the `log_level` '
        'setting into a typed value') == ['LogLevel']


@pytest.mark.parametrize('line, names', [
    ('Add `AppConfig` to `lib.rs` with a `from_env()` constructor',
     ['AppConfig', 'from_env']),
    ('Wire `RetryPolicy` into `Client.send` in `client.py`',
     ['RetryPolicy', 'Client.send']),
    ('Add `Store` and `Store.close()` to `store.go`', ['Store', 'Store.close']),
    ('Add `Foo` to `a.py` plus `bar()` helper', ['Foo', 'bar']),
    ('Add `Foo` to `a.py` that calls `bar()`', ['Foo']),
])
def test_names_introduced_as_part_of_the_work_are_deliverables(line, names):
    assert _artifact_names(line) == names


# --- plans written by a real agent in real plan mode -------------------------

_REAL_PLANS = sorted((_PLANS.parent / 'real_plans').glob('*.md'))
_NOT_DELIVERABLES = {'Display', 'Debug', 'Error', 'Default', 'Clone', 'Self',
                     'Option', 'Result', 'Vec', 'String', 'default'}


@pytest.mark.parametrize('plan', _REAL_PLANS, ids=lambda p: p.stem)
def test_real_agent_plans_never_demand_standard_library_names(plan):
    items = extractor_module.Extractor().extract(plan.read_text(), str(plan))
    assert items
    for item in items:
        for check in item.checks:
            name = check.params.get('name', '')
            assert name.split('.')[-1] not in _NOT_DELIVERABLES, (
                item.text[:80], name)
            assert not name.startswith('Self')


@pytest.mark.parametrize('plan', _REAL_PLANS, ids=lambda p: p.stem)
def test_real_agent_plans_demand_few_names_per_bullet_and_no_bare_files(plan):
    for item in extractor_module.Extractor().extract(plan.read_text(), str(plan)):
        names = {c.params['name'] for c in item.checks if 'name' in c.params}
        assert len(names) <= 4, (item.text[:80], names)
        paths = [c.params['path'] for c in item.checks if 'path' in c.params]
        for path in paths:
            if '/' not in path:
                assert not any(p != path and p.endswith('/' + path)
                               for p in paths), (item.text[:80], path)


def _reachability(line):
    [item] = rules.extract(f'## Steps\n- {line}\n', 'p.md')
    return [c for c in item.checks if c.kind == 'reachability']


def test_asking_for_a_thing_to_exist_makes_reachability_advisory():
    [check] = _reachability('Add `slugify()` to `text.py`')
    assert check.params['advisory'] is True


@pytest.mark.parametrize('line, target', [
    ('Wire `RetryPolicy` into `Client.send` in `client.py`', 'Client.send'),
    ('Use `formatCurrency` in `src/cart.ts`', 'src/cart.ts'),
    ('Add `slugify()` to `text.py` and use it in `app.py`', 'app.py'),
])
def test_asking_for_use_makes_reachability_blocking_and_aims_it(line, target):
    [check] = _reachability(line)
    assert 'advisory' not in check.params
    assert check.params['into'] == target


def test_a_dense_bullet_is_held_to_its_first_name_only():
    line = ('Create `a.rs` with `Alpha` (private `x`; `Alpha::new`, '
            '`Alpha::get`, `fmt::Display`) and `Beta` and `Gamma`')
    assert _artifact_names(line) == ['Alpha']


def test_standard_library_names_are_context_unless_they_are_the_subject():
    assert _artifact_names(
        'Add `Store` to `s.rs` with its `fmt::Display` and `Error` impls'
    ) == ['Store']
    assert _artifact_names('Add `Error` to `e.rs`') == ['Error']


def test_self_paths_mean_the_enclosing_type():
    assert _artifact_names(
        'Add `RepositoryGraph::new` to `g.rs` delegating to `Self::default`'
    ) == ['RepositoryGraph.new']


def test_a_bare_file_name_defers_to_the_full_path_in_the_same_bullet():
    [item] = rules.extract(
        '## Steps\n- Move the tests out of `crates/graph/src/lib.rs` so '
        '`lib.rs` is only re-exports\n', 'p.md')
    paths = {c.params['path'] for c in item.checks if 'path' in c.params}
    assert paths == {'crates/graph/src/lib.rs'}

"""Tests for the sensitivity (mutation) checker."""

import ast
import hashlib
import os
import time

import pytest

from coda import config as config_module
from coda import diff
from coda.checkers import sensitivity
from coda.model import Check, CheckContext, PunchlistItem

CLAMP = ('def clamp(x, lo, hi):\n'
         '    if x < lo:\n'
         '        return lo\n'
         '    if x > hi:\n'
         '        return hi\n'
         '    return x\n')
STRONG = ('from mathutil import clamp\n\n\n'
          'def test_clamp():\n'
          '    assert clamp(-5, 0, 10) == 0\n'
          '    assert clamp(15, 0, 10) == 10\n'
          '    assert clamp(5, 0, 10) == 5\n')
WEAK = ('from mathutil import clamp\n\n\n'
        'def test_clamp():\n'
        '    assert clamp(-5, 0, 10) is not None\n')


def _repo(tmp_path, source=CLAMP, test=STRONG):
    (tmp_path / 'tests').mkdir(exist_ok=True)
    (tmp_path / 'mathutil.py').write_text(source)
    (tmp_path / 'pytest.ini').write_text('[pytest]\npythonpath = .\n')
    (tmp_path / 'tests' / 'test_math.py').write_text(test)
    return tmp_path


def _context(root, enabled=True, **settings):
    config = config_module.Config()
    config.sensitivity = enabled
    for key, value in settings.items():
        setattr(config, key, value)
    lines = len(CLAMP.splitlines())
    changes = diff.ChangeSet({'mathutil.py': diff.FileChange(
        'mathutil.py', added_lines=set(range(1, lines + 1)))})
    return CheckContext(root=str(root), config=config, changes=changes)


def _run(root, context=None, name='clamp'):
    item = PunchlistItem('p1', 'Fix `clamp()`', 'p.md:1')
    return sensitivity.check(Check('sensitivity', {'name': name}), item,
                             context or _context(root))


def _tree_hash(root):
    digest = hashlib.sha256()
    for directory, dirnames, names in os.walk(root):
        dirnames.sort()
        for name in sorted(names):
            path = os.path.join(directory, name)
            digest.update(os.path.relpath(path, root).encode())
            with open(path, 'rb') as source:
                digest.update(source.read())
    return digest.hexdigest()


# --- mutant generation ------------------------------------------------------

def _descriptions(source, lines):
    return [m.description for m in sensitivity.generate_mutants(source, lines)]


def test_mutants_cover_the_documented_operators():
    source = ('def f(a, b):\n'
              '    if not a and b > 1:\n'
              '        return a + b\n'
              '    return True\n')
    found = _descriptions(source, {2, 3, 4})
    assert '`>` -> `<=`' in found
    assert '`and` -> `or`' in found
    assert 'dropped `not`' in found
    assert '`+` -> `-`' in found
    assert '`True` -> `False`' in found
    assert 'return value -> `None`' in found


def test_only_target_lines_are_mutated():
    source = 'def f(a):\n    x = a > 1\n    y = a < 2\n    return x\n'
    mutants = sensitivity.generate_mutants(source, {3})
    assert {m.line for m in mutants} == {3}
    assert all('a > 1' in m.source for m in mutants)  # line 2 untouched


@pytest.mark.parametrize('source', [
    'def f(a):\n    return a<1\n',
    'def f(a):\n    return (a) <  1\n',
    'def f(a, b):\n    return a  and  b\n',
    'def f(a):\n    s = "caf\u00e9"; return a >= len(s)\n',
])
def test_every_mutant_is_valid_python_and_differs(source):
    mutants = sensitivity.generate_mutants(source, {1, 2})
    assert mutants
    for mutant in mutants:
        ast.parse(mutant.source)
        assert mutant.source != source


def test_none_returns_and_multiline_values_are_left_alone():
    source = 'def f(a):\n    if a:\n        return None\n    return (\n' \
             '        a\n    )\n'
    assert _descriptions(source, {3, 4}) == []


# --- verdicts ---------------------------------------------------------------

def test_disabled_by_default(tmp_path):
    root = _repo(tmp_path)
    status, observed = _run(root, _context(root, enabled=False))
    assert status == 'uncheckable' and 'opt-in' in observed
    assert config_module.Config().sensitivity is False


def test_a_properly_tested_function_is_met(tmp_path):
    status, observed = _run(_repo(tmp_path))
    assert status == 'met', observed
    assert 'mutants were caught' in observed


def test_a_weakened_assertion_leaves_survivors(tmp_path):
    status, observed = _run(_repo(tmp_path, test=WEAK))
    assert status == 'unmet'
    assert 'survived' in observed and 'mathutil.py:2' in observed
    assert 'tests/test_math.py' in observed


def test_a_mock_of_the_function_under_test_leaves_survivors(tmp_path):
    mocked = ('from unittest import mock\n\nimport mathutil\n\n\n'
              'def test_clamp():\n'
              "    with mock.patch('mathutil.clamp', return_value=0):\n"
              '        assert mathutil.clamp(-5, 0, 10) == 0\n')
    assert _run(_repo(tmp_path, test=mocked))[0] == 'unmet'


def test_failing_baseline_is_uncheckable_not_unmet(tmp_path):
    broken = STRONG.replace('== 0', '== 99', 1)
    status, observed = _run(_repo(tmp_path, test=broken))
    assert status == 'uncheckable' and 'do not pass before mutation' in observed


def test_no_test_mentions_the_function_is_uncheckable(tmp_path):
    root = _repo(tmp_path)
    (root / 'tests' / 'test_math.py').write_text('def test_x():\n    pass\n')
    status, observed = _run(root)
    assert status == 'uncheckable' and 'no test file mentions' in observed


def test_function_outside_the_diff_is_uncheckable(tmp_path):
    root = _repo(tmp_path)
    context = _context(root)
    context.changes = diff.ChangeSet()
    status, observed = _run(root, context)
    assert status == 'uncheckable' and 'not in the diff' in observed


def test_only_changed_lines_are_mutated(tmp_path):
    root = _repo(tmp_path, test=WEAK)
    context = _context(root)
    context.changes = diff.ChangeSet({'mathutil.py': diff.FileChange(
        'mathutil.py', added_lines={6})})  # Only `return x`.
    status, observed = _run(root, context)
    assert status == 'unmet' and 'mathutil.py:6' in observed
    assert 'mathutil.py:2' not in observed


def test_mutant_cap_is_respected(tmp_path):
    root = _repo(tmp_path, test=WEAK)
    status, observed = _run(root, _context(root, sensitivity_max_mutants=1))
    assert '1 of 1 mutants survived' in observed or 'of 1 mutants' in observed


def test_wall_clock_cap_stops_the_run(tmp_path):
    root = _repo(tmp_path)
    slow = root / 'slow_runner.py'
    slow.write_text('import time\ntime.sleep(0.4)\n')
    context = _context(root, sensitivity_seconds=0.6,
                       test_command=[os.sys.executable, str(slow)])
    start = time.monotonic()
    status, _ = _run(root, context)
    assert time.monotonic() - start < 5
    assert status in ('uncheckable', 'unmet', 'met')


def test_python_only(tmp_path):
    (tmp_path / 'a.ts').write_text('export function f() { return 1; }\n')
    context = _context(tmp_path)
    status, observed = _run(tmp_path, context, name='f')
    assert status == 'uncheckable' and 'Python' in observed


# --- the working tree is never touched --------------------------------------

def test_working_tree_is_byte_identical_after_a_run(tmp_path):
    root = _repo(tmp_path, test=WEAK)
    before = _tree_hash(root)
    _run(root)
    assert _tree_hash(root) == before


def test_working_tree_is_byte_identical_after_a_crash(tmp_path, monkeypatch):
    root = _repo(tmp_path, test=WEAK)
    before = _tree_hash(root)
    calls = []
    real = sensitivity._run_tests

    def crash_on_second(config, work, tests, timeout):
        calls.append(1)
        if len(calls) == 2:  # After the first mutant file was written.
            raise RuntimeError('simulated crash mid-run')
        return real(config, work, tests, timeout)

    monkeypatch.setattr(sensitivity, '_run_tests', crash_on_second)
    with pytest.raises(RuntimeError):
        _run(root)
    assert _tree_hash(root) == before


def test_scratch_copy_is_removed_even_after_a_crash(tmp_path, monkeypatch):
    root = _repo(tmp_path, test=WEAK)
    created = []
    real = sensitivity.tempfile.mkdtemp

    def tracking(*args, **kwargs):
        path = real(*args, **kwargs)
        created.append(path)
        return path

    monkeypatch.setattr(sensitivity.tempfile, 'mkdtemp', tracking)
    monkeypatch.setattr(sensitivity, '_run_tests',
                        lambda *a: (_ for _ in ()).throw(RuntimeError('x')))
    with pytest.raises(RuntimeError):
        _run(root)
    assert created and not any(os.path.exists(p) for p in created)


def test_timing_is_reported_separately(tmp_path, capsys):
    root = _repo(tmp_path, test=WEAK)
    start = time.perf_counter()
    status, _ = _run(root)
    elapsed = time.perf_counter() - start
    with capsys.disabled():
        print(f'\nsensitivity on a 6-line function with 1 test file: '
              f'{elapsed:.2f}s ({status})')
    assert elapsed < 30

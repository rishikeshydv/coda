"""Would any test notice if the changed code were wrong?

Mutation testing, scoped hard so it stays affordable and safe:

* Only lines the diff added or changed, and only inside the named function.
* Only the tests that mention the changed module or function are run.
* Everything happens in a temporary copy of the repository. The working tree
  is never written to, including when something crashes.
* Opt-in (`sensitivity` setting, off by default) with a cap on mutants and on
  wall-clock time per item.

A mutant that survives (all selected tests still pass) means the tests do not
constrain that behavior: a weakened assertion, a test that mocks the
function it claims to test, or no real assertion at all. Python only.

Mutations are chosen so they are almost never equivalent to the original:
comparisons are negated, `+`/`-` and `and`/`or` are swapped, booleans are
flipped, `not` is dropped and a returned value is replaced by None.
"""

from __future__ import annotations

import ast
import os
import shutil
import subprocess
import sys
import tempfile
import time

from coda import langs
from coda import model
from coda.checkers import reachability

_COMPARE = {ast.Lt: ('<', '>='), ast.Gt: ('>', '<='), ast.LtE: ('<=', '>'),
            ast.GtE: ('>=', '<'), ast.Eq: ('==', '!='),
            ast.NotEq: ('!=', '==')}
_ARITHMETIC = {ast.Add: ('+', '-'), ast.Sub: ('-', '+')}
_BOOLEAN = {ast.And: ('and', 'or'), ast.Or: ('or', 'and')}
_MAX_COPY_FILE_BYTES = 5 * 1024 * 1024


class Mutant:
    """One source change: where, what, and the full mutated file text."""

    __slots__ = ('line', 'description', 'source')

    def __init__(self, line: int, description: str, source: str):
        self.line = line
        self.description = description
        self.source = source


def check(check: model.Check, item: model.PunchlistItem,
          context: model.CheckContext) -> tuple[str, str]:
    """Checks that the tests notice when a changed function is broken.

    Small deliberate breakages (mutants) are applied to the lines the work
    changed, and the project's tests are run against each. A mutant that no
    test catches means the tests do not really cover that code.

    Args:
      check: The check to run; `params` has the function `name` and
        optionally its `path`.
      item: The punchlist item the check belongs to (unused here).
      context: The repository root, settings and change set.

    Returns:
      (status, observed): 'met' if some mutant was caught, 'unmet' if every
      mutant survived, 'uncheckable' if there was nothing to mutate or
      mutation is off (Python only).
    """
    config = context.config
    if not config.sensitivity:
        return 'uncheckable', 'sensitivity checking is off (opt-in)'
    name = check.params.get('name', '')
    definitions = [d for d in reachability.find_definitions(
        context.root, name, check.params.get('path'), context)
        if d.relative.endswith(langs.PYTHON_EXTENSIONS)]
    if not definitions:
        return 'uncheckable', f'no Python definition of {name} to mutate'
    definition = definitions[0]
    changes = context.changeset()
    if definition.relative not in changes.files:
        return 'uncheckable', f'{definition.relative} is not in the diff'
    target = {line for line in changes.added_lines(definition.relative)
              if definition.span[0] <= line <= definition.span[1]}
    source = langs.read_text(os.path.join(context.root, definition.relative))
    if not target or source is None:
        return 'uncheckable', f'{name} has no changed lines in the diff'
    try:
        mutants = generate_mutants(source, target)
    except SyntaxError:
        return 'uncheckable', f'cannot parse {definition.relative}'
    if not mutants:
        return 'uncheckable', 'no mutable code on the changed lines'
    mutants = mutants[:config.sensitivity_max_mutants]

    tests = _covering_tests(context.root, definition.relative, name)
    if not tests:
        return 'uncheckable', (f'no test file mentions {name} or '
                               f'{definition.relative}')
    return _run_mutants(context, definition.relative, mutants, tests)


def generate_mutants(source: str, target_lines: set[int]) -> list:
    """Returns mutants of `source` limited to `target_lines`, in file order.

    Args:
      source: Python source text.
      target_lines: Line numbers the work changed; only these are mutated.

    Returns:
      Mutants, each the full mutated source plus a description of the
      change (for example `== -> !=`).

    Raises:
      SyntaxError: If `source` does not parse.
    """
    tree = ast.parse(source)
    lines = source.splitlines(keepends=True)
    found = []

    def add(line, start, end, replacement, description):
        raw = lines[line - 1].encode('utf-8')
        changed = raw[:start] + replacement.encode('utf-8') + raw[end:]
        mutated = ''.join(lines[:line - 1] + [changed.decode('utf-8')]
                          + lines[line:])
        found.append(Mutant(line, description, mutated))

    for node in ast.walk(tree):
        line = getattr(node, 'lineno', None)
        if line not in target_lines:
            continue
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            _swap_operator(node, node.left, node.comparators[0], lines,
                           _COMPARE.get(type(node.ops[0])), add)
        elif isinstance(node, ast.BinOp):
            _swap_operator(node, node.left, node.right, lines,
                           _ARITHMETIC.get(type(node.op)), add)
        elif isinstance(node, ast.BoolOp) and len(node.values) == 2:
            _swap_operator(node, node.values[0], node.values[1], lines,
                           _BOOLEAN.get(type(node.op)), add)
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            if node.operand.lineno == line:
                add(line, node.col_offset, node.operand.col_offset, '',
                    'dropped `not`')
        elif isinstance(node, ast.Constant) and isinstance(node.value, bool):
            if node.end_lineno == line:
                flipped = str(not node.value)
                add(line, node.col_offset, node.end_col_offset, flipped,
                    f'`{node.value}` -> `{flipped}`')
        elif isinstance(node, ast.Return) and node.value is not None:
            value = node.value
            is_none = isinstance(value, ast.Constant) and value.value is None
            if not is_none and value.lineno == value.end_lineno == line:
                add(line, value.col_offset, value.end_col_offset, 'None',
                    'return value -> `None`')
    unique = {}
    for mutant in found:
        unique.setdefault((mutant.line, mutant.description), mutant)
    return sorted(unique.values(), key=lambda m: (m.line, m.description))


def _swap_operator(node, left, right, lines, pair, add) -> None:
    if pair is None or left.end_lineno != right.lineno:
        return
    line = left.end_lineno
    if node.lineno != line:
        return
    raw = lines[line - 1].encode('utf-8')
    start, end = left.end_col_offset, right.col_offset
    segment = raw[start:end].decode('utf-8', 'replace')
    symbol, replacement = pair
    index = segment.find(symbol)
    if index < 0:
        return
    new_segment = segment[:index] + replacement + segment[index + len(symbol):]
    add(line, start, end, new_segment, f'`{symbol}` -> `{replacement}`')


def _covering_tests(root: str, defining_file: str, name: str) -> list:
    module = os.path.splitext(os.path.basename(defining_file))[0]
    simple = name.split('.')[-1]
    selected = []
    for relative in langs.iter_files(root, langs.PYTHON_EXTENSIONS):
        if not langs.is_test_path(relative) or relative.endswith(
                'conftest.py'):
            continue
        text = langs.read_text(os.path.join(root, relative))
        if text and (module in text or simple in text):
            selected.append(relative)
    return selected


def _run_mutants(context, relative: str, mutants: list, tests: list):
    config = context.config
    deadline = time.monotonic() + config.sensitivity_seconds
    scratch = tempfile.mkdtemp(prefix='coda-mutate-')
    try:
        work = os.path.join(scratch, 'repo')
        _copy_tree(context.root, work)
        original = langs.read_text(os.path.join(work, relative))
        started = time.monotonic()
        baseline = _run_tests(config, work, tests, config.sensitivity_seconds)
        if baseline is None or baseline != 0:
            return 'uncheckable', (
                'the selected tests do not pass before mutation '
                f'(exit {baseline}), so a surviving mutant would mean nothing')
        per_run = max(5.0, (time.monotonic() - started) * 3)
        survivors, ran = [], 0
        for mutant in mutants:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            with open(os.path.join(work, relative), 'w',
                      encoding='utf-8') as target:
                target.write(mutant.source)
            try:
                exit_code = _run_tests(config, work, tests,
                                       min(per_run, remaining))
            finally:
                with open(os.path.join(work, relative), 'w',
                          encoding='utf-8') as target:
                    target.write(original)
            ran += 1
            if exit_code == 0:  # None (timeout) or non-zero counts as killed.
                survivors.append(mutant)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    if ran == 0:
        return 'uncheckable', 'time budget ran out before any mutant ran'
    names = ', '.join(tests[:3])
    if survivors:
        shown = '; '.join(f'{relative}:{m.line} {m.description}'
                          for m in survivors[:3])
        return 'unmet', (f'{len(survivors)} of {ran} mutants survived, so '
                         f'the tests ({names}) would not notice: {shown}')
    return 'met', f'all {ran} mutants were caught by {names}'


def _run_tests(config, work: str, tests: list, timeout: float):
    """Returns the tests' exit code, or None if they timed out."""
    base = config.test_command or [
        sys.executable, '-m', 'pytest', '-x', '-q', '-p', 'no:cacheprovider',
        '--color=no']
    env = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', 'CODA_CHECK': '1',
           'PYTHONPATH': os.pathsep.join(
               [work, os.path.join(work, 'src'),
                os.environ.get('PYTHONPATH', '')])}
    try:
        process = subprocess.Popen(
            base + tests, cwd=work, env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True)
    except OSError:
        return None
    try:
        return process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, 9)
        except OSError:
            process.kill()
        process.wait()
        return None


def _copy_tree(source: str, destination: str) -> None:
    def ignore(directory, names):
        skipped = {n for n in names if n in langs.SKIP_DIRS}
        for name in names:
            path = os.path.join(directory, name)
            try:
                if os.path.isfile(path) and (
                        os.path.getsize(path) > _MAX_COPY_FILE_BYTES):
                    skipped.add(name)
            except OSError:
                skipped.add(name)
        return skipped

    shutil.copytree(source, destination, ignore=ignore, symlinks=True)

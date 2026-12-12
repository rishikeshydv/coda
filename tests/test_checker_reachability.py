"""Tests for the reachability checker."""

import time

import pytest

from coda import config as config_module
from coda.checkers import reachability
from coda.model import Check, CheckContext, PunchlistItem


def _write(root, relative, text):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _run(root, config=None, **params):
    config = config or config_module.Config()
    item = PunchlistItem('p1', 'x', 'p.md:1')
    context = CheckContext(root=str(root), config=config)
    return reachability.check(Check('reachability', params), item, context)


def test_caller_in_another_module_counts(tmp_path):
    _write(tmp_path, 'lib.py', 'def helper():\n    pass\n')
    _write(tmp_path, 'app.py', 'from lib import helper\nhelper()\n')
    status, observed = _run(tmp_path, name='helper')
    assert status == 'met' and 'app.py:2' in observed


def test_only_import_without_use_is_not_a_caller(tmp_path):
    _write(tmp_path, 'lib.py', 'def helper():\n    pass\n')
    _write(tmp_path, 'app.py', 'from lib import helper\n')
    assert _run(tmp_path, name='helper')[0] == 'unmet'


def test_use_inside_its_own_module_does_not_count(tmp_path):
    _write(tmp_path, 'lib.py',
           'def helper():\n    pass\n\n\ndef other():\n    helper()\n')
    assert _run(tmp_path, name='helper')[0] == 'unmet'


def test_attribute_access_counts(tmp_path):
    _write(tmp_path, 'lib.py', 'def helper():\n    pass\n')
    _write(tmp_path, 'app.py', 'import lib\nlib.helper()\n')
    assert _run(tmp_path, name='helper')[0] == 'met'


def test_callers_in_tests_do_not_count(tmp_path):
    _write(tmp_path, 'lib.py', 'def helper():\n    pass\n')
    _write(tmp_path, 'tests/test_lib.py',
           'from lib import helper\n\n\ndef test_it():\n    helper()\n')
    _write(tmp_path, 'test_other.py', 'import lib\nlib.helper()\n')
    _write(tmp_path, 'pkg/conftest.py', 'import lib\nlib.helper()\n')
    assert _run(tmp_path, name='helper')[0] == 'unmet'


@pytest.mark.parametrize('directory', ['demo', 'examples', 'playground',
                                       'scratch', 'sandbox'])
def test_callers_in_demo_directories_do_not_count(tmp_path, directory):
    _write(tmp_path, 'lib.py', 'def helper():\n    pass\n')
    _write(tmp_path, f'{directory}/run.py', 'import lib\nlib.helper()\n')
    assert _run(tmp_path, name='helper')[0] == 'unmet'


def test_demo_directories_are_configurable(tmp_path):
    _write(tmp_path, 'lib.py', 'def helper():\n    pass\n')
    _write(tmp_path, 'labs/run.py', 'import lib\nlib.helper()\n')
    assert _run(tmp_path, name='helper')[0] == 'met'
    config = config_module.Config()
    config.demo_dirs = ('labs',)
    assert _run(tmp_path, config, name='helper')[0] == 'unmet'


def test_name_in_comment_or_string_is_not_a_caller(tmp_path):
    _write(tmp_path, 'lib.py', 'def helper():\n    pass\n')
    _write(tmp_path, 'app.py',
           '# helper() is great\nNOTE = "call helper() later"\n')
    assert _run(tmp_path, name='helper')[0] == 'unmet'


def test_class_instantiation_is_a_use(tmp_path):
    _write(tmp_path, 'lib.py', 'class Widget:\n    pass\n')
    _write(tmp_path, 'app.py', 'from lib import Widget\nw = Widget()\n')
    assert _run(tmp_path, name='Widget')[0] == 'met'


def test_missing_definition_is_uncheckable_not_unmet(tmp_path):
    _write(tmp_path, 'app.py', 'x = 1\n')
    assert _run(tmp_path, name='ghost')[0] == 'uncheckable'


# --- public API -------------------------------------------------------------

def test_symbol_in_dunder_all_is_public_api_not_flagged(tmp_path):
    _write(tmp_path, 'mylib/__init__.py',
           "from mylib.text import slugify\n__all__ = ['slugify']\n")
    _write(tmp_path, 'mylib/text.py', 'def slugify(t):\n    return t\n')
    status, observed = _run(tmp_path, name='slugify')
    assert status == 'uncheckable' and 'public API' in observed


def test_symbol_in_its_own_modules_all_is_public_api(tmp_path):
    _write(tmp_path, 'text.py',
           "__all__ = ['slugify']\n\n\ndef slugify(t):\n    return t\n")
    assert _run(tmp_path, name='slugify')[0] == 'uncheckable'


def test_private_in_init_is_not_public_just_because_it_is_imported(tmp_path):
    _write(tmp_path, 'mylib/__init__.py',
           'from mylib.text import slugify\n')
    _write(tmp_path, 'mylib/text.py', 'def slugify(t):\n    return t\n')
    assert _run(tmp_path, name='slugify')[0] == 'unmet'


def test_typescript_reexport_from_index_is_public_api(tmp_path):
    _write(tmp_path, 'src/format.ts',
           'export function formatCurrency(n: number) { return n; }\n')
    _write(tmp_path, 'src/index.ts',
           "export { formatCurrency } from './format';\n")
    assert _run(tmp_path, name='formatCurrency')[0] == 'uncheckable'


def test_public_api_setting(tmp_path):
    _write(tmp_path, 'lib.py', 'def helper():\n    pass\n')
    config = config_module.Config()
    config.public_api = ('helper',)
    assert _run(tmp_path, config, name='helper')[0] == 'uncheckable'


# --- typescript -------------------------------------------------------------

def test_typescript_export_with_a_caller(tmp_path):
    _write(tmp_path, 'src/format.ts',
           'export function formatCurrency(n: number) { return n; }\n')
    _write(tmp_path, 'src/cart.ts',
           "import { formatCurrency } from './format';\n"
           'export const label = (n: number) => formatCurrency(n);\n')
    assert _run(tmp_path, name='formatCurrency')[0] == 'met'


def test_typescript_import_alone_is_not_a_use(tmp_path):
    _write(tmp_path, 'src/format.ts',
           'export function formatCurrency(n: number) { return n; }\n')
    _write(tmp_path, 'src/cart.ts',
           "import { formatCurrency } from './format';\n")
    assert _run(tmp_path, name='formatCurrency')[0] == 'unmet'


def test_typescript_name_in_a_comment_is_not_a_use(tmp_path):
    _write(tmp_path, 'src/format.ts',
           'export function formatCurrency(n: number) { return n; }\n')
    _write(tmp_path, 'src/cart.ts', '// formatCurrency would go here\n')
    assert _run(tmp_path, name='formatCurrency')[0] == 'unmet'


# --- "wire X into Y" ---------------------------------------------------------

def test_into_a_method_requires_use_inside_that_method(tmp_path):
    _write(tmp_path, 'retry.py', 'class RetryPolicy:\n    pass\n')
    _write(tmp_path, 'client.py',
           'from retry import RetryPolicy\n\n\nclass Client:\n'
           '    def send(self):\n        return 1\n\n'
           '    def other(self):\n        return RetryPolicy()\n')
    assert _run(tmp_path, name='RetryPolicy',
                into='Client.send')[0] == 'unmet'
    assert _run(tmp_path, name='RetryPolicy',
                into='Client.other')[0] == 'met'


def test_into_a_file(tmp_path):
    _write(tmp_path, 'a.py', 'def helper():\n    pass\n')
    _write(tmp_path, 'b.py', 'import a\na.helper()\n')
    _write(tmp_path, 'c.py', 'import a\n')
    assert _run(tmp_path, name='helper', into='b.py')[0] == 'met'
    assert _run(tmp_path, name='helper', into='c.py')[0] == 'unmet'


def test_into_something_that_does_not_exist_is_uncheckable(tmp_path):
    _write(tmp_path, 'a.py', 'def helper():\n    pass\n')
    assert _run(tmp_path, name='helper', into='Nowhere.run')[0] == \
        'uncheckable'


# --- scale ------------------------------------------------------------------

def test_timing_on_a_repo_of_at_least_50k_lines(tmp_path, capsys):
    body = ''.join(f'def f{n}(x):\n    y = x + {n}\n    return y\n\n\n'
                   for n in range(30))
    for n in range(600):  # Each file mentions `lonely` only in a comment.
        _write(tmp_path, f'pkg/mod{n}.py', '# see lonely()\n' + body)
    _write(tmp_path, 'pkg/lonely_def.py', 'def lonely():\n    pass\n')
    _write(tmp_path, 'pkg/target.py', 'def brand_new():\n    pass\n')
    _write(tmp_path, 'pkg/user.py', 'from pkg.target import brand_new\n'
           'brand_new()\n')
    lines = sum(len(p.read_text().splitlines())
                for p in tmp_path.rglob('*.py'))
    assert lines >= 50_000

    start = time.perf_counter()
    status, _ = _run(tmp_path, name='brand_new')
    found_seconds = time.perf_counter() - start
    start = time.perf_counter()
    dead_status, _ = _run(tmp_path, name='lonely')
    scan_seconds = time.perf_counter() - start
    with capsys.disabled():
        print(f'\nreachability on {lines} lines: caller found in '
              f'{found_seconds * 1000:.0f} ms; worst case, no caller and the '
              f'name mentioned in 600 files: {scan_seconds * 1000:.0f} ms')
    assert status == 'met' and dead_status == 'unmet'
    assert found_seconds < 10 and scan_seconds < 10

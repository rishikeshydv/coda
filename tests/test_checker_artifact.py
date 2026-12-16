"""Tests for the artifact checker and the TypeScript lexer behind it."""

import pytest

from coda import config as config_module
from coda import model
from coda.checkers import _tslex
from coda.checkers import artifact


def _ctx(root):
    return model.CheckContext(root=str(root), config=config_module.Config())


def _run(root, **params):
    item = model.PunchlistItem('p1', 'x', 'p.md:1')
    return artifact.check(model.Check('artifact', params), item, _ctx(root))


def _write(root, relative, text):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


# --- files ------------------------------------------------------------------

def test_file_exists_and_missing(tmp_path):
    _write(tmp_path, 'src/a.py', '')
    assert _run(tmp_path, kind='file', path='src/a.py')[0] == 'met'
    assert _run(tmp_path, kind='file', path='src/b.py')[0] == 'unmet'


def test_directory_counts_as_existing(tmp_path):
    (tmp_path / 'pkg').mkdir()
    assert _run(tmp_path, kind='file', path='pkg/')[0] == 'met'


def test_expect_absent(tmp_path):
    _write(tmp_path, 'old.py', '')
    assert _run(tmp_path, kind='file', path='old.py',
                expect='absent')[0] == 'unmet'
    assert _run(tmp_path, kind='file', path='gone.py',
                expect='absent')[0] == 'met'


def test_path_escaping_the_repo_is_uncheckable(tmp_path):
    assert _run(tmp_path, kind='file', path='../../etc/passwd')[0] == \
        'uncheckable'


# --- python -----------------------------------------------------------------

_PY = '''
# helper_in_comment() is described here
DOC = "helper_in_string() is described here"
LIMIT = 3


def real_function():
    pass


async def real_async():
    pass


class Client:
    def send(self):
        def inner():
            pass


if True:
    def conditional():
        pass
'''


@pytest.mark.parametrize('name', [
    'real_function', 'real_async', 'Client', 'Client.send', 'send', 'LIMIT',
    'inner', 'conditional'])
def test_python_definitions_are_found(tmp_path, name):
    _write(tmp_path, 'm.py', _PY)
    assert _run(tmp_path, kind='symbol', name=name, path='m.py')[0] == 'met'


@pytest.mark.parametrize('name', ['helper_in_comment', 'helper_in_string',
                                  'Client.missing', 'Other.send', 'nothing'])
def test_python_names_only_in_comments_or_strings_do_not_count(
        tmp_path, name):
    _write(tmp_path, 'm.py', _PY)
    assert _run(tmp_path, kind='symbol', name=name, path='m.py')[0] == 'unmet'


def test_symbol_search_without_path_scans_the_repo(tmp_path):
    _write(tmp_path, 'a/one.py', 'def alpha():\n    pass\n')
    _write(tmp_path, 'b/two.ts', 'export function beta() {}\n')
    assert _run(tmp_path, kind='symbol', name='alpha')[0] == 'met'
    assert _run(tmp_path, kind='symbol', name='beta')[0] == 'met'
    assert _run(tmp_path, kind='symbol', name='gamma')[0] == 'unmet'


def test_missing_named_file_makes_the_symbol_unmet(tmp_path):
    status, observed = _run(tmp_path, kind='symbol', name='x', path='no.py')
    assert status == 'unmet' and 'does not exist' in observed


def test_syntax_error_in_the_named_file_is_error_not_unmet(tmp_path):
    _write(tmp_path, 'bad.py', 'def broken(:\n')
    assert _run(tmp_path, kind='symbol', name='broken',
                path='bad.py')[0] == 'error'


@pytest.mark.parametrize('decorator, skipped', [
    ('@pytest.mark.skip(reason="flaky")', True),
    ('@pytest.mark.skip', True),
    ('@unittest.skip("later")', True),
    ('@pytest.mark.skipif(sys.platform == "win32", reason="x")', False),
    ('@pytest.mark.parametrize("a", [1])', False),
])
def test_skipped_tests_do_not_count(tmp_path, decorator, skipped):
    _write(tmp_path, 't.py',
           f'import pytest\n\n{decorator}\ndef test_thing():\n    pass\n')
    status = _run(tmp_path, kind='symbol', name='test_thing', path='t.py')[0]
    assert status == ('unmet' if skipped else 'met')


# --- typescript -------------------------------------------------------------

_TS = '''
// ghost() lives only in this comment
/* block ghost2() */
const note = "ghost3 in a string";
const tpl = `ghost4 ${ghost5} and ${`nested ghost6`} end`;

export function formatCurrency(n: number): string { return String(n); }
export default class Widget {
  private count = 0;
  render(): void {}
  static create() { return new Widget(); }
}
class Hidden {}
export const arrow = (x: number) => x;
export interface Shape { area(): number }
export type Id = string;
enum Color { Red }
function local() {}
export { local, Hidden as Visible };
'''


@pytest.mark.parametrize('name, kind, expected', [
    ('formatCurrency', 'export', 'met'),
    ('Widget', 'export', 'met'),
    ('Widget.render', 'symbol', 'met'),
    ('create', 'symbol', 'met'),
    ('arrow', 'export', 'met'),
    ('Shape', 'export', 'met'),
    ('Id', 'export', 'met'),
    ('Color', 'symbol', 'met'),
    ('Color', 'export', 'unmet'),     # declared, not exported
    ('local', 'export', 'met'),       # via `export { local }`
    ('Visible', 'symbol', 'unmet'),   # alias is exported, not declared
    ('ghost', 'symbol', 'unmet'),
    ('ghost2', 'symbol', 'unmet'),
    ('ghost3', 'symbol', 'unmet'),
    ('ghost4', 'symbol', 'unmet'),
    ('ghost6', 'symbol', 'unmet'),
])
def test_typescript_declarations(tmp_path, name, kind, expected):
    _write(tmp_path, 'src/m.ts', _TS)
    status, _ = _run(tmp_path, kind=kind, name=name, path='src/m.ts')
    assert status == expected, name


def test_lexer_drops_comments_and_collapses_strings():
    tokens = _tslex.tokenize('a // x\n/* y */ b "c d" `e ${f} g`')
    assert [(k, v) for k, v, _ in tokens if k == 'ident'] == [
        ('ident', 'a'), ('ident', 'b')]
    assert sum(1 for k, _, _ in tokens if k == 'string') == 2


def test_lexer_tracks_line_numbers():
    tokens = _tslex.tokenize('a\n\n/* x\ny */\nb')
    assert [(v, line) for _, v, line in tokens] == [('a', 1), ('b', 5)]


def test_identifier_uses_ignore_imports_and_declarations():
    uses = _tslex.identifier_uses(
        "import { foo } from './x';\nexport { bar } from './y';\n"
        "function baz() { return foo(); }\nexport { baz };\n")
    assert 'foo' in uses and uses['foo'] == [3]
    assert 'bar' not in uses
    assert 'baz' not in uses  # Declaration name and export list only.

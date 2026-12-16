"""Tests for the per-language understanding of source files."""

import os
import threading

import pytest

from coda import config as config_module
from coda import langs
from coda import languages
from coda import model
from coda.checkers import artifact
from coda.checkers import reachability
from coda.languages import go
from coda.languages import rust


def _by_name(decls):
    return {d.qualified: d for d in decls}


# --- registry ---------------------------------------------------------------

def test_registry_covers_the_four_languages():
    names = sorted(language.NAME for language in languages.all_languages())
    assert names == ['go', 'python', 'rust', 'typescript']
    assert set(languages.extensions()) == set(langs.SOURCE_EXTENSIONS)


@pytest.mark.parametrize('path, language', [
    ('a/b.py', 'python'), ('a/b.ts', 'typescript'), ('b.tsx', 'typescript'),
    ('b.js', 'typescript'), ('s/server.go', 'go'), ('crates/x/lib.rs', 'rust'),
])
def test_files_map_to_their_language(path, language):
    assert languages.for_path(path).NAME == language


def test_the_registry_is_never_seen_half_loaded_from_many_threads():
    # The check engine looks languages up from worker threads, and a
    # half-built registry once made a .rs file look unreadable.
    results = []
    for _ in range(20):
        languages.all_languages.cache_clear()
        barrier = threading.Barrier(8)

        def look_up():
            barrier.wait()
            results.append(languages.for_path('crates/g/src/lib.rs'))

        threads = [threading.Thread(target=look_up) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    assert len(results) == 160
    assert all(language is not None and language.NAME == 'rust'
               for language in results)
    assert len(languages.all_languages()) == 4


def test_unknown_files_have_no_language():
    assert languages.for_path('Makefile') is None
    assert languages.for_path('notes.md') is None


@pytest.mark.parametrize('files, expected', [
    (['Cargo.toml'], ['rust']),
    (['go.mod'], ['go']),
    (['crates/graph/Cargo.toml', 'go.mod'], ['go', 'rust']),
    (['package.json', 'pyproject.toml'], ['python', 'typescript']),
    ([], []),
])
def test_languages_are_detected_from_build_files(tmp_path, files, expected):
    for relative in files:
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('')
    assert langs.detect_languages(str(tmp_path)) == expected


def test_build_output_directories_are_never_scanned(tmp_path):
    (tmp_path / 'target' / 'debug').mkdir(parents=True)
    (tmp_path / 'target' / 'debug' / 'junk.rs').write_text('fn junk() {}')
    (tmp_path / 'vendor').mkdir()
    (tmp_path / 'vendor' / 'junk.go').write_text('package v')
    (tmp_path / 'src').mkdir()
    (tmp_path / 'src' / 'lib.rs').write_text('fn real() {}')
    assert langs.iter_files(str(tmp_path), languages.extensions()) == [
        'src/lib.rs']


@pytest.mark.parametrize('path, is_test', [
    ('server/server_test.go', True), ('server/server.go', False),
    ('crates/x/tests/it.rs', True), ('crates/x/src/lib.rs', False),
    ('crates/x/benches/b.rs', True), ('pkg/testdata/f.go', True),
    ('src/foo.test.ts', True), ('tests/test_a.py', True),
])
def test_test_files_by_language_convention(path, is_test):
    assert langs.is_test_path(path) is is_test


def test_match_name_rules():
    method = languages.Decl('send', 'Client.send')
    func = languages.Decl('open_store')
    assert languages.match_name(method, 'send')
    assert languages.match_name(method, 'Client.send')
    assert not languages.match_name(method, 'Other.send')
    assert languages.match_name(func, 'graph.open_store')   # module-qualified
    assert languages.match_name(func, 'open_store')
    assert not languages.match_name(func, 'Graph.open_store')


# --- rust -------------------------------------------------------------------

RUST = '''
//! crate docs mention ghost_fn() and GhostType
/* block comment: fn ghost_block() {}  /* nested ghost_nested() */ still */
use std::collections::HashMap;

pub struct GraphStore<'a> {
    nodes: HashMap<&'a str, u32>,
}

pub(crate) struct Hidden;

impl<'a> GraphStore<'a> {
    pub fn open(path: &str) -> Self { todo!() }
    fn private_helper(&self) -> u32 { 1 }
}

pub trait Indexer {
    fn index(&self, text: &str) -> usize;
}

impl Indexer for GraphStore<'_> {
    fn index(&self, text: &str) -> usize { text.len() }
}

pub fn open_store() -> GraphStore<'static> {
    let s = "fn ghost_string() {}";
    let r = r#"pub fn ghost_raw() { "quoted" }"#;
    let c = '}';
    let lifetime_label: &'static str = "x";
    GraphStore::open(s)
}

pub const MAX_NODES: usize = 10;
pub enum Mode { Fast, Slow }
pub mod util {}
macro_rules! shout { () => {} }

#[cfg(test)]
mod tests {
    #[test]
    fn adds_up() { assert_eq!(1 + 1, 2); }

    #[test]
    #[ignore]
    fn ignored_one() {}

    #[tokio::test]
    async fn async_test() {}

    #[test]
    #[ignore = "slow"]
    fn ignored_with_reason() {}
}
'''


@pytest.fixture(scope='module')
def rust_decls():
    return _by_name(rust.declarations(RUST, 'src/lib.rs'))


@pytest.mark.parametrize('name', [
    'GraphStore', 'Hidden', 'GraphStore.open', 'GraphStore.private_helper',
    'Indexer', 'Indexer.index', 'GraphStore.index', 'open_store',
    'MAX_NODES', 'Mode', 'util', 'shout', 'adds_up'])
def test_rust_finds_real_declarations(rust_decls, name):
    assert name in rust_decls, sorted(rust_decls)


@pytest.mark.parametrize('name', [
    'ghost_fn', 'GhostType', 'ghost_block', 'ghost_nested', 'ghost_string',
    'ghost_raw'])
def test_rust_ignores_names_in_comments_and_strings(rust_decls, name):
    assert name not in rust_decls


def test_rust_visibility(rust_decls):
    assert rust_decls['GraphStore'].exported
    assert not rust_decls['Hidden'].exported            # pub(crate)
    assert rust_decls['GraphStore.open'].exported
    assert not rust_decls['GraphStore.private_helper'].exported
    assert rust_decls['Indexer.index'].exported         # trait items are pub


def test_rust_tests_and_ignored_tests(rust_decls):
    assert rust_decls['adds_up'].is_test and not rust_decls['adds_up'].skipped
    assert rust_decls['ignored_one'].skipped
    assert rust_decls['ignored_with_reason'].skipped
    assert rust_decls['async_test'].is_test
    assert not rust_decls['open_store'].is_test


def test_rust_function_span_covers_the_body(rust_decls):
    decl = rust_decls['open_store']
    assert decl.end_line - decl.line >= 5


def test_rust_lifetimes_and_char_literals_do_not_swallow_code():
    source = "fn a<'x>(v: &'x str) -> char { '\\'' }\nfn b() { let c = '}'; }\n"
    assert {'a', 'b'} <= set(_by_name(rust.declarations(source)))


def test_rust_uses_skip_use_lines_and_declaration_names():
    uses = rust.uses('use crate::graph::open_store;\n'
                     'fn run() { open_store(); }\n'
                     '// open_store()\n')
    assert uses['open_store'] == [2]
    assert 'run' not in uses  # Only the declaration itself.


# --- go ---------------------------------------------------------------------

GO = '''package store

import (
    "fmt"
    helper "example.com/ghost_import"
)

// Ghost() is documented here.
const Version = "ghost_const_in_string"

const (
    MaxNodes = 10
    minNodes = 1
)

type Store struct {
    nodes map[string]int
}

type Indexer interface {
    Index(text string) int
}

type (
    Alias = Store
    Mode  int
)

var defaultStore = &Store{}

func Open(path string) (*Store, error) {
    msg := `func Ghost() {}`
    fmt.Println(msg, "func GhostString() {}")
    return &Store{}, nil
}

func (s *Store) Close() error { return nil }

func (s Store) Len() int {
    return len(s.nodes)
}

func helperFunc(x interface{}) interface{} { return x }

func generic[T any](v T) T { return v }
'''

GO_TEST = '''package store

import "testing"

func TestOpen(t *testing.T) {
    if _, err := Open("x"); err != nil {
        t.Fatal(err)
    }
}

func TestSkippedForever(t *testing.T) {
    t.Skip("flaky")
}

func TestSkippedConditionally(t *testing.T) {
    if testing.Short() {
        t.Skip("short mode")
    }
}

func helperNotATest(t *testing.T) {}
'''


@pytest.fixture(scope='module')
def go_decls():
    return _by_name(go.declarations(GO, 'store/store.go'))


@pytest.mark.parametrize('name', [
    'Version', 'MaxNodes', 'minNodes', 'Store', 'Indexer', 'Alias', 'Mode',
    'defaultStore', 'Open', 'Store.Close', 'Store.Len', 'helperFunc',
    'generic'])
def test_go_finds_real_declarations(go_decls, name):
    assert name in go_decls, sorted(go_decls)


@pytest.mark.parametrize('name', ['Ghost', 'GhostString', 'ghost_import'])
def test_go_ignores_names_in_comments_strings_and_imports(go_decls, name):
    assert name not in go_decls


def test_go_exported_names_and_kinds(go_decls):
    assert go_decls['Open'].exported and not go_decls['helperFunc'].exported
    assert go_decls['Store'].kind == 'struct'
    assert go_decls['Indexer'].kind == 'interface'
    assert go_decls['Store.Close'].kind == 'method'


def test_go_tests_and_skips():
    decls = _by_name(go.declarations(GO_TEST, 'store/store_test.go'))
    assert decls['TestOpen'].is_test and not decls['TestOpen'].skipped
    assert decls['TestSkippedForever'].skipped
    # A skip inside an `if` is a conditional skip, not "the test is off".
    assert not decls['TestSkippedConditionally'].skipped
    assert not decls['helperNotATest'].is_test


def test_go_test_prefix_only_counts_in_test_files():
    decls = _by_name(go.declarations('package a\nfunc TestLike() {}\n',
                                     'a/a.go'))
    assert not decls['TestLike'].is_test


def test_go_uses_skip_imports_and_declarations():
    uses = go.uses(GO + '\nfunc caller() { Open("p") }\n')
    assert uses['Open'] == [len(GO.splitlines()) + 2]
    assert 'ghost_import' not in uses and 'fmt' in uses


def test_go_public_api_rules(tmp_path):
    (tmp_path / 'store').mkdir()
    (tmp_path / 'store' / 'store.go').write_text(GO)
    (tmp_path / 'internal' / 'x').mkdir(parents=True)
    (tmp_path / 'internal' / 'x' / 'x.go').write_text('package x\nfunc Do() {}')
    (tmp_path / 'cmd').mkdir()
    (tmp_path / 'cmd' / 'main.go').write_text('package main\nfunc Run() {}')
    exported = languages.Decl('Open', exported=True)
    private = languages.Decl('helperFunc', exported=False)
    root = str(tmp_path)
    assert go.is_public_api(root, 'store/store.go', exported)
    assert not go.is_public_api(root, 'store/store.go', private)
    assert not go.is_public_api(root, 'internal/x/x.go', exported)
    assert not go.is_public_api(root, 'cmd/main.go', exported)


# --- artifact and reachability across languages -----------------------------

def _context(root):
    return model.CheckContext(root=str(root), config=config_module.Config())


def _write(root, relative, text):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _art(root, **params):
    return artifact.check(model.Check('artifact', params),
                          model.PunchlistItem('p1', 'x', 'p:1'), _context(root))


def _reach(root, **params):
    return reachability.check(model.Check('reachability', params),
                              model.PunchlistItem('p1', 'x', 'p:1'), _context(root))


def test_artifact_finds_rust_and_go_symbols(tmp_path):
    _write(tmp_path, 'crates/g/src/lib.rs', RUST)
    _write(tmp_path, 'store/store.go', GO)
    assert _art(tmp_path, kind='symbol', name='GraphStore',
                path='crates/g/src/lib.rs')[0] == 'met'
    assert _art(tmp_path, kind='symbol', name='GraphStore.open')[0] == 'met'
    assert _art(tmp_path, kind='symbol', name='graph.open_store')[0] == 'met'
    assert _art(tmp_path, kind='symbol', name='Store.Close')[0] == 'met'
    assert _art(tmp_path, kind='symbol', name='store.Open')[0] == 'met'


def test_artifact_does_not_find_names_that_are_only_prose(tmp_path):
    _write(tmp_path, 'crates/g/src/lib.rs', RUST)
    _write(tmp_path, 'store/store.go', GO)
    for name in ('ghost_fn', 'ghost_string', 'Ghost', 'GhostString'):
        assert _art(tmp_path, kind='symbol', name=name)[0] == 'unmet', name


def test_artifact_export_means_pub_or_capitalized(tmp_path):
    _write(tmp_path, 'src/lib.rs', RUST)
    _write(tmp_path, 'store.go', GO)
    assert _art(tmp_path, kind='export', name='GraphStore',
                path='src/lib.rs')[0] == 'met'
    assert _art(tmp_path, kind='export', name='Hidden',
                path='src/lib.rs')[0] == 'unmet'
    assert _art(tmp_path, kind='export', name='Open',
                path='store.go')[0] == 'met'
    assert _art(tmp_path, kind='export', name='helperFunc',
                path='store.go')[0] == 'unmet'


def test_artifact_rejects_ignored_rust_and_skipped_go_tests(tmp_path):
    _write(tmp_path, 'src/lib.rs', RUST)
    _write(tmp_path, 'store/store_test.go', GO_TEST)
    status, observed = _art(tmp_path, kind='symbol', name='ignored_one',
                            path='src/lib.rs')
    assert status == 'unmet' and 'skipped' in observed
    assert _art(tmp_path, kind='symbol', name='adds_up',
                path='src/lib.rs')[0] == 'met'
    assert _art(tmp_path, kind='symbol', name='TestSkippedForever',
                path='store/store_test.go')[0] == 'unmet'
    assert _art(tmp_path, kind='symbol', name='TestSkippedConditionally',
                path='store/store_test.go')[0] == 'met'


def test_artifact_on_an_unreadable_file_type_is_uncheckable(tmp_path):
    _write(tmp_path, 'Makefile', 'all:\n')
    assert _art(tmp_path, kind='symbol', name='all',
                path='Makefile')[0] == 'uncheckable'


def test_rust_reachability(tmp_path):
    _write(tmp_path, 'crates/g/Cargo.toml', '[package]\nname = "g"\n')
    _write(tmp_path, 'crates/g/src/lib.rs', 'pub mod store;\n')
    _write(tmp_path, 'crates/g/src/store.rs',
           'pub fn open_store() {}\nfn unused_helper() {}\n')
    _write(tmp_path, 'crates/g/src/main.rs',
           'use g::store::open_store;\nfn main() { open_store(); }\n')
    assert _reach(tmp_path, name='open_store')[0] == 'met'
    assert _reach(tmp_path, name='unused_helper')[0] == 'unmet'


def test_rust_pub_in_lib_rs_is_public_api(tmp_path):
    _write(tmp_path, 'Cargo.toml', '[package]\nname = "g"\n')
    _write(tmp_path, 'src/lib.rs', 'pub fn exposed() {}\n')
    status, observed = _reach(tmp_path, name='exposed')
    assert status == 'uncheckable' and 'public API' in observed


def test_rust_pub_use_makes_a_deep_item_public_api(tmp_path):
    _write(tmp_path, 'Cargo.toml', '[package]\nname = "g"\n')
    _write(tmp_path, 'src/lib.rs', 'mod inner;\npub use inner::deep;\n')
    _write(tmp_path, 'src/inner.rs', 'pub fn deep() {}\npub fn shallow() {}\n')
    assert _reach(tmp_path, name='deep')[0] == 'uncheckable'
    assert _reach(tmp_path, name='shallow')[0] == 'unmet'


def test_rust_callers_in_tests_dir_and_examples_do_not_count(tmp_path):
    _write(tmp_path, 'src/store.rs', 'fn helper() {}\n')
    _write(tmp_path, 'tests/it.rs', 'fn t() { helper(); }\n')
    _write(tmp_path, 'examples/e.rs', 'fn main() { helper(); }\n')
    assert _reach(tmp_path, name='helper')[0] == 'unmet'


def test_go_reachability(tmp_path):
    _write(tmp_path, 'go.mod', 'module example.com/app\n')
    _write(tmp_path, 'internal/store/store.go',
           'package store\nfunc Open() {}\nfunc unused() {}\n')
    _write(tmp_path, 'cmd/app/main.go',
           'package main\nimport "example.com/app/internal/store"\n'
           'func main() { store.Open() }\n')
    assert _reach(tmp_path, name='Open')[0] == 'met'
    assert _reach(tmp_path, name='unused')[0] == 'unmet'


def test_go_exported_api_outside_internal_is_not_flagged(tmp_path):
    _write(tmp_path, 'go.mod', 'module example.com/lib\n')
    _write(tmp_path, 'lib.go', 'package lib\nfunc Public() {}\n')
    assert _reach(tmp_path, name='Public')[0] == 'uncheckable'


def test_wire_into_works_in_rust_and_go(tmp_path):
    _write(tmp_path, 'src/retry.rs', 'pub struct RetryPolicy;\n')
    _write(tmp_path, 'src/client.rs',
           'impl Client {\n    pub fn send(&self) {\n'
           '        let p = RetryPolicy;\n    }\n    pub fn other(&self) {}\n}\n')
    assert _reach(tmp_path, name='RetryPolicy', into='Client.send')[0] == 'met'
    assert _reach(tmp_path, name='RetryPolicy',
                  into='Client.other')[0] == 'unmet'
    _write(tmp_path, 'retry.go', 'package a\ntype policy struct{}\n')
    _write(tmp_path, 'client.go',
           'package a\nfunc (c *Client) Send() {\n    _ = policy{}\n}\n'
           'func (c *Client) Other() {}\n')
    assert _reach(tmp_path, name='policy', into='Client.Send')[0] == 'met'
    assert _reach(tmp_path, name='policy', into='Client.Other')[0] == 'unmet'


def test_mixed_language_repo_is_searched_across_languages(tmp_path):
    _write(tmp_path, 'a.py', 'def alpha(): pass\n')
    _write(tmp_path, 'b.ts', 'export function beta() {}\n')
    _write(tmp_path, 'c.go', 'package c\nfunc gamma() {}\n')
    _write(tmp_path, 'd.rs', 'fn delta() {}\n')
    for name in ('alpha', 'beta', 'gamma', 'delta'):
        assert _art(tmp_path, kind='symbol', name=name)[0] == 'met', name


def test_every_language_module_follows_the_contract():
    for language in languages.all_languages():
        assert language.NAME and language.EXTENSIONS
        assert callable(language.declarations) and callable(language.uses)
        assert callable(language.is_public_api)
    assert os.path.isdir(os.path.dirname(languages.__file__))


# --- struct fields ----------------------------------------------------------

def test_rust_struct_fields_are_declarations():
    decls = _by_name(rust.declarations(
        'pub struct AppConfig {\n    pub bind: String,\n    log_level: u8,\n}\n'
        'struct Unit;\nstruct Tup(u32);\n'
        'fn f() { let c = AppConfig { bind: String::new(), log_level: 1 }; }\n'
        'impl AppConfig { pub fn new() -> Self { todo!() } }\n'))
    assert decls['AppConfig.bind'].kind == 'field'
    assert decls['AppConfig.bind'].exported
    assert not decls['AppConfig.log_level'].exported
    # A struct literal in a function body is not a field declaration.
    assert [q for q in decls if q.endswith('.bind')] == ['AppConfig.bind']
    assert 'Unit.x' not in decls and 'Tup.0' not in decls


def test_go_struct_fields_are_declarations():
    decls = _by_name(go.declarations(
        'package a\n\ntype Server struct {\n\tAddr string\n\tport int\n}\n'
        'func (s *Server) Start() {}\n', 'a/a.go'))
    assert decls['Server.Addr'].exported and decls['Server.Addr'].kind == 'field'
    assert not decls['Server.port'].exported


_ENUM = '''
pub enum EdgeError {
    /// No candidates at all.
    NoCandidates,
    #[allow(dead_code)]
    SingleCandidate { target: String, extra: Vec<(u32, u32)> },
    Wrapped(std::collections::HashMap<String, u32>),
    Coded = 4,
}
enum Hidden { A, B }
'''


def test_rust_enum_variants_are_declarations_and_their_field_types_are_not():
    decls = _by_name(rust.declarations(_ENUM))
    for name in ('NoCandidates', 'SingleCandidate', 'Wrapped', 'Coded'):
        assert f'EdgeError.{name}' in decls
        assert decls[f'EdgeError.{name}'].kind == 'variant'
    assert decls['EdgeError.NoCandidates'].exported
    assert not decls['Hidden.A'].exported
    inner = [q for q in decls if q.startswith('EdgeError.')]
    assert sorted(inner) == sorted(f'EdgeError.{n}' for n in (
        'NoCandidates', 'SingleCandidate', 'Wrapped', 'Coded'))


_PRECISE_CAPTURE = '''
pub struct View<'a> { edges: &'a [u32] }

impl<'a> View<'a> {
    pub fn outgoing(&self) -> impl Iterator<Item = &'a u32> + use<'a> {
        self.edges.iter()
    }

    pub fn incoming(&self) -> impl Iterator<Item = &'a u32> + use<'a> {
        self.edges.iter().rev()
    }

    pub fn count(&self) -> usize { self.edges.len() }
}

use std::fmt;
pub use inner::Thing;
'''


def test_precise_capturing_use_is_not_a_use_statement():
    # Found on real agent code: `+ use<'a>` was read as `use ...;` and threw
    # off brace tracking, so the methods after it lost their impl.
    decls = _by_name(rust.declarations(_PRECISE_CAPTURE))
    for name in ('View.outgoing', 'View.incoming', 'View.count'):
        assert decls[name].kind == 'method', sorted(decls)
    assert 'Thing' in decls and decls['Thing'].kind == 'reexport'
    assert 'fmt' not in decls  # A private `use` is an import, not a name.


def test_precise_capturing_does_not_hide_later_uses():
    uses = rust.uses(_PRECISE_CAPTURE + 'fn run(v: &View) { v.incoming(); }\n')
    assert 'incoming' in uses and 'count' in uses or 'incoming' in uses


def test_artifact_finds_enum_variants(tmp_path):
    _write(tmp_path, 'src/edge.rs', _ENUM)
    assert _art(tmp_path, kind='symbol',
                name='EdgeError::NoCandidates')[0] == 'met'
    assert _art(tmp_path, kind='symbol',
                name='EdgeError.Missing')[0] == 'unmet'


def test_self_prefixed_names_match_any_type(tmp_path):
    _write(tmp_path, 'src/g.rs',
           'impl RepositoryGraph { pub fn default() -> Self { todo!() } }\n')
    assert _art(tmp_path, kind='symbol', name='Self.default')[0] == 'met'


def test_artifact_finds_fields_by_qualified_or_simple_name(tmp_path):
    _write(tmp_path, 'src/lib.rs',
           'pub struct AppConfig {\n    pub log_level: u8,\n}\n')
    assert _art(tmp_path, kind='symbol', name='AppConfig.log_level')[0] == 'met'
    assert _art(tmp_path, kind='symbol', name='log_level',
                path='src/lib.rs')[0] == 'met'
    assert _art(tmp_path, kind='symbol', name='AppConfig.missing')[0] == 'unmet'

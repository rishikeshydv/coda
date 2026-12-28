# Languages

Which languages Coda understands, and how to add one.

| | Existence and exports | Skipped tests | Callers (reachability) | Mutation checks |
|---|---|---|---|---|
| Python | `ast` | `@pytest.mark.skip` | yes | yes (opt-in) |
| TypeScript / JavaScript | lexer | no | yes | no |
| Go | lexer | `t.Skip` (not inside an `if`) | yes | no |
| Rust | lexer | `#[ignore]` | yes | no |

The checkers themselves never change when a language is added, but a new
language touches more than one file; see **Adding a language** below.
The Go, Rust and TypeScript readers are tokenizers, not compilers: they skip
comments and strings but do no type or macro resolution (Rust items generated
by macros are invisible; Go `x.Name()` is matched by name alone). What counts
as "public API" (so that no internal caller is demanded) is per language:
Python `__all__`, a TypeScript `index.*` re-export, a Go exported name outside
`internal/` and `cmd/`, a Rust `pub` item in `lib.rs` or named in a `pub use`
there.

## Adding a language

1. Add `coda/languages/<name>.py` with `NAME`, `EXTENSIONS`, `declarations`,
   `uses` and `is_public_api` (`coda/languages/go.py` is the closest model).
2. Add its name to `_NAMES` in `coda/languages/__init__.py`.
3. Add its extensions to `SOURCE_EXTENSIONS` and its build file to `_MARKERS`
   in `coda/langs.py`.
4. Add the tool its commands start with to `_LANGUAGE_TOOLS` in
   `coda/cli.py`, so `coda doctor` shows its time limits (and to
   `DEFAULT_TOOL_TIMEOUTS` in `coda/config.py` if that tool is slow).
5. Update the two tests that count languages in `tests/test_languages.py`:
   `test_registry_covers_the_four_languages` and
   `test_the_registry_is_never_seen_half_loaded_from_many_threads`.
6. Add tests for the reader, and a row to the table above.

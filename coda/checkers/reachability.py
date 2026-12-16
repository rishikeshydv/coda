"""Is the thing that was built actually used?

Catches the "built to the test" failure: code that exists and passes its own
tests while the feature asked for sits unused. For a named symbol, the check
looks for a caller that is outside the symbol's own file, outside test files,
and outside demo/example/playground directories (that is exactly where this
failure hides).

Works for every language in `coda.languages`. Scope: definitions are looked
up in the diff first, and callers are searched only in files whose text
mentions the name, so cost stays proportional to the change.

Public API: a symbol the language treats as externally visible (Python
`__all__`, a TypeScript `index.*` re-export, a Go exported name outside
`internal/`, a Rust `pub` item in `lib.rs`), or one listed in the
`public_api` setting, is intended for outside consumers. It is reported
`uncheckable`, not `unmet`, because an internal caller is not expected.
"""

from __future__ import annotations

import os
import re

from coda import langs
from coda import languages
from coda import model

_PATH_LIKE = re.compile(r'[/\\]|\.\w{1,4}$')


class _Definition:
    """Where a symbol is defined.

    Attributes:
      relative: File path relative to the repository root.
      span: (first line, last line) of the declaration.
      bounded: True if `span` really bounds the body; False for languages
        that only report where a declaration starts.
      decl: The languages.Decl.
    """

    __slots__ = ('relative', 'span', 'bounded', 'decl')

    def __init__(self, relative: str, decl):
        self.relative = relative
        self.decl = decl
        self.span = (decl.line, decl.end_line)
        self.bounded = decl.end_known


def check(check: model.Check, item: model.PunchlistItem,
          context: model.CheckContext) -> tuple[str, str]:
    """Checks that something outside a symbol's own file actually uses it.

    Args:
      check: The check to run; `params` has `name`, and optionally `path`
        (where it is defined) and `into` (where the use must be).
      item: The punchlist item the check belongs to (unused here).
      context: The repository root, settings and change set.

    Returns:
      (status, observed): 'met' with the first use found, 'unmet' with how
      many files were scanned, or 'uncheckable' for public API, tests and
      members of a type.
    """
    params = check.params
    name = params.get('name', '').replace('::', '.')
    if not name:
        return 'uncheckable', 'no symbol to trace'
    simple = name.split('.')[-1]
    root, config = context.root, context.config

    definitions = find_definitions(root, name, params.get('path'), context)
    if not definitions:
        # The artifact check reports a missing definition; do not double up.
        return 'uncheckable', f'no definition of {name} to trace'
    if all(d.decl.kind in ('variant', 'field') for d in definitions):
        return 'uncheckable', (f'{name} is a member of a type; it is used '
                               'through that type, which is what to trace')
    if all(d.decl.is_test for d in definitions):
        return 'uncheckable', (f'{name} is a test: the test runner runs it, '
                               'other code does not call it')
    if simple in config.public_api or any(
            languages.for_path(d.relative).is_public_api(
                root, d.relative, d.decl) for d in definitions):
        return 'uncheckable', (f'{name} is public API; no internal caller '
                               'is expected')

    into = params.get('into')
    targets = None
    if into:
        targets = _targets(root, into.replace('::', '.'), context)
    if into and not targets:
        return 'uncheckable', f'cannot find {into} to look for a caller in'

    own = {d.relative for d in definitions}
    scanned = 0
    for relative in langs.iter_files(root, languages.extensions()):
        # Tests and demos never count as callers... unless the plan itself
        # says the use belongs in that very file ("... in tests/it.rs").
        if targets is None and (langs.is_test_path(relative)
                                or langs.is_demo_path(
                                    relative, config.demo_dirs)):
            continue
        spans = None
        if targets is not None:
            if relative not in targets:
                continue
            spans = targets[relative]
        elif relative in own:
            continue
        text = langs.read_text(os.path.join(root, relative))
        if text is None or simple not in text:
            continue
        scanned += 1
        line = _first_use(languages.for_path(relative), text, simple, spans)
        if line:
            return 'met', f'{name} is used in {relative}:{line}'
    where = (f'inside {into}' if into else
             'outside its own file, tests and demo directories')
    return 'unmet', f'no caller of {name} {where} ({scanned} files scanned)'


def find_definitions(root: str, name: str, path: str | None,
                     context: model.CheckContext) -> list[_Definition]:
    """Finds where `name` is defined, preferring files in the diff."""
    if path:
        return _defs_in(root, [path], name)
    wanted = languages.extensions()
    changed = [p for p in context.changeset().paths() if p.endswith(wanted)]
    found = _defs_in(root, changed, name)
    return found or _defs_in(root, langs.iter_files(root, wanted), name)


def _defs_in(root: str, files: list, name: str) -> list:
    simple = name.split('.')[-1]
    found = []
    for relative in files:
        language = languages.for_path(relative)
        text = langs.read_text(os.path.join(root, relative))
        if language is None or text is None or simple not in text:
            continue
        try:
            decls = language.declarations(text, relative)
        except SyntaxError:
            continue
        found.extend(_Definition(relative, decl) for decl in decls
                     if languages.match_name(decl, name))
    return found


def _targets(root: str, into: str, context) -> dict:
    """Maps file -> list of line spans (or None for the whole file)."""
    if _PATH_LIKE.search(into) and os.path.isfile(os.path.join(root, into)):
        return {into: None}
    targets = {}
    for definition in find_definitions(root, into, None, context):
        if not definition.bounded:
            targets[definition.relative] = None
        elif targets.get(definition.relative, []) is not None:
            targets.setdefault(definition.relative, []).append(
                definition.span)
    return targets


def _first_use(language, text: str, simple: str, spans) -> int:
    """Line of the first real use of `simple`, honoring `spans`, or 0."""
    for line in language.uses(text).get(simple, []):
        if spans is None or any(a <= line <= b for a, b in spans):
            return line
    return 0

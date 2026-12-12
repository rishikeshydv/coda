"""Is the thing that was built actually used?

Catches the "built to the test" failure: code that exists and passes its own
tests while the feature asked for sits unused. For a named symbol, the check
looks for a caller that is outside the symbol's own module, outside test
files, and outside demo/example/playground directories (that is exactly where
this failure hides).

Scope: definitions are looked up in the diff first, and callers are searched
only in files whose text mentions the name, so cost stays proportional to
the change, not the repository.

Public API: a symbol exported through `__all__` (Python), an `index.*`
re-export (TypeScript), or listed in the `public_api` setting is intended for
external consumers. It is reported `uncheckable`, not `unmet`, because an
internal caller is not expected.
"""

from __future__ import annotations

import ast
import os
import re

from coda import langs
from coda.checkers import _tslex, artifact

_PATH_LIKE = re.compile(r'[/\\]|\.\w{1,4}$')
_ALL_SOURCE = langs.PYTHON_EXTENSIONS + langs.TS_EXTENSIONS


class _Definition:
    """Where a symbol is defined: file and (Python only) its line span."""

    __slots__ = ('relative', 'span')

    def __init__(self, relative: str, span: tuple | None):
        self.relative = relative
        self.span = span


def check(check, item, context):
    """Runs one reachability check; see the module docstring."""
    params = check.params
    name = params.get('name', '')
    if not name:
        return 'uncheckable', 'no symbol to trace'
    simple = name.split('.')[-1]
    root, config = context.root, context.config

    definitions = find_definitions(root, name, params.get('path'), context)
    if not definitions:
        # The artifact check reports a missing definition; do not double up.
        return 'uncheckable', f'no definition of {name} to trace'
    if _is_public_api(root, simple, definitions, config):
        return 'uncheckable', (f'{name} is public API; no internal caller '
                               'is expected')

    into = params.get('into')
    targets = _targets(root, into, context) if into else None
    if into and not targets:
        return 'uncheckable', f'cannot find {into} to look for a caller in'

    own = {d.relative for d in definitions}
    scanned = 0
    for relative in langs.iter_files(root, _ALL_SOURCE):
        if langs.is_test_path(relative) or langs.is_demo_path(
                relative, config.demo_dirs):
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
        line = _first_reference(relative, text, simple, spans, definitions)
        if line:
            return 'met', f'{name} is used in {relative}:{line}'
    where = (f'inside {into}' if into else
             'outside its own module, tests and demo directories')
    return 'unmet', f'no caller of {name} {where} ({scanned} files scanned)'


def find_definitions(root, name, path, context) -> list:
    """Finds where `name` is defined, preferring files in the diff."""
    if path:
        return _defs_in(root, [path], name)
    changed = [p for p in context.changeset().paths()
               if p.endswith(_ALL_SOURCE)]
    found = _defs_in(root, changed, name)
    return found or _defs_in(root, langs.iter_files(root, _ALL_SOURCE), name)


def _defs_in(root: str, files: list, name: str) -> list:
    simple = name.split('.')[-1]
    found = []
    for relative in files:
        text = langs.read_text(os.path.join(root, relative))
        if text is None or simple not in text:
            continue
        if relative.endswith(langs.PYTHON_EXTENSIONS):
            try:
                tree = ast.parse(text)
            except SyntaxError:
                continue
            for qualified, node in artifact.python_defs(tree):
                if qualified == name or qualified.endswith('.' + name) or (
                        '.' not in name and qualified.split('.')[-1] == name):
                    span = (node.lineno, getattr(node, 'end_lineno',
                                                 node.lineno))
                    found.append(_Definition(relative, span))
        else:
            for decl in _tslex.declarations(text):
                if decl.qualified == name or decl.name == name:
                    found.append(_Definition(relative, None))
                    break
    return found


def _targets(root: str, into: str, context) -> dict:
    """Maps file -> list of line spans (or None for the whole file)."""
    if _PATH_LIKE.search(into) and os.path.isfile(os.path.join(root, into)):
        return {into: None}
    targets = {}
    for definition in find_definitions(root, into, None, context):
        spans = targets.setdefault(definition.relative, [])
        if definition.span is None:
            targets[definition.relative] = None
        elif spans is not None:
            spans.append(definition.span)
    return targets


def _first_reference(relative, text, simple, spans, definitions):
    """Returns the line of the first reference to `simple`, or 0."""
    if relative.endswith(langs.PYTHON_EXTENSIONS):
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return 0
        own_span = [d.span for d in definitions if d.relative == relative]
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id == simple and \
                    isinstance(node.ctx, ast.Load):
                line = node.lineno
            elif isinstance(node, ast.Attribute) and node.attr == simple:
                line = node.lineno
            else:
                continue
            if spans is not None and not any(a <= line <= b
                                             for a, b in spans):
                continue
            if any(a <= line <= b for a, b in own_span) and spans is None:
                continue
            return line
        return 0
    lines = _tslex.identifier_uses(text).get(simple, [])
    return lines[0] if lines else 0


def _is_public_api(root, simple, definitions, config) -> bool:
    if simple in config.public_api:
        return True
    for definition in definitions:
        directory = os.path.dirname(definition.relative)
        if definition.relative.endswith(langs.PYTHON_EXTENSIONS):
            candidates = [definition.relative]
            while True:
                candidates.append(os.path.join(directory, '__init__.py'))
                if not directory:
                    break
                directory = os.path.dirname(directory)
            if any(_python_all_contains(root, c, simple) for c in candidates):
                return True
        else:
            for name in ('index.ts', 'index.js', 'index.tsx', 'index.mjs'):
                if _ts_reexports(root, os.path.join(directory, name), simple):
                    return True
    return False


def _python_all_contains(root: str, relative: str, name: str) -> bool:
    text = langs.read_text(os.path.join(root, relative))
    if text is None or name not in text:
        return False
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return False
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == '__all__'
                for t in node.targets):
            if isinstance(node.value, (ast.List, ast.Tuple)):
                return any(isinstance(e, ast.Constant) and e.value == name
                           for e in node.value.elts)
    return False


def _ts_reexports(root: str, relative: str, name: str) -> bool:
    text = langs.read_text(os.path.join(root, relative))
    if text is None or name not in text:
        return False
    tokens = _tslex.tokenize(text)
    for index, (kind, value, _) in enumerate(tokens):
        if kind == 'ident' and value == 'export':
            statement = []
            for token in tokens[index + 1:index + 80]:
                if token[1] == ';':
                    break
                statement.append(token[1])
            if 'from' in statement and name in statement:
                return True
    return False

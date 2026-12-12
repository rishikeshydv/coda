"""Does a named file, function, class or export exist?

Python is parsed with `ast`; TypeScript/JavaScript with the lexer in
`_tslex`. Both ignore names that appear only in comments and strings. A
substring test is used only to decide which files are worth parsing, never
to decide the verdict.
"""

from __future__ import annotations

import ast
import os
import re

from coda import langs
from coda.checkers import _tslex

_SKIP_DECORATOR = re.compile(r'(?:^|\.)skip(?:\(|$)')
_MAX_FILES_PARSED = 3000


def check(check, item, context):
    """Runs one artifact check; see the module docstring."""
    params = check.params
    kind = params.get('kind', 'symbol')
    if kind == 'file':
        return _check_file(params, context.root)
    return _check_symbol(params, kind, context.root)


def _check_file(params: dict, root: str):
    path = params.get('path', '')
    full = langs.inside(root, path)
    if full is None:
        return 'uncheckable', f'{path!r} is outside the repository'
    exists = os.path.exists(full)
    if params.get('expect') == 'absent':
        return (('unmet', f'{path} still exists') if exists
                else ('met', f'{path} does not exist'))
    return (('met', f'{path} exists') if exists
            else ('unmet', f'{path} does not exist'))


def _check_symbol(params: dict, kind: str, root: str):
    name = params.get('name', '')
    path = params.get('path')
    if not name:
        return 'uncheckable', 'no name to look for'
    if path:
        full = langs.inside(root, path)
        if full is None:
            return 'uncheckable', f'{path!r} is outside the repository'
        if not os.path.isfile(full):
            return 'unmet', f'{path} does not exist, so {name} cannot'
        files = [path]
    else:
        files = langs.iter_files(root, langs.PYTHON_EXTENSIONS
                                 + langs.TS_EXTENSIONS)
    last = name.split('.')[-1]
    searched = 0
    for relative in files[:_MAX_FILES_PARSED]:
        text = langs.read_text(os.path.join(root, relative))
        if text is None or last not in text:
            continue  # Cheap candidate filter only; parsing decides.
        searched += 1
        try:
            found = _find(relative, text, name, kind)
        except SyntaxError as error:
            if path:
                return 'error', f'cannot parse {relative}: {error.msg}'
            continue
        if found is True:
            return 'met', f'{name} found in {relative}'
        if found:  # A reason string: found but disqualified.
            return 'unmet', f'{name} in {relative}: {found}'
    where = path or f'{len(files)} source files'
    return 'unmet', f'no definition of {name} in {where}'


def _find(relative: str, text: str, name: str, kind: str):
    """Returns True if defined, a reason string if disqualified, else False."""
    if relative.endswith(langs.PYTHON_EXTENSIONS):
        return _find_python(text, name)
    return _find_ts(text, name, kind)


def _find_python(text: str, name: str):
    tree = ast.parse(text)
    for qualified, node in python_defs(tree):
        if qualified == name or qualified.endswith('.' + name) or (
                '.' not in name and qualified.split('.')[-1] == name):
            if name.split('.')[-1].startswith('test_') and _is_skipped(node):
                return 'the test is skipped'
            return True
    return False


def python_defs(tree: ast.AST, prefix: str = ''):
    """Yields (qualified_name, node) for every definition in a module.

    Functions, async functions and classes at any depth (qualified with
    their enclosing classes/functions), plus module-level assignments.
    """
    for node in ast.iter_child_nodes(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef)):
            qualified = prefix + node.name
            yield qualified, node
            yield from python_defs(node, qualified + '.')
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and not prefix:
            targets = (node.targets if isinstance(node, ast.Assign)
                       else [node.target])
            for target in targets:
                if isinstance(target, ast.Name):
                    yield target.id, node
        elif isinstance(node, (ast.If, ast.Try, ast.With)):
            yield from python_defs(node, prefix)


def _is_skipped(node: ast.AST) -> bool:
    return any(_SKIP_DECORATOR.search(_unparse(d))
               for d in getattr(node, 'decorator_list', []))


def _unparse(node: ast.AST) -> str:
    try:
        return ast.unparse(node)
    except (AttributeError, ValueError):
        return ''


def _find_ts(text: str, name: str, kind: str):
    for decl in _tslex.declarations(text):
        if decl.qualified == name or decl.name == name:
            if kind == 'export' and not decl.exported:
                return 'it is declared but not exported'
            return True
    return False

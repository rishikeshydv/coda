"""Python, understood with the standard library's `ast`."""

from __future__ import annotations

import ast
from collections.abc import Iterator
import os
import re

from coda import langs
from coda import languages

NAME = 'python'
EXTENSIONS = ('.py',)

_SKIP_DECORATOR = re.compile(r'(?:^|\.)skip(?:\(|$)')


def python_defs(tree: ast.AST,
                prefix: str = '') -> Iterator[tuple[str, ast.AST]]:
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


def declarations(text: str, relative: str = '') -> list[languages.Decl]:
    """Returns the module's declarations. Raises SyntaxError if unparsable."""
    decls = []
    for qualified, node in python_defs(ast.parse(text)):
        name = qualified.split('.')[-1]
        is_class = isinstance(node, ast.ClassDef)
        is_function = isinstance(node, (ast.FunctionDef,
                                        ast.AsyncFunctionDef))
        kind = ('class' if is_class else 'function' if is_function
                else 'variable')
        is_test = is_function and name.startswith('test_')
        decls.append(languages.Decl(
            name, qualified, kind, not name.startswith('_'), node.lineno,
            getattr(node, 'end_lineno', node.lineno), is_test,
            is_test and _is_skipped(node)))
    return decls


def uses(text: str) -> dict:
    """Maps name -> lines where it is loaded or accessed as an attribute."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return {}
    found = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            found.setdefault(node.id, []).append(node.lineno)
        elif isinstance(node, ast.Attribute):
            found.setdefault(node.attr, []).append(node.lineno)
    return found


def is_public_api(root: str, relative: str, decl: languages.Decl) -> bool:
    """True if `decl.name` is listed in `__all__` of its module or package."""
    directory = os.path.dirname(relative)
    candidates = [relative]
    while True:
        candidates.append(os.path.join(directory, '__init__.py'))
        if not directory:
            break
        directory = os.path.dirname(directory)
    return any(_all_contains(root, c, decl.name) for c in candidates)


def _all_contains(root: str, relative: str, name: str) -> bool:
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


def _is_skipped(node: ast.AST) -> bool:
    return any(_SKIP_DECORATOR.search(_unparse(d))
               for d in getattr(node, 'decorator_list', []))


def _unparse(node: ast.AST) -> str:
    try:
        return ast.unparse(node)
    except (AttributeError, ValueError):
        return ''

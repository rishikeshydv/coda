"""TypeScript and JavaScript, through the lexer in coda.checkers._tslex.

Known limits: a regular-expression literal containing a quote or comment
marker can confuse the lexer, and destructuring declarations are not seen.
"""

from __future__ import annotations

import os

from coda import langs
from coda import languages
from coda.checkers import _tslex

NAME = 'typescript'
EXTENSIONS = ('.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs')
_INDEX_FILES = ('index.ts', 'index.js', 'index.tsx', 'index.mjs')


def declarations(text: str, relative: str = '') -> list[languages.Decl]:
    """Returns the file's declarations (the end of each body is unknown)."""
    return [languages.Decl(d.name, d.qualified, d.kind, d.exported, d.line)
            for d in _tslex.declarations(text)]  # Extent of body not known.


def uses(text: str) -> dict:
    """Maps each identifier to the lines where it is used."""
    return _tslex.identifier_uses(text)


def is_public_api(root: str, relative: str, decl: languages.Decl) -> bool:
    """True if an `index.*` file next to the declaration re-exports it."""
    directory = os.path.dirname(relative)
    return any(_reexports(root, os.path.join(directory, name), decl.name)
               for name in _INDEX_FILES)


def _reexports(root: str, relative: str, name: str) -> bool:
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

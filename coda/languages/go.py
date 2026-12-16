"""Go, through a tokenizer and a declaration matcher.

Understands: `func` (including methods, qualified as `Receiver.Method`),
`type` (struct fields as `Struct.Field`), `const` and `var` (single and
grouped), exported names (capitalized),
`_test.go` test functions (`TestX`, `BenchmarkX`, `FuzzX`, `ExampleX`), and
unconditional skips (`t.Skip*` directly in the test body; a skip inside an
`if` is a conditional skip and is not counted).

Known limits: no type checking, so `x.Name()` is matched by name alone; build
tags are ignored; generated code is treated like any other code.

Public API: an exported name in a package that is neither `main` nor under
`internal/` or `cmd/` is the package's API, so no internal caller is expected.
"""

from __future__ import annotations

import os

from coda import langs
from coda import languages

NAME = 'go'
EXTENSIONS = ('.go',)

_TEST_PREFIXES = ('Test', 'Benchmark', 'Fuzz', 'Example')
_SKIP_CALLS = frozenset({'Skip', 'Skipf', 'SkipNow'})
_DECL_KEYWORDS = frozenset({'func', 'type', 'var', 'const'})
_NON_API_DIRS = frozenset({'internal', 'cmd'})


def tokenize(source: str) -> list:
    """Returns (kind, value, line); kinds: ident, string, num, punct."""
    tokens = []
    i, line, n = 0, 1, len(source)
    while i < n:
        c = source[i]
        if c == '\n':
            line += 1
            i += 1
        elif c in ' \t\r\f\v':
            i += 1
        elif source.startswith('//', i):
            while i < n and source[i] != '\n':
                i += 1
        elif source.startswith('/*', i):
            end = source.find('*/', i + 2)
            end = n if end == -1 else end + 2
            line += source.count('\n', i, end)
            i = end
        elif c == '"':
            start = i
            i += 1
            while i < n and source[i] not in '"\n':
                i += 2 if source[i] == '\\' else 1
            i += 1
            tokens.append(('string', source[start:i], line))
        elif c == '`':
            end = source.find('`', i + 1)
            end = n - 1 if end == -1 else end
            tokens.append(('string', '`', line))
            line += source.count('\n', i, end)
            i = end + 1
        elif c == "'":
            i += 1
            while i < n and source[i] not in "'\n":
                i += 2 if source[i] == '\\' else 1
            i += 1
            tokens.append(('string', "'", line))
        elif c.isalpha() or c == '_':
            start = i
            while i < n and (source[i].isalnum() or source[i] == '_'):
                i += 1
            tokens.append(('ident', source[start:i], line))
        elif c.isdigit():
            start = i
            while i < n and (source[i].isalnum() or source[i] in '._'):
                i += 1
            tokens.append(('num', source[start:i], line))
        else:
            tokens.append(('punct', c, line))
            i += 1
    return tokens


def package_name(text: str) -> str:
    """Returns the file's package name, or ''."""
    tokens = tokenize(text)
    for index, (kind, value, _) in enumerate(tokens[:-1]):
        if kind == 'ident' and value == 'package':
            return tokens[index + 1][1]
    return ''


def declarations(text: str, relative: str = '') -> list[languages.Decl]:
    """Finds top-level declarations."""
    tokens = tokenize(text)
    in_test_file = relative.endswith('_test.go')
    decls = []
    depth = 0
    for index, (kind, value, line) in enumerate(tokens):
        if kind == 'punct' and value == '{':
            depth += 1
        elif kind == 'punct' and value == '}':
            depth -= 1
        elif kind == 'ident' and depth == 0 and value == 'func':
            decl = _function(tokens, index, in_test_file)
            if decl:
                decls.append(decl)
        elif kind == 'ident' and depth == 0 and value in (
                'type', 'const', 'var'):
            decls.extend(_declaration_group(tokens, index, value))
    return decls


def _function(tokens: list, index: int, in_test_file: bool):
    position = index + 1
    receiver = None
    if tokens[position][1] == '(':
        close = languages.match_closing(tokens, position, '(', ')')
        idents = [t[1] for t in tokens[position + 1:close]
                  if t[0] == 'ident']
        if idents:
            receiver = idents[1] if len(idents) >= 2 else idents[0]
        position = close + 1
    if position >= len(tokens) or tokens[position][0] != 'ident':
        return None
    name, line = tokens[position][1], tokens[position][2]
    body_open = _body_open(tokens, position + 1)
    end_line, skipped = line, False
    if body_open is not None:
        close = languages.match_closing(tokens, body_open, '{', '}')
        end_line = tokens[close][2]
        skipped = _skips_unconditionally(tokens, body_open, close)
    is_test = (in_test_file and receiver is None
               and name.startswith(_TEST_PREFIXES))
    qualified = f'{receiver}.{name}' if receiver else name
    kind = 'method' if receiver else 'function'
    return languages.Decl(name, qualified, kind, name[:1].isupper(), line,
                          end_line, is_test, is_test and skipped)


def _body_open(tokens: list, start: int):
    """Index of the `{` that opens a function body, or None."""
    parens = 0
    for position in range(start, min(start + 600, len(tokens))):
        value = tokens[position][1]
        kind = tokens[position][0]
        if kind != 'punct':
            continue
        if value == '(':
            parens += 1
        elif value == ')':
            parens -= 1
        elif value == '{' and parens == 0:
            previous = tokens[position - 1][1]
            if previous in ('interface', 'struct'):  # A type literal.
                position = languages.match_closing(tokens, position, '{', '}')
                continue
            return position
    return None


def _skips_unconditionally(tokens: list, open_index: int,
                           close_index: int) -> bool:
    depth = 0
    for position in range(open_index, close_index + 1):
        kind, value = tokens[position][0], tokens[position][1]
        if kind == 'punct' and value == '{':
            depth += 1
        elif kind == 'punct' and value == '}':
            depth -= 1
        elif (kind == 'ident' and depth == 1 and value in _SKIP_CALLS
              and tokens[position - 1][1] == '.'):
            return True
    return False


def _declaration_group(tokens: list, index: int, keyword: str) -> list:
    """Declarations introduced by `type`, `const` or `var` (single or group)."""
    kind = {'type': 'type', 'const': 'const', 'var': 'variable'}[keyword]
    position = index + 1
    if position >= len(tokens):
        return []
    if tokens[position][1] == '(':
        close = languages.match_closing(tokens, position, '(', ')')
        found, depth, previous_line = [], 0, tokens[position][2]
        for token in tokens[position:close + 1]:
            if token[1] in '({':
                depth += 1
            elif token[1] in ')}':
                depth -= 1
            elif (token[0] == 'ident' and depth == 1
                  and token[2] != previous_line):
                found.append(languages.Decl(
                    token[1], None, kind, token[1][:1].isupper(), token[2]))
            previous_line = token[2]
        # The first entry shares the line of `(` only in one-line groups.
        return found
    if tokens[position][0] != 'ident':
        return []
    name = tokens[position][1]
    refined = kind
    if keyword == 'type' and position + 1 < len(tokens):
        following = tokens[position + 1][1]
        if following in ('struct', 'interface'):
            refined = following
    found = [languages.Decl(name, None, refined, name[:1].isupper(),
                            tokens[position][2])]
    if refined == 'struct' and position + 2 < len(tokens) and (
            tokens[position + 2][1] == '{'):
        found.extend(_struct_fields(tokens, name, position + 2))
    return found


def _struct_fields(tokens: list, owner: str, open_index: int) -> list:
    """Fields of `type Owner struct { ... }`: the first name on each line."""
    close = languages.match_closing(tokens, open_index, '{', '}')
    fields, depth, previous_line = [], 0, tokens[open_index][2]
    for token in tokens[open_index:close + 1]:
        if token[1] in '{(':
            depth += 1
        elif token[1] in '})':
            depth -= 1
        elif (token[0] == 'ident' and depth == 1
              and token[2] != previous_line):
            fields.append(languages.Decl(
                token[1], f'{owner}.{token[1]}', 'field',
                token[1][:1].isupper(), token[2]))
        previous_line = token[2]
    return fields


def uses(text: str) -> dict:
    """Maps identifier -> lines of real uses (not imports, not declarations)."""
    tokens = tokenize(text)
    found = {}
    depth = 0
    index, count = 0, len(tokens)
    while index < count:
        kind, value, line = tokens[index]
        if kind == 'punct' and value == '{':
            depth += 1
        elif kind == 'punct' and value == '}':
            depth -= 1
        elif kind == 'ident' and value == 'import' and depth == 0:
            index = _skip_import(tokens, index)
            continue
        elif kind == 'ident':
            previous = tokens[index - 1][1] if index else ''
            following = tokens[index + 1][1] if index + 1 < count else ''
            declares = depth == 0 and (
                previous in _DECL_KEYWORDS
                or (previous == ')' and following == '('))
            if not declares:
                found.setdefault(value, []).append(line)
        index += 1
    return found


def _skip_import(tokens: list, index: int) -> int:
    position = index + 1
    if position < len(tokens) and tokens[position][1] == '(':
        return languages.match_closing(tokens, position, '(', ')') + 1
    while position < len(tokens) and tokens[position][0] != 'string':
        position += 1
    return position + 1


def is_public_api(root: str, relative: str, decl: languages.Decl) -> bool:
    """True for an exported name in a non-main, non-internal package."""
    if not decl.exported or relative.endswith('_test.go'):
        return False
    if _NON_API_DIRS & set(relative.split('/')[:-1]):
        return False
    text = langs.read_text(os.path.join(root, relative)) or ''
    return package_name(text) not in ('main', '')

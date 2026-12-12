"""A small TypeScript/JavaScript lexer and declaration finder.

Not a full parser: it tokenizes (so comments, strings and template literals
are skipped, which is what keeps a name mentioned only in prose from
counting) and then matches declarations on the token stream. Known limits: a
regular-expression literal containing a quote or comment marker can confuse
it, and destructuring declarations are not recognized.
"""

from __future__ import annotations

_IDENT_START = frozenset(
    'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_$')
_IDENT_PART = _IDENT_START | frozenset('0123456789')
_MODIFIERS = frozenset({'public', 'private', 'protected', 'static', 'async',
                        'readonly', 'get', 'set', 'abstract', 'override',
                        'declare'})
_NOT_METHODS = frozenset({'if', 'for', 'while', 'switch', 'catch', 'return',
                          'function', 'new', 'typeof', 'await', 'super',
                          'import', 'constructor_'})


class Decl:
    """A declaration found in a file.

    Attributes:
      name: Simple name, e.g. 'send'.
      qualified: 'Client.send' for members, else the same as `name`.
      kind: 'function', 'class', 'interface', 'type', 'enum', 'namespace',
        'variable' or 'method'.
      exported: True if exported from the module.
      line: 1-based line of the name.
    """

    __slots__ = ('name', 'qualified', 'kind', 'exported', 'line')

    def __init__(self, name, qualified, kind, exported, line):
        self.name = name
        self.qualified = qualified
        self.kind = kind
        self.exported = exported
        self.line = line


def tokenize(source: str) -> list:
    """Returns (kind, value, line) tokens; kinds: ident, string, num, punct.

    Comments are dropped. String and template contents are collapsed into a
    single 'string' token, so names inside them are never identifiers.
    """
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
        elif c in '\'"':
            start = i
            i += 1
            while i < n and source[i] != c and source[i] != '\n':
                i += 2 if source[i] == '\\' else 1
            i += 1
            tokens.append(('string', source[start:i], line))
        elif c == '`':
            start, start_line = i, line
            i, line = _skip_template(source, i, line)
            tokens.append(('string', source[start:i], start_line))
        elif c in _IDENT_START:
            start = i
            while i < n and source[i] in _IDENT_PART:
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


def _skip_template(source: str, i: int, line: int):
    """Skips a template literal starting at source[i] == '`'."""
    n = len(source)
    i += 1
    while i < n:
        c = source[i]
        if c == '\\':
            i += 2
        elif c == '\n':
            line += 1
            i += 1
        elif c == '`':
            return i + 1, line
        elif source.startswith('${', i):
            i, line = _skip_expression(source, i + 2, line)
        else:
            i += 1
    return n, line


def _skip_expression(source: str, i: int, line: int):
    """Skips a `${ ... }` body, honoring nested strings and templates."""
    depth, n = 1, len(source)
    while i < n and depth:
        c = source[i]
        if c == '{':
            depth += 1
            i += 1
        elif c == '}':
            depth -= 1
            i += 1
        elif c == '`':
            i, line = _skip_template(source, i, line)
        elif c in '\'"':
            i += 1
            while i < n and source[i] != c and source[i] != '\n':
                i += 2 if source[i] == '\\' else 1
            i += 1
        else:
            if c == '\n':
                line += 1
            i += 1
    return i, line


def declarations(source: str) -> list:
    """Finds declarations (functions, classes, types, variables, methods)."""
    tokens = tokenize(source)
    decls = []
    exported_names = set()
    class_stack = []  # (name, brace_depth_of_body)
    depth = 0
    pending_class = None
    for index, (kind, value, line) in enumerate(tokens):
        if kind == 'punct':
            if value == '{':
                depth += 1
                if pending_class:
                    class_stack.append((pending_class, depth))
                    pending_class = None
            elif value == '}':
                if class_stack and class_stack[-1][1] == depth:
                    class_stack.pop()
                depth -= 1
            continue
        if kind != 'ident':
            continue
        exported = _is_exported(tokens, index)
        nxt = tokens[index + 1] if index + 1 < len(tokens) else None
        if value in ('function', 'class', 'interface', 'type', 'enum',
                     'namespace', 'const', 'let', 'var'):
            name_index = index + 1
            if value == 'function' and nxt and nxt[1] == '*':
                name_index += 1
            if name_index < len(tokens) and tokens[name_index][0] == 'ident':
                name = tokens[name_index][1]
                if name in ('in', 'of'):  # `for (const x of ...)`
                    continue
                decl_kind = {'const': 'variable', 'let': 'variable',
                             'var': 'variable'}.get(value, value)
                decls.append(Decl(name, name, decl_kind, exported,
                                  tokens[name_index][2]))
                if value == 'class':
                    pending_class = name
        elif value == 'export' and nxt and nxt[1] == '{':
            exported_names |= _export_list(tokens, index + 1)
        elif value == 'default' and index and tokens[index - 1][1] == 'export' \
                and nxt and nxt[0] == 'ident':
            exported_names.add(nxt[1])
        elif (class_stack and class_stack[-1][1] == depth and nxt
              and nxt[1] in ('(', '=', ':') and value not in _NOT_METHODS
              and value not in _MODIFIERS | {'constructor'}
              and _is_member_start(tokens, index)):
            owner = class_stack[-1][0]
            decls.append(Decl(value, f'{owner}.{value}', 'method', False,
                              line))
    for decl in decls:
        if decl.name in exported_names:
            decl.exported = True
    return decls


def _is_exported(tokens: list, index: int) -> bool:
    j = index - 1
    while j >= 0 and tokens[j][1] in ('default', 'async', 'abstract',
                                      'declare'):
        j -= 1
    return j >= 0 and tokens[j][1] == 'export'


def _is_member_start(tokens: list, index: int) -> bool:
    j = index - 1
    while j >= 0 and tokens[j][1] in _MODIFIERS | {'*'}:
        j -= 1
    return j < 0 or tokens[j][1] in ('{', '}', ';', ')')


def _export_list(tokens: list, brace_index: int) -> set:
    """Names exported by `export { a, b as c }` (the exported-as names)."""
    names, j = set(), brace_index + 1
    last = None
    while j < len(tokens) and tokens[j][1] != '}':
        if tokens[j][0] == 'ident':
            if tokens[j][1] != 'as':
                last = tokens[j][1]
                names.add(last)
        j += 1
    return names


def identifier_uses(source: str) -> dict:
    """Maps identifier -> list of lines where it is *used*.

    A use is any identifier token that is not part of an import or export
    statement header and not a declaration of its own name.
    """
    tokens = tokenize(source)
    uses = {}
    skip = None  # None, 'string' (to the module specifier) or '}'.
    for index, (kind, value, line) in enumerate(tokens):
        following = tokens[index + 1][1] if index + 1 < len(tokens) else ''
        previous = tokens[index - 1][1] if index else ''
        if skip == 'string':
            skip = None if kind == 'string' else skip
            continue
        if skip == '}':
            skip = None if value == '}' else skip
            continue
        if (kind == 'ident' and value == 'import' and following != '('
                and previous != '.'):
            skip = 'string'
            continue
        if kind == 'ident' and value == 'export' and following in ('{', '*'):
            skip = 'string' if _has_from(tokens, index) else '}'
            continue
        if kind == 'ident' and previous not in _DECL_KEYWORDS:
            uses.setdefault(value, []).append(line)
    return uses


_DECL_KEYWORDS = frozenset({'function', 'class', 'interface', 'type', 'enum',
                            'namespace', 'const', 'let', 'var'})


def _has_from(tokens: list, index: int) -> bool:
    """True if the export statement at `index` re-exports `from '...'`."""
    for j in range(index + 1, min(index + 200, len(tokens))):
        if tokens[j][1] == 'from':
            return True
        if tokens[j][1] in (';', 'function', 'class', 'const', 'let', 'var'):
            return False
    return False

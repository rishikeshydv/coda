"""Per-language understanding of source files.

Every supported language is a module exposing the same small contract:

    NAME: str                      e.g. 'rust'
    EXTENSIONS: tuple              e.g. ('.rs',)
    declarations(text, relative)   -> list[Decl]; may raise SyntaxError
    uses(text)                     -> {identifier: [line, ...]} of real uses
    is_public_api(root, relative, decl) -> bool

The checkers (artifact, reachability, sensitivity) talk only to this
contract, so they never change when a language is added. A new language still
needs a few small edits outside its own module (`_NAMES` here, the extension
and build-file lists in `langs.py`, the tool list in `cli.py`, and the tests
that count languages); docs/LANGUAGES.md "Adding a language" lists them all.

None of these are full compilers. Python uses `ast`. The other three use a
tokenizer that skips comments and string literals (so a name that appears
only in prose never counts) and then match declarations on the token stream.
Their known limits are listed in each module's docstring.
"""

from __future__ import annotations

import functools
import importlib
import types

_NAMES = ('python', 'typescript', 'go', 'rust')


class Decl:
    """A declaration found in a source file.

    Attributes:
      name: Simple name, e.g. 'send'.
      qualified: Owner-qualified name, e.g. 'Client.send'; else `name`.
      kind: 'function', 'class', 'struct', 'enum', 'trait', 'interface',
        'type', 'variable', 'const', 'method', 'module' or 'macro'.
      exported: True if visible outside its module (public/exported).
      line: 1-based line of the name.
      end_line: Last line of the declaration's body, or `line`.
      end_known: False if the language cannot tell where the body ends.
      is_test: True for a test function in that language's convention.
      skipped: True if the test is unconditionally skipped or ignored.
    """

    __slots__ = ('name', 'qualified', 'kind', 'exported', 'line', 'end_line',
                 'end_known', 'is_test', 'skipped')

    def __init__(self, name, qualified=None, kind='function', exported=True,
                 line=1, end_line=None, is_test=False, skipped=False):
        self.name = name
        self.qualified = qualified or name
        self.kind = kind
        self.exported = exported
        self.line = line
        # A language that cannot tell where a declaration ends passes None;
        # callers must then treat the extent as unknown, not as one line.
        self.end_known = end_line is not None
        self.end_line = end_line if end_line is not None else line
        self.is_test = is_test
        self.skipped = skipped


@functools.lru_cache(maxsize=None)
def all_languages() -> tuple[types.ModuleType, ...]:
    """Returns the language modules, loaded on first use.

    Safe to call from several threads at once (the check engine does): the
    tuple is complete before it is cached, so no caller can ever see a
    half-loaded registry. Two threads racing on the first call may both do
    the (idempotent) imports.
    """
    return tuple(importlib.import_module(f'coda.languages.{name}')
                 for name in _NAMES)


def for_path(relative: str) -> types.ModuleType | None:
    """Returns the language module for a file path, or None."""
    for language in all_languages():
        if relative.endswith(language.EXTENSIONS):
            return language
    return None


def extensions() -> tuple:
    """All source-file extensions Coda understands."""
    return tuple(ext for language in all_languages()
                 for ext in language.EXTENSIONS)


def match_name(decl: Decl, name: str) -> bool:
    """True if `decl` is what `name` refers to.

    `Client.send` must match the method exactly. A bare `send` matches any
    declaration called send. A name qualified by a lowercase module or
    package ("text.slugify", "store.Open", "graph::open_store") also matches
    on the part after the qualifier.

    Args:
      decl: A declaration found in a source file.
      name: The (dot-qualified) name a plan item asked for.

    Returns:
      True if `decl` is the thing `name` refers to.
    """
    if name.startswith('Self.'):  # `Self::default` is on whichever type.
        name = name[len('Self.'):]
    if decl.qualified == name or decl.name == name:
        return True
    if '.' in name:
        head, _, rest = name.partition('.')
        if head[:1].islower() and (decl.qualified == rest
                                   or decl.name == rest):
            return True
        return decl.qualified.endswith('.' + name)
    return False


def match_closing(tokens: list, index: int, opening: str,
                  closing: str) -> int:
    """Finds the bracket that closes the one at `index`.

    Args:
      tokens: (kind, value, line) tokens from a language's tokenizer.
      index: Position of the opening bracket.
      opening: The opening bracket, e.g. '{'.
      closing: The matching closing bracket, e.g. '}'.

    Returns:
      The position of the matching close, or of the last token if the
      bracket is never closed.
    """
    depth = 0
    for position in range(index, len(tokens)):
        value = tokens[position][1]
        if tokens[position][0] != 'punct':
            continue
        if value == opening:
            depth += 1
        elif value == closing:
            depth -= 1
            if depth == 0:
                return position
    return len(tokens) - 1

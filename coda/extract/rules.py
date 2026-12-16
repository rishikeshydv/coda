"""Deterministic, rule-based punchlist extraction.

Reads a markdown plan or ticket and turns each actionable bullet into a
PunchlistItem. A check is attached only when the bullet itself names what to
check: a backticked file path, symbol or command. Bare prose such as "make it
faster" becomes an `uncheckable` item, never a guessed check.
"""

from __future__ import annotations

import re

from coda.model import Check, PunchlistItem

_BULLET = re.compile(r'^(\s*)(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?(\S.*?)\s*$')
_HEADING = re.compile(r'^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$')
_FENCE = re.compile(r'^\s*(?:```|~~~)')
_SKIP_SECTION = re.compile(
    r'\b(context|background|risks?|notes?|non-?goals?|out of scope|'
    r'alternatives?|open questions?|assumptions?|overview|summary|why|'
    r'motivation|references?|problem)\b', re.IGNORECASE)
_VERIFY_SECTION = re.compile(r'verif|test|accept|check|validation',
                             re.IGNORECASE)
_BACKTICK = re.compile(r'`([^`\n]+)`')
_BARE_PATH = re.compile(
    r'(?<![`\w/.-])((?:[\w.-]+/)*[\w.-]+\.(?:py|ts|tsx|js|jsx|mjs|go|rs|'
    r'java|rb|sh|toml|ya?ml|json|md|sql|lock|xml|csv|conf|env|proto|tf|kt|swift|cc|cpp|hpp|cs|php|gradle|properties|mod|sum))(?![\w`])')
_BARE_CALL = re.compile(r'(?<![`\w.])([A-Za-z_][\w.]*)\(\)')

_RUNNERS = frozenset({
    'pytest', 'python', 'python3', 'npm', 'npx', 'pnpm', 'yarn', 'uv', 'make',
    'ruff', 'mypy', 'go', 'cargo', 'tox', 'nox', 'node', 'tsc', 'jest',
    'vitest', 'pip', 'poetry', 'coda', 'bash', 'sh', 'git', 'curl', 'rm',
    'rustc', 'gofmt', 'golangci-lint', 'staticcheck', 'deno', 'bun', 'maturin',
    'mvn', 'gradle'})
_PATH_TOKEN = re.compile(
    # A file with an extension, or a directory with a trailing slash. A bare
    # `a/b/c` is not a path: it is as likely a git ref like origin/main.
    r'^(?:[\w.-]+/)*[\w.-]+\.(?:py|ts|tsx|js|jsx|mjs|go|rs|java|rb|sh|toml|'
    r'ya?ml|json|md|sql|txt|cfg|ini|css|html|lock|xml|csv|conf|env|proto|tf|kt|swift|cc|cpp|hpp|cs|php|gradle|properties|mod|sum)$|^(?:[\w.-]+/)+$')
_LEADING_ACTION = re.compile(
    r'^[\s\W_]*(?:(?:then|also|finally|and|next)\s+)?'
    r'(add|create|write|implement|fix|update|delete|remove|rename|extract|'
    r'wire|export|expose|introduce|define|build|make|run|running|verify|'
    r'ensure|confirm|move|replace|refactor|split|inline|simplify|support|'
    r'provide|include|hook|integrate|register|connect|call|route|drop|'
    r'modify|change|edit|extend|use)\b', re.IGNORECASE)
_STATES_DONE = re.compile(
    r'\b(?:is|are|must be|should be)\s+(?:added|created|implemented|exported|'
    r'defined|written|removed|deleted|renamed|wired|clean|green)\b|'
    r'\b(?:passes|pass|passing)\b', re.IGNORECASE)
_GENERICS = re.compile(r'<[^<>]*>')
_SYMBOL_TOKEN = re.compile(
    # A name, optionally with generics (`RevisionView<'a>`), optionally
    # qualified (`a.B`, `A::b`), optionally called (`f()`).
    r'^[A-Za-z_]\w*(?:<[^`]*>)?(?:(?:\.|::)[A-Za-z_]\w*(?:<[^`]*>)?)*'
    r'(?:\(\))?$')
_DOC_ITEM = re.compile(
    r'\b(?:(?:crate|module|file)\s+doc(?:umentation)?(?:\s+comment)?|'
    r'doc(?:umentation)?\s+comments?|docstrings?|rustdoc)\b', re.IGNORECASE)

_CREATE = re.compile(
    r'\b(add|adds|added|create|creates|created|introduce|introduced|'
    r'implement|implements|implemented|write|define|defined|build|new|make|'
    r'export|exports|exported|expose|support|provide|include)\b',
    re.IGNORECASE)
_FIX = re.compile(r'\b(fix|fixes|fixed)\b', re.IGNORECASE)
_MODIFY = re.compile(r'\b(update|modify|change|edit|fix|refactor|rename|'
                     r'extend|move|replace|extract|split|inline|simplify)\b',
                     re.IGNORECASE)
_REMOVE = re.compile(r'\b(remove|delete|drop|eliminate)\b', re.IGNORECASE)
_REMOVE_OBJECT = re.compile(
    r'^\s*(?:remove|delete|drop)\s+(?:the\s+)?(?:file\s+|directory\s+)?`([^`]+)`',
    re.IGNORECASE)
_WIRE = re.compile(r'\b(wire|wired|hook|integrate|call|calls|use|uses|invoke|'
                   r'register|connect|plug|route)\b', re.IGNORECASE)
_RUN = re.compile(r'\b(run|runs|execute|verify|confirm|ensure|passes|pass|'
                  r'passing|running|green|clean|succeeds?)\b', re.IGNORECASE)
_LEADS_WITH_REMOVAL = re.compile(
    r'^[\s\W_]*(?:replace|remove|delete|drop|eliminate)\b', re.IGNORECASE)
_REPLACEMENT = re.compile(r'\b(?:with|by|to|into)\s+`([^`]+)`',
                          re.IGNORECASE)
_RENAME = re.compile(r'\brename\s+`([^`]+)`\s+to\s+`([^`]+)`', re.IGNORECASE)
_INTO = re.compile(r'\b(?:into|in|to|from|inside)\s+`([^`]+)`', re.IGNORECASE)

_NO_CHECK = 'no file, symbol or command is named in this item'


def extract(text: str, source: str, id_prefix: str = 'p') -> list:
    """Extracts a punchlist from markdown `text`.

    Args:
      text: The plan or ticket contents.
      source: Path or URL used in each item's `source_ref`.
      id_prefix: Prefix for item ids ('p' for plans).

    Returns:
      PunchlistItems in document order. Deterministic: the same text always
      gives the same list.
    """
    items = []
    section = ''
    in_fence = False
    for number, line in enumerate(text.splitlines(), start=1):
        if _FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            command = _fenced_command(line, section)
            if command:
                items.append(_command_item(len(items) + 1, id_prefix, command,
                                           f'{source}:{number}'))
            continue
        heading = _HEADING.match(line)
        if heading:
            section = heading.group(1)
            continue
        bullet = _BULLET.match(line)
        if not bullet or _SKIP_SECTION.search(section):
            continue
        items.append(_item(len(items) + 1, id_prefix, bullet.group(2),
                           f'{source}:{number}'))
    return items


def _fenced_command(line: str, section: str) -> str | None:
    if not _VERIFY_SECTION.search(section):
        return None
    command = line.strip()
    if command.startswith('$ '):
        command = command[2:]
    first = command.split(' ', 1)[0]
    return command if first in _RUNNERS or first.startswith('./') else None


def _command_item(index: int, prefix: str, command: str, ref: str):
    return PunchlistItem(
        id=f'{prefix}{index}', text=command, source_ref=ref,
        confidence='explicit',
        checks=[Check('execution', {'command': command})])


def _item(index: int, prefix: str, text: str, ref: str) -> PunchlistItem:
    item = PunchlistItem(id=f'{prefix}{index}', text=text, source_ref=ref)
    tokens = _BACKTICK.findall(text)
    commands = [t for t in tokens if _is_command(t)]
    paths = [t for t in tokens if t not in commands and _PATH_TOKEN.match(t)]
    # A bare `lib.rs` next to `crates/graph/src/lib.rs` is the same file.
    paths = [p for p in paths if '/' in p or not any(
        other != p and other.endswith('/' + p) for other in paths)]
    symbols = [t for t in tokens if t not in commands and t not in paths
               and _SYMBOL_TOKEN.match(t) and _is_namey(t)]
    confidence = 'explicit'

    rename = _RENAME.search(text)
    if rename:  # After a rename only the new name must exist.
        symbols = [s for s in symbols if s == rename.group(2)]
    elif _LEADS_WITH_REMOVAL.match(text):
        # "Replace `old` with `new`": `old` is going away; only `new` (the
        # target after with/by/to) is expected to exist afterwards.
        targets = _REPLACEMENT.findall(text)
        symbols = [s for s in symbols if s in targets]

    symbols = _deliverable_symbols(text, symbols)
    if _DOC_ITEM.search(text):
        # "Add to lib.rs the crate doc comment saying `X` holds..." asks for
        # a sentence, not for X to be defined in that file.
        symbols = []

    if not paths:  # Bare paths are inferred, so they are only 'derived'.
        bare = _BARE_PATH.findall(text)
        if bare and not tokens:
            paths, confidence = bare, 'derived'
    if not symbols and not tokens:
        bare_calls = _BARE_CALL.findall(text)
        if bare_calls:
            symbols, confidence = [c + '()' for c in bare_calls], 'derived'

    create = bool(_CREATE.search(text))
    modify = bool(_MODIFY.search(text))
    remove = bool(_REMOVE.search(text))
    wire = bool(_WIRE.search(text))
    run = bool(_RUN.search(text))

    checks = []
    if commands and run:
        checks += [Check('execution', {'command': c}) for c in commands]
    removed = _REMOVE_OBJECT.match(text)
    for path in paths:
        if removed and removed.group(1) == path:
            checks.append(Check('artifact', {'kind': 'file', 'path': path,
                                             'expect': 'absent'}))
        elif remove:
            continue  # "Remove X from file": the file itself stays.
        elif create or modify:
            checks.append(Check('artifact', {'kind': 'file', 'path': path}))
    if symbols and not remove and (create or modify or wire):
        # In "use X in file.py" the path is the caller, not X's home.
        home = (paths[0] if len(paths) == 1 and (create or modify) else None)
        for symbol in symbols:
            name = _name(symbol)
            params = {'kind': 'symbol', 'name': name}
            if home:
                params['path'] = home
            checks.append(Check('artifact', params))
        first = _name(symbols[0])
        if (create or wire) and not _is_test_name(first):
            params = {'name': first}
            if home:
                params['path'] = home
            wire_match = _WIRE.search(text)
            into = (_into(text, first, wire_match.end() if wire_match else 0)
                    or _into(text, first))
            if wire and into:
                params['into'] = into
            elif wire and len(paths) == 1 and not create:
                params['into'] = paths[0]
            if not wire:
                # The plan asked for the thing to exist, not to be used. A
                # missing caller is worth saying, but not worth blocking.
                params['advisory'] = True
            checks.append(Check('reachability', params))
        if (create or _FIX.search(text)) and not _is_test_name(first) and (
                symbols[0].endswith('()') or '_' in first):
            params = {'name': first}
            if home:
                params['path'] = home
            checks.append(Check('sensitivity', params))

    if checks:
        # Only an item that is phrased as an action to take (or a state that
        # must hold) is a deliverable. Descriptive prose that happens to name
        # a file or function ("Only `x` uses it") is kept as a warning, but
        # never allowed to block.
        if not (_action_names_the_target(text)
                or _STATES_DONE.search(text)):
            confidence = 'derived'
        item.checks, item.confidence = checks, confidence
    else:
        item.uncheckable_reason = _NO_CHECK
    return item


def _into(text: str, name: str, start: int = 0) -> str | None:
    """The place the thing must be used: the first `in/into/to `x`` after
    `start` (the wiring verb), skipping the thing itself."""
    for match in _INTO.finditer(text, start):
        target = match.group(1)
        if target != name and target.rstrip('()') != name:
            return target.rstrip('()')
    return None


def _action_names_the_target(text: str) -> bool:
    """True if the item opens with an action whose object is the first name.

    "Add `slugify()` to `text.py`" qualifies. "Make truncation visible.
    Both repositories report `row_count`..." does not: the name is in a
    different sentence from the verb, so it is context, not the target.
    """
    match = _LEADING_ACTION.match(text)
    if not match:
        return False
    rest = text[match.end():]
    before = rest.split('`', 1)[0]
    return not re.search(r'[.;:!?][\W_]*\s', before + ' ') and len(
        before.split()) <= 6


_DENSE_BULLET_SYMBOLS = 4
_EXTERNAL = frozenset({
    # Rust std traits and types a plan names while describing what it uses.
    'Display', 'Debug', 'Error', 'Default', 'Clone', 'Copy', 'PartialEq',
    'Eq', 'PartialOrd', 'Ord', 'Hash', 'Send', 'Sync', 'From', 'Into',
    'TryFrom', 'TryInto', 'FromStr', 'ToString', 'AsRef', 'Iterator',
    'IntoIterator', 'Drop', 'Deref', 'Option', 'Result', 'Some', 'None',
    'Ok', 'Err', 'Vec', 'String', 'Box', 'Rc', 'Arc', 'HashMap', 'HashSet',
    'BTreeMap', 'BTreeSet', 'Self',
    # Go and Python built-ins and base classes.
    'error', 'Stringer', 'Exception', 'ValueError', 'TypeError', 'KeyError',
    'Enum', 'Protocol', 'ABC',
})
_CONNECTOR = re.compile(
    r'\b(?:with|and|plus|including|also|then|into|in|to|from|inside|onto)\b',
    re.IGNORECASE)


def _deliverable_symbols(text: str, symbols: list) -> list:
    """Keeps the first code name, and later ones only if the text introduces
    them as part of the work.

    "Add `AppConfig` to `lib.rs` with a `from_env()` constructor" asks for
    both names. "Add `LogLevel` to `lib.rs` parsing the `log_level` setting"
    asks for `LogLevel` only: `log_level` is an existing thing the sentence
    talks about, and demanding it be created would block correct work.
    """
    kept, previous_end = [], 0
    for match in _BACKTICK.finditer(text):
        token = match.group(1)
        gap = text[previous_end:match.start()]
        if token in symbols and (not kept or _CONNECTOR.search(gap)):
            kept.append(token)
        previous_end = match.end()
    if len(symbols) > _DENSE_BULLET_SYMBOLS:
        # A bullet that lists many names is an inventory of the design, not
        # one deliverable; hold the author to the first (the thing being
        # added) and treat the rest as context.
        kept = kept[:1]
    # Standard-library names ("its `fmt::Display` and `Error` impls") are
    # things the work uses, not things the work defines.
    # `Self::default` is a member of the type the sentence is already about.
    return [token for position, token in enumerate(kept)
            if position == 0 or (
                _name(token).split('.')[-1] not in _EXTERNAL
                and not token.startswith('Self::'))]


_TEST_NAME = re.compile(r'^(?:test_|(?:Test|Benchmark|Fuzz|Example)(?:[A-Z0-9_]|$))')


def _is_test_name(name: str) -> bool:
    """True for names test runners call by convention (Python, Go).

    A test is run by the test runner, not called by other code, so asking who
    calls it (or mutating it) makes no sense.
    """
    return bool(_TEST_NAME.match(name.split('.')[-1]))


def _name(symbol: str) -> str:
    """Normalizes a backticked symbol to the name checkers look for.

    `retry()` -> `retry`; `Client::send()` -> `Client.send`. A Rust path such
    as `graph::GraphStore::open` drops its lowercase module prefix
    (`GraphStore.open`); `graph::open_store` keeps just the function.
    """
    name = symbol[:-2] if symbol.endswith('()') else symbol
    while _GENERICS.search(name):  # `RevisionView<'a>` -> `RevisionView`.
        name = _GENERICS.sub('', name)
    if '::' in name:
        parts = name.split('::')
        if parts[0] == 'Self':  # `Self::default` is `default` on this type.
            parts = parts[1:] or parts
        start = next((i for i, part in enumerate(parts) if part[:1].isupper()),
                     len(parts) - 1)
        name = '.'.join(parts[start:])
    return name




def _is_command(token: str) -> bool:
    first = token.split(' ', 1)[0]
    return first in _RUNNERS or first.startswith('./')


def _is_namey(token: str) -> bool:
    """True for tokens that look like code names, not plain English words."""
    if token.endswith('()') or '.' in token or '::' in token or '_' in token:
        return True
    return any(c.isupper() for c in token) and any(c.islower() for c in token)

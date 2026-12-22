"""Deterministic, rule-based punchlist extraction.

Reads a markdown plan or ticket and turns each actionable bullet into a
model.PunchlistItem. A check is attached only when the bullet itself names
what to check: a backticked file path, symbol or command. Bare prose such as
"make it faster" becomes an `uncheckable` item, never a guessed check.
"""

from __future__ import annotations

import re

from coda import model

_COMMON_EXTENSIONS = (
    r'py|ts|tsx|js|jsx|mjs|go|rs|java|rb|sh|toml|ya?ml|json|md|sql|lock|xml|'
    r'csv|conf|env|proto|tf|kt|swift|cc|cpp|hpp|cs|php|gradle|properties|'
    r'mod|sum')

_BULLET = re.compile(
    r'^(\s*)(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?(\S.*?)\s*$')
_ORDERED = re.compile(r'^\s*(\d+)[.)]\s')
_HEADING_NUMBER = re.compile(
    r'^(?:(?:phase|step|part|milestone|section|stage|slice|item|task)\s+)?'
    r'(\d+(?:\.\d+)*|[A-Za-z])(?=[\s.:)\u2014-]|$)', re.IGNORECASE)
_HEADING = re.compile(r'^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$')
_FENCE = re.compile(r'^\s*(?:```|~~~)')
_SKIP_SECTION = re.compile(
    r'\b(context|background|risks?|notes?|non-?goals?|out of scope|'
    r'alternatives?|open questions?|assumptions?|overview|summary|why|'
    r'do not|don.t|must not|needs? a person|'
    r'motivation|references?|problem)\b', re.IGNORECASE)
_VERIFY_SECTION = re.compile(r'verif|test|accept|check|validation',
                             re.IGNORECASE)
_BACKTICK = re.compile(r'`([^`\n]+)`')
_BARE_PATH = re.compile(
    r'(?<![`\w/.-])((?:[\w.-]+/)*[\w.-]+\.(?:' + _COMMON_EXTENSIONS +
    r'))(?![\w`])')
_BARE_CALL = re.compile(r'(?<![`\w.])([A-Za-z_][\w.]*)\(\)')
_PATH_TOKEN = re.compile(
    # A file with an extension, or a directory with a trailing slash. A bare
    # `a/b/c` is not a path: it is as likely a git ref like origin/main.
    r'^(?:[\w.-]+/)*[\w.-]+\.(?:' + _COMMON_EXTENSIONS +
    r'|txt|cfg|ini|css|html)$|^(?:[\w.-]+/)+$')
_GENERICS = re.compile(r'<[^<>]*>')
_SYMBOL_TOKEN = re.compile(
    # A name, optionally with generics (`RevisionView<'a>`), optionally
    # qualified (`a.B`, `A::b`), optionally called (`f()`).
    r'^[A-Za-z_]\w*(?:<[^`]*>)?(?:(?:\.|::)[A-Za-z_]\w*(?:<[^`]*>)?)*'
    r'(?:\(\))?$')
_DOC_ITEM = re.compile(
    r'\b(?:(?:crate|module|file)\s+doc(?:umentation)?(?:\s+comment)?|'
    r'doc(?:umentation)?\s+comments?|docstrings?|rustdoc)\b', re.IGNORECASE)
_TEST_NAME = re.compile(
    r'^(?:test_|(?:Test|Benchmark|Fuzz|Example)(?:[A-Z0-9_]|$))')
_CONNECTOR = re.compile(
    r'\b(?:with|and|plus|including|also|then|into|in|to|from|inside|onto)\b',
    re.IGNORECASE)

# Verbs that say what kind of change an item asks for.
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
    r'^\s*(?:remove|delete|drop)\s+(?:the\s+)?(?:file\s+|directory\s+)?'
    r'`([^`]+)`', re.IGNORECASE)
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

_SUITE_GREEN = re.compile(
    r'\b(?:(?:the|whole|full|entire|all|existing)\s+)*(?:test\s+)?suite\s+'
    r'(?:(?:is|are|now|still|stays?|remains?)\s+)*'
    r'(?:green|pass(?:es|ing)?|passed)\b'
    r'|\b(?:all|existing)\s+(?:the\s+)?tests?\s+'
    r'(?:(?:are|is|now|still)\s+)*(?:green|pass(?:es|ing)?)\b'
    r'|^\W*tests?\s+(?:pass|are\s+green)\b', re.IGNORECASE)
# A sentence that says to ask first, or that makes running optional, is an
# instruction to the agent about how to behave, not a command to verify.
_ASKS_FIRST = re.compile(
    r'\b(?:ask(?:ing)?|confirm|check)\b[^.;\n]{0,40}\bbefore\b'
    r'|\bbefore\s+(?:you\s+)?(?:run|running|executing)\b'
    r'|\b(?:only\s+if|if\s+(?:needed|asked|necessary)|when\s+asked'
    r'|on\s+request|optionally)\b', re.IGNORECASE)
_RUNNERS = frozenset({
    'pytest', 'python', 'python3', 'npm', 'npx', 'pnpm', 'yarn', 'uv', 'make',
    'ruff', 'mypy', 'go', 'cargo', 'tox', 'nox', 'node', 'tsc', 'jest',
    'vitest', 'pip', 'poetry', 'coda', 'bash', 'sh', 'git', 'curl', 'rm',
    'rustc', 'gofmt', 'golangci-lint', 'staticcheck', 'deno', 'bun', 'maturin',
    'mvn', 'gradle'})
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
_NO_CHECK = 'no file, symbol or command is named in this item'


def extract(text: str, source: str,
            id_prefix: str = 'p') -> list[model.PunchlistItem]:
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
    heading_number = ''
    counter = 0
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
            found = _HEADING_NUMBER.match(section)
            heading_number = found.group(1).upper() if found else ''
            counter = 0
            continue
        bullet = _BULLET.match(line)
        if not bullet or _SKIP_SECTION.search(section):
            continue
        item = _item(len(items) + 1, id_prefix, bullet.group(2),
                     f'{source}:{number}')
        ordered = _ORDERED.match(line)
        if ordered:
            counter = int(ordered.group(1))
            item.ref = (f'{heading_number}.{counter}'
                        if heading_number else str(counter))
        else:
            counter += 1
            if heading_number:
                item.ref = f'{heading_number}.{counter}'
        items.append(item)
    return _with_refs(items)


def _with_refs(items: list[model.PunchlistItem]) -> list[model.PunchlistItem]:
    """Gives every item a reference: the plan's own number, else its place.

    The plan's numbers are used only if every item has one and they are all
    different; otherwise (two lists that each start at 1, or bullets with no
    number) the items are simply numbered 1, 2, 3 in order, so a reference
    always points at exactly one row.
    """
    refs = [item.ref for item in items]
    if all(refs) and len(set(refs)) == len(refs):
        return items
    for position, item in enumerate(items, start=1):
        item.ref = str(position)
    return items


def _fenced_command(line: str, section: str) -> str | None:
    """Returns a command line in a verification code block, else None."""
    if not _VERIFY_SECTION.search(section):
        return None
    command = line.strip()
    if command.startswith('$ '):
        command = command[2:]
    first = command.split(' ', 1)[0]
    return command if first in _RUNNERS or first.startswith('./') else None


def _command_item(index: int, prefix: str, command: str,
                  ref: str) -> model.PunchlistItem:
    return model.PunchlistItem(
        id=f'{prefix}{index}', text=command, source_ref=ref,
        confidence='explicit',
        checks=[model.Check('execution', {'command': command})])


def _item(index: int, prefix: str, text: str,
          ref: str) -> model.PunchlistItem:
    """Builds the item for one bullet, with the checks the bullet supports."""
    item = model.PunchlistItem(id=f'{prefix}{index}', text=text,
                               source_ref=ref)
    commands, paths, symbols, confidence = _mentions(text)
    checks = _checks_for(text, commands, paths, symbols)
    states_a_suite = _wants_green_suite(text) and not any(
        check.kind == 'execution' for check in checks)
    if states_a_suite:
        checks.append(model.Check('execution', {'suite': 'tests'}))
    if not checks:
        item.uncheckable_reason = _NO_CHECK
        return item
    if states_a_suite and len(checks) == 1:
        # "The suite is green" is a state that must hold, by its nature.
        item.checks, item.confidence = checks, 'explicit'
        return item
    # Only an item that is phrased as an action to take (or a state that must
    # hold) is a deliverable. Descriptive prose that happens to name a file or
    # function ("Only `x` uses it") is kept as a warning, but never allowed
    # to block.
    if not (_action_names_the_target(text) or _STATES_DONE.search(text)):
        confidence = 'derived'
    item.checks, item.confidence = checks, confidence
    return item


def _wants_green_suite(text: str) -> bool:
    """True for a criterion that says the project's tests must pass.

    "The whole suite is green" and "tests pass" name no command, so the check
    runs the project's own test command (see `coda.suite`). A criterion about
    one named test ("`test_x` passes") is not about the suite.
    """
    if any(_is_test_name(token) for token in _BACKTICK.findall(text)):
        return False
    return bool(_SUITE_GREEN.search(text))


def _mentions(text: str) -> tuple[list[str], list[str], list[str], str]:
    """Finds what a bullet names: commands, file paths and code symbols.

    Returns:
      (commands, paths, symbols, confidence). Confidence is 'explicit' when
      everything came from backticked names and 'derived' when a bare path or
      call had to be guessed from prose.
    """
    tokens = _BACKTICK.findall(text)
    commands = [t for t in tokens if _is_command(t)]
    paths = [t for t in tokens if t not in commands and _PATH_TOKEN.match(t)]
    # A bare `lib.rs` next to `crates/graph/src/lib.rs` is the same file.
    paths = [p for p in paths if '/' in p or not any(
        other != p and other.endswith('/' + p) for other in paths)]
    symbols = [t for t in tokens if t not in commands and t not in paths
               and _SYMBOL_TOKEN.match(t) and _is_namey(t)]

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

    confidence = 'explicit'
    if not paths:  # Bare paths are inferred, so they are only 'derived'.
        bare = _BARE_PATH.findall(text)
        if bare and not tokens:
            paths, confidence = bare, 'derived'
    if not symbols and not tokens:
        bare_calls = _BARE_CALL.findall(text)
        if bare_calls:
            symbols, confidence = [c + '()' for c in bare_calls], 'derived'
    return commands, paths, symbols, confidence


def _checks_for(text: str, commands: list[str], paths: list[str],
                symbols: list[str]) -> list[model.Check]:
    """Chooses the checks that the bullet's verbs and names support."""
    create = bool(_CREATE.search(text))
    modify = bool(_MODIFY.search(text))
    remove = bool(_REMOVE.search(text))
    wire = bool(_WIRE.search(text))

    checks = []
    if commands and _RUN.search(text) and not _ASKS_FIRST.search(text):
        checks += [model.Check('execution', {'command': c}) for c in commands]
    removed = _REMOVE_OBJECT.match(text)
    for path in paths:
        if removed and removed.group(1) == path:
            checks.append(model.Check(
                'artifact',
                {'kind': 'file', 'path': path, 'expect': 'absent'}))
        elif remove:
            continue  # "Remove X from file": the file itself stays.
        elif create or modify:
            checks.append(model.Check('artifact',
                                      {'kind': 'file', 'path': path}))
    if symbols and not remove and (create or modify or wire):
        checks += _symbol_checks(text, symbols, paths, create, wire)
    return checks


def _symbol_checks(text: str, symbols: list[str], paths: list[str],
                   create: bool, wire: bool) -> list[model.Check]:
    """Existence, reachability and sensitivity checks for named symbols."""
    # In "use X in file.py" the path is the caller, not X's home.
    modify = bool(_MODIFY.search(text))
    home = paths[0] if len(paths) == 1 and (create or modify) else None

    def params(name: str, **extra) -> dict:
        found = {'name': name, **extra}
        if home:
            found['path'] = home
        return found

    checks = [model.Check('artifact', params(_name(s), kind='symbol'))
              for s in symbols]
    first = _name(symbols[0])
    if _is_test_name(first):
        return checks
    if create or wire:
        reach = params(first)
        wire_match = _WIRE.search(text)
        into = (_into(text, first, wire_match.end() if wire_match else 0)
                or _into(text, first))
        if wire and into:
            reach['into'] = into
        elif wire and len(paths) == 1 and not create:
            reach['into'] = paths[0]
        if not wire:
            # The plan asked for the thing to exist, not to be used. A
            # missing caller is worth saying, but not worth blocking.
            reach['advisory'] = True
        checks.append(model.Check('reachability', reach))
    if (create or _FIX.search(text)) and (
            symbols[0].endswith('()') or '_' in first):
        checks.append(model.Check('sensitivity', params(first)))
    return checks


def _into(text: str, name: str, start: int = 0) -> str | None:
    """Returns where the thing must be used, or None.

    That is the first backticked name after an "in", "into" or "to" that
    comes after `start` (the wiring verb), skipping the thing itself.
    """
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


def _deliverable_symbols(text: str, symbols: list[str]) -> list[str]:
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

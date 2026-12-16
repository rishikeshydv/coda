"""Does a named file, function, class or export exist?

Works for every language in `coda.languages` (Python, TypeScript/JavaScript,
Go, Rust). Python is parsed with `ast`; the others with a tokenizer that
skips comments and strings, so a name mentioned only in prose never counts.
A substring test decides which files are worth parsing, never the verdict.

For test functions the check also rejects tests that are skipped (Python
`@pytest.mark.skip`, Go `t.Skip`, Rust `#[ignore]`), because a skipped test
proves nothing.
"""

from __future__ import annotations

import os

from coda import langs
from coda import languages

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
    name = params.get('name', '').replace('::', '.')
    path = params.get('path')
    if not name:
        return 'uncheckable', 'no name to look for'
    if path:
        full = langs.inside(root, path)
        if full is None:
            return 'uncheckable', f'{path!r} is outside the repository'
        if not os.path.isfile(full):
            return 'unmet', f'{path} does not exist, so {name} cannot'
        if languages.for_path(path) is None:
            return 'uncheckable', (f'{path} is not a language Coda can '
                                   'read, so it cannot look for symbols')
        files = [path]
    else:
        files = langs.iter_files(root, languages.extensions())
    last = name.split('.')[-1]
    searched = 0
    for relative in files[:_MAX_FILES_PARSED]:
        text = langs.read_text(os.path.join(root, relative))
        if text is None or last not in text:
            continue  # Cheap candidate filter only; parsing decides.
        searched += 1
        language = languages.for_path(relative)
        try:
            found = _find(language, relative, text, name, kind)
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


def _find(language, relative: str, text: str, name: str, kind: str):
    """Returns True if defined, a reason string if disqualified, else False."""
    for decl in language.declarations(text, relative):
        if not languages.match_name(decl, name):
            continue
        if kind == 'export' and not decl.exported:
            return 'it is declared but not exported'
        if decl.is_test and decl.skipped:
            return 'the test is skipped'
        return True
    return False

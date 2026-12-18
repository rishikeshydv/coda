"""Chooses the command that runs a repository's own test suite.

A ticket criterion such as "the whole suite is green" names no command, so
Coda has to pick the project's. It prefers what the project itself uses (its
virtualenv, `uv`, `cargo`, `go`, `npm test`) over Coda's own interpreter,
because running a Python project's tests with the wrong interpreter fails for
reasons that have nothing to do with the work.
"""

from __future__ import annotations

import json
import os
import re
import shutil

from coda import langs

_MAKE_TEST = re.compile(r'^test\s*:', re.MULTILINE)
_LANGUAGE_ORDER = ('python', 'rust', 'go', 'typescript')
_PYTEST_HINTS = ('pytest.ini', 'tox.ini', 'setup.cfg', 'conftest.py')
_VENVS = ('.venv', 'venv')


def command(root: str, configured: list[str] | None = None
            ) -> list[str] | None:
    """Returns the argv that runs the test suite at `root`, or None.

    Args:
      root: The repository working tree.
      configured: The `test_command` setting, if the project set one. It always
        wins.

    Returns:
      The command, or None when no runner can be determined. Order: the
      setting, then `make test` if the Makefile has a `test` target, then by
      language (the first of Python, Rust, Go, TypeScript that is detected).
      Set `test_command` in `.coda.json` to choose another.
    """
    if configured:
        return list(configured)
    if _MAKE_TEST.search(_read(os.path.join(root, 'Makefile'))):
        return ['make', 'test']  # The project's own declared convention.
    detected = set(langs.detect_languages(root))
    if _looks_like_pytest_project(root):
        # A small project may have `pytest.ini` and `tests/` but no
        # `pyproject.toml`, so the build-file markers alone miss it.
        detected.add('python')
    for name in _LANGUAGE_ORDER:
        if name in detected:
            argv = _BUILDERS[name](root)
            if argv:
                return argv
    return None


def _python(root: str) -> list[str] | None:
    if not _uses_pytest(root):
        return None
    for venv in _VENVS:
        interpreter = os.path.join(root, venv, 'bin', 'python')
        if os.path.exists(interpreter):
            return [interpreter, '-m', 'pytest', '-q']
    if os.path.exists(os.path.join(root, 'uv.lock')) and shutil.which('uv'):
        return ['uv', 'run', 'pytest', '-q']
    return ['python3', '-m', 'pytest', '-q']


def _looks_like_pytest_project(root: str) -> bool:
    """True if `root` is recognisably a pytest project without build files."""
    if any(os.path.exists(os.path.join(root, name))
           for name in ('pytest.ini', 'conftest.py')):
        return True
    tests = os.path.join(root, 'tests')
    try:
        return any(name.startswith('test_') and name.endswith('.py')
                   or name.endswith('_test.py')
                   for name in os.listdir(tests))
    except OSError:
        return False


def _uses_pytest(root: str) -> bool:
    if os.path.isdir(os.path.join(root, 'tests')):
        return True
    if any(os.path.exists(os.path.join(root, name))
           for name in _PYTEST_HINTS):
        return True
    return 'pytest' in _read(os.path.join(root, 'pyproject.toml'))


def _rust(root: str) -> list[str] | None:
    return (['cargo', 'test']
            if os.path.exists(os.path.join(root, 'Cargo.toml')) else None)


def _go(root: str) -> list[str] | None:
    return (['go', 'test', './...']
            if os.path.exists(os.path.join(root, 'go.mod')) else None)


def _typescript(root: str) -> list[str] | None:
    try:
        scripts = json.loads(_read(os.path.join(root, 'package.json'))
                             ).get('scripts', {})
    except (ValueError, AttributeError):
        return None
    return ['npm', 'test'] if isinstance(scripts, dict) and (
        'test' in scripts) else None


def _read(path: str) -> str:
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as source:
            return source.read()
    except OSError:
        return ''


_BUILDERS = {'python': _python, 'rust': _rust, 'go': _go,
             'typescript': _typescript}

"""Source-file helpers shared by the checkers."""

from __future__ import annotations

import os

PYTHON_EXTENSIONS = ('.py',)
TS_EXTENSIONS = ('.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs')
SKIP_DIRS = frozenset({'.git', '__pycache__', 'node_modules', '.venv', 'venv',
                       '.pytest_cache', '.mypy_cache', '.ruff_cache', 'dist',
                       'build', '.tox', '.coda', '.eggs'})
_TEST_DIRS = frozenset({'tests', 'test', '__tests__', 'spec', 'specs'})
_MAX_FILES = 20000
_MAX_FILE_BYTES = 1024 * 1024


def iter_files(root: str, extensions: tuple) -> list:
    """Returns repo-relative paths (with '/') of source files under `root`."""
    found = []
    for directory, dirnames, names in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(names):
            if name.endswith(extensions):
                relative = os.path.relpath(os.path.join(directory, name), root)
                found.append(relative.replace(os.sep, '/'))
                if len(found) >= _MAX_FILES:
                    return found
    return found


def is_test_path(relative: str) -> bool:
    """True for test files and directories, by naming convention."""
    parts = relative.lower().split('/')
    name = parts[-1]
    return (any(part in _TEST_DIRS for part in parts[:-1])
            or name.startswith('test_') or name.endswith('_test.py')
            or '.test.' in name or '.spec.' in name or name == 'conftest.py')


def is_demo_path(relative: str, demo_dirs: tuple) -> bool:
    """True if any directory on the path is a configured demo directory."""
    return any(part in demo_dirs for part in relative.split('/')[:-1])


def read_text(path: str) -> str | None:
    """Reads a source file, or None if unreadable, binary or huge."""
    try:
        if os.path.getsize(path) > _MAX_FILE_BYTES:
            return None
        with open(path, 'r', encoding='utf-8') as source:
            return source.read()
    except (OSError, UnicodeDecodeError):
        return None


def inside(root: str, relative: str) -> str | None:
    """Returns the absolute path of `relative`, or None if it escapes `root`."""
    full = os.path.normpath(os.path.join(root, relative))
    root = os.path.normpath(root)
    return full if full == root or full.startswith(root + os.sep) else None

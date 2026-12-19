"""Source-file helpers shared by the checkers."""

from __future__ import annotations

import os

PYTHON_EXTENSIONS = ('.py',)
TS_EXTENSIONS = ('.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs')
GO_EXTENSIONS = ('.go',)
RUST_EXTENSIONS = ('.rs',)
SOURCE_EXTENSIONS = (PYTHON_EXTENSIONS + TS_EXTENSIONS + GO_EXTENSIONS
                     + RUST_EXTENSIONS)
# Build output and vendored code are never part of the change: scanning them
# (Rust's `target/` alone can hold hundreds of thousands of files) would be
# slow and would produce phantom callers.
SKIP_DIRS = frozenset({'.git', '__pycache__', 'node_modules', '.venv', 'venv',
                       '.pytest_cache', '.mypy_cache', '.ruff_cache', 'dist',
                       'build', '.tox', '.coda', '.eggs', 'target', 'vendor',
                       '.cargo', '.gradle', '.next'})
_TEST_DIRS = frozenset({'tests', 'test', '__tests__', 'spec', 'specs',
                        'testdata', 'benches'})
_MARKERS = (('Cargo.toml', 'rust'), ('go.mod', 'go'),
            ('tsconfig.json', 'typescript'), ('package.json', 'typescript'),
            ('pyproject.toml', 'python'), ('setup.py', 'python'),
            ('requirements.txt', 'python'))


def detect_languages(root: str) -> list:
    """Guesses the languages of a repository from its build files.

    Looks at the root and two levels down (so `crates/*/Cargo.toml` in a Rust
    workspace counts). Returns names in a stable order, e.g. ['go', 'rust'].
    """
    found = set()
    directories = [root]
    frontier = [root]
    for _ in range(2):  # Two levels covers crates/*/Cargo.toml.
        following = []
        for directory in frontier:
            try:
                names = sorted(os.listdir(directory))
            except OSError:
                continue
            following += [os.path.join(directory, n) for n in names
                          if n not in SKIP_DIRS and not n.startswith('.')
                          and os.path.isdir(os.path.join(directory, n))]
        directories += following
        frontier = following
    for directory in directories:
        for marker, language in _MARKERS:
            if os.path.exists(os.path.join(directory, marker)):
                found.add(language)
    return sorted(found)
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
            or name.endswith('_test.go') or name == 'tests.rs'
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


def locate(root: str, relative: str) -> str | None:
    """Finds a path a plan named, even if it is named loosely.

    Plans write `packages/x/mod.py` from the repository root, or just
    `test_a.py`, or a path relative to some package. The exact path wins;
    otherwise the first file or folder under `root` whose path ends with
    `relative` is used.

    Args:
      root: The project root.
      relative: The path as the plan wrote it.

    Returns:
      The path relative to `root`, or None if nothing matches.
    """
    wanted = relative.strip('/')
    if not wanted:
        return None
    full = inside(root, wanted)
    if full is None:
        return None
    if os.path.exists(full):
        return wanted
    suffix = '/' + wanted
    seen = 0
    for directory, dirnames, names in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(dirnames) + sorted(names):
            seen += 1
            if seen > 2 * _MAX_FILES:
                return None
            candidate = os.path.relpath(os.path.join(directory, name), root)
            candidate = candidate.replace(os.sep, '/')
            if candidate == wanted or candidate.endswith(suffix):
                return candidate
    return None


def inside(root: str, relative: str) -> str | None:
    """Returns the absolute path of `relative`, or None if it escapes `root`."""
    full = os.path.normpath(os.path.join(root, relative))
    root = os.path.normpath(root)
    return full if full == root or full.startswith(root + os.sep) else None

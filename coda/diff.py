"""What changed in the working tree: files and the added line numbers.

Checkers use this to stay scoped to the diff, which keeps them affordable on
large repositories.
"""

from __future__ import annotations

import difflib
import os
import re
import subprocess

import fnmatch

from coda import langs

_HUNK = re.compile(r'^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@')
_MAX_FILE_BYTES = 1024 * 1024


class FileChange:
    """One changed file.

    Attributes:
      path: Path relative to the repository root, with '/' separators.
      is_new: True if the file did not exist before the change.
      deleted: True if the change removed the file.
      added_lines: 1-based line numbers added or modified in the new file.
    """

    __slots__ = ('path', 'is_new', 'deleted', 'added_lines')

    def __init__(self, path: str, is_new: bool = False, deleted: bool = False,
                 added_lines: set | None = None):
        self.path = path
        self.is_new = is_new
        self.deleted = deleted
        self.added_lines = added_lines or set()


class ChangeSet:
    """All changed files, keyed by relative path."""

    def __init__(self, files: dict | None = None):
        self.files = files or {}

    def paths(self) -> list:
        """Paths of files that still exist after the change."""
        return sorted(p for p, c in self.files.items() if not c.deleted)

    def added_lines(self, path: str) -> set[int]:
        """Returns the line numbers added or changed in `path`, if any."""
        change = self.files.get(path)
        return set(change.added_lines) if change else set()


def from_dirs(base: str | None, repo: str) -> ChangeSet:
    """Compares a `base` tree to a `repo` tree (used for test fixtures).

    With no `base`, every file in `repo` counts as new.

    Args:
      base: Directory holding the tree before the change, or None.
      repo: Directory holding the tree after the change.

    Returns:
      The files that were added, changed or deleted, with the line numbers
      that were added or changed in each.
    """
    before = _tree(base) if base else {}
    after = _tree(repo)
    files = {}
    for path, new_text in after.items():
        old_text = before.get(path)
        if old_text == new_text:
            continue
        new_lines = new_text.splitlines()
        if old_text is None:
            every_line = set(range(1, len(new_lines) + 1))
            files[path] = FileChange(path, is_new=True, added_lines=every_line)
            continue
        matcher = difflib.SequenceMatcher(
            None, old_text.splitlines(), new_lines, autojunk=False)
        added = set()
        for tag, _, _, j1, j2 in matcher.get_opcodes():
            if tag in ('replace', 'insert'):
                added.update(range(j1 + 1, j2 + 1))
        files[path] = FileChange(path, added_lines=added)
    for path in before:
        if path not in after:
            files[path] = FileChange(path, deleted=True)
    return ChangeSet(files)


def from_git(root: str) -> ChangeSet:
    """Computes the change set of the working tree against its base.

    The base is the merge-base with main/master when the checked-out branch
    differs from it, otherwise HEAD (so uncommitted work on main counts).
    Untracked files count as new. Returns an empty set outside a repository.
    """
    base = _base_ref(root)
    if base is None:
        return ChangeSet()
    diff = _git(root, 'diff', '--unified=0', '--no-color', base, '--')
    files = {}
    current = None
    for line in (diff or '').splitlines():
        if line.startswith('+++ '):
            path = line[4:]
            current = None if path == '/dev/null' else path[2:]
            if current:
                files.setdefault(current, FileChange(current))
        elif line.startswith('--- ') and line.endswith('/dev/null'):
            continue
        elif line.startswith('deleted file mode'):
            continue
        elif current and (hunk := _HUNK.match(line)):
            start = int(hunk.group(1))
            count = int(hunk.group(2)) if hunk.group(2) is not None else 1
            files[current].added_lines.update(range(start, start + count))
    for path in (_git(root, 'ls-files', '--others', '--exclude-standard')
                 or '').splitlines():
        full = os.path.join(root, path)
        text = _read(full)
        if text is not None:
            count = len(text.splitlines())
            files[path] = FileChange(path, is_new=True,
                                     added_lines=set(range(1, count + 1)))
    return ChangeSet(files)


_SECRET_PATTERNS = ('.env', '*.env', '.env.*', '*.pem', '*.key', '*.p12',
                    'id_rsa*', 'id_ed25519*', '*secret*', '*credential*',
                    '*.keystore', '.npmrc', '.pypirc')
_MAX_UNTRACKED_CHARS = 4000


def text(root: str, limit: int) -> str:
    """Returns the working-tree diff against its base, as text, capped.

    Files that look like secrets (`.env`, keys, anything named like a secret or
    credential) are left out, because this text may be sent to a model.
    Untracked files are included as new files, each cut short.

    Args:
      root: The repository root.
      limit: The most characters to return.

    Returns:
      A unified diff followed by the untracked files; '' outside a
      repository or when nothing changed.
    """
    base = _base_ref(root)
    if base is None:
        return ''
    exclusions = [f':(exclude,glob)**/{pattern}' for pattern in
                  _SECRET_PATTERNS] + [f':(exclude,glob){pattern}'
                                       for pattern in _SECRET_PATTERNS]
    parts = [_git(root, 'diff', '--unified=3', '--no-color', base, '--', '.',
                  *exclusions) or '']
    for path in (_git(root, 'ls-files', '--others', '--exclude-standard')
                 or '').splitlines():
        if _looks_secret(path):
            continue
        content = _read(os.path.join(root, path))
        if content is not None:
            parts.append(f'new file: {path}\n'
                         f'{content[:_MAX_UNTRACKED_CHARS]}\n')
    return ''.join(parts)[:limit]


def _looks_secret(path: str) -> bool:
    name = os.path.basename(path).lower()
    return any(fnmatch.fnmatch(name, pattern) for pattern in _SECRET_PATTERNS)


def _base_ref(root: str) -> str | None:
    head = _git(root, 'rev-parse', '--verify', '-q', 'HEAD')
    if not head:
        return None
    head = head.strip()
    for candidate in ('main', 'master', 'origin/main', 'origin/master'):
        merge_base = _git(root, 'merge-base', 'HEAD', candidate)
        if merge_base and merge_base.strip() != head:
            return merge_base.strip()
    return head


def _git(root: str, *args: str) -> str | None:
    try:
        result = subprocess.run(['git', *args], cwd=root, capture_output=True,
                                text=True, timeout=20, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def _tree(root: str) -> dict:
    files = {}
    for directory, dirnames, names in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in langs.SKIP_DIRS]
        for name in names:
            full = os.path.join(directory, name)
            text = _read(full)
            if text is not None:
                files[os.path.relpath(full, root).replace(os.sep, '/')] = text
    return files


def _read(path: str) -> str | None:
    try:
        if os.path.getsize(path) > _MAX_FILE_BYTES:
            return None
        with open(path, 'r', encoding='utf-8') as source:
            return source.read()
    except (OSError, UnicodeDecodeError):
        return None

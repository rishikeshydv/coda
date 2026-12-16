#!/usr/bin/env python3
"""Runs every check a change must pass before it counts as done.

One command, one verdict, so a person or a coding agent never has to guess
what "done" means here:

    python3 scripts/verify.py

Steps: the test suite, a check that every relative link in the Markdown files
resolves, and `claude plugin validate .` when the `claude` CLI is installed.
Exits 0 only if every step that ran passed.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SKIP_DIRS = frozenset({'.git', '.serena', '.pytest_cache', 'tests',
                        'node_modules', '__pycache__'})
_LINK = re.compile(r'\]\(([^)\s]+)\)')
_FENCE = re.compile(r'^\s*(?:```|~~~)')


def _markdown_files(root: str) -> list[str]:
    """Returns every Markdown file under `root`, skipping tool directories."""
    found = []
    for directory, subdirs, names in os.walk(root):
        subdirs[:] = [d for d in subdirs if d not in _SKIP_DIRS]
        found.extend(os.path.join(directory, n) for n in names
                     if n.endswith('.md'))
    return sorted(found)


def broken_links(root: str) -> list[str]:
    """Finds relative Markdown links that point at nothing.

    Args:
      root: Repository root.

    Returns:
      One "file: target" line per broken link. Web links, in-page anchors and
      links inside code blocks are not checked.
    """
    problems = []
    for path in _markdown_files(root):
        in_fence = False
        with open(path, encoding='utf-8') as md_file:
            for line in md_file:
                if _FENCE.match(line):
                    in_fence = not in_fence
                    continue
                if in_fence:
                    continue
                for target in _LINK.findall(line):
                    if target.startswith(('http', '#', 'mailto:')):
                        continue
                    file_part = target.split('#')[0]
                    full = os.path.join(os.path.dirname(path), file_part)
                    if file_part and not os.path.exists(full):
                        problems.append(
                            f'{os.path.relpath(path, root)}: {target}')
    return problems


def _run(name: str, argv: list[str]) -> bool:
    print(f'== {name}: {" ".join(argv)}', flush=True)
    result = subprocess.run(argv, cwd=_ROOT, check=False)
    return result.returncode == 0


def main() -> int:
    """Runs all steps and returns the process exit code."""
    results = {}
    results['tests'] = _run('tests', [
        sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider',
        '--color=no'])

    print('== links: relative Markdown links resolve', flush=True)
    problems = broken_links(_ROOT)
    for problem in problems:
        print(f'  BROKEN {problem}')
    results['links'] = not problems

    if shutil.which('claude'):
        results['plugin'] = _run('plugin', ['claude', 'plugin', 'validate',
                                            '.'])
    else:
        print('== plugin: skipped (the `claude` CLI is not installed)')

    print()
    for name, passed in results.items():
        print(f'{"PASS" if passed else "FAIL"}  {name}')
    return 0 if all(results.values()) else 1


if __name__ == '__main__':
    sys.exit(main())

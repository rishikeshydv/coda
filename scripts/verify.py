#!/usr/bin/env python3
"""Runs every check a change must pass before it counts as done.

One command, one verdict, so a person or a coding agent never has to guess
what "done" means here:

    python3 scripts/verify.py                    # the repository is healthy
    python3 scripts/verify.py --task tasks/X.md  # ... and the task is done

Steps: the test suite, a check that every relative link in the Markdown files
resolves, `claude plugin validate .` when the `claude` CLI is installed, and,
with `--task`, Coda's own check of the task's "Done looks like" lines against
the repository. The last line is `RESULT: DONE` or `RESULT: NOT DONE`, and the
exit code is 0 only for DONE.
"""

from __future__ import annotations

import argparse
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
_ACTIVE = 'CODA_VERIFY_ACTIVE'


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


def check_task(root: str, task_path: str) -> tuple[bool, str]:
    """Checks a task file against the repository using Coda's own checks.

    Args:
      root: Repository root.
      task_path: The task file.

    Returns:
      (done, report): whether the task is done, and the text to show.
    """
    if root not in sys.path:
        sys.path.insert(0, root)
    from coda import taskcheck  # Imported here so the other steps need no Coda.
    try:
        items = taskcheck.load_task(task_path)
    except OSError as error:
        return False, f'cannot read the task file: {error}'
    evaluation = taskcheck.evaluate(items, root)
    # The combined RESULT line at the end of main() replaces this one.
    lines = taskcheck.report(evaluation).splitlines()
    return evaluation.done, '\n'.join(
        line for line in lines if not line.startswith('RESULT:'))


def _run(name: str, argv: list[str]) -> bool:
    print(f'== {name}: {" ".join(argv)}', flush=True)
    result = subprocess.run(argv, cwd=_ROOT, check=False)
    return result.returncode == 0


def main(argv: list[str] | None = None) -> int:
    """Runs all steps and returns the process exit code."""
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--task', help='also check this task file is done')
    args = parser.parse_args(argv)

    if os.environ.get(_ACTIVE):
        # A task line that runs this script would otherwise recurse forever.
        print('verify: skipped, already running inside a verify')
        return 0
    os.environ[_ACTIVE] = '1'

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

    if args.task:
        print(f'== task: {args.task}', flush=True)
        done, report = check_task(_ROOT, args.task)
        print(report)
        results['task'] = done

    print()
    for name, passed in results.items():
        print(f'{"PASS" if passed else "FAIL"}  {name}')
    everything = all(results.values())
    print('RESULT: DONE' if everything else 'RESULT: NOT DONE')
    return 0 if everything else 1


if __name__ == '__main__':
    sys.exit(main())

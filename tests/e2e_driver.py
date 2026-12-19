"""Drives the real hook through a simulated agent session.

Used by tests/test_loop.py and by `python3 tests/e2e_driver.py` (which prints
the transcript committed as docs/DEMO.md). The "agent" is simulated: it
claims "done", and between stops this module writes the files a real agent
would have written. Everything else (plan lookup, extraction, checks,
reporting, round counting) is the real code, reached through bin/coda-hook.
"""

from __future__ import annotations

import datetime
import json
import os
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOK = os.path.join(ROOT, 'bin', 'coda-hook')

PLAN = """\
# Slugs

## Steps
- Add `slugify()` to `text.py` and use it in `app.py`
- Add `test_slugify` in `tests/test_text.py`
- Run `python -m pytest -q` and confirm it passes
"""
CLAIM = "I've implemented slugify and added the tests. All tests pass."

TEXT_PY = "def slugify(text):\n    return '-'.join(text.lower().split())\n"
TEST_PY = ("from text import slugify\n\n\ndef test_slugify():\n"
           "    assert slugify('A B') == 'a-b'\n")
APP_PY = ("from text import slugify\n\n\ndef url(title):\n"
          "    return '/' + slugify(title)\n")


class Scenario:
    """A scratch repo, a plan, a transcript and a Coda home."""

    def __init__(self, base: str | None = None, session_id: str = 'demo-1'):
        self.base = base or tempfile.mkdtemp(prefix='coda-e2e-')
        self.repo = os.path.join(self.base, 'repo')
        self.claude = os.path.join(self.base, 'claude')
        self.home = os.path.join(self.base, 'home')
        self.session_id = session_id
        os.makedirs(self.repo)
        self.write('pytest.ini', '[pytest]\npythonpath = .\n')
        start = time.time() - 600
        plan = os.path.join(self.claude, 'plans', 'slugs.md')
        os.makedirs(os.path.dirname(plan))
        with open(plan, 'w') as plan_file:
            plan_file.write(PLAN)
        os.utime(plan, (start + 60, start + 60))
        self.transcript = os.path.join(self.base, 'transcript.jsonl')
        stamp = datetime.datetime.fromtimestamp(
            start, datetime.timezone.utc).isoformat()
        with open(self.transcript, 'w') as transcript:
            transcript.write(json.dumps(
                {'type': 'user', 'timestamp': stamp,
                 'message': {'role': 'user', 'content': 'plan it'}}) + '\n')
            transcript.write(json.dumps(
                {'type': 'assistant', 'message': {'content': [
                    {'type': 'tool_use', 'name': 'ExitPlanMode',
                     'input': {'planFilePath': plan}}]}}) + '\n')

    def write(self, relative: str, text: str) -> None:
        path = os.path.join(self.repo, relative)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as out:
            out.write(text)

    def stop(self, message: str = CLAIM, env: dict | None = None):
        """Sends one Stop event through bin/coda-hook."""
        payload = json.dumps({
            'session_id': self.session_id, 'cwd': self.repo,
            'transcript_path': self.transcript, 'hook_event_name': 'Stop',
            'stop_hook_active': False, 'last_assistant_message': message})
        full_env = {**os.environ, 'CODA_HOME': self.home,
                    'CODA_CLAUDE_DIR': self.claude, **(env or {})}
        for name in ('CODA_DEBUG', 'CODA_ENFORCE_TIMING'):
            full_env.pop(name, None)
        start = time.perf_counter()
        result = subprocess.run([HOOK], input=payload, text=True,
                                capture_output=True, env=full_env,
                                timeout=120, check=False)
        result.elapsed = time.perf_counter() - start
        return result


def _show(label: str, result, scrub: str = '') -> None:
    print(f'\n### {label}')
    print(f'exit code: {result.returncode}')
    if result.stdout:
        data = json.loads(result.stdout)
        if 'systemMessage' in data:
            shown = '\n'.join('    ' + line for line in
                              data['systemMessage'].splitlines())
            print(f'\nShown to the person:\n{shown}')
        if 'reason' in data:
            print('\nSent back to the agent:')
            for line in data['reason'].splitlines():
                print(f'    {line.replace(scrub, "<scratch>")}')
    else:
        print('(no output at all)')


def main() -> None:
    scenario = Scenario()
    print('# Coda end-to-end demo (simulated agent, real hook)\n')
    print('Plan the session approved:\n')
    for line in PLAN.splitlines():
        print(f'    {line}')
    print(f'\nThe agent says: "{CLAIM}"')
    print('The repository contains only pytest.ini. Nothing was built.')

    scrub = scenario.base
    _show('Round 1: the agent claims done with nothing built',
          scenario.stop(), scrub)

    scenario.write('text.py', TEXT_PY)
    scenario.write('tests/test_text.py', TEST_PY)
    print('\n--- the agent writes text.py and the test, but wires nothing in')
    _show('Round 2: the work exists, but slugify has no caller',
          scenario.stop(), scrub)

    scenario.write('app.py', APP_PY)
    print('\n--- the agent calls slugify from app.py')
    _show('Round 3: everything in the plan is now true', scenario.stop(),
          scrub)


if __name__ == '__main__':
    sys.exit(main())

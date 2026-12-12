"""The `coda` command line."""

from __future__ import annotations

import argparse
import os
import sys
import time

from coda import paths
from coda.adapters import claude_code
from coda.plan import resolver
from coda.plan.sources import plan_file
from coda.plan.sources import tickets as ticket_source


def _doctor(args: argparse.Namespace) -> int:
    """Reports what Coda would resolve for a session."""
    cwd = os.path.abspath(args.cwd)
    plans_dir, source = plan_file.plans_directory(cwd, paths.claude_dir())
    tracker, note = ticket_source.find_tracker(cwd)
    print(f'coda home:       {paths.coda_home()}')
    print(f'plans directory: {plans_dir}  (from {source})')
    print(f'  exists:        {os.path.isdir(plans_dir)}')
    print(f'tracker:         {tracker or "none"}  ({note})')

    event = claude_code.StopEvent(
        session_id=args.session_id or 'doctor', cwd=cwd,
        stop_hook_active=False, last_message='',
        transcript_path=args.transcript)
    resolution = resolver.resolve(event)
    plan = resolution.plan
    if plan:
        age = time.time() - plan.mtime
        print(f'plan:            {plan.path}')
        print(f'  bound by:      {plan.binding}  (modified {age / 60:.0f} min '
              f'ago, sha256 {plan.sha256[:12]})')
    else:
        print('plan:            none')
    print(f'tickets:         {len(resolution.tickets)} open for this branch')
    verdict = ('would check this session' if not resolution.empty
               else 'nothing to check: Coda stays silent')
    print(f'resolves to:     {verdict}')
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='coda')
    commands = parser.add_subparsers(dest='command', required=True)

    doctor = commands.add_parser('doctor', help='show what Coda would use')
    doctor.add_argument('--cwd', default=os.getcwd())
    doctor.add_argument('--session-id')
    doctor.add_argument('--transcript', help='transcript .jsonl of a session')
    doctor.set_defaults(func=_doctor)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Entry point for `coda`."""
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == '__main__':
    sys.exit(main())

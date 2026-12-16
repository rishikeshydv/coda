"""The `coda` command line."""

from __future__ import annotations

import argparse
import datetime
import glob
import json
import os
import shlex
import shutil
import sys
import time

from coda import config as config_module
from coda import engine
from coda import evalharness
from coda import extract
from coda import langs
from coda import model
from coda import paths
from coda import replay
from coda import runner
from coda.adapters import claude_code
from coda.adapters import cursor
from coda.extract import extractor
from coda.plan import resolver
from coda.plan.sources import plan_file
from coda.plan.sources import tickets as ticket_source


_LANGUAGE_TOOLS = {'rust': ('cargo',), 'go': ('go',),
                   'typescript': ('npm', 'tsc'), 'python': ('pytest',)}


def _doctor(args: argparse.Namespace) -> int:
    """Reports what Coda would resolve for a session."""
    cwd = os.path.abspath(args.cwd)
    plans_dir, source = plan_file.plans_directory(cwd, paths.claude_dir())
    tracker, note = ticket_source.find_tracker(cwd)
    detected = langs.detect_languages(cwd)
    config = config_module.load(cwd)
    tools = [t for language in detected for t in _LANGUAGE_TOOLS.get(
        language, ())]
    limits = ', '.join(
        f'{tool} {config.timeout_for_command(tool):g}s' for tool in tools)
    mode_note = ('observe and record; never blocks or prints'
                 if config.mode == 'shadow' else 'blocks and reports')
    budget_note = ('' if config.budget_explicit
                   else ' (grows with the slowest tool the plan names)')
    print(f'mode:            {config.mode}  ({mode_note})')
    print(f'languages:       {", ".join(detected) or "none detected"}')
    print(f'time limits:     {limits + "; " if limits else ""}'
          f'other checks {config.check_timeout:g}s each')
    print(f'session budget:  {config.budget_seconds:g}s{budget_note}, '
          f'{config.max_rounds} rounds')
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
    if resolution.empty:
        verdict = 'nothing to check: Coda stays silent'
    elif config.mode == 'shadow':
        verdict = ('would check this session, but only record the result '
                   '(shadow mode never blocks)')
    else:
        verdict = 'would check this session'
    print(f'resolves to:     {verdict}')
    return 0


def _extract(args: argparse.Namespace) -> int:
    """Prints the punchlist for a plan file as JSON."""
    try:
        with open(args.plan, 'r', encoding='utf-8') as plan:
            text = plan.read()
    except OSError as error:
        print(f'coda: cannot read {args.plan}: {error}', file=sys.stderr)
        return 1
    items = extractor.Extractor().extract(text, args.plan)
    print(json.dumps([item.to_dict() for item in items], indent=2))
    return 0


def _check(args: argparse.Namespace) -> int:
    """Runs the full pipeline against the working tree and prints verdicts."""
    cwd = os.path.abspath(args.cwd)
    config = config_module.load(cwd)
    config.sensitivity = config.sensitivity or args.sensitivity
    if args.plan:
        try:
            with open(args.plan, 'r', encoding='utf-8') as plan:
                items = extractor.Extractor().extract(plan.read(), args.plan)
        except OSError as error:
            print(f'coda: cannot read {args.plan}: {error}', file=sys.stderr)
            return 1
    else:
        event = claude_code.StopEvent(
            args.session_id or 'check', cwd, False, '',
            transcript_path=args.transcript)
        resolution = resolver.resolve(event)
        if resolution.empty:
            print('Nothing to check: no plan or tickets resolved. '
                  '(Try `coda doctor`, or pass --plan FILE.)')
            return 0
        items = extract.punchlist_for(resolution)
    context = model.CheckContext(root=cwd, config=config)
    verdicts = engine.run_checks(items, context)
    by_id = {verdict.item_id: verdict for verdict in verdicts}
    blocking = 0
    for item in items:
        verdict = by_id[item.id]
        marker = verdict.status
        if verdict.status == 'unmet':
            if item.confidence == 'explicit':
                blocking += 1
            else:
                marker = 'unmet (warning: inferred, never blocks)'
        print(f'[{marker}] {item.id} {item.text}')
        if verdict.observed:
            print(f'    {verdict.observed}')
        print(f'    {item.source_ref}')
    print(f'\n{blocking} blocking item(s).')
    return 1 if blocking else 0


_PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _install(args: argparse.Namespace) -> int:
    """Registers the Stop hook for hosts other than the Claude Code plugin."""
    hook = os.path.join(_PLUGIN_ROOT, 'bin', 'coda-hook')
    project = os.path.abspath(args.project)
    try:
        changed = cursor.install(project, hook)
    except cursor.SettingsError as error:
        print(f'coda: {error}', file=sys.stderr)
        return 1
    print(f'{"Registered" if changed else "Already registered"}: Stop hook '
          f'in {os.path.join(project, ".claude", "settings.json")}')
    return 0


def _uninstall(args: argparse.Namespace) -> int:
    project = os.path.abspath(args.project)
    try:
        changed = cursor.uninstall(project)
    except cursor.SettingsError as error:
        print(f'coda: {error}', file=sys.stderr)
        return 1
    print('Removed the Coda hook.' if changed else 'Nothing to remove.')
    return 0


def _purge(args: argparse.Namespace) -> int:
    """Deletes Coda's state directory (session records and logs)."""
    home = paths.coda_home()
    if not os.path.isdir(home):
        print(f'Nothing to remove: {home} does not exist.')
        return 0
    if not args.yes:
        print(f'This deletes {home} (session records, logs). '
              'Re-run with --yes to confirm.')
        return 1
    shutil.rmtree(home)
    print(f'Removed {home}.')
    return 0


_OUTCOME_LABELS = {'shadow-block': 'would BLOCK (shadow)',
                   'silent': 'SILENT', 'block': 'BLOCK',
                   'release': 'RELEASE'}


def _log(args: argparse.Namespace) -> int:
    """Shows what Coda did in each recorded session, in plain terms."""
    home = args.home or paths.coda_home()
    files = sorted(glob.glob(os.path.join(home, 'sessions', '*.json')),
                   key=os.path.getmtime)
    if not files:
        print(f'No sessions recorded under {home}.')
        return 0
    for path in files:
        try:
            with open(path, 'r', encoding='utf-8') as record_file:
                record = json.load(record_file)
        except (OSError, ValueError):
            continue
        plan = record.get('plan') or {}
        print(f'session {record.get("session_id", "?")}')
        print(f'  repo:   {record.get("cwd") or "?"}')
        print(f'  plan:   {os.path.basename(plan.get("path", "")) or "none"}'
              f'  (found by: {plan.get("binding", "?")})')
        history = record.get('history', [])
        shadow_blocks = sum(1 for e in history
                            if e['outcome'] == 'shadow-block')
        if history and all(e.get('mode') == 'shadow' for e in history):
            print(f'  shadow: nothing was sent to the agent; Coda would '
                  f'have blocked {shadow_blocks} of {len(history)} claims')
        else:
            print(f'  rounds: {record.get("rounds", 0)} sent back, '
                  f'{record.get("spent_seconds", 0):.1f}s of checking, '
                  f'{"RELEASED" if record.get("released") else "still active"}')
        for entry in history:
            when = datetime.datetime.fromtimestamp(entry['at']).strftime(
                '%H:%M:%S')
            counts = ', '.join(f'{n} {s}' for s, n in
                               sorted(entry['counts'].items()))
            label = _OUTCOME_LABELS.get(entry['outcome'],
                                        entry['outcome'].upper())
            print(f'  {when}  claim -> {label:22s} '
                  f'{entry["items"]} items ({counts}) in '
                  f'{entry["seconds"]}s')
            for blocker in entry['blockers']:
                print(f'      [{blocker["id"]}] {blocker["text"]}')
                print(f'          {blocker["observed"]}')
        print()
    return 0


def _replay(args: argparse.Namespace) -> int:
    """Measures the false-done rate on past sessions, locally."""
    try:
        seconds = replay.parse_since(args.since)
    except ValueError as error:
        print(f'coda: {error}', file=sys.stderr)
        return 1
    projects = args.projects_dir or replay.default_projects_dir()
    summary = replay.replay(projects, seconds)
    print(replay.render(summary, details=args.details))
    return 0


def _eval(args: argparse.Namespace) -> int:
    """Runs the gaming corpus and prints the report."""
    if not os.path.isdir(args.corpus):
        print(f'coda: no such corpus directory: {args.corpus}',
              file=sys.stderr)
        return 1
    results = evalharness.run_corpus(args.corpus)
    print(evalharness.render_markdown(results) if args.markdown
          else evalharness.render_text(results))
    return 0


def _run(args: argparse.Namespace) -> int:
    """Runs an agent on a task until Coda's checks pass, or attempts run out."""
    cwd = os.path.abspath(args.cwd)
    if not os.path.isfile(args.task):
        print(f'coda: no such task file: {args.task}', file=sys.stderr)
        return 1
    problem = runner.unwritable_reason(cwd)
    if problem:
        print(f'coda: {problem}', file=sys.stderr)
        return 1
    if args.agent_cmd:
        template = shlex.split(args.agent_cmd)

        def make_command(prompt: str) -> list[str]:
            return runner.custom_command(template, prompt)
    else:
        def make_command(prompt: str) -> list[str]:
            return runner.claude_command(prompt, args.budget_usd)
    if args.dry_run:
        print(' '.join(shlex.quote(part) for part in make_command(
            runner.build_prompt(runner.display_path(args.task, cwd), cwd,
                                []))))
        return 0
    result = runner.run_task(
        args.task, cwd, make_command, max_attempts=args.max_attempts,
        attempt_timeout=args.attempt_timeout,
        on_event=lambda message: print(f'coda run: {message}', flush=True))
    print(runner.summary(result))
    if result.attempts:
        print(f'Agent output saved in {runner.save_logs(result, "run")}')
    return {'complete': 0, 'incomplete': 1, 'nothing-to-check': 1,
            'agent-failed': 3}[result.status]


def build_parser() -> argparse.ArgumentParser:
    """Builds the `coda` argument parser with all of its subcommands."""
    parser = argparse.ArgumentParser(prog='coda')
    commands = parser.add_subparsers(dest='command', required=True)

    check = commands.add_parser(
        'check', help='check the working tree against the plan, no hook')
    check.add_argument('--cwd', default=os.getcwd())
    check.add_argument('--plan', help='a plan file (default: resolve one)')
    check.add_argument('--session-id')
    check.add_argument('--transcript')
    check.add_argument('--sensitivity', action='store_true',
                       help='also run the slow mutation checker')
    check.set_defaults(func=_check)

    install = commands.add_parser(
        'install', help='register the hook for a project (Cursor)')
    install.add_argument('--host', choices=['cursor'], default='cursor')
    install.add_argument('--project', default=os.getcwd())
    install.set_defaults(func=_install)

    uninstall = commands.add_parser(
        'uninstall', help='remove the hook added by `coda install`')
    uninstall.add_argument('--host', choices=['cursor'], default='cursor')
    uninstall.add_argument('--project', default=os.getcwd())
    uninstall.set_defaults(func=_uninstall)

    purge = commands.add_parser('purge', help='delete Coda\'s state directory')
    purge.add_argument('--yes', action='store_true')
    purge.set_defaults(func=_purge)

    log = commands.add_parser(
        'log', help='show what Coda did in each recorded session')
    log.add_argument('--home', help='Coda state directory (default ~/.coda)')
    log.set_defaults(func=_log)

    replay = commands.add_parser(
        'replay', help='measure your false-done rate on past sessions')
    replay.add_argument('--since', default='30d', help='e.g. 30d, 12h, 2w')
    replay.add_argument('--projects-dir',
                        help='default: ~/.claude/projects')
    replay.add_argument('--details', action='store_true',
                        help='list flagged sessions and their unmet items')
    replay.set_defaults(func=_replay)

    eval_ = commands.add_parser('eval', help='run the gaming corpus')
    eval_.add_argument('--corpus', default='tests/gaming')
    eval_.add_argument('--report', action='store_true',
                       help='print the report (the default)')
    eval_.add_argument('--markdown', action='store_true')
    eval_.set_defaults(func=_eval)

    run = commands.add_parser(
        'run', help='run a coding agent on a task until the checks pass')
    run.add_argument('task', help='task file, e.g. tasks/0001-java-reader.md')
    run.add_argument('--cwd', default='.',
                     help='repository the agent works in (use a scratch copy '
                          'or a branch: the agent runs commands unprompted)')
    run.add_argument('--agent-cmd',
                     help='command for another agent; the prompt is added as '
                          'its last argument (default: Claude Code)')
    run.add_argument('--max-attempts', type=int,
                     default=runner.DEFAULT_MAX_ATTEMPTS)
    run.add_argument('--attempt-timeout', type=float,
                     default=runner.DEFAULT_ATTEMPT_TIMEOUT,
                     help='seconds one attempt may run')
    run.add_argument('--budget-usd', type=float,
                     help='spend cap per attempt (Claude Code only)')
    run.add_argument('--dry-run', action='store_true',
                     help='print the agent command and stop')
    run.set_defaults(func=_run)

    extract = commands.add_parser('extract', help='print a plan\'s punchlist')
    extract.add_argument('plan')
    extract.set_defaults(func=_extract)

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

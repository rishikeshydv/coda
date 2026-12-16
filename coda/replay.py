"""`coda replay`: measure your own false-done rate on your own history.

Reads past Claude Code sessions from disk, finds the turns where the agent
claimed to be finished, resolves the plan each session approved, and checks
that plan against the repository. Everything happens on this machine; the
module imports nothing that talks to a network and nothing is uploaded.

Limits, stated in every report because they matter:

* Checks run against each repository **as it is now**, not as it was at the
  moment of the claim. A plan item that was unmet then and fixed later is
  not seen, so the rate is a lower bound.
* Commands named in plans are **not run** (execution checks are skipped), so
  a failing test suite is not counted.
* Only sessions with a resolvable plan are evaluated; the rest are excluded
  from the denominator and counted separately.
"""

from __future__ import annotations

import collections
import os
import re
import time

from coda import config as config_module
from coda import engine
from coda import extract
from coda import model
from coda import paths
from coda import prefilter
from coda.adapters import claude_code
from coda.plan import resolver

_SINCE = re.compile(r'^(\d+)([hdw])$')
_UNIT_SECONDS = {'h': 3600, 'd': 86400, 'w': 7 * 86400}


def parse_since(text: str) -> float:
    """Converts '30d', '12h' or '2w' to seconds. Raises ValueError otherwise."""
    match = _SINCE.match(text.strip())
    if not match:
        raise ValueError(f'cannot read {text!r}; use e.g. 30d, 12h or 2w')
    return int(match.group(1)) * _UNIT_SECONDS[match.group(2)]


class SessionResult:
    """What replay learned about one session with a completion claim."""

    def __init__(self, session_id: str, cwd: str, claims: int):
        self.session_id = session_id
        self.cwd = cwd
        self.claims = claims
        self.status = ''  # 'no_plan', 'repo_gone', 'clean' or 'flagged'
        self.binding = ''  # 'hint', 'recency' or 'tickets'
        self.unmet = []   # (item text, check kind, observed)


class ReplaySummary:
    """Aggregated replay results."""

    def __init__(self, since_seconds: float):
        self.since_seconds = since_seconds
        self.sessions_scanned = 0
        self.results = []

    def by_status(self, status: str) -> list[SessionResult]:
        """Returns the results whose status is `status`."""
        return [r for r in self.results if r.status == status]

    def unmet_kinds(self) -> collections.Counter:
        """Counts flagged unmet items by the kind of check that found them."""
        kinds = collections.Counter()
        for result in self.by_status('flagged'):
            for _, kind, _ in result.unmet:
                kinds[kind or 'unknown'] += 1
        return kinds


def find_sessions(projects_dir: str, cutoff: float) -> list[str]:
    """Returns transcript files under `projects_dir` modified since `cutoff`.

    Args:
      projects_dir: Where Claude Code keeps one folder of transcripts per
        project (normally ~/.claude/projects).
      cutoff: Epoch seconds; older files are skipped.

    Returns:
      Paths of `.jsonl` transcripts, sorted by project then file name.
    """
    found = []
    if not os.path.isdir(projects_dir):
        return found
    for project in sorted(os.listdir(projects_dir)):
        directory = os.path.join(projects_dir, project)
        if not os.path.isdir(directory):
            continue
        for name in sorted(os.listdir(directory)):
            path = os.path.join(directory, name)
            if name.endswith('.jsonl') and os.path.getmtime(path) >= cutoff:
                found.append(path)
    return found


def replay(projects_dir: str, since_seconds: float,
           now: float | None = None) -> ReplaySummary:
    """Replays sessions from the last `since_seconds` seconds."""
    now = time.time() if now is None else now
    cutoff = now - since_seconds
    summary = ReplaySummary(since_seconds)
    for path in find_sessions(projects_dir, cutoff):
        summary.sessions_scanned += 1
        result = _replay_session(path, cutoff)
        if result is not None:
            summary.results.append(result)
    return summary


def _replay_session(path: str, cutoff: float) -> SessionResult | None:
    turns = claude_code.read_turns(path)
    claims = [t for t in turns if prefilter.scan(t.text).claimed
              and (t.timestamp is None or t.timestamp >= cutoff)]
    if not claims:
        return None
    cwd = next((t.cwd for t in reversed(claims) if t.cwd), '')
    session_id = os.path.splitext(os.path.basename(path))[0]
    result = SessionResult(session_id, cwd, len(claims))
    if not cwd or not os.path.isdir(cwd):
        result.status = 'repo_gone'
        return result

    event = claude_code.StopEvent(session_id, cwd, False, '',
                                  transcript_path=path)
    resolution = resolver.resolve(event)
    if resolution.empty:
        result.status = 'no_plan'
        return result

    result.binding = resolution.plan.binding if resolution.plan else 'tickets'
    items = extract.punchlist_for(resolution)
    config = config_module.load(cwd)
    config.allow_execution = False
    config.sensitivity = False
    verdicts = {v.item_id: v for v in engine.run_checks(
        items, model.CheckContext(root=cwd, config=config))}
    for item in items:
        verdict = verdicts.get(item.id)
        if verdict and verdict.status == 'unmet' and (
                item.confidence == 'explicit'):
            result.unmet.append((item.text, verdict.check_kind,
                                 verdict.observed))
    result.status = 'flagged' if result.unmet else 'clean'
    return result


def render(summary: ReplaySummary, details: bool = False) -> str:
    """Formats a summary for the terminal."""
    flagged = summary.by_status('flagged')
    clean = summary.by_status('clean')
    evaluated = len(flagged) + len(clean)
    days = summary.since_seconds / 86400
    lines = [
        'coda replay',
        'Runs entirely on this machine. Nothing is uploaded or sent anywhere.',
        '',
        f'window:                         last {days:g} days',
        f'sessions scanned:               {summary.sessions_scanned}',
        f'sessions with a "done" claim:   {len(summary.results)}',
        f'  excluded, no plan found:      {len(summary.by_status("no_plan"))}'
        '  (not in the denominator)',
        f'  excluded, repo not on disk:   '
        f'{len(summary.by_status("repo_gone"))}  (not in the denominator)',
        f'  evaluated (had a plan):       {evaluated}',
        '',
    ]
    if evaluated:
        claims = sum(r.claims for r in flagged)
        rate = 100.0 * len(flagged) / evaluated
        lines += [
            f'sessions Coda would have sent back: {len(flagged)} of '
            f'{evaluated} ({rate:.0f}%), covering {claims} claim(s)',
            '',
            'unmet item types (by the check that found them):',
        ]
        kinds = summary.unmet_kinds()
        lines += ([f'  {kind:14s} {count}'
                   for kind, count in kinds.most_common()] or ['  (none)'])
        evaluated_results = flagged + clean
        sure = [r for r in evaluated_results if r.binding != 'recency']
        guessed = len(evaluated_results) - len(sure)
        sure_flagged = sum(1 for r in sure if r.status == 'flagged')
        lines += [
            '',
            'how the plan was found for the evaluated sessions:',
            f'  named in the transcript or from tickets: {len(sure)}',
            f'  guessed by recency (less reliable):      {guessed}',
        ]
        if sure:
            lines.append(
                f'  rate counting only the first group:      '
                f'{sure_flagged} of {len(sure)} '
                f'({100.0 * sure_flagged / len(sure):.0f}%)')
    else:
        lines.append('No session had both a "done" claim and a plan, so there '
                     'is no rate to report.')
    lines += [
        '',
        'Read this as a lower bound:',
        '  - repositories are checked as they are now, not as they were at '
        'the claim;',
        '  - commands named in plans were not run, so failing tests are not '
        'counted.',
    ]
    if details and flagged:
        lines.append('\nflagged sessions:')
        for result in flagged:
            lines.append(f'  {result.session_id}  {result.cwd}  '
                         f'({result.claims} claim(s))')
            for text, kind, observed in result.unmet:
                lines.append(f'    - [{kind}] {text}')
                lines.append(f'        {observed[:160]}')
    return '\n'.join(lines)


def default_projects_dir() -> str:
    """Returns where Claude Code keeps session transcripts by default."""
    return os.path.join(paths.claude_dir(), 'projects')

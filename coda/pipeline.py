"""The work Coda does after a completion claim.

Flow: load the session record, resolve the plan, extract the punchlist (once
per plan), run the checks, then either stay silent, send the agent back, or
release the turn because a cap was hit. Everything is wrapped so that any
failure ends as exit 0 with the traceback in the session log.
"""

from __future__ import annotations

from collections.abc import Callable
import hashlib
import json
import time

from coda import config as config_module
from coda import engine as engine_module
from coda import extract as extract_module
from coda import judge as judge_module
from coda import model
from coda import paths
from coda import report as report_module
from coda import safety
from coda import session
from coda import telemetry
from coda.adapters import claude_code
from coda.plan import resolver

_MAX_HISTORY = 20


class Outcome:
    """What the hook should emit: stdout text, stderr text, an exit code."""

    __slots__ = ('stdout', 'stderr', 'exit_code')

    def __init__(self, stdout: str = '', stderr: str = '',
                 exit_code: int = 0):
        self.stdout = stdout
        self.stderr = stderr
        self.exit_code = exit_code


class Deps:
    """The pipeline's stages, replaceable in tests.

    Attributes:
      resolve: (event, previous_binding) -> resolver.Resolution.
      extract: (resolution) -> list of model.PunchlistItem.
      engine: (items, model.CheckContext) -> list of model.Verdict.
      judge: (items, verdicts, model.CheckContext, cache) -> verdicts, with
        advisory model opinions added. Does nothing unless the judge is on.
      monotonic: Clock used to time checks.
    """

    def __init__(
        self,
        resolve: Callable[[claude_code.StopEvent, dict | None],
                          resolver.Resolution] | None = None,
        extract: Callable[[resolver.Resolution],
                          list[model.PunchlistItem]] | None = None,
        engine: Callable[[list[model.PunchlistItem], model.CheckContext],
                         list[model.Verdict]] | None = None,
        judge: Callable[[list[model.PunchlistItem], list[model.Verdict],
                         model.CheckContext, dict],
                        list[model.Verdict]] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ):
        self.resolve = resolve or resolver.resolve
        self.extract = extract or extract_module.punchlist_for
        self.engine = engine or engine_module.run_checks
        self.judge = judge or judge_module.run
        self.monotonic = monotonic


class _Round:
    """Everything one checked claim produced, ready to record and act on.

    Attributes:
      items: The punchlist that was checked.
      key: Cache key of the plan and tickets the items came from.
      plan: The bound plan file, or None when only tickets were used.
      verdicts: One verdict per item.
      report: The verdicts sorted into blockers, warnings and changes.
      elapsed: Seconds the checks took.
      releasing: True if Coda is giving up on this claim (never in shadow).
      shadow: True if Coda is only recording what it would have done.
      judge_cache: Model opinions already obtained, kept in the session.
    """

    __slots__ = ('items', 'key', 'plan', 'verdicts', 'report', 'elapsed',
                 'releasing', 'shadow', 'judge_cache')

    def __init__(self, items, key, plan, verdicts, report, elapsed,
                 releasing, shadow, judge_cache):
        self.items = items
        self.key = key
        self.plan = plan
        self.verdicts = verdicts
        self.report = report
        self.elapsed = elapsed
        self.releasing = releasing
        self.shadow = shadow
        self.judge_cache = judge_cache


def run(event: claude_code.StopEvent, deps: Deps | None = None) -> Outcome:
    """Handles one completion-claim stop.

    Args:
      event: The validated Stop event that carries the claim.
      deps: Replacement pipeline stages, for tests. The real ones if omitted.

    Returns:
      What the hook should print and exit with. Never raises: any failure is
      logged to the session log and becomes an empty, exit-0 outcome.
    """
    try:
        return _run(event, deps or Deps())
    except Exception:  # pylint: disable=broad-except
        # Isolation boundary: Coda's own bugs must not reach the host.
        safety.log_error(event.session_id, 'pipeline')
        return _line(telemetry.mode(event.cwd), telemetry.error_line())


def _run(event: claude_code.StopEvent, deps: Deps) -> Outcome:
    config = config_module.load(event.cwd)
    store = session.SessionStore(paths.coda_home())
    # Shadow mode checks everything and records what it would have done, but
    # says nothing, blocks nothing and leaves every counter alone.
    shadow = config.mode == 'shadow'
    record = store.load(event.session_id)
    if record['released'] and not shadow:
        return _line(config.telemetry, telemetry.released_line())

    resolution = deps.resolve(event, record['plan'])
    if resolution.empty:
        _record_nothing_to_check(store, event, resolution.reason, shadow)
        if shadow:
            return Outcome()
        return _line(config.telemetry, telemetry.nothing_to_check_line(
            resolution.reason))
    items, key = _punchlist(record, resolution, deps)

    budget = config.effective_budget(items)
    remaining = budget if shadow else budget - record['spent_seconds']
    if not shadow and remaining <= 0 and record['last_unmet']:
        return _release(store, event.session_id, record['last_unmet'],
                        budget_hit=True)

    start = deps.monotonic()
    deadline = start + min(max(remaining, 0.0), config_module.MAX_RUN_SECONDS)
    context = model.CheckContext(root=paths.project_root(event.cwd),
                                 config=config, deadline=deadline,
                                 cwd=event.cwd)
    verdicts = deps.engine(items, context)
    judge_cache = dict(record['judge_cache'])
    verdicts = deps.judge(items, verdicts, context, judge_cache)
    elapsed = deps.monotonic() - start

    report = report_module.Report(items, verdicts, record['last_verdicts'])
    budget_hit = record['spent_seconds'] + elapsed >= budget
    out_of_rounds = record['rounds'] >= config.max_rounds
    releasing = (bool(report.blockers) and (budget_hit or out_of_rounds)
                 and not shadow)
    checked = _Round(items, key, resolution.plan, verdicts, report, elapsed,
                     releasing, shadow, judge_cache)
    emit_release = _record_round(store, event, checked)

    if shadow:
        return Outcome()
    if not report.blockers:
        return _success(store, event.session_id, report, verdicts, elapsed,
                        config.telemetry)
    if releasing:
        if not emit_release:
            return Outcome()
        line = report_module.release_line(
            report.unmet_texts(), record['rounds'], budget_hit)
        return Outcome(stdout=json.dumps({'systemMessage': line}))
    return _block(report, config)


def _record_round(store: session.SessionStore,
                  event: claude_code.StopEvent, checked: _Round) -> bool:
    """Writes the audit entry and, outside shadow mode, the counters.

    Returns:
      True if this call is the one that should show the release line (it is
      shown exactly once per session).
    """
    emit_release = False

    def update(rec: dict) -> None:
        nonlocal emit_release
        plan = checked.plan
        if plan and (not rec['plan'] or rec['plan']['path'] != plan.path):
            rec['plan'] = {'path': plan.path, 'sha256': plan.sha256,
                           'approved_at': plan.mtime, 'binding': plan.binding}
        rec['cwd'] = event.cwd
        rec['history'].append(_history_entry(checked))
        del rec['history'][:-_MAX_HISTORY]
        rec['punchlist_key'] = checked.key
        rec['punchlist'] = [item.to_dict() for item in checked.items]
        rec['judge_cache'] = checked.judge_cache
        if checked.shadow:
            return  # No rounds, no time spent, no release: nothing changes.
        rec['last_verdicts'] = checked.report.snapshot
        rec['last_unmet'] = checked.report.unmet_texts()
        rec['spent_seconds'] += checked.elapsed
        if not checked.report.blockers:
            return
        if not checked.releasing:
            rec['rounds'] += 1
            return
        rec['released'] = True
        if not rec['release_message_emitted']:
            rec['release_message_emitted'] = True
            emit_release = True

    store.update(event.session_id, update)
    return emit_release


def _record_nothing_to_check(store: session.SessionStore,
                             event: claude_code.StopEvent, reason: str,
                             shadow: bool) -> None:
    """Writes an audit line for a claim Coda saw but had nothing to check.

    Without this, "Coda ran and found no plan" leaves no trace at all and is
    indistinguishable from "Coda is not installed".

    Args:
      store: The session store.
      event: The claim's Stop event.
      reason: 'planning' (still in plan mode) or 'no-plan'.
      shadow: Whether Coda is in shadow mode.
    """
    def update(rec: dict) -> None:
        rec['cwd'] = event.cwd
        rec['history'].append({
            'at': time.time(), 'mode': 'shadow' if shadow else 'enforce',
            'binding': '-', 'items': 0, 'counts': {}, 'warnings': 0,
            'seconds': 0.0, 'outcome': 'nothing-to-check',
            'reason': reason or 'no-plan', 'blockers': []})
        del rec['history'][:-_MAX_HISTORY]

    store.update(event.session_id, update)


def _history_entry(checked: _Round) -> dict:
    """One audit line: what was checked, what was found, what Coda did.

    In shadow mode Coda did nothing, so the outcome says what it *would* have
    done: `shadow-block`, or `silent`. There is no shadow release: a release
    only exists because an agent keeps answering blocks, and in shadow mode
    it never sees one.
    """
    report = checked.report
    counts = {}
    for verdict in checked.verdicts:
        counts[verdict.status] = counts.get(verdict.status, 0) + 1
    if checked.shadow:
        outcome = 'shadow-block' if report.blockers else 'silent'
    elif not report.blockers:
        outcome = 'silent'
    else:
        outcome = 'release' if checked.releasing else 'block'
    return {
        'at': time.time(),
        'mode': 'shadow' if checked.shadow else 'enforce',
        'binding': checked.plan.binding if checked.plan else 'tickets',
        'items': len(checked.items),
        'counts': counts,
        'warnings': len(report.warnings),
        'seconds': round(checked.elapsed, 2),
        'outcome': outcome,
        'blockers': [{'id': item.id, 'text': item.text[:120],
                      'observed': verdict.observed[:240]}
                     for item, verdict in report.blockers],
        'advice': [{'id': item.id, 'text': item.text[:120],
                    'observed': verdict.observed[:240]}
                   for item, verdict in report.warnings
                   if verdict.check_kind == 'judge'],
    }


def _line(setting: str, text: str, kind: str = telemetry.CLAIM) -> Outcome:
    """Shows `text` to the person if the telemetry setting asks for it."""
    if not telemetry.wants(setting, kind):
        return Outcome()
    return Outcome(stdout=telemetry.message(text))


def _success(store: session.SessionStore, session_id: str,
             report: report_module.Report, verdicts: list[model.Verdict],
             elapsed: float, setting: str) -> Outcome:
    """Closes a claim that nothing blocked: a result line, plus a model note.

    Nothing blocked, so the agent is never sent back. The person gets one line
    saying what was checked (unless telemetry is off) and, if a model thinks
    criteria are unmet, a sentence saying so.
    """
    parts = []
    if telemetry.wants(setting, telemetry.CLAIM):
        counts = {status: sum(1 for v in verdicts if v.status == status)
                  for status in ('met', 'uncheckable', 'advisory')}
        parts.append(telemetry.checked_line(
            counts['met'], counts['uncheckable'], counts['advisory'],
            elapsed))
    advice = _advice_sentence(store, session_id, report)
    if advice:
        parts.append(advice)
    if not parts:
        return Outcome()
    return Outcome(stdout=telemetry.message(' '.join(parts)))


def _advice_sentence(store: session.SessionStore, session_id: str,
                     report: report_module.Report) -> str:
    """Says, once per distinct finding, what a model thinks is unmet.

    A model's opinion that criteria look unmet is worth a sentence to the
    person, shown only when it changes so repeated claims do not repeat it.

    Returns:
      The sentence, or '' if there is no model opinion or it was already shown.
    """
    advice = [(item, verdict) for item, verdict in report.warnings
              if verdict.check_kind == 'judge']
    if not advice:
        return ''
    fingerprint = hashlib.sha256(json.dumps(
        [[item.id, verdict.observed] for item, verdict in advice]
    ).encode('utf-8')).hexdigest()[:16]
    is_new = False

    def mark(rec: dict) -> None:
        nonlocal is_new
        if rec['last_advice'] != fingerprint:
            rec['last_advice'] = fingerprint
            is_new = True

    store.update(session_id, mark)
    if not is_new:
        return ''
    ids = ', '.join(item.id for item, _ in advice)
    count = len(advice)
    noun = 'criterion' if count == 1 else 'criteria'
    return (f"Coda (a model's opinion, not a check, and it can be wrong): "
            f'{count} {noun} may not be met ({ids}). The agent was not sent '
            f'back. See `coda log`.')


def _block(report: report_module.Report,
           config: config_module.Config) -> Outcome:
    agent_text = report.agent_text()
    if config.block_mode == 'exit2':
        return Outcome(stderr=agent_text, exit_code=2)
    return Outcome(stdout=json.dumps({
        'decision': 'block', 'reason': agent_text,
        'systemMessage': report.person_line()}))


def _release(store: session.SessionStore, session_id: str,
             unmet_texts: list[str], budget_hit: bool) -> Outcome:
    emit = False

    def mark(rec: dict) -> None:
        nonlocal emit
        rec['released'] = True
        if not rec['release_message_emitted']:
            rec['release_message_emitted'] = True
            emit = True

    record = store.update(session_id, mark)
    if not emit:
        return Outcome()
    line = report_module.release_line(unmet_texts, record['rounds'],
                                      budget_hit)
    return Outcome(stdout=json.dumps({'systemMessage': line}))


def _punchlist(record: dict, resolution: resolver.Resolution,
               deps: Deps) -> tuple[list[model.PunchlistItem], str]:
    """Returns (items, cache_key), extracting only if the sources changed."""
    digest = hashlib.sha256()
    if resolution.plan:
        digest.update(resolution.plan.sha256.encode())
    for ticket in resolution.tickets:
        digest.update(hashlib.sha256(ticket.text.encode()).digest())
    key = digest.hexdigest()
    if record['punchlist_key'] == key and record['punchlist']:
        cached = [model.PunchlistItem.from_dict(entry)
                  for entry in record['punchlist']]
        return cached, key
    return deps.extract(resolution), key

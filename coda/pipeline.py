"""The work Coda does after a completion claim.

Flow: load the session record, resolve the plan, extract the punchlist (once
per plan), run the checks, then either stay silent, send the agent back, or
release the turn because a cap was hit. Everything is wrapped so that any
failure ends as exit 0 with the traceback in the session log.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import time

from coda import config as config_module
from coda import paths
from coda import report as report_module
from coda import safety
from coda.model import CheckContext, PunchlistItem
from coda.plan import resolver
from coda.session import SessionStore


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
      resolve: (event, previous_binding) -> coda.plan.resolver.Resolution.
      extract: (resolution) -> list of PunchlistItem.
      engine: (items, CheckContext) -> list of Verdict.
      monotonic: Clock used to time checks.
    """

    def __init__(self, resolve=None, extract=None, engine=None,
                 monotonic=time.monotonic):
        self.resolve = resolve or resolver.resolve
        self.extract = extract or _default_extract
        self.engine = engine or _default_engine
        self.monotonic = monotonic


def run(event, deps: Deps | None = None) -> Outcome:
    """Handles one completion-claim stop. Never raises."""
    try:
        return _run(event, deps or Deps())
    except Exception:  # pylint: disable=broad-except
        safety.log_error(event.session_id, 'pipeline')
        return Outcome()


def _run(event, deps: Deps) -> Outcome:
    config = config_module.load(event.cwd)
    store = SessionStore(paths.coda_home())
    session_id = event.session_id
    # Shadow mode checks everything and records what it would have done, but
    # says nothing, blocks nothing and leaves every counter alone.
    shadow = config.mode == 'shadow'
    record = store.load(session_id)
    if record['released'] and not shadow:
        return Outcome()

    resolution = deps.resolve(event, record['plan'])
    if resolution.empty:
        return Outcome()
    items, key = _punchlist(record, resolution, deps)

    budget = config.effective_budget(items)
    remaining = budget if shadow else budget - record['spent_seconds']
    if not shadow and remaining <= 0 and record['last_unmet']:
        return _release(store, session_id, record['last_unmet'], config,
                        budget_hit=True)

    start = deps.monotonic()
    context = CheckContext(
        root=event.cwd, config=config,
        deadline=start + min(max(remaining, 0.0), config_module.MAX_RUN_SECONDS))
    verdicts = deps.engine(items, context)
    elapsed = deps.monotonic() - start

    report = report_module.Report(items, verdicts, record['last_verdicts'])
    budget_hit = record['spent_seconds'] + elapsed >= budget
    out_of_rounds = record['rounds'] >= config.max_rounds
    releasing = (bool(report.blockers) and (budget_hit or out_of_rounds)
                 and not shadow)
    decision = {'emit_release': False}

    def persist(rec: dict) -> None:
        plan = resolution.plan
        if plan and (not rec['plan'] or rec['plan']['path'] != plan.path):
            rec['plan'] = {'path': plan.path, 'sha256': plan.sha256,
                           'approved_at': plan.mtime, 'binding': plan.binding}
        rec['cwd'] = event.cwd
        rec['history'].append(_history_entry(
            plan, items, verdicts, report, elapsed, releasing, shadow))
        del rec['history'][:-_MAX_HISTORY]
        rec['punchlist_key'] = key
        rec['punchlist'] = [item.to_dict() for item in items]
        if shadow:
            return  # No rounds, no time spent, no release: nothing changes.
        rec['last_verdicts'] = report.snapshot
        rec['last_unmet'] = report.unmet_texts()
        rec['spent_seconds'] += elapsed
        if not report.blockers:
            return
        if releasing:
            rec['released'] = True
            if not rec['release_message_emitted']:
                rec['release_message_emitted'] = True
                decision['emit_release'] = True
        else:
            rec['rounds'] += 1

    store.update(session_id, persist)

    if shadow or not report.blockers:
        return Outcome()
    if releasing:
        if decision['emit_release']:
            line = report_module.release_line(
                report.unmet_texts(), record['rounds'], budget_hit)
            return Outcome(stdout=json.dumps({'systemMessage': line}))
        return Outcome()
    return _block(report, config)


_MAX_HISTORY = 20


def _history_entry(plan, items, verdicts, report, elapsed, releasing,
                   shadow=False) -> dict:
    """One audit line: what was checked, what was found, what Coda did.

    In shadow mode Coda did nothing, so the outcome says what it *would* have
    done: `shadow-block`, or `silent`. There is no shadow release: a release
    only exists because an agent keeps answering blocks, and in shadow mode
    it never sees one.
    """
    counts = {}
    for verdict in verdicts:
        counts[verdict.status] = counts.get(verdict.status, 0) + 1
    if shadow:
        outcome = 'shadow-block' if report.blockers else 'silent'
    else:
        outcome = ('release' if releasing and report.blockers
                   else 'block' if report.blockers else 'silent')
    return {
        'at': time.time(),
        'mode': 'shadow' if shadow else 'enforce',
        'binding': plan.binding if plan else 'tickets',
        'items': len(items),
        'counts': counts,
        'warnings': len(report.warnings),
        'seconds': round(elapsed, 2),
        'outcome': outcome,
        'blockers': [{'id': item.id, 'text': item.text[:120],
                      'observed': verdict.observed[:240]}
                     for item, verdict in report.blockers],
    }


def _block(report, config) -> Outcome:
    agent_text = report.agent_text()
    if config.block_mode == 'exit2':
        return Outcome(stderr=agent_text, exit_code=2)
    return Outcome(stdout=json.dumps({
        'decision': 'block', 'reason': agent_text,
        'systemMessage': report.person_line()}))


def _release(store, session_id, unmet_texts, config, budget_hit) -> Outcome:
    state = {'emit': False}

    def mark(rec: dict) -> None:
        rec['released'] = True
        if not rec['release_message_emitted']:
            rec['release_message_emitted'] = True
            state['emit'] = True

    record = store.update(session_id, mark)
    if not state['emit']:
        return Outcome()
    line = report_module.release_line(unmet_texts, record['rounds'],
                                      budget_hit)
    return Outcome(stdout=json.dumps({'systemMessage': line}))


def _punchlist(record: dict, resolution, deps: Deps):
    """Returns (items, cache_key), extracting only if the sources changed."""
    digest = hashlib.sha256()
    if resolution.plan:
        digest.update(resolution.plan.sha256.encode())
    for ticket in resolution.tickets:
        digest.update(hashlib.sha256(ticket.text.encode()).digest())
    key = digest.hexdigest()
    if record['punchlist_key'] == key and record['punchlist']:
        return [PunchlistItem.from_dict(d) for d in record['punchlist']], key
    return deps.extract(resolution), key


def _default_extract(resolution) -> list:
    if importlib.util.find_spec('coda.extract') is None:
        return []
    from coda import extract
    return extract.punchlist_for(resolution)


def _default_engine(items, context) -> list:
    if importlib.util.find_spec('coda.engine') is None:
        return []
    from coda import engine
    return engine.run_checks(items, context)

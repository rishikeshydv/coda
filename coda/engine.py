"""Dispatches punchlist items to checkers and combines the results.

Checks run in parallel, cheapest kinds first. A checker that raises or
times out yields `error`, never `unmet`: Coda only sends the agent back for
things it has positively found to be missing.
"""

from __future__ import annotations

import threading
import time

from coda import checkers, safety
from coda.model import Verdict

_MAX_PARALLEL = 4
_POLL_SECONDS = 0.005
_MAX_OBSERVED = 900
_RANK = {'unmet': 0, 'error': 1, 'met': 2, 'uncheckable': 3, 'advisory': 4}


def run_checks(items: list, context) -> list:
    """Checks every item and returns one Verdict per item, in item order.

    Args:
      items: PunchlistItems to check.
      context: A CheckContext (root, config, deadline).

    Returns:
      Verdicts. An item with no checks is `uncheckable`. Checks that cannot
      start before the context deadline are reported as `error`.
    """
    jobs = []
    for order, item in enumerate(items):
        for check in item.checks:
            jobs.append((checkers.cost_rank(check.kind), order, item, check))
    jobs.sort(key=lambda job: (job[0], job[1]))
    results = _schedule(jobs, context)

    verdicts = []
    for item in items:
        if not item.checks:
            verdicts.append(Verdict(item.id, 'uncheckable',
                                    item.uncheckable_reason or '', ''))
            continue
        strict = bool(getattr(context.config, 'strict_reachability', False))
        verdicts.append(_combine(item, [
            (check.kind, *results[(item.id, index)],
             bool(check.params.get('advisory')) and not strict)
            for index, check in enumerate(item.checks)]))
    return verdicts


def _combine(item, outcomes: list) -> Verdict:
    """Merges one item's check outcomes into a single verdict.

    Each outcome is (kind, status, observed, advisory).

    unmet beats error beats met beats uncheckable, so an item is met if at
    least one check proved it and none disproved it; checks that merely
    could not decide do not change a met verdict.

    An *advisory* check (for instance "nothing calls this", when the plan
    only asked for the thing to exist) never makes an item unmet. If it found
    a problem and nothing else did, the verdict is `advisory`: worth saying,
    not worth blocking.
    """
    firm = [o for o in outcomes if not o[3]]
    advisory_unmet = [o for o in outcomes if o[3] and o[1] == 'unmet']
    if firm:
        verdict = _decide(item, firm)
        if advisory_unmet and verdict.status in ('met', 'uncheckable'):
            return _advisory(item, advisory_unmet)
        return verdict
    if advisory_unmet:
        return _advisory(item, advisory_unmet)
    return _decide(item, outcomes)


def _advisory(item, outcomes: list) -> Verdict:
    kind, _, text, _ = outcomes[0]
    return Verdict(item.id, 'advisory',
                   f'{kind}: {text} (the plan did not ask for this, so it '
                   'does not block)'[:_MAX_OBSERVED], kind)


def _decide(item, outcomes: list) -> Verdict:
    best = min(outcomes, key=lambda o: _RANK[o[1]])
    status = best[1]
    deciding, seen_kinds = [], set()
    for outcome in outcomes:  # One line per checker kind is enough evidence.
        if outcome[1] == status and outcome[0] not in seen_kinds:
            seen_kinds.add(outcome[0])
            deciding.append(outcome)
    observed = '; '.join(f'{kind}: {text}' for kind, _, text, _ in deciding)
    return Verdict(item.id, status, observed[:_MAX_OBSERVED], best[0])


def _schedule(jobs: list, context) -> dict:
    """Runs jobs with bounded parallelism and per-check timeouts."""
    results = {}
    pending = list(jobs)
    running = []  # (thread, box, started, job)
    while pending or running:
        now = time.monotonic()
        while pending and len(running) < _MAX_PARALLEL:
            job = pending.pop(0)
            if context.deadline is not None and now >= context.deadline:
                results[_key(job)] = ('error', 'time budget exhausted')
                continue
            box = {}
            thread = threading.Thread(target=_run_one,
                                      args=(job, context, box), daemon=True)
            thread.start()
            running.append((thread, box, time.monotonic(), job))
        still_running = []
        for thread, box, started, job in running:
            timeout = context.config.timeout_for_check(job[3])
            if not thread.is_alive():
                results[_key(job)] = box.get(
                    'result', ('error', 'checker produced no result'))
            elif time.monotonic() - started > timeout:
                results[_key(job)] = (
                    'error', f'timed out after {timeout:g}s (this tool\'s '
                    'limit; raise it under "timeouts" in .coda.json)')
            else:
                still_running.append((thread, box, started, job))
        running = still_running
        if running:
            time.sleep(_POLL_SECONDS)
    return results


def _key(job):
    _, _, item, check = job
    return (item.id, item.checks.index(check))


def _run_one(job, context, box: dict) -> None:
    _, _, item, check = job
    module = checkers.load(check.kind)
    if module is None:
        box['result'] = ('uncheckable', f'no {check.kind} checker available')
        return
    try:
        status, observed = module.check(check, item, context)
        if status not in _RANK:
            raise ValueError(f'checker returned status {status!r}')
        box['result'] = (status, str(observed))
    except Exception as error:  # pylint: disable=broad-except
        safety.log_error(None, f'{check.kind} checker')
        box['result'] = ('error', f'{type(error).__name__}: {error}')

"""Dispatches punchlist items to checkers and combines the results.

Checks run in parallel, cheapest kinds first. A checker that raises or
times out yields `error`, never `unmet`: Coda only sends the agent back for
things it has positively found to be missing.
"""

from __future__ import annotations

import threading
import time
from typing import NamedTuple

from coda import checkers
from coda import model
from coda import safety

_MAX_PARALLEL = 4
_POLL_SECONDS = 0.005
_MAX_OBSERVED = 900
_RANK = {'unmet': 0, 'error': 1, 'met': 2, 'uncheckable': 3, 'advisory': 4}


class _Job(NamedTuple):
    """One check of one item, waiting to run."""

    rank: int  # Cost rank of the checker kind: cheapest runs first.
    order: int  # Position of the item in the punchlist.
    item: model.PunchlistItem
    check: model.Check


class _Outcome(NamedTuple):
    """What one check found."""

    kind: str
    status: str
    observed: str
    advisory: bool  # An unmet advisory check never blocks.


def run_checks(items: list[model.PunchlistItem],
               context: model.CheckContext) -> list[model.Verdict]:
    """Checks every item and returns one verdict per item, in item order.

    Args:
      items: The punchlist to check.
      context: Where to check (repository root), the settings, and the
        deadline after which no new check may start.

    Returns:
      Verdicts. An item with no checks is `uncheckable`. Checks that cannot
      start before the context deadline are reported as `error`.
    """
    jobs = [_Job(checkers.cost_rank(check.kind), order, item, check)
            for order, item in enumerate(items) for check in item.checks]
    jobs.sort(key=lambda job: (job.rank, job.order))
    results = _schedule(jobs, context)
    strict = bool(getattr(context.config, 'strict_reachability', False))

    verdicts = []
    for item in items:
        if not item.checks:
            verdicts.append(model.Verdict(
                item.id, 'uncheckable', item.uncheckable_reason or '', ''))
            continue
        outcomes = []
        for index, check in enumerate(item.checks):
            status, observed = results[(item.id, index)]
            advisory = bool(check.params.get('advisory')) and not strict
            outcomes.append(_Outcome(check.kind, status, observed, advisory))
        verdicts.append(_combine(item, outcomes))
    return verdicts


def _combine(item: model.PunchlistItem,
             outcomes: list[_Outcome]) -> model.Verdict:
    """Merges one item's check outcomes into a single verdict.

    unmet beats error beats met beats uncheckable, so an item is met if at
    least one check proved it and none disproved it; checks that merely
    could not decide do not change a met verdict.

    An *advisory* check (for instance "nothing calls this", when the plan
    only asked for the thing to exist) never makes an item unmet. If it found
    a problem and nothing else did, the verdict is `advisory`: worth saying,
    not worth blocking.
    """
    firm = [outcome for outcome in outcomes if not outcome.advisory]
    advisory_unmet = [outcome for outcome in outcomes
                      if outcome.advisory and outcome.status == 'unmet']
    if firm:
        verdict = _decide(item, firm)
        if advisory_unmet and verdict.status in ('met', 'uncheckable'):
            return _advisory(item, advisory_unmet[0])
        return verdict
    if advisory_unmet:
        return _advisory(item, advisory_unmet[0])
    return _decide(item, outcomes)


def _advisory(item: model.PunchlistItem, outcome: _Outcome) -> model.Verdict:
    note = (f'{outcome.kind}: {outcome.observed} (the plan did not ask for '
            'this, so it does not block)')
    return model.Verdict(item.id, 'advisory', note[:_MAX_OBSERVED],
                         outcome.kind)


def _decide(item: model.PunchlistItem,
            outcomes: list[_Outcome]) -> model.Verdict:
    best = min(outcomes, key=lambda outcome: _RANK[outcome.status])
    deciding, seen_kinds = [], set()
    for outcome in outcomes:  # One line per checker kind is enough evidence.
        if outcome.status == best.status and outcome.kind not in seen_kinds:
            seen_kinds.add(outcome.kind)
            deciding.append(outcome)
    observed = '; '.join(f'{outcome.kind}: {outcome.observed}'
                         for outcome in deciding)
    return model.Verdict(item.id, best.status, observed[:_MAX_OBSERVED],
                         best.kind)


def _schedule(jobs: list[_Job],
              context: model.CheckContext) -> dict[tuple, tuple[str, str]]:
    """Runs jobs with bounded parallelism and per-check timeouts.

    Returns:
      A (status, observed) pair per (item id, check index).
    """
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
            timeout = context.config.timeout_for_check(job.check)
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


def _key(job: _Job) -> tuple[str, int]:
    return (job.item.id, job.item.checks.index(job.check))


def _run_one(job: _Job, context: model.CheckContext, box: dict) -> None:
    """Runs one check on a worker thread and leaves its result in `box`."""
    module = checkers.load(job.check.kind)
    if module is None:
        box['result'] = ('uncheckable',
                         f'no {job.check.kind} checker available')
        return
    try:
        status, observed = module.check(job.check, job.item, context)
        if status not in _RANK:
            raise ValueError(f'checker returned status {status!r}')
        box['result'] = (status, str(observed))
    except Exception as error:  # pylint: disable=broad-except
        # Isolation boundary: a crashing checker must not take the others
        # down with it, and is reported as `error`, never as `unmet`.
        safety.log_error(None, f'{job.check.kind} checker')
        box['result'] = ('error', f'{type(error).__name__}: {error}')

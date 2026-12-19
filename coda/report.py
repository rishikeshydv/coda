"""Turns verdicts into what the agent and the person are told.

Two outputs: a numbered list of unmet items with observed facts and source
references for the agent, and one sentence for the person. A later round
reports only what changed since the round before.
"""

from __future__ import annotations

import hashlib

from coda import summary

_MAX_TEXT = 100
_MAX_NAMED_IN_RELEASE = 5


def digest(observed: str) -> str:
    """Short stable fingerprint of an observation, to detect change."""
    return hashlib.sha1(observed.encode('utf-8', 'replace')).hexdigest()[:12]


class Report:
    """Verdicts sorted into what blocks, what only warns, what changed.

    Attributes:
      blockers: (item, verdict) pairs that are unmet and explicit.
      warnings: (item, verdict) pairs that are unmet but only derived.
      changed: blockers that are new or whose evidence changed this round.
      unchanged: blockers identical to the previous round.
      resolved: items unmet last round and not unmet now.
      snapshot: item id -> {'status', 'digest'}, to store for next round.
    """

    def __init__(self, items, verdicts, previous: dict):
        by_id = {verdict.item_id: verdict for verdict in verdicts}
        self.blockers, self.warnings = [], []
        self.snapshot = {}
        for item in items:
            verdict = by_id.get(item.id)
            if verdict is None:
                continue
            self.snapshot[item.id] = {'status': verdict.status,
                                      'digest': digest(verdict.observed)}
            if verdict.status == 'advisory':
                self.warnings.append((item, verdict))
                continue
            if verdict.status != 'unmet':
                continue
            if item.confidence == 'explicit':
                self.blockers.append((item, verdict))
            else:
                self.warnings.append((item, verdict))
        self.changed, self.unchanged = [], []
        for item, verdict in self.blockers:
            before = previous.get(item.id)
            if before and before.get('status') == 'unmet' and before.get(
                    'digest') == self.snapshot[item.id]['digest']:
                self.unchanged.append((item, verdict))
            else:
                self.changed.append((item, verdict))
        item_by_id = {item.id: item for item in items}
        self.resolved = [
            item_by_id[item_id] for item_id, before in previous.items()
            if before.get('status') == 'unmet' and item_id in item_by_id
            and self.snapshot.get(item_id, {}).get('status') != 'unmet']

    def unmet_texts(self) -> list:
        """Texts of every blocking item, for the release message."""
        return [item.text for item, _ in self.blockers]

    def agent_text(self) -> str:
        """The message sent back to the agent."""
        lines = ['Coda found work from the plan that is not done yet.']
        for number, (item, verdict) in enumerate(self.changed, start=1):
            lines.append(f'{number}. [{item.id}] {_clip(item.text)}')
            if verdict.observed:
                lines.append(f'   Observed: {_clip(verdict.observed, 300)}')
            lines.append(f'   Source: {item.source_ref}')
        if self.unchanged:
            ids = ', '.join(item.id for item, _ in self.unchanged)
            lines.append(f'Still unmet, unchanged since last round: {ids}.')
        if self.resolved:
            ids = ', '.join(item.id for item in self.resolved)
            lines.append(f'Now met: {ids}.')
        if self.warnings:
            lines.append('Also noticed (not blocking: inferred from the plan, '
                         'or something it did not ask for):')
            for item, verdict in self.warnings:
                lines.append(f'- [{item.id}] {_clip(item.text)}: '
                             f'{_clip(verdict.observed, 200)}')
        lines.append('Finish these, then stop again.')
        return '\n'.join(lines)

    def person_line(self) -> str:
        """The one sentence shown to the person when the agent is sent back."""
        names = summary.names([item.text for item, _ in self.blockers])
        return f'Coda sent the agent back. Still not done: {names}.'


def release_line(unmet_texts: list, rounds: int, budget_hit: bool) -> str:
    """The one line shown when Coda gives up and lets the agent stop."""
    named = [_clip(text, 60) for text in unmet_texts[:_MAX_NAMED_IN_RELEASE]]
    extra = len(unmet_texts) - len(named)
    if extra > 0:
        named.append(f'and {extra} more')
    why = 'its time budget ran out' if budget_hit else (
        f'it reached {rounds} rounds')
    what = '; '.join(named) if named else 'some plan items'
    return f'Coda stopped checking because {why}. Still unmet: {what}.'


def _clip(text: str, limit: int = _MAX_TEXT) -> str:
    text = ' '.join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + '…'

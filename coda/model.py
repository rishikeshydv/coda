"""Data shared by extraction, the check engine and the reporter."""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from coda import diff

if TYPE_CHECKING:  # config imports model for its own annotations.
    from coda import config as config_module

CONFIDENCES = ('explicit', 'derived')
STATUSES = ('met', 'unmet', 'error', 'uncheckable', 'advisory')


@dataclasses.dataclass
class Check:
    """One deterministic check to run for an item.

    Attributes:
      kind: 'artifact', 'execution', 'reachability' or 'sensitivity'.
      params: Checker-specific parameters (names, paths, a command).
    """

    kind: str
    params: dict = dataclasses.field(default_factory=dict)


@dataclasses.dataclass
class PunchlistItem:
    """One thing the plan or ticket said must be true.

    Attributes:
      id: Stable id within a punchlist, e.g. 'p3'.
      text: Verbatim text from the source.
      source_ref: 'path:line' of the plan file, or the ticket path/URL.
      confidence: 'explicit' if the source itself names what to check,
        'derived' if the check was inferred. Only explicit items block.
      checks: Checks to run. Empty means the item is uncheckable.
      uncheckable_reason: Why there are no checks, when there are none.
      ref: The number the person sees for this item: the plan's own
        numbering when it has one ('3', '2.1'), else its position in the
        plan. Empty until extraction assigns it.
      trusted: True if the item came from a plan the person approved in plan
        mode. Only such items may have chained commands or a local server
        run for them.
    """

    id: str
    text: str
    source_ref: str
    confidence: str = 'derived'
    checks: list[Check] = dataclasses.field(default_factory=list)
    uncheckable_reason: str | None = None
    ref: str = ''
    trusted: bool = False

    def to_dict(self) -> dict:
        """Returns a JSON-serializable form, for the session record."""
        return {
            'id': self.id, 'text': self.text, 'source_ref': self.source_ref,
            'confidence': self.confidence,
            'checks': [dataclasses.asdict(c) for c in self.checks],
            'uncheckable_reason': self.uncheckable_reason,
            'ref': self.ref, 'trusted': self.trusted,
        }

    @classmethod
    def from_dict(cls, data: dict) -> PunchlistItem:
        """Rebuilds an item from `to_dict` output (a named constructor)."""
        return cls(
            id=data['id'], text=data['text'], source_ref=data['source_ref'],
            confidence=data.get('confidence', 'derived'),
            checks=[Check(c['kind'], c.get('params', {}))
                    for c in data.get('checks', [])],
            uncheckable_reason=data.get('uncheckable_reason'),
            ref=data.get('ref', ''), trusted=bool(data.get('trusted')))


@dataclasses.dataclass
class Verdict:
    """The outcome of checking one item.

    Attributes:
      item_id: Id of the item.
      status: 'met', 'unmet', 'error' (the checker failed, not the work),
        'uncheckable', or 'advisory' (something worth saying that the plan
        did not ask for, such as "nothing calls this yet"; never blocks).
      observed: Short factual evidence (an exit code and output tail, a
        missing file, a caller count). Never a model's opinion.
      check_kind: Which checker produced the deciding result, or ''.
      opinion: A model's read on an item nothing else could prove: 'met',
        'unmet', 'unclear' or 'n/a' (an instruction with nothing to verify),
        or '' if none was asked. Advisory only; it never creates a block.
      evidence_verified: True if the model quoted text from a file and that
        text really is in the file. Recorded so its mistakes can be reviewed.
    """

    item_id: str
    status: str
    observed: str = ''
    check_kind: str = ''
    opinion: str = ''
    evidence_verified: bool = False

    def to_dict(self) -> dict:
        """Returns the verdict as a plain dict."""
        return dataclasses.asdict(self)


@dataclasses.dataclass
class CheckContext:
    """What a checker may use besides its own parameters.

    Attributes:
      root: Repository working tree.
      config: The settings for this run.
      deadline: time.monotonic() value after which no check may start, or
        None for no limit.
      changes: The working tree's changes, or None if not computed yet.
      cwd: The folder the agent was working in, which may be a package inside
        `root` (the project root). Plans name files from the root; commands
        usually run from here. None means the same as `root`.
      notes: Plain sentences checkers add for the person, such as "Coda
        couldn't ask Claude to read the changes (not logged in)".
    """

    root: str
    config: config_module.Config
    deadline: float | None = None
    changes: diff.ChangeSet | None = None
    cwd: str | None = None
    notes: list[str] = dataclasses.field(default_factory=list)

    def changeset(self) -> diff.ChangeSet:
        """Returns the working tree's ChangeSet, computed once on demand."""
        if self.changes is None:
            self.changes = diff.from_git(self.root)
        return self.changes

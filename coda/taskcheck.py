"""Checks a task file against the repository: is the task really done?

A coding agent that has been pointed at this repository calls this (through
`python3 scripts/verify.py --task TASK.md`) to find out whether it may stop.
Coda starts no agent and reads nothing the agent said; the only evidence is
the repository.

A task is done when every line under its "Done looks like" heading that names
a file, function or command is confirmed by a deterministic check. Lines that
name nothing checkable are listed so the author can reword them, but they
cannot hold a task open, because nobody could ever show them to be true.
"""

from __future__ import annotations

import dataclasses

from coda import config as config_module
from coda import engine
from coda import model
from coda.extract import extractor

_OBSERVED_LIMIT = 400


@dataclasses.dataclass
class Evaluation:
    """The repository checked against a task.

    Attributes:
      items: The task's punchlist.
      unmet: Items explicitly asked for and not true yet, with the evidence.
      errors: Items a checker could not decide (failed or timed out).
      unchecked: Items that name nothing Coda can check.
      met: How many items are confirmed.
    """

    items: list[model.PunchlistItem]
    unmet: list[tuple[model.PunchlistItem, model.Verdict]]
    errors: list[tuple[model.PunchlistItem, model.Verdict]]
    unchecked: list[model.PunchlistItem]
    met: int

    @property
    def checkable(self) -> bool:
        """True if at least one item can be checked."""
        return any(item.checks for item in self.items)

    @property
    def done(self) -> bool:
        """True when something was checked and nothing is unmet or undecided."""
        return self.checkable and not self.unmet and not self.errors


def load_task(task_path: str) -> list[model.PunchlistItem]:
    """Reads a task file and extracts its punchlist.

    Args:
      task_path: Path of the task file.

    Returns:
      The items, in document order.

    Raises:
      OSError: If the file cannot be read.
    """
    with open(task_path, 'r', encoding='utf-8') as task_file:
        text = task_file.read()
    return extractor.Extractor().extract(text, task_path)


def evaluate(items: list[model.PunchlistItem],
             root: str) -> Evaluation:
    """Checks the repository against a task's items.

    Args:
      items: The task's punchlist.
      root: The repository working tree.

    Returns:
      Which items are met, unmet or undecided. Only items the task asks for
      explicitly (a named file, symbol or command) count as unmet; inferred
      ones never hold a task open.
    """
    context = model.CheckContext(root=root, config=config_module.load(root))
    by_id = {v.item_id: v for v in engine.run_checks(items, context)}
    unmet, errors, unchecked, met = [], [], [], 0
    for item in items:
        verdict = by_id[item.id]
        if not item.checks:
            unchecked.append(item)
        elif verdict.status == 'met':
            met += 1
        elif verdict.status == 'unmet' and item.confidence == 'explicit':
            unmet.append((item, verdict))
        elif verdict.status == 'error':
            errors.append((item, verdict))
    return Evaluation(items, unmet, errors, unchecked, met)


def report(evaluation: Evaluation) -> str:
    """Formats an evaluation as the text an agent reads to decide what to do.

    Args:
      evaluation: The result of `evaluate`.

    Returns:
      Plain text ending in a `RESULT:` line, `DONE` or `NOT DONE`.
    """
    lines = []
    if not evaluation.checkable:
        lines.append(
            'No line in this task names a file, function or command that '
            'Coda can check. Reword the "Done looks like" lines as actions on '
            'named things, in backticks (see tasks/README.md).')
        lines.append('RESULT: NOT DONE (the task cannot be checked)')
        return '\n'.join(lines)
    for item, verdict in evaluation.unmet:
        lines.append(f'UNMET [{item.id}] {item.text}')
        if verdict.observed:
            lines.append(f'    found: {verdict.observed[:_OBSERVED_LIMIT]}')
    for item, verdict in evaluation.errors:
        lines.append(f'UNDECIDED [{item.id}] {item.text}')
        lines.append(f'    {verdict.observed[:_OBSERVED_LIMIT]}')
    for item in evaluation.unchecked:
        lines.append(f'NOT CHECKABLE [{item.id}] {item.text}')
        lines.append('    (nothing Coda can verify; make sure it is true '
                     'yourself, or reword it)')
    lines.append(f'{evaluation.met} item(s) confirmed, '
                 f'{len(evaluation.unmet)} unmet, '
                 f'{len(evaluation.errors)} undecided, '
                 f'{len(evaluation.unchecked)} not checkable.')
    lines.append('RESULT: DONE' if evaluation.done
                 else 'RESULT: NOT DONE (finish the UNMET and UNDECIDED '
                      'items, then run this again)')
    return '\n'.join(lines)

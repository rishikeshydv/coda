"""Turns a checked claim into a table the person can read at a glance.

The person reads this in the terminal after the agent says it is done. Every
item in the plan gets one row: its number (the plan's own where it has one),
what the plan asked, whether it is done, and how Coda knows (a check Coda ran,
or Claude's read of the code). A row that is not done, or that Coda could not
tell, says why on the line beneath. It never says "all done" unless that is
true.

The same text is saved in the session record, so `coda log` shows what was
shown.
"""

from __future__ import annotations

import re
import textwrap
from typing import NamedTuple

DONE = 'Done'
NOT_DONE = 'Not done'
UNSURE = "Couldn't tell"
NOT_APPLICABLE = 'n/a'

DEFAULT_WIDTH = 100
_MAX_LABEL_CHARS = 70
_MAX_LISTED = 3
_GAP = '  '

# (text found in the checker's own words, how to say it to a person).
_SKIPPED_PHRASES = (
    ('shell operator', "it chains commands (&& or pipes), which Coda doesn't "
                       'run here'),
    ('keeps running', "it starts a server, which Coda runs only for a plan "
                      'you approved'),
    ('destructive or networked', "it could change things or use the "
                                 "network, so Coda didn't run it"),
    ('changes state or uses the network', "it could change things or use the "
                                          "network, so Coda didn't run it"),
    ('network address', "it uses a network address, so Coda didn't run it"),
    ('no test command', "Coda couldn't tell how this project runs its tests"),
    ('disabled', 'running commands is turned off'),
    ('is public API', "it's public API, so no caller is expected"),
    ('not from a plan you approved', "it isn't from a plan you approved, so "
                                     "Coda didn't run it"),
)


class Row(NamedTuple):
    """One line of the table."""

    ref: str
    text: str
    status: str
    how: str
    note: str


def label(text: str) -> str:
    """Shortens an item's text to a recognisable, one-line name.

    Args:
      text: The item text, as written in the plan.

    Returns:
      The text on one line, without markdown emphasis or backticks, cut at a
      word boundary.
    """
    plain = _plain(text)
    if len(plain) <= _MAX_LABEL_CHARS:
        return plain.rstrip('.')
    cut = plain[:_MAX_LABEL_CHARS].rsplit(' ', 1)[0].rstrip(',;:. (')
    return cut + '...'


def names(texts: list[str]) -> str:
    """Joins item labels for a sentence, showing the first few."""
    shown = [label(text) for text in texts[:_MAX_LISTED]]
    more = len(texts) - len(shown)
    joined = '; '.join(shown)
    return f'{joined} (and {more} more)' if more > 0 else joined


def rows(items: list, verdicts: list) -> list[Row]:
    """Builds one table row per item that has a verdict.

    Args:
      items: The punchlist.
      verdicts: One verdict per item.

    Returns:
      The rows, in plan order.
    """
    by_id = {verdict.item_id: verdict for verdict in verdicts}
    return [_row(item, by_id[item.id]) for item in items
            if item.id in by_id]


def statuses(items: list, verdicts: list) -> dict[str, str]:
    """Returns {reference: status} so a later claim can tell what changed."""
    return {row.ref: row.status for row in rows(items, verdicts)}


def summarize(items: list, verdicts: list, elapsed: float,
              notes: list[str] | None = None,
              previous: dict[str, str] | None = None,
              width: int = DEFAULT_WIDTH) -> str:
    """Describes a claim that was checked and did not block.

    Args:
      items: The punchlist.
      verdicts: One verdict per item.
      elapsed: Seconds the checks took.
      notes: Extra sentences to add (for example, that Claude could not be
        asked).
      previous: The statuses shown for the previous claim in this session. If
        nothing changed, a single line says so instead of repeating the table.
      width: The width to fit the table into.

    Returns:
      The text to show.
    """
    table_rows = rows(items, verdicts)
    took = f' ({elapsed:.0f}s)' if elapsed >= 2 else ''
    if not table_rows:
        return '\n'.join(
            [f'Coda checked the work against the plan{took}.',
             'There was nothing in it that Coda could check.']
            + list(notes or []))
    counts = _counts(table_rows)
    if previous is not None and previous == statuses(items, verdicts):
        return '\n'.join(
            [f'Coda checked again{took}: nothing changed since the last '
             f'check. {_footer(counts, len(table_rows))}']
            + list(notes or []))
    lines = [f'Coda checked the work against the plan{took}.']
    lines.extend(_table(table_rows, width))
    lines.append(_footer(counts, len(table_rows)))
    lines.extend(notes or [])
    return '\n'.join(lines)


def _row(item, verdict) -> Row:
    ref = item.ref or item.id
    text = _plain(item.text)
    opinion = getattr(verdict, 'opinion', '')
    if opinion:
        status = {'met': DONE, 'unmet': NOT_DONE,
                  'n/a': NOT_APPLICABLE}.get(opinion, UNSURE)
        return Row(ref, text, status, 'Claude',
                   '' if opinion == 'met' else _opinion_why(verdict))
    if verdict.status == 'met':
        return Row(ref, text, DONE, 'checked', '')
    if verdict.status == 'advisory':
        return Row(ref, text, DONE, 'checked', _short(verdict.observed))
    if verdict.status == 'unmet':
        return Row(ref, text, UNSURE, '-',
                   f'looks missing ({_unmet_reason(item, verdict)}); not '
                   'confirmed')
    if verdict.status == 'error' or item.checks:
        return Row(ref, text, UNSURE, '-', _why_not(item, verdict))
    return Row(ref, text, UNSURE, '-',
               'nothing in it Coda can look up, and Claude was not asked')


def _counts(table_rows: list[Row]) -> dict[str, int]:
    counts = {DONE: 0, NOT_DONE: 0, UNSURE: 0, NOT_APPLICABLE: 0}
    for row in table_rows:
        counts[row.status] += 1
    return counts


def _footer(counts: dict[str, int], total: int) -> str:
    applicable = total - counts[NOT_APPLICABLE]
    parts = [f'{counts[DONE]} of {applicable} done']
    if counts[NOT_DONE]:
        parts.append(f'{counts[NOT_DONE]} not done')
    if counts[UNSURE]:
        parts.append(f"{counts[UNSURE]} couldn't be told")
    if counts[NOT_APPLICABLE]:
        parts.append(f'{counts[NOT_APPLICABLE]} not applicable')
    return ', '.join(parts) + '.'


def _table(table_rows: list[Row], width: int) -> list[str]:
    ref_width = max(len('#'), max(len(row.ref) for row in table_rows))
    status_width = max(len('Status'),
                       max(len(row.status) for row in table_rows))
    how_width = max(len(row.how) for row in table_rows)
    text_width = max(24, width - ref_width - status_width - how_width
                     - 3 * len(_GAP) - 2)
    head = _cells('#', 'What the plan asked', 'Status', 'How', ref_width,
                  text_width, status_width)
    lines = [head]
    for row in table_rows:
        lines.append(_cells(row.ref, _clip(row.text, text_width), row.status,
                            row.how, ref_width, text_width, status_width))
        if row.note:
            indent = ' ' * (2 + ref_width + len(_GAP))
            wrapped = textwrap.wrap(row.note, max(20, width - len(indent) - 3))
            for number, piece in enumerate(wrapped):
                lead = '-> ' if number == 0 else '   '
                lines.append(f'{indent}{lead}{piece}')
    return lines


def _cells(ref, text, status, how, ref_width, text_width, status_width) -> str:
    return '  ' + _GAP.join([ref.ljust(ref_width), text.ljust(text_width),
                             status.ljust(status_width), how]).rstrip()


def _clip(text: str, width: int) -> str:
    return text if len(text) <= width else text[:width - 3].rstrip() + '...'


def _plain(text: str) -> str:
    plain = re.sub(r'\*\*|__|`', '', ' '.join(text.split()))
    return re.sub(r'^[^\w(]+', '', plain)


def _opinion_why(verdict) -> str:
    reason = verdict.observed.split('. ', 1)[-1].rstrip('.')
    return reason or 'no reason given'


def _why_not(item, verdict) -> str:
    observed = verdict.observed
    timed_out = re.search(r'timed out after (\S+)', observed)
    if timed_out:
        return f'it timed out after {timed_out.group(1)}'
    not_found = re.search(r'command not found: (\S+)', observed)
    if not_found:
        return f"{not_found.group(1)} isn't installed"
    for needle, phrase in _SKIPPED_PHRASES:
        if needle in observed:
            return phrase
    return _short(observed) or 'it could not be verified'


def _unmet_reason(item, verdict) -> str:
    observed = verdict.observed
    missing = re.search(r'(\S+) does not exist', observed)
    if missing:
        return f"{missing.group(1)} isn't there"
    undefined = re.search(r'no definition of (\S+) in (\S+)', observed)
    if undefined:
        return f"{undefined.group(1)} isn't defined in {undefined.group(2)}"
    failed = re.search(r'exit=(\d+)', observed)
    if failed:
        return f'the command failed with exit code {failed.group(1)}'
    return _short(observed)


def _short(text: str) -> str:
    text = ' '.join(text.split())
    text = re.sub(r'^\w+: ', '', text)
    return text if len(text) <= 60 else text[:57].rsplit(' ', 1)[0] + '...'

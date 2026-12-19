"""Turns a checked claim into a few plain sentences for the person.

The person reads this in the terminal after the agent says it is done, so it
leads with what was confirmed, names each thing in the plan's own words, and
gives a reason for everything Coda did not or could not check. It never says
"all met" unless that is true, and it never shows item numbers or status codes.

The same text is saved in the session record, so `coda log` shows what was
shown.
"""

from __future__ import annotations

import re

_MAX_LABEL_CHARS = 70
_MAX_LISTED = 3

# (text found in the checker's own words, how to say it to a person).
_SKIPPED_PHRASES = (
    ('shell operator', "it chains commands (&& or pipes), which Coda doesn't "
                       'run'),
    ('keeps running', "it starts a server that never stops, so Coda didn't "
                      'run it'),
    ('destructive or networked', "it could change things or use the "
                                 "network, so Coda didn't run it"),
    ('changes state or uses the network', "it could change things or use the "
                                          "network, so Coda didn't run it"),
    ('network address', "it uses a network address, so Coda didn't run it"),
    ('no test command', "Coda couldn't tell how this project runs its tests"),
    ('disabled', 'running commands is turned off'),
    ('is public API', "it's public API, so no caller is expected"),
)


def label(text: str) -> str:
    """Shortens an item's text to a recognisable, one-line name.

    Args:
      text: The item text, as written in the plan.

    Returns:
      The text on one line, without markdown emphasis or backticks, cut at a
      word boundary.
    """
    plain = re.sub(r'\*\*|__|`', '', ' '.join(text.split()))
    plain = re.sub(r'^[^\w(]+', '', plain)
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


def summarize(items: list, verdicts: list, elapsed: float,
              notes: list[str] | None = None) -> str:
    """Describes a claim that was checked and did not block.

    Args:
      items: The punchlist.
      verdicts: One verdict per item.
      elapsed: Seconds the checks took.
      notes: Extra sentences to add (for example, that the model could not be
        asked).

    Returns:
      A few short lines of plain text.
    """
    by_id = {verdict.item_id: verdict for verdict in verdicts}
    met, off, noted, tried, prose = [], [], [], [], []
    liked, disliked, unsure = [], [], []
    for item in items:
        verdict = by_id.get(item.id)
        if verdict is None:
            continue
        opinion = getattr(verdict, 'opinion', '')
        if opinion:
            {'met': liked, 'unmet': disliked}.get(
                opinion, unsure).append((item, verdict))
        elif verdict.status == 'met':
            met.append(item)
        elif verdict.status == 'unmet':
            off.append((item, verdict))
        elif verdict.status == 'advisory':
            noted.append((item, verdict))
        elif not item.checks:
            prose.append(item)
        else:  # It had a check, but the check could not decide.
            tried.append((item, verdict))

    took = f' ({elapsed:.0f}s)' if elapsed >= 2 else ''
    lines = [f'Coda checked the work against the plan{took}.']
    if met:
        lines.append(f'Confirmed: {names([item.text for item in met])}.')
    if off:
        lines.append(
            f'Possibly not done: {_listed(off, _unmet_reason)}. Coda is '
            "only inferring that from the plan, so it didn't block.")
    if noted:
        lines.append('Worth a look, but not blocking: '
                     f'{_listed(noted, lambda item, v: _short(v.observed))}.')
    if tried:
        lines.append(f"Couldn't verify: {_listed(tried, _why_not)}.")
    if prose:
        lines.append(_prose_line(len(prose)))
    if liked or disliked or unsure:
        lines.append(_opinion_line(liked, disliked, len(unsure)))
    lines.extend(notes or [])
    if len(lines) == 1:
        lines.append('There was nothing in it that Coda could check.')
    return '\n'.join(lines)


def _listed(pairs: list, reason) -> str:
    shown = pairs[:_MAX_LISTED]
    parts = [f'{label(item.text)} ({reason(item, verdict)})'
             for item, verdict in shown]
    more = len(pairs) - len(shown)
    text = '; '.join(parts)
    return f'{text}; and {more} more' if more > 0 else text


def _prose_line(count: int) -> str:
    if count == 1:
        return ("Couldn't check 1 item: it describes code or behaviour, with "
                'nothing in it Coda can look up.')
    return (f"Couldn't check {count} items: they describe code or behaviour, "
            'with nothing in them Coda can look up.')


def _opinion_line(liked: list, disliked: list, unsure: int) -> str:
    reviewed = len(liked) + len(disliked) + unsure
    noun = 'item' if reviewed == 1 else 'items'
    verb = 'looks' if len(liked) == 1 else 'look'
    text = (f'Claude read the changes for {reviewed} descriptive {noun}: '
            f'{len(liked)} {verb} done')
    if unsure:
        text += f", and Claude couldn't tell for {unsure}"
    if disliked:
        listed = _listed(disliked, lambda item, v: _opinion_why(v))
        text += f". Doesn't look done: {listed}"
    return text + '.'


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

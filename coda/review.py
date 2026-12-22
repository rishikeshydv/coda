"""Lets a person mark Claude's reads right or wrong, and counts the mistakes.

Coda shows what Claude thinks of each plan item but never lets it block the
agent. Whether that could ever change is a question about evidence: how often
was Claude wrong? `coda review` lists what Claude said in recent sessions,
records a person's verdict on each (`--mark ID right|wrong`), and reports the
numbers. Nothing here changes what Coda does; it is a record to read.
"""

from __future__ import annotations

import glob
import json
import os

from coda import safety

LABELS_FILE = 'review-labels.json'
CLAIMS_NEEDED = 20
VALID_MARKS = ('right', 'wrong')


def collect(home: str) -> list[dict]:
    """Returns every recorded read by Claude, oldest first.

    Each entry has an `id` that `--mark` accepts, the session, the plan
    item's number and text, Claude's opinion, whether its evidence was found
    in the code, and what it said.
    """
    found = []
    paths = sorted(glob.glob(os.path.join(home, 'sessions', '*.json')),
                   key=os.path.getmtime)
    for path in paths:
        try:
            with open(path, 'r', encoding='utf-8') as source:
                record = json.load(source)
        except (OSError, ValueError):
            continue
        session = str(record.get('session_id', '?'))
        for entry in record.get('history', []):
            for review in entry.get('reviews', []):
                found.append({
                    'id': f'{session[:8]}.{int(entry.get("at", 0))}'
                          f'.{review.get("ref", "")}',
                    'session': session, 'at': entry.get('at', 0),
                    'claim': f'{session}:{entry.get("at", 0)}',
                    **{key: review.get(key) for key in
                       ('ref', 'text', 'opinion', 'verified', 'status',
                        'said')}})
    return found


def load_labels(home: str) -> dict[str, str]:
    """Returns {review id: 'right' | 'wrong'} as recorded so far."""
    try:
        with open(os.path.join(home, LABELS_FILE), 'r',
                  encoding='utf-8') as source:
            data = json.load(source)
    except (OSError, ValueError):
        return {}
    return {key: value for key, value in data.items()
            if value in VALID_MARKS} if isinstance(data, dict) else {}


def mark(home: str, review_id: str, verdict: str) -> bool:
    """Records that Claude's read `review_id` was right or wrong.

    Args:
      home: Coda's state folder.
      review_id: An id printed by `coda review`.
      verdict: 'right' or 'wrong'.

    Returns:
      False if the id is unknown or the verdict is not one of the two.
    """
    if verdict not in VALID_MARKS:
        return False
    if review_id not in {entry['id'] for entry in collect(home)}:
        return False
    labels = load_labels(home)
    labels[review_id] = verdict
    os.makedirs(home, exist_ok=True)
    target = os.path.join(home, LABELS_FILE)
    temporary = f'{target}.{os.getpid()}.tmp'
    try:
        with open(temporary, 'w', encoding='utf-8') as out:
            json.dump(labels, out, indent=1, sort_keys=True)
        os.replace(temporary, target)
    except OSError:
        safety.log_error(None, 'review')
        return False
    return True


def stats(reviews: list[dict], labels: dict[str, str]) -> dict:
    """Counts reads, how many carried real evidence, and how many were wrong.

    Returns:
      A dict with `reads`, `claims`, `verified`, `unverified`, `marked`,
      `wrong`, `wrong_rate` (None until something is marked) and
      `enough` (True once CLAIMS_NEEDED claims have been reviewed).
    """
    claims = {entry['claim'] for entry in reviews}
    marked = [entry for entry in reviews if entry['id'] in labels]
    wrong = [entry for entry in marked if labels[entry['id']] == 'wrong']
    verified = sum(1 for entry in reviews if entry.get('verified'))
    return {'reads': len(reviews), 'claims': len(claims),
            'verified': verified, 'unverified': len(reviews) - verified,
            'marked': len(marked), 'wrong': len(wrong),
            'wrong_rate': (len(wrong) / len(marked)) if marked else None,
            'enough': len(claims) >= CLAIMS_NEEDED}


def render(reviews: list[dict], labels: dict[str, str],
           limit: int = 30) -> str:
    """Plain text for `coda review`: recent reads, then the numbers."""
    if not reviews:
        return ('Claude has not read any plan items yet. Reads are recorded '
                'after a checked claim when the judge is on.')
    lines = []
    for entry in reviews[-limit:]:
        label = labels.get(entry['id'], 'not marked')
        proof = 'quote found' if entry.get('verified') else 'no proof'
        lines.append(f'{entry["id"]}  {entry.get("opinion") or "?"}, {proof}'
                     f'  [{label}]')
        lines.append(f'    {(entry.get("text") or "")[:90]}')
        lines.append(f'    {(entry.get("said") or "")[:160]}')
    numbers = stats(reviews, labels)
    lines.append('')
    lines.append(f'{numbers["reads"]} reads over {numbers["claims"]} claims; '
                 f'{numbers["verified"]} had a quote that was found in the '
                 f'code, {numbers["unverified"]} did not.')
    if numbers['marked']:
        lines.append(
            f'You marked {numbers["marked"]}: {numbers["wrong"]} wrong '
            f'({numbers["wrong_rate"]:.0%}).')
    else:
        lines.append('Nothing marked yet. Mark one with: coda review '
                     '--mark ID right|wrong')
    if numbers['enough']:
        lines.append('That is enough claims to judge how often Claude is '
                     'wrong. Coda still never lets it block.')
    else:
        lines.append(f'{numbers["claims"]} of {CLAIMS_NEEDED} claims '
                     'reviewed: not enough to say how often Claude is wrong.')
    return '\n'.join(lines)

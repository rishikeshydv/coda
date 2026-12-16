"""Punchlist extraction with an optional model and a rule-based fallback.

A model may appear here and nowhere else in Coda. Whatever it returns is
treated as untrusted: item text must be verbatim from the source, and every
check parameter must literally appear in that item's text. Anything that
fails validation is downgraded to `uncheckable`, so extraction can never
invent a check the source did not support.
"""

from __future__ import annotations

import hashlib

from coda import model
from coda.extract import rules

_CHECK_KINDS = ('artifact', 'execution', 'reachability', 'sensitivity')
_UNSUPPORTED = 'the model proposed a check the source text does not support'


class Extractor:
    """Extracts punchlists, caching by content hash.

    Attributes:
      model: Optional object with `extract(text) -> list[dict]`, where each
        dict has 'text', optional 'confidence' and optional 'checks' (a list
        of {'kind', 'params'}). Called at most once per distinct text.
      cache: Mapping of content hash to extracted item dicts. Pass the same
        dict across calls (or persist it) to avoid repeat model calls.
    """

    def __init__(self, model=None, cache: dict | None = None):
        self.model = model
        self.cache = cache if cache is not None else {}

    def extract(self, text: str, source: str, id_prefix: str = 'p') -> list:
        """Returns the punchlist for `text`, from cache if seen before."""
        key = hashlib.sha256(f'{source}\0{id_prefix}\0{text}'.encode()
                             ).hexdigest()
        if key in self.cache:
            return [model.PunchlistItem.from_dict(d) for d in self.cache[key]]
        items = self._extract_uncached(text, source, id_prefix)
        self.cache[key] = [item.to_dict() for item in items]
        return items

    def _extract_uncached(self, text, source, id_prefix) -> list:
        if self.model is not None:
            try:
                proposed = self.model.extract(text)
                items = _validate_model_items(proposed, text, source,
                                              id_prefix)
            except Exception:  # pylint: disable=broad-except
                items = None  # Degrade to rules; never fail.
            if items:
                return items
        return [validate_item(item)
                for item in rules.extract(text, source, id_prefix)]


def validate_item(item: model.PunchlistItem) -> model.PunchlistItem:
    """Drops checks whose parameters are not literally in the item text.

    An item left with no supported checks becomes `uncheckable`. This is the
    guard behind the "zero invented items" requirement.
    """
    supported = [c for c in item.checks if _supported(c, item.text)]
    if len(supported) != len(item.checks):
        item.confidence = 'derived'
    item.checks = supported
    if not supported:
        item.uncheckable_reason = item.uncheckable_reason or _UNSUPPORTED
    return item


def _supported(check: model.Check, text: str) -> bool:
    """True if the check's kind is known and its names appear in `text`."""
    if check.kind not in _CHECK_KINDS:
        return False
    dotted = text.replace('::', '.')  # `a::B` is normalized to `a.B`.
    for key in ('path', 'name', 'command', 'into'):
        value = check.params.get(key)
        if value is not None and (not isinstance(value, str) or (
                value not in text and value not in dotted)):
            return False
    return True


def _validate_model_items(proposed: list[dict], text: str, source: str,
                          id_prefix: str) -> list[model.PunchlistItem]:
    """Turns a model's proposed items into validated PunchlistItems.

    Items whose text is not verbatim from `text` are dropped.
    """
    items = []
    lines = text.splitlines()
    for candidate in proposed:
        item_text = candidate['text']
        if not isinstance(item_text, str) or item_text not in text:
            continue  # Not verbatim: drop it.
        line_number = next((number for number, line in enumerate(lines, 1)
                            if item_text in line), 1)
        item = model.PunchlistItem(
            id=f'{id_prefix}{len(items) + 1}', text=item_text,
            source_ref=f'{source}:{line_number}',
            confidence=candidate.get('confidence', 'derived'),
            checks=[model.Check(c['kind'], dict(c.get('params', {})))
                    for c in candidate.get('checks', [])])
        if item.confidence not in ('explicit', 'derived'):
            item.confidence = 'derived'
        if not item.checks:
            item.uncheckable_reason = 'no check proposed'
        items.append(validate_item(item))
    return items

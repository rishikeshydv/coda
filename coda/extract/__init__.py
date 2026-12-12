"""Turns a plan or ticket set into a punchlist."""

from __future__ import annotations

from coda.extract.extractor import Extractor, validate_item

__all__ = ['Extractor', 'punchlist_for', 'validate_item']


def punchlist_for(resolution, extractor: Extractor | None = None) -> list:
    """Builds the punchlist for a resolved plan and/or ticket set.

    Plan items are numbered p1, p2, ...; each ticket's items are t1.1,
    t1.2, ... so ids stay unique across sources.
    """
    extractor = extractor or Extractor()
    items = []
    if resolution.plan:
        items += extractor.extract(resolution.plan.text, resolution.plan.path)
    for number, ticket in enumerate(resolution.tickets, start=1):
        items += extractor.extract(ticket.text, ticket.path,
                                   id_prefix=f't{number}.')
    return items

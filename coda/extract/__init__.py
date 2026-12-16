"""Turns a plan or ticket set into a punchlist."""

from __future__ import annotations

from coda import model
from coda.extract import extractor as extractor_module
from coda.plan import resolver


def punchlist_for(
    resolution: resolver.Resolution,
    extractor: extractor_module.Extractor | None = None,
) -> list[model.PunchlistItem]:
    """Builds the punchlist for a resolved plan and/or ticket set.

    Plan items are numbered p1, p2, ...; each ticket's items are t1.1,
    t1.2, ... so ids stay unique across sources.

    Args:
      resolution: The plan and tickets a session is accountable for.
      extractor: The extractor to use. A rule-based one, with its own empty
        cache, if omitted.

    Returns:
      The items of the plan followed by the items of each ticket.
    """
    extractor = extractor or extractor_module.Extractor()
    items = []
    if resolution.plan:
        items += extractor.extract(resolution.plan.text, resolution.plan.path)
    for number, ticket in enumerate(resolution.tickets, start=1):
        items += extractor.extract(ticket.text, ticket.path,
                                   id_prefix=f't{number}.')
    return items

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
        approved = resolution.plan.binding == 'approved'
        for item in extractor.extract(resolution.plan.text,
                                      resolution.plan.path):
            item.trusted = approved
            items.append(item)
    for number, ticket in enumerate(resolution.tickets, start=1):
        for position, item in enumerate(
                extractor.extract(ticket.text, ticket.path,
                                  id_prefix=f't{number}.'), start=1):
            item.ref = f'{number}.{position}'
            items.append(item)
    if not resolution.tickets and resolution.plan:
        return items
    return _renumber_when_mixed(items, bool(resolution.plan))


def _renumber_when_mixed(items: list[model.PunchlistItem],
                         has_plan: bool) -> list[model.PunchlistItem]:
    """Keeps references unique when a plan and tickets are shown together."""
    if not has_plan:
        return items
    for position, item in enumerate(items, start=1):
        item.ref = str(position)
    return items

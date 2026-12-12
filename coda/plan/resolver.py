"""Resolves what a session was supposed to deliver: a plan or a ticket set."""

from __future__ import annotations

from coda import paths
from coda.adapters import claude_code
from coda.plan.sources import plan_file
from coda.plan.sources import tickets as ticket_source


class Resolution:
    """The work a session is accountable for.

    Attributes:
      plan: The bound plan file, or None.
      tickets: Open tickets for the session's branch (possibly empty).
      plans_dir: The plans directory that was searched.
      plans_dir_source: Where `plans_dir` came from.
      changed_after_approval: True if the plan file's content changed since
        Coda first recorded it.
    """

    __slots__ = ('plan', 'tickets', 'plans_dir', 'plans_dir_source',
                 'changed_after_approval')

    def __init__(self, plan, tickets, plans_dir, plans_dir_source,
                 changed_after_approval):
        self.plan = plan
        self.tickets = tickets
        self.plans_dir = plans_dir
        self.plans_dir_source = plans_dir_source
        self.changed_after_approval = changed_after_approval

    @property
    def empty(self) -> bool:
        """True when there is neither a plan nor tickets: Coda stays inert."""
        return self.plan is None and not self.tickets


def resolve(event: claude_code.StopEvent,
            previous_binding: dict | None = None) -> Resolution:
    """Finds the plan and tickets for the session behind `event`."""
    plans_dir, source = plan_file.plans_directory(event.cwd,
                                                  paths.claude_dir())
    hint = claude_code.plan_hint(event, plans_dir)
    plan = plan_file.resolve_plan(plans_dir, hint,
                                  claude_code.session_started_at(event))
    changed = bool(plan) and plan_file.changed_after_approval(
        previous_binding, plan)
    tickets = ticket_source.fetch_tickets(event.cwd) if event.cwd else []
    return Resolution(plan, tickets, plans_dir, source, changed)

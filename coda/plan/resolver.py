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
      reason: Why the resolution is empty: 'planning' (the session is still
        in plan mode, so any plan is only a proposal) or 'no-plan' (nothing
        was found). Empty string when there is something to check.
    """

    __slots__ = ('plan', 'tickets', 'plans_dir', 'plans_dir_source',
                 'changed_after_approval', 'reason')

    def __init__(self, plan, tickets, plans_dir, plans_dir_source,
                 changed_after_approval, reason=''):
        self.plan = plan
        self.tickets = tickets
        self.plans_dir = plans_dir
        self.plans_dir_source = plans_dir_source
        self.changed_after_approval = changed_after_approval
        self.reason = reason

    @property
    def empty(self) -> bool:
        """True when there is neither a plan nor tickets: Coda stays inert."""
        return self.plan is None and not self.tickets


def resolve(event: claude_code.StopEvent,
            previous_binding: dict | None = None) -> Resolution:
    """Finds the plan and tickets for the session behind `event`."""
    plans_dir, source = plan_file.plans_directory(event.cwd,
                                                  paths.claude_dir())
    signals = claude_code.read_plan_signals(event, plans_dir)
    if signals.planning or event.permission_mode == 'plan':
        # Still planning: whatever the agent wrote is a proposal. Checking it
        # as finished work would block the agent for not having done what it
        # was only asked to plan.
        return Resolution(None, [], plans_dir, source, False,
                          reason='planning')
    if signals.approved_text is not None:
        plan = plan_file.from_text(signals.approved_path,
                                   signals.approved_text, 'approved')
    else:
        plan = plan_file.resolve_plan(plans_dir, signals.hint,
                                      claude_code.session_started_at(event))
    changed = bool(plan) and plan_file.changed_after_approval(
        previous_binding, plan)
    refs = claude_code.read_ticket_refs(event)
    tickets = (ticket_source.load_files(refs.files)
               + ticket_source.from_issues(refs.issues))
    if not tickets and event.cwd:
        # Nothing the session was handed: fall back to guessing from the
        # branch name, as before.
        tickets = ticket_source.fetch_tickets(
            paths.project_root(event.cwd))
    resolution = Resolution(plan, tickets, plans_dir, source, changed)
    if resolution.empty:
        resolution.reason = 'no-plan'
    return resolution

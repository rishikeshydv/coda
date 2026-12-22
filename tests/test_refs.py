"""Tests for the number each plan item is shown under, and trust."""

from coda import extract
from coda.extract import rules
from coda.plan import resolver
from coda.plan.sources import plan_file
from coda.plan.sources import tickets as ticket_source


def _refs(text):
    return [item.ref for item in rules.extract(text, 'p.md')]


def test_a_plans_own_numbered_list_keeps_its_numbers():
    assert _refs('1. Add `a.py`\n2. Add `b.py`\n3. Add `c.py`\n') == [
        '1', '2', '3']


def test_numbers_under_a_numbered_heading_are_dotted():
    plan = ('## Phase 2: Build\n1. Add `a.py`\n2. Add `b.py`\n'
            '- Add `c.py`\n## Phase 3\n- Add `d.py`\n')
    assert _refs(plan) == ['2.1', '2.2', '2.3', '3.1']


def test_step_and_milestone_headings_count():
    plan = '## Step 4 - Wire it\n- Add `a.py`\n## Milestone 5\n- Add `b.py`\n'
    assert _refs(plan) == ['4.1', '5.1']


def test_a_letter_heading_gives_letter_numbers():
    plan = ('## A. Setup\n- Add `a.py`\n- Add `b.py`\n'
            '## B. Tests\n- Add `c.py`\n')
    assert _refs(plan) == ['A.1', 'A.2', 'B.1']


def test_plain_bullets_are_numbered_by_position():
    assert _refs('- Add `a.py`\n- Add `b.py`\n') == ['1', '2']


def test_two_lists_that_both_start_at_one_fall_back_to_positions():
    # Otherwise two different rows would both be called "1".
    plan = '## Alpha\n1. Add `a.py`\n## Beta\n1. Add `b.py`\n'
    assert _refs(plan) == ['1', '2']


def test_a_reference_always_points_at_exactly_one_row():
    plan = ('## Phase 1\n1. Add `a.py`\n- Add `b.py`\n## Phase 1\n'
            '1. Add `c.py`\n')
    refs = _refs(plan)
    assert len(set(refs)) == len(refs)


def _resolution(plan_binding=None, tickets=()):
    plan = None
    if plan_binding:
        plan = plan_file.from_text('/p.md', '- Add `a.py`\n- Add `b.py`\n',
                                   plan_binding)
    return resolver.Resolution(plan, list(tickets), '/plans', 'default', False)


def test_items_from_an_approved_plan_are_trusted():
    items = extract.punchlist_for(_resolution('approved'))
    assert [item.trusted for item in items] == [True, True]


def test_items_from_a_guessed_plan_are_not_trusted():
    for binding in ('hint', 'recency'):
        items = extract.punchlist_for(_resolution(binding))
        assert [item.trusted for item in items] == [False, False]


def test_ticket_items_are_never_trusted_and_are_numbered_by_ticket():
    tickets = [
        ticket_source.Ticket('t1.md',
                             '- [ ] Add `a.py`\n- [ ] Add `b.py`\n'),
        ticket_source.Ticket('t2.md', '- [ ] Add `c.py`\n')]
    items = extract.punchlist_for(_resolution(tickets=tickets))
    assert [item.ref for item in items] == ['1.1', '1.2', '2.1']
    assert not any(item.trusted for item in items)


def test_a_plan_and_tickets_together_are_numbered_without_clashes():
    tickets = [ticket_source.Ticket('t1.md', '- [ ] Add `c.py`\n')]
    items = extract.punchlist_for(_resolution('approved', tickets))
    refs = [item.ref for item in items]
    assert refs == ['1', '2', '3']
    assert [item.trusted for item in items] == [True, True, False]


def test_trust_and_reference_survive_the_session_record():
    items = extract.punchlist_for(_resolution('approved'))
    rebuilt = [type(item).from_dict(item.to_dict()) for item in items]
    assert [(i.ref, i.trusted) for i in rebuilt] == [('1', True), ('2', True)]

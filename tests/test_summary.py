"""Tests for the table shown after a checked claim.

The main case is a real session: a plan for a small CRUD API where some files
were confirmed, a chained lint command and a server command could not be run,
and one startup item only looked missing. The line used to say "checked 2
items, all met", which was false.
"""

import pytest

from coda import model
from coda import summary


def _item(item_id, ref, text, *kinds, trusted=False):
    return model.PunchlistItem(
        item_id, text, 'plan.md:1', ref=ref, trusted=trusted,
        checks=[model.Check(k, {}) for k in kinds])


def _verdict(item_id, status, observed='', kind='', opinion=''):
    return model.Verdict(item_id, status, observed, kind, opinion)


def _real_session():
    items = [
        _item('p1', '1', 'Write `config.py`, `database.py`, `models.py`',
              'artifact'),
        _item('p2', '2', 'Write `schemas.py` with validation constraints',
              'artifact'),
        _item('p3', '3', 'Tables created at startup via '
                         '`Base.metadata.create_all` in the app', 'artifact'),
        _item('p4', '4', '`uv run ruff check . && uv run ruff format --check`',
              'execution'),
        _item('p5', '5', 'Manual: `uv run uvicorn crud_api.main:app '
                         '--reload`, open http://127.0.0.1:8000/docs',
              'execution'),
        _item('p6', '6', '`TodoCreate`: title is 1-200 characters'),
        _item('p7', '7', 'Commit subjects imperative, about 65 characters'),
    ]
    verdicts = [
        _verdict('p1', 'met', 'ok', 'artifact'),
        _verdict('p2', 'met', 'ok', 'artifact'),
        _verdict('p3', 'unmet', 'artifact: no definition of '
                 'Base.metadata.create_all in main.py', 'artifact'),
        _verdict('p4', 'uncheckable', 'refused to run: contains a shell '
                 'operator (pipe, redirect, substitution)', 'execution'),
        _verdict('p5', 'uncheckable', 'refused to run: starts a server that '
                 'keeps running', 'execution'),
        _verdict('p6', 'uncheckable', 'model opinion (it can be wrong): this '
                 'looks done. schemas.py:12 has Field(min_length=1, '
                 'max_length=200)', 'judge', opinion='met'),
        _verdict('p7', 'uncheckable', 'model opinion (it can be wrong): it is '
                 'an instruction to the agent', 'judge', opinion='n/a'),
    ]
    return items, verdicts


def _lines(text):
    return text.splitlines()


def test_the_real_session_becomes_a_table_with_a_row_per_plan_item():
    items, verdicts = _real_session()
    lines = _lines(summary.summarize(items, verdicts, 47.0))
    assert lines[0] == 'Coda checked the work against the plan (47s).'
    assert lines[1].split() == ['#', 'What', 'the', 'plan', 'asked', 'Status',
                                'How']
    assert lines[2].split()[:4] == ['1', 'Write', 'config.py,', 'database.py,']
    assert lines[2].split()[-2:] == ['Done', 'checked']
    assert lines[3].split()[-2:] == ['Done', 'checked']


def test_every_row_is_present_in_plan_order_with_its_number():
    items, verdicts = _real_session()
    rows = summary.rows(items, verdicts)
    assert [row.ref for row in rows] == ['1', '2', '3', '4', '5', '6', '7']
    assert [row.status for row in rows] == [
        'Done', 'Done', "Couldn't tell", "Couldn't tell", "Couldn't tell",
        'Done', 'n/a']
    assert [row.how for row in rows] == [
        'checked', 'checked', '-', '-', '-', 'Claude', 'Claude']


def test_a_row_that_is_not_confirmed_says_why_on_the_line_beneath():
    items, verdicts = _real_session()
    text = summary.summarize(items, verdicts, 47.0)
    assert "Base.metadata.create_all isn't defined in main.py" in text
    assert 'not confirmed' in text
    assert 'it chains commands (&& or pipes)' in text
    assert ('it starts a server, which Coda runs only for a plan you '
            'approved') in text


def test_the_footer_does_not_count_instructions_as_things_to_do():
    items, verdicts = _real_session()
    footer = _lines(summary.summarize(items, verdicts, 1.0))[-1]
    assert footer == "3 of 6 done, 3 couldn't be told, 1 not applicable."


def test_it_never_says_all_done_when_it_is_not():
    items, verdicts = _real_session()
    text = summary.summarize(items, verdicts, 1.0)
    assert 'all met' not in text and 'all done' not in text


def test_no_internal_ids_backticks_or_status_codes_leak():
    items, verdicts = _real_session()
    text = summary.summarize(items, verdicts, 1.0)
    assert '`' not in text
    for code in ('uncheckable', 'advisory', 'p1', 'p2', 'explicit'):
        assert code not in text


def test_a_not_done_row_from_claude_carries_the_evidence():
    items = [_item('p1', '2.1', 'Titles are 1-200 characters')]
    verdicts = [_verdict(
        'p1', 'advisory', 'model opinion (it can be wrong): this does not '
        'look met. validators.py:3 uses 0 <= len(title)', 'judge',
        opinion='unmet')]
    lines = _lines(summary.summarize(items, verdicts, 3.0))
    assert lines[2].lstrip().startswith('2.1')
    assert 'Not done' in lines[2] and 'Claude' in lines[2]
    assert 'validators.py:3 uses 0 <= len(title)' in lines[3]


def test_a_note_is_shown_for_advisory_items_that_are_otherwise_done():
    items = [_item('p1', '1', 'Add `x()` to `x.py`', 'artifact')]
    verdicts = [_verdict('p1', 'advisory',
                         'reachability: nothing calls x yet', 'reachability')]
    text = summary.summarize(items, verdicts, 1.0)
    assert 'Done' in text and 'nothing calls x yet' in text


def test_a_long_description_is_cut_to_fit_the_width():
    long = 'Add ' + 'a very long description of the work ' * 8
    items = [_item('p1', '1', long, 'artifact')]
    lines = _lines(summary.summarize(items, [_verdict('p1', 'met')], 1.0,
                                     width=80))
    assert all(len(line) <= 80 for line in lines)
    assert '...' in lines[2]


def test_two_digit_and_dotted_numbers_line_up():
    items = [_item('p1', '2.1', 'First', 'artifact'),
             _item('p2', '10.12', 'Second', 'artifact')]
    verdicts = [_verdict('p1', 'met'), _verdict('p2', 'met')]
    lines = _lines(summary.summarize(items, verdicts, 1.0))
    assert lines[2].index('First') == lines[3].index('Second')


def test_a_claim_that_changed_nothing_is_one_line_not_a_second_table():
    items, verdicts = _real_session()
    state = summary.statuses(items, verdicts)
    text = summary.summarize(items, verdicts, 31.0, previous=state)
    assert text.startswith('Coda checked again (31s): nothing changed since '
                           'the last check.')
    assert len(_lines(text)) == 1


def test_a_claim_where_a_row_changed_shows_the_full_table_again():
    items, verdicts = _real_session()
    state = summary.statuses(items, verdicts)
    verdicts[2] = _verdict('p3', 'met', 'ok', 'artifact')
    text = summary.summarize(items, verdicts, 5.0, previous=state)
    assert text.startswith('Coda checked the work against the plan')
    assert len(_lines(text)) > 5


def test_the_first_claim_in_a_session_is_always_the_full_table():
    items, verdicts = _real_session()
    assert len(_lines(summary.summarize(items, verdicts, 1.0,
                                        previous=None))) > 5


def test_seconds_are_shown_only_when_they_matter():
    items = [_item('p1', '1', 'x', 'artifact')]
    verdicts = [_verdict('p1', 'met')]
    assert '(' not in summary.summarize(items, verdicts, 1.9).splitlines()[0]
    assert '(2s)' in summary.summarize(items, verdicts, 2.0).splitlines()[0]


def test_an_empty_punchlist_says_there_was_nothing_to_check():
    assert summary.summarize([], [], 0.0).splitlines()[-1] == (
        'There was nothing in it that Coda could check.')


def test_a_plan_item_with_nothing_to_look_up_says_so():
    items = [_item('p1', '1', 'Be careful')]
    text = summary.summarize(items, [_verdict('p1', 'uncheckable')], 1.0)
    assert "Couldn't tell" in text
    assert 'nothing in it Coda can look up' in text


def test_claude_could_not_decide_is_shown_as_couldnt_tell():
    items = [_item('p1', '1', 'Works on Windows')]
    verdicts = [_verdict('p1', 'uncheckable', 'model opinion (it can be '
                         'wrong): it could not tell. no Windows code',
                         'judge', opinion='unclear')]
    row = summary.rows(items, verdicts)[0]
    assert (row.status, row.how) == ("Couldn't tell", 'Claude')
    assert 'no Windows code' in row.note


def test_extra_notes_are_appended():
    items = [_item('p1', '1', 'Behaviour')]
    text = summary.summarize(
        items, [_verdict('p1', 'uncheckable')], 1.0,
        ["Coda couldn't ask Claude to read the code (not logged in)."])
    assert text.splitlines()[-1].startswith("Coda couldn't ask Claude")


@pytest.mark.parametrize('observed, expected', [
    ('artifact: a/b.py does not exist', "a/b.py isn't there"),
    ('artifact: no definition of run in a.py', "run isn't defined in a.py"),
    ('execution: pytest: exit=1; output tail: boom',
     'the command failed with exit code 1'),
])
def test_an_inferred_item_that_looks_missing_gets_a_human_reason(observed,
                                                                  expected):
    items = [_item('p1', '1', 'Add the thing', 'artifact')]
    text = summary.summarize(items, [_verdict('p1', 'unmet', observed)], 1.0)
    assert expected in text


@pytest.mark.parametrize('observed, phrase', [
    ('refused to run: starts a server that keeps running', 'starts a server'),
    ('refused to run: `rm` is destructive or networked', 'could change things'),
    ('no test command could be determined', 'how this project runs its tests'),
    ('command not found: uv', "uv isn't installed"),
    ('running commands is disabled in this mode', 'turned off'),
    ('refused to run: not from a plan you approved', "isn't from a plan you "
                                                    'approved'),
    ('timed out after 108s', 'it timed out after 108s'),
])
def test_why_something_could_not_be_run_is_in_plain_words(observed, phrase):
    items = [_item('p1', '1', 'Run it', 'execution')]
    text = summary.summarize(items, [_verdict('p1', 'uncheckable', observed)],
                             1.0)
    assert phrase in text


def test_labels_are_short_clean_and_cut_at_a_word():
    long = ('**Add** the `really_long_function_name()` helper to the module '
            'so that every caller of the old function can move over soon')
    shown = summary.label(long)
    assert len(shown) <= 74 and shown.endswith('...')
    assert '*' not in shown and '`' not in shown
    assert summary.label('- [ ] Do the thing.') == 'Do the thing'


def test_columns_line_up_even_when_every_status_is_short():
    items = [_item('p1', '1', 'Add a', 'artifact'),
             _item('p2', '2', 'Add b', 'artifact')]
    verdicts = [_verdict('p1', 'met'), _verdict('p2', 'met')]
    lines = _lines(summary.summarize(items, verdicts, 1.0))
    column = lines[1].index('How')
    assert lines[2].index('checked') == column
    assert lines[3].index('checked') == column

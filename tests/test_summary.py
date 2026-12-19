"""Tests for the plain-language summary shown after a checked claim.

The main case is a real session: a plan for a small todo API where two items
were confirmed, one inferred item looked unmet, a chained command was refused,
a server command timed out, and the rest were descriptions of code. The
summary used to say "checked 2 items, all met", which was false.
"""

import pytest

from coda import model
from coda import summary


def _item(item_id, text, *kinds):
    return model.PunchlistItem(
        item_id, text, 'plan.md:1', checks=[model.Check(k, {}) for k in kinds])


def _verdict(item_id, status, observed='', kind='', opinion=''):
    return model.Verdict(item_id, status, observed, kind, opinion)


def _real_session():
    items = [
        _item('p1', 'Follow the team Python project setup '
                    '(`python:create-project` skill): `uv init --package`',
              'artifact'),
        _item('p2', 'Code follows the `production-python` skill (Google '
                    'style, type hints).'),
        _item('p3', 'Use the `python:fastapi-dependencies` skills for how '
                    'the store is created'),
        _item('p6', '`TodoUpdate`: all fields optional (used for partial '
                    'update)', 'artifact'),
        _item('p8', '`uv run ruff check . && uv run mypy src`', 'execution'),
        _item('p9', '`uv run pytest`', 'execution'),
        _item('p10', '`uv run uvicorn todo_api.main:app --reload`, then open '
                     'the docs', 'execution'),
    ]
    verdicts = [
        _verdict('p1', 'unmet', 'artifact: src/todo_api/main.py does not '
                                'exist', 'artifact'),
        _verdict('p2', 'uncheckable'), _verdict('p3', 'uncheckable'),
        _verdict('p6', 'met', 'ok', 'artifact'),
        _verdict('p8', 'uncheckable', 'refused to run: contains a shell '
                 'operator (pipe, redirect, substitution)', 'execution'),
        _verdict('p9', 'met', 'exit=0', 'execution'),
        _verdict('p10', 'error', 'timed out after 108s', 'execution'),
    ]
    return items, verdicts


def test_the_real_session_is_told_truthfully():
    items, verdicts = _real_session()
    text = summary.summarize(items, verdicts, 108.0)
    lines = text.splitlines()
    assert lines[0] == 'Coda checked the work against the plan (108s).'
    assert lines[1] == ('Confirmed: TodoUpdate: all fields optional (used for '
                        'partial update); uv run pytest.')
    assert lines[2].startswith('Possibly not done: Follow the team Python '
                               'project setup')
    assert "src/todo_api/main.py isn't there" in lines[2]
    assert "only inferring that from the plan, so it didn't block" in lines[2]
    assert lines[3].startswith("Couldn't verify: ")
    assert "it chains commands (&& or pipes)" in lines[3]
    assert 'it timed out after 108s' in lines[3]
    assert lines[4] == ("Couldn't check 2 items: they describe code or "
                        'behaviour, with nothing in them Coda can look up.')
    assert 'all met' not in text


def test_no_item_numbers_or_backticks_leak_into_the_text():
    items, verdicts = _real_session()
    text = summary.summarize(items, verdicts, 1.0)
    assert '`' not in text
    assert not any(f'p{n}' in text.split() for n in range(1, 12))


def test_when_everything_is_confirmed_it_says_only_that():
    items = [_item('p1', 'Add `a()` to `a.py`', 'artifact'),
             _item('p2', 'Add `b()` to `b.py`', 'artifact')]
    verdicts = [_verdict('p1', 'met'), _verdict('p2', 'met')]
    text = summary.summarize(items, verdicts, 0.4)
    assert text == ('Coda checked the work against the plan.\n'
                    'Confirmed: Add a() to a.py; Add b() to b.py.')


def test_seconds_are_shown_only_when_they_matter():
    items = [_item('p1', 'x', 'artifact')]
    verdicts = [_verdict('p1', 'met')]
    assert '(' not in summary.summarize(items, verdicts, 1.9).splitlines()[0]
    assert '(2s)' in summary.summarize(items, verdicts, 2.0).splitlines()[0]


def test_a_long_list_shows_the_first_few_and_counts_the_rest():
    items = [_item(f'p{n}', f'Add thing {n}', 'artifact') for n in range(6)]
    verdicts = [_verdict(f'p{n}', 'met') for n in range(6)]
    line = summary.summarize(items, verdicts, 0.1).splitlines()[1]
    assert line == ('Confirmed: Add thing 0; Add thing 1; Add thing 2 '
                    '(and 3 more).')


def test_a_plan_with_nothing_checkable_says_so_plainly():
    items = [_item('p1', 'Be careful')]
    text = summary.summarize(items, [_verdict('p1', 'uncheckable')], 0.1)
    assert "Couldn't check 1 item: it describes code or behaviour" in text


def test_an_empty_punchlist_says_there_was_nothing_to_check():
    assert summary.summarize([], [], 0.0).splitlines()[-1] == (
        'There was nothing in it that Coda could check.')


def test_the_models_read_is_reported_in_plain_words():
    items = [_item(f'p{n}', f'Behaviour number {n}') for n in range(1, 6)]
    verdicts = [_verdict(f'p{n}', 'uncheckable', opinion='met')
                for n in range(1, 5)]
    verdicts.append(_verdict(
        'p5', 'advisory', 'model opinion (it can be wrong): this does not '
        'look met. created_at is never set.', 'judge', opinion='unmet'))
    text = summary.summarize(items, verdicts, 3.0)
    assert ('Claude read the changes for 5 descriptive items: 4 look done. '
            "Doesn't look done: Behaviour number 5 (created_at is never "
            'set).') in text
    assert "Couldn't check" not in text      # The model covered them all.


def test_an_item_the_model_could_not_decide_is_counted_not_hidden():
    items = [_item('p1', 'Behaviour one'), _item('p2', 'Behaviour two')]
    verdicts = [_verdict('p1', 'uncheckable', opinion='met'),
                _verdict('p2', 'uncheckable', opinion='unclear')]
    text = summary.summarize(items, verdicts, 1.0)
    assert "1 looks done, and Claude couldn't tell for 1" in text


def test_extra_notes_are_appended():
    items = [_item('p1', 'Behaviour')]
    text = summary.summarize(
        items, [_verdict('p1', 'uncheckable')], 1.0,
        ["Coda couldn't ask Claude to read the changes (not logged in)."])
    assert text.splitlines()[-1].startswith("Coda couldn't ask Claude")


@pytest.mark.parametrize('observed, expected', [
    ('artifact: a/b.py does not exist', "a/b.py isn't there"),
    ('artifact: no definition of run in a.py', "run isn't defined in a.py"),
    ('execution: pytest: exit=1; output tail: boom',
     'the command failed with exit code 1'),
])
def test_an_inferred_item_that_looks_unmet_gets_a_human_reason(observed,
                                                                expected):
    items = [_item('p1', 'Add the thing', 'artifact')]
    text = summary.summarize(items, [_verdict('p1', 'unmet', observed)], 1.0)
    assert f'({expected})' in text


@pytest.mark.parametrize('observed, phrase', [
    ('refused to run: starts a server that keeps running', 'never stops'),
    ('refused to run: `rm` is destructive or networked', 'could change things'),
    ('no test command could be determined', "how this project runs its tests"),
    ('command not found: uv', "uv isn't installed"),
    ('running commands is disabled in this mode', 'turned off'),
])
def test_why_something_could_not_be_verified_is_in_plain_words(observed,
                                                                phrase):
    items = [_item('p1', 'Run it', 'execution')]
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

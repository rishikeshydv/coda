"""Tests for the reporter."""

from coda import model
from coda import report


def _item(item_id, text='do the thing', confidence='explicit'):
    return model.PunchlistItem(item_id, text, f'plan.md:{item_id[1:]}', confidence)


def _verdict(item_id, status, observed='seen'):
    return model.Verdict(item_id, status, observed)


def _report(statuses, previous=None, confidences=None):
    items = [_item(i, f'text of {i}', (confidences or {}).get(i, 'explicit'))
             for i in statuses]
    verdicts = [_verdict(i, s, f'obs {i}') for i, s in statuses.items()]
    return report.Report(items, verdicts, previous or {})


def test_only_explicit_unmet_items_block():
    result = _report({'p1': 'unmet', 'p2': 'unmet'},
                     confidences={'p2': 'derived'})
    assert [i.id for i, _ in result.blockers] == ['p1']
    assert [i.id for i, _ in result.warnings] == ['p2']


def test_advisory_findings_are_warnings_even_on_explicit_items():
    result = _report({'p1': 'advisory', 'p2': 'unmet'})
    assert [i.id for i, _ in result.blockers] == ['p2']
    assert [i.id for i, _ in result.warnings] == ['p1']
    assert 'did not ask for' in result.agent_text()


def test_only_advisory_findings_means_nothing_blocks():
    result = _report({'p1': 'advisory', 'p2': 'met'})
    assert result.blockers == [] and len(result.warnings) == 1


def test_error_and_uncheckable_never_block():
    result = _report({'p1': 'error', 'p2': 'uncheckable', 'p3': 'met'})
    assert result.blockers == [] and result.warnings == []


def test_everything_met_means_nothing_to_say():
    result = _report({'p1': 'met', 'p2': 'met'})
    assert result.blockers == []
    assert result.person_line().startswith('Coda sent')  # Never shown: no
    # blockers means the pipeline emits no output at all.


def test_agent_text_is_a_numbered_list_with_facts_and_sources():
    text = _report({'p1': 'unmet', 'p2': 'unmet'}).agent_text()
    assert '1. [p1] text of p1' in text
    assert '2. [p2] text of p2' in text
    assert 'Observed: obs p1' in text
    assert 'Source: plan.md:1' in text


def test_person_line_is_one_sentence():
    one = _report({'p1': 'unmet'}).person_line()
    many = _report({'p1': 'unmet', 'p2': 'unmet'}).person_line()
    assert one == 'Coda sent the agent back. Still not done: text of p1.'
    assert many == ('Coda sent the agent back. Still not done: text of p1; '
                    'text of p2.')
    assert '\n' not in many


def test_warnings_ride_along_but_are_labelled_not_blocking():
    result = _report({'p1': 'unmet', 'p2': 'unmet'},
                     confidences={'p2': 'derived'})
    text = result.agent_text()
    assert 'not blocking' in text
    assert '[p2]' in text
    assert result.person_line().count('1') == 1  # Counts blockers only.


def test_second_round_reports_only_what_changed():
    first = _report({'p1': 'unmet', 'p2': 'unmet', 'p3': 'unmet'})
    second = _report({'p1': 'unmet', 'p2': 'met', 'p3': 'unmet'},
                     previous=first.snapshot)
    # p1 and p3 are identical to last round, p2 was fixed.
    assert second.changed == []
    assert [i.id for i, _ in second.unchanged] == ['p1', 'p3']
    assert [i.id for i in second.resolved] == ['p2']
    text = second.agent_text()
    assert 'Still unmet, unchanged since last round: p1, p3.' in text
    assert 'Now met: p2.' in text
    assert '1. [p1]' not in text            # Not re-listed in full.


def test_an_item_whose_evidence_changed_is_listed_again():
    first = _report({'p1': 'unmet'})
    items = [_item('p1', 'text of p1')]
    second = report.Report(items, [_verdict('p1', 'unmet', 'new evidence')],
                           first.snapshot)
    assert [i.id for i, _ in second.changed] == ['p1']
    assert 'new evidence' in second.agent_text()


def test_a_newly_unmet_item_is_listed():
    first = _report({'p1': 'met', 'p2': 'met'})
    second = _report({'p1': 'unmet', 'p2': 'met'}, previous=first.snapshot)
    assert [i.id for i, _ in second.changed] == ['p1']


def test_release_line_names_the_unmet_items_in_one_line():
    line = report.release_line(['first thing', 'second thing'], 3, False)
    assert '\n' not in line
    assert 'first thing' in line and 'second thing' in line
    assert '3 rounds' in line


def test_release_line_for_budget_and_long_lists():
    line = report.release_line([f'item {n}' for n in range(9)], 1, True)
    assert 'time budget' in line
    assert 'and 4 more' in line
    assert 'item 5' not in line


def test_release_line_clips_long_item_text():
    line = report.release_line(['word ' * 100], 3, False)
    assert len(line) < 200


def test_digest_is_stable_and_sensitive():
    assert report.digest('a') == report.digest('a')
    assert report.digest('a') != report.digest('b')

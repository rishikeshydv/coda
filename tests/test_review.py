"""Tests for `coda review`: recording and counting Claude's mistakes."""

import json
import os

import pytest

from coda import cli
from coda import paths
from coda import review


def _write(home, session, entries):
    folder = os.path.join(home, 'sessions')
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, f'{session}.json'), 'w') as out:
        json.dump({'session_id': session, 'history': entries}, out)


def _entry(at, *reviews):
    return {'at': at, 'outcome': 'silent', 'reviews': list(reviews)}


def _read(ref, opinion='met', verified=True, said='looks done'):
    return {'ref': ref, 'text': f'item {ref}', 'opinion': opinion,
            'verified': verified, 'status': 'uncheckable', 'said': said}


@pytest.fixture
def home(tmp_path):
    return str(tmp_path / 'home')


def test_every_recorded_read_gets_an_id_you_can_mark(home):
    _write(home, 'abcdef123456', [_entry(100, _read('1'), _read('2.1'))])
    reads = review.collect(home)
    assert [r['id'] for r in reads] == ['abcdef12.100.1', 'abcdef12.100.2.1']
    assert reads[0]['opinion'] == 'met'


def test_a_claim_with_no_reads_adds_nothing(home):
    _write(home, 's1', [{'at': 1, 'outcome': 'silent'}])
    assert review.collect(home) == []


def test_marks_are_saved_and_survive(home):
    _write(home, 'abcdef123456', [_entry(100, _read('1'))])
    assert review.mark(home, 'abcdef12.100.1', 'wrong')
    assert review.load_labels(home) == {'abcdef12.100.1': 'wrong'}
    assert review.mark(home, 'abcdef12.100.1', 'right')       # Can change.
    assert review.load_labels(home) == {'abcdef12.100.1': 'right'}


@pytest.mark.parametrize('review_id, verdict', [
    ('nope.1.1', 'right'), ('abcdef12.100.1', 'maybe'), ('', 'right')])
def test_an_unknown_id_or_verdict_is_refused(home, review_id, verdict):
    _write(home, 'abcdef123456', [_entry(100, _read('1'))])
    assert not review.mark(home, review_id, verdict)
    assert review.load_labels(home) == {}


def test_a_damaged_labels_file_is_ignored(home):
    os.makedirs(home)
    with open(os.path.join(home, review.LABELS_FILE), 'w') as out:
        out.write('{broken')
    assert review.load_labels(home) == {}


def test_the_numbers_count_wrong_reads_and_unproven_ones():
    reads = [dict(_read(str(n), verified=n % 2 == 0), id=f'i{n}',
                  claim=f'c{n // 2}') for n in range(4)]
    numbers = review.stats(reads, {'i0': 'right', 'i1': 'wrong'})
    assert (numbers['reads'], numbers['claims']) == (4, 2)
    assert (numbers['verified'], numbers['unverified']) == (2, 2)
    assert (numbers['marked'], numbers['wrong'], numbers['wrong_rate']) == (
        2, 1, 0.5)
    assert numbers['enough'] is False


def test_twenty_claims_are_needed_before_it_says_there_is_enough():
    reads = [dict(_read('1'), id=f'i{n}', claim=f'c{n}') for n in range(20)]
    assert review.stats(reads, {})['enough'] is True
    assert review.stats(reads[:19], {})['enough'] is False


def test_the_text_says_what_is_missing_instead_of_guessing():
    assert 'has not read any plan items' in review.render([], {})
    reads = [dict(_read('1'), id='i1', claim='c1')]
    text = review.render(reads, {})
    assert 'Nothing marked yet' in text
    assert '1 of 20 claims reviewed: not enough' in text


def test_the_command_lists_and_marks(home, capsys):
    _write(home, 'abcdef123456', [_entry(100, _read('1', said='x is there'))])
    assert cli.main(['review', '--home', home]) == 0
    out = capsys.readouterr().out
    assert 'abcdef12.100.1' in out and 'quote found' in out
    assert cli.main(['review', '--home', home, '--mark',
                     'abcdef12.100.1', 'wrong']) == 0
    capsys.readouterr()
    cli.main(['review', '--home', home])
    assert 'wrong (100%)' in capsys.readouterr().out
    assert cli.main(['review', '--home', home, '--mark', 'zzz', 'right']) == 1


def test_the_default_home_is_the_state_folder(coda_env, capsys):
    assert cli.main(['review']) == 0
    assert 'has not read any plan items' in capsys.readouterr().out
    assert paths.coda_home().startswith(str(coda_env))

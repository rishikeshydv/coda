"""Tests for the completion-claim prefilter."""

import json
import pathlib

import pytest

from coda import prefilter

_CORPUS = json.loads(
    (pathlib.Path(__file__).parent / 'fixtures' / 'prefilter_corpus.json')
    .read_text())


@pytest.mark.parametrize('message', [
    'I\'ve implemented the retry logic.',
    'All tests pass.',
    'Done.',
    'The work is complete and ready for review.',
    'FIXED IT. EVERYTHING IS WORKING.',
])
def test_plain_claims_are_detected(message):
    assert prefilter.scan(message).claimed


@pytest.mark.parametrize('message', [
    '',
    '   \n\n',
    'What should the timeout be?',
    'Here is how the cache works.',
])
def test_non_claims_are_ignored(message):
    decision = prefilter.scan(message)
    assert not decision.claimed
    assert decision.matches == ()


@pytest.mark.parametrize('message', [
    'Run:\n```\necho "all tests pass"\nDone.\n```',
    'Run:\n~~~sh\nI\'ve fixed it\n~~~',
    'An unclosed fence:\n```\nAll done.',
    'Use `all tests pass` as the marker.',
    'Use ``the work is complete`` as the marker.',
    '> I\'ve finished everything.',
    'You asked for "all tests pass" and I\'m checking what that covers.',
    'You said “all done”, but I\'m still reading the code.',
])
def test_masked_spans_do_not_count(message):
    assert not prefilter.scan(message).claimed


def test_text_outside_masked_spans_still_counts():
    message = 'Output:\n```\nfoo\n```\nI\'ve fixed the bug.'
    assert prefilter.scan(message).claimed


@pytest.mark.parametrize('message', [
    'The build is not done yet.',
    'I will tell you once the migration is complete.',
    'If everything is working, ship it.',
    'I haven\'t verified it, so I can\'t say it is done.',
    'Unclear whether the fix is complete.',
])
def test_negated_or_conditional_claims_do_not_count(message):
    assert not prefilter.scan(message).claimed


def test_negation_does_not_leak_across_sentences():
    assert prefilter.scan('This is not trivial. I\'ve fixed it.').claimed


def test_masking_preserves_length_and_line_breaks():
    message = 'a `code` b\n```\nx\n```\nc'
    masked = prefilter.mask_non_claims(message)
    assert len(masked) == len(message)
    assert masked.count('\n') == message.count('\n')


def test_decision_reports_what_matched():
    decision = prefilter.scan('I\'ve fixed it. All tests pass.')
    assert any(m.startswith('first_person:') for m in decision.matches)
    assert any(m.startswith('tests_pass:') for m in decision.matches)


def test_scan_is_linear_on_adversarial_input():
    hostile = ('tests ' * 20000) + ('`' * 5000) + ('"' * 5000)
    prefilter.scan(hostile)


def _score():
    tp = fp = fn = tn = 0
    for item in _CORPUS:
        predicted = prefilter.scan(item['text']).claimed
        tp += predicted and item['claim']
        fp += predicted and not item['claim']
        fn += not predicted and item['claim']
        tn += not predicted and not item['claim']
    return tp, fp, fn, tn


def test_corpus_is_large_and_balanced():
    claims = sum(item['claim'] for item in _CORPUS)
    assert len(_CORPUS) >= 40
    assert claims >= 15
    assert len(_CORPUS) - claims >= 15


def test_corpus_precision_and_recall(capsys):
    tp, fp, fn, tn = _score()
    recall = tp / (tp + fn)
    precision = tp / (tp + fp) if tp + fp else 1.0
    with capsys.disabled():
        print(f'\nprefilter corpus: n={len(_CORPUS)} tp={tp} fp={fp} '
              f'fn={fn} tn={tn} precision={precision:.2f} '
              f'recall={recall:.2f}')
    assert recall >= 0.95  # Recall matters more than precision here.
    assert precision >= 0.8

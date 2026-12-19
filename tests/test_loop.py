"""The full loop, end to end through the real hook."""

import json
import statistics

from tests import e2e_driver


def _json(result):
    return json.loads(result.stdout)


def test_claim_block_fix_silence(tmp_path):
    scenario = e2e_driver.Scenario(str(tmp_path))

    first = scenario.stop()
    assert first.returncode == 0
    body = _json(first)
    assert body['decision'] == 'block'
    assert body['systemMessage'].startswith(
        'Coda sent the agent back. Still not done: Add slugify()')
    assert 'Add test_slugify' in body['systemMessage']
    for fragment in ('[p1] Add `slugify()`', '[p2] Add `test_slugify`',
                     '[p3] Run `python -m pytest -q`', 'text.py does not exist',
                     'exit=5'):
        assert fragment in body['reason']

    scenario.write('text.py', e2e_driver.TEXT_PY)
    scenario.write('tests/test_text.py', e2e_driver.TEST_PY)
    second = scenario.stop()
    reason = _json(second)['reason']
    assert 'app.py does not exist' in reason  # The plan said: use it in app.py
    assert 'Now met: p2, p3.' in reason
    assert '[p2]' not in reason.split('Now met')[0]

    scenario.write('app.py', e2e_driver.APP_PY)
    third = scenario.stop()
    assert third.returncode == 0
    assert third.stdout == '' and third.stderr == ''


def test_person_sees_nothing_on_a_successful_round(tmp_path):
    scenario = e2e_driver.Scenario(str(tmp_path))
    scenario.write('text.py', e2e_driver.TEXT_PY)
    scenario.write('tests/test_text.py', e2e_driver.TEST_PY)
    scenario.write('app.py', e2e_driver.APP_PY)
    result = scenario.stop()
    assert (result.returncode, result.stdout, result.stderr) == (0, '', '')


def test_no_claim_stop_is_silent_even_with_work_outstanding(tmp_path):
    scenario = e2e_driver.Scenario(str(tmp_path))
    result = scenario.stop('Which option do you prefer, A or B?')
    assert (result.returncode, result.stdout) == (0, '')


def test_exhausted_budget_gives_exactly_one_line_naming_unmet_items(tmp_path):
    scenario = e2e_driver.Scenario(str(tmp_path))
    results = [scenario.stop() for _ in range(6)]
    decisions = [_json(r) if r.stdout else None for r in results]

    assert [d['decision'] for d in decisions[:3]] == ['block'] * 3
    release = decisions[3]
    assert 'decision' not in release
    assert '\n' not in release['systemMessage']
    assert 'Add `slugify()`' in release['systemMessage']
    assert 'it reached 3 rounds' in release['systemMessage']
    assert decisions[4] is None and decisions[5] is None
    assert all(r.returncode == 0 for r in results)


def test_exit2_block_mode_goes_through_the_launcher(tmp_path):
    scenario = e2e_driver.Scenario(str(tmp_path))
    result = scenario.stop(env={'CODA_BLOCK_MODE': 'exit2'})
    assert result.returncode == 2
    assert result.stdout == ''
    assert 'Coda found work from the plan' in result.stderr


def test_a_different_session_is_not_affected_by_a_released_one(tmp_path):
    first = e2e_driver.Scenario(str(tmp_path), session_id='a')
    for _ in range(4):
        first.stop()
    assert first.stop().stdout == ''
    other = e2e_driver.Scenario.__new__(e2e_driver.Scenario)
    other.__dict__.update(first.__dict__, session_id='b')
    assert _json(other.stop())['decision'] == 'block'


def test_latency_added_per_completion_claim(tmp_path, capsys):
    durations = []
    for number in range(20):
        scenario = e2e_driver.Scenario(str(tmp_path / f's{number}'),
                                   session_id=f'lat-{number}')
        scenario.write('text.py', e2e_driver.TEXT_PY)
        scenario.write('tests/test_text.py', e2e_driver.TEST_PY)
        scenario.write('app.py', e2e_driver.APP_PY)
        durations.append(scenario.stop().elapsed)
    durations.sort()
    median = statistics.median(durations)
    with capsys.disabled():
        print(f'\nadded time per completion claim (3 checks incl. a pytest '
              f'run), n=20: min={durations[0]:.2f}s median={median:.2f}s '
              f'p90={durations[17]:.2f}s max={durations[-1]:.2f}s')
    assert median < 5

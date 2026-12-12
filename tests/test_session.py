"""Tests for the per-session record store."""

import json
import os
import subprocess
import sys

from coda import session

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_WORKER = '''
import sys
sys.path.insert(0, {root!r})
from coda import session
store = session.SessionStore({home!r})
for _ in range({count}):
    store.update({sid!r}, lambda r: r.__setitem__("rounds", r["rounds"] + 1))
'''


def _spawn(home, sid, count):
    return subprocess.Popen(
        [sys.executable, '-c',
         _WORKER.format(root=_ROOT, home=str(home), sid=sid, count=count)])


def test_missing_record_is_fresh(tmp_path):
    record = session.SessionStore(str(tmp_path)).load('s1')
    assert record['rounds'] == 0
    assert record['released'] is False


def test_update_round_trips(tmp_path):
    store = session.SessionStore(str(tmp_path))
    store.update('s1', lambda r: r.update(rounds=2, last_unmet=['a']))
    assert store.load('s1')['rounds'] == 2
    assert store.load('s1')['last_unmet'] == ['a']


def test_corrupt_record_is_replaced_not_fatal(tmp_path):
    store = session.SessionStore(str(tmp_path))
    store.update('s1', lambda r: r.update(rounds=2))
    with open(store.path('s1'), 'w') as record_file:
        record_file.write('{broken')
    assert store.load('s1')['rounds'] == 0
    store.update('s1', lambda r: r.update(rounds=1))
    assert store.load('s1')['rounds'] == 1


def test_record_from_another_session_is_ignored(tmp_path):
    store = session.SessionStore(str(tmp_path))
    store.update('s1', lambda r: r.update(rounds=2))
    os.replace(store.path('s1'), store.path('s2'))
    assert store.load('s2')['rounds'] == 0


def test_hostile_session_ids_stay_inside_the_sessions_directory(tmp_path):
    store = session.SessionStore(str(tmp_path))
    path = store.path('../../etc/passwd')
    assert os.path.dirname(path) == str(tmp_path / 'sessions')


def test_new_fields_are_added_to_old_records(tmp_path):
    store = session.SessionStore(str(tmp_path))
    store.update('s1', lambda r: None)
    with open(store.path('s1')) as record_file:
        data = json.load(record_file)
    del data['last_unmet']
    with open(store.path('s1'), 'w') as record_file:
        json.dump(data, record_file)
    assert store.load('s1')['last_unmet'] == []


def test_two_processes_updating_one_session_lose_no_updates(tmp_path):
    workers = [_spawn(tmp_path, 's1', 40) for _ in range(2)]
    assert [w.wait(timeout=60) for w in workers] == [0, 0]
    store = session.SessionStore(str(tmp_path))
    assert store.load('s1')['rounds'] == 80


def test_concurrent_sessions_do_not_clobber_each_other(tmp_path):
    workers = [_spawn(tmp_path, f's{n}', 30) for n in range(4)]
    assert [w.wait(timeout=60) for w in workers] == [0, 0, 0, 0]
    store = session.SessionStore(str(tmp_path))
    for n in range(4):
        with open(store.path(f's{n}')) as record_file:
            record = json.load(record_file)  # Valid JSON, not torn.
        assert record['session_id'] == f's{n}'
        assert record['rounds'] == 30

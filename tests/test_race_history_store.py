"""Integration of session contracts with the existing JSON journal."""
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict

import pytest

from stintoryx.sessions import (HistoryError, HistoryStore, Identity, Session,
    LapRecord, Note, SetupTrial, SourceRef, new_id)
from stintoryx.setups.race_engineer import read_trials, read_setup, record_trial


def test_no_creation_on_read_and_roundtrip(tmp_path):
    path = tmp_path / 'journal.json'
    store = HistoryStore(path)
    assert store.list_sessions() == () and not path.exists()
    s = Session(new_id(), Identity('Car', 'user'), Identity('Track', 'user'))
    store.add_session(s)
    store.add_lap(LapRecord(s.session_id, 2, 'verified_complete', 90))
    store.add_lap(LapRecord(s.session_id, 1, 'partial'))
    note = Note(new_id(), s.session_id, 'feedback', 'synthetic feedback')
    trial = SetupTrial(new_id(), s.session_id, ('Wing',), True, 'symptom', 'result')
    source = SourceRef(s.session_id, 'manual:synthetic', 'manual')
    store.add_note(note); store.add_trial(trial); store.add_source(source)
    reopened = HistoryStore(path)
    assert reopened.get_session(s.session_id) == s
    assert [l.lap_number for l in reopened.list_laps(s.session_id)] == [1, 2]
    assert reopened.list_notes(s.session_id) == (note,)
    assert reopened.list_trials(s.session_id) == (trial,)
    assert reopened.list_sources(s.session_id) == (source,)
    # ARCH-FIX-03: one journal writer: the trial is a row of the single journal list
    assert [(r['kind'], r['trial_id']) for r in read_trials(path)] == [('session_trial', trial.trial_id)]
    assert json.loads(path.read_text()).get('session_history', {}).get('trials', []) == []
    assert reopened.delete_session(s.session_id)
    assert reopened.list_laps(s.session_id) == reopened.list_notes(s.session_id) == ()


@pytest.mark.parametrize('contents', ['{', '[]', '{}', '{"version":99,"trials":[]}',
    '{"version":1,"trials":[],"session_history":{}}'])
def test_invalid_original_preserved(tmp_path, contents):
    p = tmp_path / 'j.json'; p.write_text(contents)
    store = HistoryStore(p)
    with pytest.raises(HistoryError): store.add_session(Session(new_id()))
    assert p.read_text() == contents


def test_failed_write_and_duplicate_leave_old_bytes(tmp_path, monkeypatch):
    import stintoryx.core.json_store as storage
    p = tmp_path / 'j.json'; store = HistoryStore(p); s = Session(new_id())
    store.add_session(s); before = p.read_bytes()
    with pytest.raises(HistoryError): store.add_session(s)
    assert p.read_bytes() == before
    def fail(*args): raise PermissionError('synthetic private marker')
    monkeypatch.setattr(storage.os, 'replace', fail)
    with pytest.raises(HistoryError) as exc: store.add_session(Session(new_id()))
    assert 'marker' not in str(exc.value) and p.read_bytes() == before
    assert sorted(x.name for x in tmp_path.iterdir()) == ['j.json']


def test_orphans_and_bad_history_are_rejected(tmp_path):
    p = tmp_path / 'j.json'; store = HistoryStore(p)
    with pytest.raises(HistoryError): store.add_lap(LapRecord(new_id(), 1))
    assert not p.exists()
    s = Session(new_id()); store.add_session(s)
    raw = json.loads(p.read_text()); raw['session_history']['sessions'].append(asdict(s))
    p.write_text(json.dumps(raw)); before = p.read_bytes()
    with pytest.raises(HistoryError): store.list_sessions()
    with pytest.raises(HistoryError): store.add_session(Session(new_id()))
    assert p.read_bytes() == before


def test_unknown_fields_preserved_and_updates(tmp_path):
    p = tmp_path / 'j.json'; s = Session(new_id()); store = HistoryStore(p)
    store.add_session(s)
    raw = json.loads(p.read_text()); raw['future'] = {'keep': [1,2]}
    row = raw['session_history']['sessions'][0]; row['future'] = 4; row['car']['extra'] = True
    p.write_text(json.dumps(raw))
    updated = store.update_identities(s.session_id, car=Identity('Car','user'))
    assert updated.car.origin == 'user'
    result = json.loads(p.read_text())
    assert result['future'] == raw['future']
    assert result['session_history']['sessions'][0]['car']['extra'] is True
    assert result['session_history']['sessions'][0]['future'] == 4


def test_concurrent_writers_share_lock_and_file(tmp_path):
    path = tmp_path / 'journal.json'
    def add(_): HistoryStore(path).add_session(Session(new_id()))
    with ThreadPoolExecutor(max_workers=4) as pool: list(pool.map(add, range(16)))
    assert len(HistoryStore(path).list_sessions()) == 16


def test_legacy_svm_trials_and_history_preserve_each_other(tmp_path):
    from pathlib import Path
    from dataclasses import replace
    setup = read_setup(Path(__file__).parent / 'fixtures/lmu/baseline.svm')
    p = next(p for p in setup.parameters if p.key == 'RWSetting')
    changed = replace(setup, parameters=tuple(replace(x, raw=x.raw+'1') if x == p else x
                                             for x in setup.parameters))
    journal = tmp_path/'j.json'; store = HistoryStore(journal)
    old = record_trial(setup, changed, 'symptom', 'result', 'keep', journal)
    s = Session(new_id()); store.add_session(s)
    assert read_trials(journal) == [old]
    record_trial(setup, changed, 'symptom2', 'result2', 'revert', journal)
    assert store.get_session(s.session_id) == s and len(read_trials(journal)) == 2


def test_symlink_path_refused_without_requiring_windows_privilege(tmp_path, monkeypatch):
    from pathlib import Path
    store = HistoryStore(tmp_path/'j.json')
    monkeypatch.setattr(Path, 'is_symlink', lambda self: True)
    with pytest.raises(HistoryError): store.add_session(Session(new_id()))
    assert not store.path.exists()

"""ARCH-FIX-03: personal data protection, single journal (I3) and recordings by identity (I4)."""
import hashlib
import json
import os
import time
from pathlib import Path

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.core import user_data

ROOT = Path(__file__).resolve().parents[1]


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ------------------------------------------------------------------------------------------- data protection
def test_personal_installed_and_lmu_originals_are_kept_apart():
    from stintoryx.core.paths import USER_DIR
    assert user_data.user_data_dir() == USER_DIR                    # Stintoryx: outside the program folder
    assert ROOT not in (USER_DIR, *USER_DIR.parents)
    assert not any(p.startswith(i) for p in user_data.PERSONAL for i in user_data.INSTALLED)
    assert not any(p.endswith(('.duckdb', '.svm', '.xml')) for p in user_data.PERSONAL)
    assert user_data.default_backup_root().parent == USER_DIR.parent  # never inside the data folder itself


def test_backup_verify_and_reversible_restore(tmp_path):
    home = tmp_path / 'stintoryx'
    (home / 'config').mkdir(parents=True)
    (home / 'data').mkdir()
    (home / 'config/race_trials.json').write_text('{"version": 1, "trials": []}')
    (home / 'data/strategy_plans.json').write_text('{"plans": [1]}')
    backup = user_data.backup('t', dest_root=tmp_path / 'b', source=home)
    assert sorted(user_data.verify(backup)) == [('config/race_trials.json', 'ok'), ('data/strategy_plans.json', 'ok')]
    assert not (backup / 'config/race_engineer_sessions.json').exists()          # absent files are never created
    (home / 'config/race_trials.json').write_text('{"damaged": true}')            # the update went wrong
    safety = user_data.restore(backup, target=home)
    assert json.loads((home / 'config/race_trials.json').read_text()) == {'version': 1, 'trials': []}
    assert json.loads((safety / 'config/race_trials.json').read_text()) == {'damaged': True}   # restore is undoable
    (backup / 'data/strategy_plans.json').write_text('tampered')
    with pytest.raises(ValueError, match='backup_not_verified'):
        user_data.restore(backup, target=home)
    with pytest.raises(ValueError):
        user_data.backup('t', ['../outside.json'], dest_root=tmp_path / 'b', source=home)



def test_existing_driver_profile_survives_backup_and_restore(tmp_path):
    from stintoryx.engineering.race_engineer_coach import load_profile

    home = tmp_path / 'stintoryx'
    profile = home / 'config' / 'race_driver_profile.json'
    profile.parent.mkdir(parents=True)
    profile.write_text(json.dumps({'objective': 'qualifying', 'priorities': ['traction'],
                                   'focus': {'traction': 'low'}, 'stiffness': 'soft',
                                   'stiffness_except': ['Sebring']}), encoding='utf-8')
    original = _sha(profile)
    backup = user_data.backup('upgrade', dest_root=tmp_path / 'backups', source=home)
    preferences = load_profile(profile)
    assert preferences['focus'] == {'traction': 'low'}
    assert preferences['stiffness_except'] == ['Sebring']
    assert _sha(profile) == original

    profile.write_text('{}', encoding='utf-8')
    safety = user_data.restore(backup, target=home)
    assert _sha(profile) == original and load_profile(profile) == preferences
    assert (safety / 'config' / profile.name).read_text(encoding='utf-8') == '{}'


def _journal_with_history(path):
    """A journal with every historical format: manual + guided + demo rows, and a legacy session_history.trials row
    exactly as the code before ARCH-FIX-03 wrote it (asdict of a SetupTrial)."""
    from dataclasses import asdict
    from stintoryx.sessions import HistoryStore, Identity, Session, SetupTrial, new_id
    base = dict(time='2026-11-01T10:00:00+00:00', base='base.svm', base_hash='a' * 64, candidate_hash='b' * 64,
                change='REARWING/RWSetting: 1 -> 2', symptom='s', result='r', decision='keep')
    path.write_text(json.dumps({'version': 1, 'trials': [base, dict(base, kind='guided', decision='revert'),
                                                         dict(base, demo=True, change='DEMO change')]}), encoding='utf-8')
    session = Session(new_id(), Identity('Car', 'user'), Identity('Track', 'user'))
    HistoryStore(path).add_session(session)
    legacy = asdict(SetupTrial(new_id(), session.session_id, ('Legacy.Key',), True, 'legacy symptom', 'legacy result'))
    legacy['changed_internal_keys'] = list(legacy['changed_internal_keys'])
    data = json.loads(path.read_text(encoding='utf-8'))
    data['session_history']['trials'].append(legacy)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    return session.session_id, legacy['trial_id']



def test_single_journal_keeps_every_historical_record(tmp_path):
    from stintoryx.setups.race_engineer import read_trials
    from stintoryx.sessions import HistoryStore, SetupTrial, new_id
    journal = tmp_path / 'race_trials.json'
    sid, tid = _journal_with_history(journal)
    store = HistoryStore(journal)
    before = _sha(journal)
    assert [t.trial_id for t in store.legacy_trials()] == [tid]                    # legacy rows still read
    assert _sha(journal) == before                                                 # reading never writes
    trial = SetupTrial(new_id(), sid, ('REARWING.RWSetting',), True, 'new symptom', 'new result', 'keep')
    store.add_trial(trial)
    data = json.loads(journal.read_text(encoding='utf-8'))
    assert data['session_history']['trials'][0]['trial_id'] == tid                # legacy row untouched
    assert len(data['session_history']['trials']) == 1                             # nothing written there again
    assert [r.get('kind') for r in data['trials']] == [None, 'guided', None, 'session_trial']
    assert {t.trial_id for t in store.list_trials(sid)} == {tid, trial.trial_id}  # one read, both sources
    assert [r['change'] for r in read_trials(journal, demo=True)] == ['DEMO change']   # test mode stays apart
    assert 'DEMO change' not in [r['change'] for r in read_trials(journal)]


@pytest.mark.skipif(os.name != 'nt', reason='Qt offscreen on the owner machine')
def test_diary_shows_one_list_with_all_kinds_and_opening_never_writes(tmp_path):
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    journal = tmp_path / 'journal.json'
    _journal_with_history(journal)
    before = _sha(journal)
    view = RaceEngineerView(journal_path=journal)
    try:
        cells = [[view._history.item(r, c).text() for c in range(5)] for r in range(view._history.rowCount())]
        assert len(cells) == 3                                                     # manual, guided, legacy (no demo)
        assert any('Legacy.Key' in row[1] for row in cells) and not any('DEMO' in row[1] for row in cells)
        assert not view._setup_panel._trials.isVisibleTo(view._setup_panel)       # no second list in the Diary
        assert _sha(journal) == before
    finally:
        view.close()


# ------------------------------------------------------------------------------------------- I4 recordings
def _wait(app, cond, seconds=60):
    end = time.monotonic() + seconds
    while not cond() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    assert cond()


@pytest.mark.skipif(os.name != 'nt', reason='Qt offscreen on the owner machine')
def test_telemetry_shows_a_guided_session_keeps_b_and_stint_keeps_both(tmp_path):
    pytest.importorskip('duckdb')
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from stintoryx.telemetry.race_duckdb import _digest
    from tests.test_race_stint import _stint_recording
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    a = _stint_recording(tmp_path / 'A.duckdb', pit=False)
    b = _stint_recording(tmp_path / 'B.duckdb', pit=True)                         # different content, other SHA
    sha_a, sha_b = _digest(a).hex(), _digest(b).hex()
    assert sha_a != sha_b
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    try:
        stint = view._stint
        view._telemetry.load_file(a)                                              # Telemetría shows A
        _wait(app, lambda: view._telemetry._process is None and stint.result is not None)
        stint.prefetch(b)                                                         # the Engineer links B
        _wait(app, lambda: stint.result_for(sha_b) is not None)
        assert stint.shown_path == str(a) and stint.result['file_sha256'] == sha_a    # the view still shows A
        assert stint.result_for(sha_a) is not None and stint.result_for(sha_b)['file'] == 'B.duckdb'
        session_b = type('S', (), {'file_sha256': sha_b})()
        assert any('kPa' in line for line in view._session._stint_lines(session_b))   # B's measurements kept
        reads = []
        stint._reader.start = lambda *args, **kw: reads.append(args)
        stint.set_recording(a)                                                    # same unchanged file: cached
        assert reads == [] and stint.result['file_sha256'] == sha_a
        focused = []
        stint.focus_lap.connect(lambda *args: focused.append(args))
        view._telemetry_page.stack.setCurrentIndex(1)
        stint._table.cellDoubleClicked.emit(0, 0)                                 # opens A's lap, A is in Telemetría
        assert view._telemetry_path == str(a) and view._telemetry_page.stack.currentIndex() == 0
    finally:
        view.close()


@pytest.mark.skipif(os.name != 'nt', reason='Qt offscreen on the owner machine')
def test_telemetry_loading_a_never_relinks_the_guided_session_from_b(tmp_path):
    """The guided session links B (its Diagnosis analysis); Telemetría then loads A, Diagnosis follows A: the session
    stays on B with B's measures, Diagnosis and Stint show A, nothing is mixed."""
    pytest.importorskip('duckdb')
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from stintoryx.telemetry.race_duckdb import _digest
    from tests.test_race_stint import _stint_recording
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    a = _stint_recording(tmp_path / 'A.duckdb', pit=False)
    b = _stint_recording(tmp_path / 'B.duckdb', pit=True)
    sha_a, sha_b = _digest(a).hex(), _digest(b).hex()
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    try:
        coach, session, stint = view._coach, view._session, view._stint
        coach.analyze_paths([str(b)], origin='session')                          # what _pick_recording asks for B
        stint.prefetch(b)
        _wait(app, lambda: session._linked == sha_b and stint.result_for(sha_b) is not None)
        view._telemetry.load_file(a)                                              # Telemetría shows A
        _wait(app, lambda: view._telemetry._process is None and stint.result is not None
              and (coach.result or {}).get('file_sha256') == sha_a, 90)
        app.processEvents()
        assert coach.result_origin == 'telemetry' and coach.result['file_sha256'] == sha_a    # Diagnosis follows A
        assert session._linked == sha_b                                           # the Engineer keeps B
        assert session._measured[sha_b]['file_sha256'] == sha_b                  # B's measures, by B's identity
        assert session._measured[sha_a]['file_sha256'] == sha_a                  # A's kept apart, not mixed
        assert stint.shown_path == str(a) and stint.result_for(sha_b)['file_sha256'] == sha_b
        coach.analyze_paths([str(a)], origin='user')                              # the user picks A in Diagnosis
        _wait(app, lambda: coach.result_origin == 'user' and session._linked == sha_a, 90)
    finally:
        view.close()

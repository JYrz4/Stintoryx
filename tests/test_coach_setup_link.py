"""COACH-SETUP-LINK-01: the recordings of a Base setup in the Coach (associations, availability, navigation)."""
from __future__ import annotations

import json
import os
import time

import pytest

from stintoryx.driving import performance_coach as pc
from stintoryx.setups import race_setup_memory as mem
from stintoryx.setups import setup_recordings as sr
from stintoryx.setups.race_engineer import read_setup
from tests.test_race_setup_memory import BASE, car_setup_json, write_svm

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
CAR = 'LMP2 Oreca_07 WEC2026'
CORE = [k for k in BASE if k not in ('VM_FUEL_LEVEL', 'WM_COMPOUND-W_FL')]       # 7 setup keys
B_CHANGES = {k: BASE[k][2] + 5 for k in CORE[:6]}                                # B: 6 keys away from A


def _setup_cs(changes=None, ranges=None, changed=()):
    cs = mem.read_car_setup(car_setup_json(changes, ranges))
    cs['changed_in_session'] = list(changed)
    return cs


def _rec(sha, date, cs, circuit='Michelin Raceway Road Atlanta', kind='Practice', complete=0, partial=1,
         entry='RD Limited 2026 #48:LM', cls='LMP2', tmp=None):
    laps = [{'lap_number': n + 1, 'complete_lap_verified': True, 'verification_status': 'verified',
             'time_source': 'lmu_lap_time', 'recorded_lap_time_s': 70.0 + n * 0.1, 'lap_uid': f'{sha}:{n}',
             'gps_start_s': 10.0 * n, 'gps_end_s': 10.0 * n + 70} for n in range(complete)]
    laps += [{'lap_number': complete + n + 1, 'complete_lap_verified': False, 'verification_status': 'not_eligible',
              'lap_uid': f'{sha}:p{n}'} for n in range(partial)]
    path = (tmp / f'{sha}.duckdb') if tmp else f'C:/none/{sha}.duckdb'
    if tmp:
        path.write_bytes(b'')
    return {'file_sha256': sha, 'file_path': str(path), 'file_name': f'{sha}.duckdb', 'circuit_id': circuit,
            'track_layout': circuit, 'car_name': entry, 'car_class': cls, 'session_type': kind, 'session_date': date,
            'raw_metadata': {'RecordingTime': date}, 'car_setup': cs, 'laps': laps, 'complete_lap_count': complete,
            'partial_segment_count': partial, 'analysis_reason': '', 'data_status': 'VERIFIED_READY'}


def _world(tmp_path, files=False):
    folder = tmp_path / 'svm' / 'Road Atlanta'
    a = read_setup(write_svm(folder, 'Flying.svm', car=CAR))
    b = read_setup(write_svm(folder, 'Misil.svm', B_CHANGES, car=CAR))
    t = tmp_path if files else None
    one = CORE[6]
    recs = [
        _rec('r1', '2026-11-22T17_56_00Z', _setup_cs(), kind='Qualify', complete=3, partial=2, tmp=t),   # == A
        _rec('r2', '2026-11-25T15_45_00Z', _setup_cs({one: BASE[one][2] + 1}, changed=['brake_bias']), tmp=t),
        _rec('r3', '2026-11-25T16_04_00Z', _setup_cs(B_CHANGES), tmp=t),                                  # == B
        _rec('r4', '2026-11-25T16_29_00Z', _setup_cs({k: BASE[k][2] + 2 for k in CORE[:4]}), tmp=t),     # far
        _rec('r5', '2026-11-20T10_00_00Z', _setup_cs({k: BASE[k][2] + 2 for k in CORE[:4]}), tmp=t),     # far
        _rec('r6', '2026-11-21T10_00_00Z', _setup_cs(), circuit='Circuit de la Sarthe', tmp=t),           # == A
        # another setup space (other ranges), same class, nothing matches: model not credited
        _rec('r7', '2026-11-24T10_00_00Z', _setup_cs({k: 30 for k in CORE}, ranges={k: 60 for k in BASE}),
             entry='Genesis Magma Racing 2026 #19:LM', cls='Hyper', tmp=t),
        _rec('r8', '2026-11-24T11_00_00Z', _setup_cs({k: 30 for k in CORE}, ranges={k: 60 for k in BASE}),
             cls='LMP2', entry='Other LMP2 #9', tmp=t),
    ]
    return a, b, recs


def test_each_recording_gets_one_relation_from_the_existing_association(tmp_path):
    a, b, recs = _world(tmp_path)
    surveyed = sr.survey(recs, [a, b], {'r5': {'svm_sha': a.digest, 'svm_name': a.name}})
    res = sr.link(a, recs, surveyed, 'circuit')
    rel = {r['sha']: r['relation'] for r in res['rows']}
    assert rel == {'r1': 'credited', 'r2': 'probable', 'r3': 'other', 'r4': 'unknown', 'r5': 'declared'}
    assert [r['sha'] for r in res['rows']] == ['r4', 'r3', 'r2', 'r1', 'r5']          # most recent first
    assert res['model'] == 'oreca' and res['model_source'] == 'measured'
    assert res['other_circuits'] == {'Circuit de la Sarthe': 1}
    assert res['excluded']['model_unknown'] == 1                                       # r8 (LMP2); r7 is Hyper
    row = {r['sha']: r for r in res['rows']}
    assert row['r2']['n_diffs'] == 1 and row['r2']['changed'] == ['brake_bias']
    assert row['r3']['other'] == 'Misil.svm'
    # the setup scope never lists an unknown or another file's recording; the car scope adds the other circuit
    assert {r['sha'] for r in sr.link(a, recs, surveyed, 'setup')['rows']} == {'r1', 'r2', 'r5', 'r6'}
    assert {r['sha'] for r in sr.link(a, recs, surveyed, 'car')['rows']} == {'r1', 'r2', 'r3', 'r4', 'r5', 'r6'}
    assert [r['sha'] for r in sr.link(a, recs, surveyed, 'unidentified')['rows']] == ['r8']
    only_q = sr.link(a, recs, surveyed, 'circuit', kind='Qualify')
    assert [r['sha'] for r in only_q['rows']] == ['r1'] and only_q['excluded']['type'] == 4
    # switching the Base: the same recordings, other relations (no association carried over)
    rel_b = {r['sha']: r['relation'] for r in sr.link(b, recs, surveyed, 'circuit')['rows']}
    assert rel_b['r3'] == 'credited' and rel_b['r1'] == 'other' and rel_b['r5'] == 'other'


def test_a_declaration_names_the_model_of_a_setup_space_and_a_conflict_names_none(tmp_path):
    a, b, recs = _world(tmp_path)
    declared = sr.survey(recs, [a, b], {'r8': {'svm_sha': a.digest, 'svm_name': a.name}})
    res = sr.link(a, recs, declared, 'car')
    rows = {r['sha']: r for r in res['rows']}
    assert rows['r8']['relation'] == 'declared' and rows['r8']['model_source'] == 'declared'
    assert 'r7' in rows and rows['r7']['relation'] == 'unknown'          # same space, now this car (declared)
    assert sr.link(a, recs, declared, 'unidentified')['rows'] == []
    ferrari = read_setup(write_svm(tmp_path / 'x', 'F.svm', {k: 30 for k in CORE}, car='Ferrari_499P Hypercar WEC2026'))
    both = sr.survey(recs, [a, b, ferrari], {'r8': {'svm_sha': a.digest, 'svm_name': a.name}})
    space = recs[7]['car_setup']['space']
    assert space not in both['spaces']                                    # oreca (declared) vs ferrari (credited)


def test_availability_is_not_eligibility(tmp_path):
    a, b, recs = _world(tmp_path, files=True)
    res = sr.link(a, recs, sr.survey(recs, [a, b], {}), 'circuit')
    row = {r['sha']: r for r in res['rows']}
    assert row['r1']['avail'] == {'telemetry': 'ok', 'coach': 'ok', 'diagnosis': 'laps', 'complete': 3, 'partial': 2,
                                  'eligible': 3, 'restart': False}
    assert row['r2']['avail']['coach'] == 'none' and row['r2']['avail']['diagnosis'] == 'segments'
    index = {'files': {r['file_path']: {'session': r} for r in recs}}
    key = pc.ident_key(pc.identity_of(recs[1]))
    assert 'r2' not in [s['sha'] for s in pc.sessions(index, key)]        # the Coach's own rule is untouched
    (tmp_path / 'r2.duckdb').unlink()
    again = {r['sha']: r for r in sr.link(a, recs, sr.survey(recs, [a, b], {}), 'circuit')['rows']}
    assert again['r2']['avail']['telemetry'] == 'missing'


def test_a_file_saved_after_the_recording_is_said(tmp_path):
    a, b, recs = _world(tmp_path)
    res = sr.link(a, recs, sr.survey(recs, [a, b], {}), 'circuit', saved_at={a.digest: '2026-11-25T16:00:00+00:00'})
    row = {r['sha']: r for r in res['rows']}
    assert row['r4']['saved_after'] is False and row['r2']['saved_after'] is True


def test_identity_models_and_the_vantage_internal_id():
    from stintoryx.core.race_identity import svm_car
    assert svm_car('AMR_LMGT3 GT3 WEC2026') == 'vantage_gt3'
    assert sr._here('Monza', {'circuit_id': 'Autodromo Nazionale Monza', 'track_layout': ''}) is True
    assert sr._here('Lemans', {'circuit_id': 'Autodromo Nazionale Monza', 'track_layout': ''}) is False


# ------------------------------------------------------------------------------------------- interface
@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _wait(qapp, box):
    for _ in range(500):
        qapp.processEvents()
        if box.surveyed is not None:
            return
        time.sleep(0.01)
    raise AssertionError('survey did not finish')


def test_from_the_setup_to_its_recordings_and_back(tmp_path, qapp, monkeypatch):
    from stintoryx.ui.widgets.race_coach_panel import RaceCoachPanel
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    from stintoryx.ui.widgets.race_telemetry import TelemetryPreview
    opened, diagnosed = [], []
    monkeypatch.setattr(TelemetryPreview, 'load_file', lambda self, path: opened.append(str(path)))
    monkeypatch.setattr(RaceCoachPanel, 'analyze_paths', lambda self, paths, origin='user': diagnosed.append(paths))
    a, b, recs = _world(tmp_path, files=True)
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    index = tmp_path / 'race_catalog_index.json'
    index.write_text(json.dumps({'files': {r['file_path']: {'session': r} for r in recs[:5]}}), encoding='utf-8')
    coach, box = view._coach_page, view._coach_page.setup_link
    coach.reload()
    assert box.base is None and 'Setup' in box._head.text() and box._btn_setup.isVisibleTo(box)
    view.set_folder(tmp_path / 'svm')
    view.load_setup(tmp_path / 'svm' / 'Road Atlanta' / 'Flying.svm')
    _wait(qapp, box)
    assert [r['sha'] for r in box.rows] == ['r4', 'r3', 'r2', 'r1', 'r5']
    assert 'Oreca 07' in box._head.text()
    assert any(coach._model.itemText(i) == 'Oreca 07' for i in range(coach._model.count()))   # COACH-03: by model
    # a short test: findable, openable, never in the Coach's history
    box._table.selectRow(2)
    assert box._row()['sha'] == 'r2' and not box._btn_hist.isEnabled() and box._btn_diag.isEnabled()
    box._btn_open.click()
    assert opened == [str(tmp_path / 'r2.duckdb')] and view._pages.currentWidget() is view._telemetry_page
    box._btn_diag.click()
    assert diagnosed[-1] == [str(tmp_path / 'r2.duckdb')]      # (opening Telemetry already asked the Diagnosis too)
    assert view._pages.currentWidget() is view._engineer_scroll and view._engineer.stack.currentWidget() is view._coach
    # declared through the History memory, then back to automatic
    box._table.selectRow(0)
    assert box._row()['sha'] == 'r4' and box._btn_declare.isEnabled()
    box._btn_declare.click()
    _wait(qapp, box)
    memory = json.loads((tmp_path / 'race_setup_memory.json').read_text(encoding='utf-8'))
    assert memory['corrections']['r4']['svm_sha'] == a.digest
    assert {r['sha']: r['relation'] for r in box.rows}['r4'] == 'declared'
    box._table.selectRow(0)
    box._btn_auto.click()
    _wait(qapp, box)
    assert {r['sha']: r['relation'] for r in box.rows}['r4'] == 'unknown'
    # the eligible one opens in the Coach's own history
    k = next(i for i, r in enumerate(box.rows) if r['sha'] == 'r1')
    box._table.selectRow(k)
    box._btn_hist.click()
    assert coach.current['sha'] == 'r1' and coach._type.currentData() == 'Qualify'
    # another Base: nothing of the previous one stays
    view.load_setup(tmp_path / 'svm' / 'Road Atlanta' / 'Misil.svm')
    _wait(qapp, box)
    rel = {r['sha']: r['relation'] for r in box.rows}
    assert rel['r3'] == 'credited' and rel['r1'] == 'other' and box._row() is None
    # filters say what they hide
    box._kind.setCurrentIndex(box._kind.findData('Race'))
    assert box.rows == [] and '5' in box._filters.text()
    box._kind.setCurrentIndex(0)
    # a new recording reaches the Coach through the History catalogue
    index.write_text(json.dumps({'files': {r['file_path']: {'session': r} for r in recs}}), encoding='utf-8')
    view._session_panel.catalog_changed.emit([])
    _wait(qapp, box)
    assert 'r6' not in {r['sha'] for r in box.rows}                   # Le Mans: another circuit, said
    assert 'Circuit de la Sarthe' in box._filters.text()
    box._scope.setCurrentIndex(box._scope.findData('car'))
    assert 'r6' in {r['sha'] for r in box.rows}
    # no folder: no Base, no rows
    view.set_folder(tmp_path / 'nothing')
    # COACH-03: no Base: the context's recordings are still listed, none associated to any setup
    assert box.base is None and all(r['relation'] == 'not_base' and r['diffs'] is None for r in box.rows)
    view.shutdown()

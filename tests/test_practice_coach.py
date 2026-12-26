"""PRACTICE-COACH-01: fresh catalog, D1 braking consistency on real-like laps, driving review, reference lap."""
import json
import os
import time
from pathlib import Path

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.driving import race_driving_review as drv
from stintoryx.telemetry import race_reference_laps as refs


# ------------------------------------------------------------------------------------------- catalog freshness
def test_entries_of_an_older_reader_are_inspected_again_once(tmp_path):
    from stintoryx.sessions import race_catalog_index as ci
    folder = tmp_path / 'rec'
    folder.mkdir()
    rec = folder / 'a.duckdb'
    rec.write_bytes(b'x' * 64)
    old = time.time() - 3600
    os.utime(rec, (old, old))
    st = rec.stat()
    index = ci.CatalogIndex(tmp_path / 'index.json')
    session = {'data_status': 'VERIFIED_READY', 'car_setup': {}, 'file_path': str(rec)}
    index.files[str(rec)] = {'size': st.st_size, 'mtime_ns': st.st_mtime_ns, 'session': dict(session),
                             'indexed_at': '2026-11-14T09:15:00+00:00'}      # stored before READER_VERSION
    plan = index.plan([str(folder)])
    assert [p for p, *_ in plan.inspect] == [str(rec)]
    index.apply(plan, {ci.session_key(str(rec)): dict(session)})
    assert index.files[str(rec)]['session']['reader_version'] == ci.READER_VERSION
    assert index.plan([str(folder)]).inspect == []                              # fresh now: never re-read again
    assert 'reader_version' not in index.sessions()[0]                         # the UI's session contract unchanged


# ------------------------------------------------------------------------------------------- D1 consistency
def test_consistency_payload_says_which_laps_and_resolution(tmp_path):
    pytest.importorskip('duckdb')
    from stintoryx.telemetry.race_duckdb import read_preview
    from tests.test_race_stint import _stint_recording
    c = read_preview(_stint_recording(tmp_path / 'c.duckdb', pit=False), include_visual=False)['driving_analysis'][
        'consistency']
    assert c['status'] == 'ready', c
    assert c['laps_used'] == c['laps_available'] == 2 and c['laps_selection'] == 'most_recent'
    assert c['distance_resolution_m'] > 0


# ------------------------------------------------------------------------------------------- driving review
def _laps(n, overlap=0.0, coast=0.01):
    return [{'lap_uid': str(i), 'observed_pedal_overlap_s': overlap, 'observed_coasting_share': coast} for i in range(n)]


def test_review_needs_repeats_and_never_names_a_cause():
    assert drv.review(None, _laps(2, overlap=1.0))['status'] == 'not_enough_laps'
    calm = drv.review({'status': 'ready', 'distance_resolution_m': 8.0, 'matched_zones': [
        {'reference_start_m': 500.0, 'start_distance_spread_m': 12.0}]}, _laps(5))
    assert calm['status'] == 'consistent' and calm['label'] == 'calculated'   # 12 m < 2 x 8 m resolution
    busy = drv.review({'status': 'ready', 'distance_resolution_m': 8.0, 'laps_used': 12, 'laps_available': 13,
                       'matched_zones': [{'reference_start_m': 560.6, 'start_distance_spread_m': 24.3},
                                         {'reference_start_m': 1203.4, 'start_distance_spread_m': 15.0}]},
                      _laps(5, overlap=0.3, coast=0.12))
    codes = {i['code']: i for i in busy['items']}
    assert busy['status'] == 'review_driving_first' and set(codes) == {'repeated_coasting', 'repeated_pedal_overlap',
                                                                       'variable_brake_start'}
    assert [z['start_m'] for z in codes['variable_brake_start']['zones']] == [560.6]
    assert codes['repeated_pedal_overlap']['may_be_intentional'] is True
    assert set(busy['causes']) == {'driver_input', 'setup_or_vehicle_response', 'external_conditions'}
    not_ready = drv.review({'status': 'unavailable'}, _laps(4))
    assert not_ready['status'] == 'consistent' and not_ready['consistency'] == 'unavailable'
    from stintoryx.ui.widgets.race_coach_texts import driving_lines
    lines = driving_lines(busy)
    assert len(lines) == 4 and '561 m' in lines[-1] and '24 m' in lines[-1]      # 560.6 m shown rounded
    assert any('unavailable' in line for line in driving_lines(not_ready))


# ------------------------------------------------------------------------------------------- reference lap
IDENTITY = {'car_id': 'Ferrari 499P', 'circuit_id': 'Fuji Speedway', 'track_layout': 'Fuji Speedway'}
LAP = {'lap_uid': 'complete:7:100-190', 'lap_number': 7, 'lap_time_s': 90.5,
       'sectors': {'s1': 30.0, 's2': 30.0, 's3': 30.5, 'status': 'ok'}}


def test_reference_store_roundtrip_and_fail_closed(tmp_path):
    path = tmp_path / 'refs.json'
    assert refs.get(IDENTITY, path) is None and not path.exists()             # reading never creates the file
    record = refs.save(IDENTITY, LAP, 'a' * 64, 'Fuji.duckdb', path)
    assert record['catalog_lap_uid'] == 'a' * 64 + ':complete:7:100-190' and record['time_label'] == 'measured'
    assert refs.get({**IDENTITY, 'car_id': 'ferrari 499p'}, path)['lap_number'] == 7    # same car, any case
    assert refs.get({**IDENTITY, 'car_id': 'Toyota GR010'}, path) is None
    assert refs.key('Car', 'Track', None) == 'car|track|track' and refs.key('', 'Track', None) is None
    with pytest.raises(ValueError):
        refs.save({'car_id': 'Car'}, LAP, 'a' * 64, 'x', path)                 # incomplete identity: refused
    assert refs.clear(IDENTITY, path) and refs.get(IDENTITY, path) is None
    path.write_text('{"kind": "other"}', encoding='utf-8')
    before = path.read_bytes()
    with pytest.raises(ValueError):
        refs.save(IDENTITY, LAP, 'a' * 64, 'x', path)
    assert path.read_bytes() == before                                         # a damaged file is never overwritten


@pytest.mark.skipif(os.name != 'nt', reason='Qt offscreen on the owner machine')
def test_stint_saves_and_compares_against_the_saved_reference(tmp_path):
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from stintoryx.ui.widgets.race_stint_panel import SAVED, RaceStintPanel
    from stintoryx.ui.widgets.race_stint_texts import text
    lap = lambda n, t: {'lap_uid': f'complete:{n}:x', 'lap_number': n, 'lap_time_s': t, 'pit': False, 'impacts': 0,
                        'sectors': {'s1': t / 3, 's2': t / 3, 's3': t / 3, 'status': 'ok'}, 'channels': {}}
    result = {'file': 'B.duckdb', 'file_sha256': 'b' * 64, 'identity': IDENTITY, 'channel_status': {},
              'pit_events': 'ok', 'laps': [lap(1, 92.0), lap(2, 91.0)], 'stints': []}
    path = tmp_path / 'refs.json'
    refs.save(IDENTITY, LAP, 'a' * 64, 'A.duckdb', path)                       # saved from another recording (A)
    panel = RaceStintPanel()
    panel.reference_path = path
    panel._show(result)
    assert panel._ref.currentData() == SAVED                                   # the saved reference is the default
    assert panel.reference()['lap_time_s'] == 90.5 and panel._table.item(0, 5).text() == '+1.500'
    assert text('summary.reference_saved', n=7, time='1:30.500', file='A.duckdb') in panel._summary.text()
    assert not panel._btn_save_ref.isEnabled()                                 # the saved one is not saved again
    panel._ref.setCurrentIndex(panel._ref.findData('complete:2:x'))
    assert panel._btn_save_ref.isEnabled()
    panel.save_reference()
    assert refs.get(IDENTITY, path)['file_sha256'] == 'b' * 64 and panel.reference()['lap_time_s'] == 91.0
    live = dict(result, live=True)
    panel.set_live(live)
    assert not panel._btn_save_ref.isEnabled() and panel._ref.findData(SAVED) == -1    # live never uses it


@pytest.mark.skipif(os.name != 'nt', reason='Qt offscreen on the owner machine')
def test_compare_marks_the_reference_and_proposes_it_as_a(tmp_path):
    from types import SimpleNamespace
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from stintoryx.ui.widgets.race_compare_panel import RaceComparePanel
    path = tmp_path / 'refs.json'
    refs.save(IDENTITY, LAP, 'a' * 64, 'A.duckdb', path)
    panel = RaceComparePanel()
    panel.reference_path = path
    session = SimpleNamespace(car_name='Ferrari 499P', circuit_id='Fuji Speedway', track_layout='Fuji Speedway')
    ref_uid, other_uid = 'a' * 64 + ':complete:7:100-190', 'b' * 64 + ':complete:2:x'
    panel._choices = [SimpleNamespace(lap_uid=ref_uid, session=session), SimpleNamespace(lap_uid=other_uid, session=session)]
    panel._reference_uids = panel._saved_reference_uids()
    assert panel._reference_for(panel._choices[1]) == ref_uid                 # A proposed for B's car / track
    assert panel._reference_for(panel._choices[0]) is None                    # never the same lap on both sides

"""OFFLINE-TRAMOS-01: recordings without a complete verified lap are classified and their synchronized partial
segments reach the Diagnosis, without any lap, sector, comparison or setup proposal being made from them."""
import io
import json
import os

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.driving import race_driving_review as drv
from stintoryx.engineering import race_engineer_coach as coach
from stintoryx.sessions.race_catalog import RealSessionInfo


def _session(**kw):
    base = dict(session_id='s', file_path='f', file_name='f.duckdb', file_size_bytes=1, file_sha256='a' * 64,
                circuit_id='C', track_layout='C', car_name='Car', car_class='GT3', session_type='Practice',
                session_date='', gps_duration_s=60.0, complete_lap_count=0, partial_segment_count=0)
    return RealSessionInfo(**dict(base, **kw))


def test_four_classes_never_call_a_lapless_file_defective():
    assert _session(complete_lap_count=3, partial_segment_count=2).recording_class == 'complete'
    assert _session(partial_segment_count=1).recording_class == 'partial'
    assert _session(analysis_reason='clock_or_units_unverified:time_nonmonotonic').recording_class == 'unsynchronized'
    assert _session(analysis_reason='no_distance').recording_class == 'insufficient'
    assert _session(data_status='DATA_ERROR').recording_class == 'unreadable'
    old = RealSessionInfo.from_dict({k: v for k, v in _session(partial_segment_count=1).to_dict().items()
                                     if k != 'analysis_reason'})          # an index entry written before the field
    assert old.analysis_reason == '' and old.recording_class == 'partial'
    from stintoryx.sessions.race_catalog_index import READER_VERSION
    assert READER_VERSION >= 3                                            # entries re-inspected once for the field


def _da(**kw):
    seg = {'complete_lap_verified': False, 'covered_duration_s': 241.0, 'distance_span_m': 13546.0,
           'brake_events_count': 19, 'observed_coasting_share': 0.0087, 'observed_pedal_overlap_s': 0.5,
           'minimum_speed_mps': 0.0, 'maximum_speed_mps': 79.3, 'verification_status': 'ambiguous'}
    return dict({'status': 'ready', 'contract_verified': True, 'laps': [seg, dict(seg, complete_lap_verified=True)]}, **kw)


def test_segments_use_only_synchronized_partial_segments():
    out = drv.segments(_da())
    assert out['count'] == 1 and out['label'] == 'calculated' and out['segments'][0]['max_kmh'] == 285
    assert 'lap_times' in out['not_available'] and 'setup_proposals' in out['not_available']
    assert drv.segments(_da(contract_verified=False)) is None               # no verified clock/units: nothing
    assert drv.segments({'status': 'unavailable', 'reason_code': 'clock_or_units_unverified'}) is None
    assert drv.segments(_da(laps=[])) is None


def test_coach_process_sends_segments_then_still_fails(monkeypatch, capsys):
    monkeypatch.setattr(coach, 'extract', lambda p: (_ for _ in ()).throw(coach.NoVerifiedLap(drv.segments(_da()))))
    monkeypatch.setattr('sys.stdin', io.StringIO(json.dumps({'paths': ['x.duckdb']}) + '\n'))
    coach.main()
    items = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [i['type'] for i in items] == ['segments', 'error'] and items[1]['reason'] == 'no_verified_lap'
    monkeypatch.setattr(coach, 'extract', lambda p: (_ for _ in ()).throw(coach.NoVerifiedLap(None)))
    monkeypatch.setattr('sys.stdin', io.StringIO(json.dumps({'paths': ['x.duckdb']}) + '\n'))
    coach.main()
    assert [json.loads(line)['type'] for line in capsys.readouterr().out.splitlines()] == ['error']


@pytest.mark.skipif(os.name != 'nt', reason='Qt offscreen on the owner machine')
def test_diagnosis_shows_segments_for_the_failed_file_and_keeps_the_report_contract(tmp_path):
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from stintoryx.ui.widgets.race_coach_panel import RaceCoachPanel
    from stintoryx.ui.widgets.race_coach_texts import text
    from stintoryx.ui.widgets.race_history_panel import _class_label
    panel = RaceCoachPanel(lambda: (None, None), lambda: None, tmp_path / 'trials.json', tmp_path / 'profile.json',
                           feedback_path=tmp_path / 'feedback.json')
    panel._reader.start = lambda *a, **k: 1
    panel.analyze_paths([tmp_path / 'Sarthe_GT3.duckdb'])
    panel._reader.segments.emit(1, drv.segments(_da()))
    panel._on_failed(1, 'no_verified_lap')
    assert not panel._segments.isHidden() and 'Sarthe_GT3.duckdb' in panel._segments.text()
    assert text('seg.na') in panel._segments.text() and panel.result is None     # never a Diagnosis result
    assert panel.recs == [] or panel._list.count() == 0                          # no setup proposal from segments
    panel.analyze_paths([tmp_path / 'other.duckdb'])
    assert panel._segments.isHidden()                                            # another analysis: gone
    from stintoryx.ui.widgets.race_stint_texts import text as stint_text
    assert _class_label(_session(partial_segment_count=2)) == stint_text('class.partial')
    assert 'time_nonmonotonic' in _class_label(_session(analysis_reason='clock_or_units_unverified:time_nonmonotonic'))
    assert _class_label(_session(data_status='DATA_ERROR', status_reason='Archivo dañado')) == 'Archivo dañado'

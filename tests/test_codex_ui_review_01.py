"""CODEX-UI-REVIEW-01: one regression per confirmed finding (docs/reviews/CODEX_UI_REVIEW_01.md). SYNTHETIC data."""
import json
import os
from types import SimpleNamespace

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.driving import performance_coach as pc
from stintoryx.driving import performance_lab as pl
from tests import test_performance_coach as base
from tests import test_performance_lab as lab_tests


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


# ---------------------------------------------------------------- H1 · the circuit is part of the identity
def _gp(sha, circuit, date='2026-11-01T10'):
    e = base._entry(sha, date, base.T)
    e['session'].update(track_layout='GP', circuit_id=circuit)
    return e


def test_two_circuits_with_the_same_layout_name_are_two_identities():
    idx = base._index(_gp('a1', 'Fuji Speedway'), _gp('b1', 'Algarve International Circuit', '2026-11-02T10'))
    keys = {i['key'] for i in pc.identities(idx)}
    assert len(keys) == 2
    fuji = pc.sessions(idx, f'{base.CAR}|{base.CLASS}|Fuji Speedway|GP')[0]
    algarve = pc.sessions(idx, f'{base.CAR}|{base.CLASS}|Algarve International Circuit|GP')[0]
    assert pc.comparable(fuji, algarve) == 'identity' and pc.certifiable(fuji, algarve) == 'identity'


def test_a_goal_keeps_its_circuit_and_an_old_one_is_recovered_only_when_verifiable(tmp_path):
    idx = base._index(_gp('a1', 'Fuji Speedway'))
    s = pc.sessions(idx, f'{base.CAR}|{base.CLASS}|Fuji Speedway|GP')[0]
    drill = {'category': 'apex', 'metric': 'min_kmh', 'zone': 'Z1', 'at_m': 561, 'sector': None, 'laps': 5,
             'baseline': 6.5, 'target': 1.0, 'reference': 77.5}
    g = pc.create_goal('Piloto', False, s['identity'], 'Practice', drill, s, tmp_path / 't.json')
    assert g['identity']['circuit'] == 'Fuji Speedway'
    old = dict(g, identity={k: v for k, v in g['identity'].items() if k != 'circuit'})   # saved before the fix
    assert pc.goal_identity(old, idx)['circuit'] == 'Fuji Speedway'                    # by its base session's SHA
    assert pc.goal_identity(old, base._index(_gp('zz', 'Fuji Speedway'))) is None      # base session not in catalogue
    other_car = dict(old, identity=dict(old['identity'], car='Another'))
    assert pc.goal_identity(other_car, idx) is None                                   # catalogue disagrees
    assert pc.goals_for({'goals': [old]}, 'Piloto', pc.ident_key(s['identity']), idx) == [old]
    assert pc.goals_for({'goals': [old]}, 'Piloto', pc.ident_key(s['identity'])) == []    # never matched blindly


def test_an_unverifiable_goal_is_never_evaluated(tmp_path, qapp, monkeypatch):
    from stintoryx.ui.widgets.performance_coach_texts import text
    view = base._view(tmp_path, monkeypatch)
    coach = view._coach_page
    try:
        coach.analyse_history()
        coach.analyse_session(0)
        coach.prepare()
        g = coach.set_goal(0)
        path = tmp_path / 'race_training.json'
        data = json.loads(path.read_text(encoding='utf-8'))
        data['goals'][0]['identity'].pop('circuit')
        data['goals'][0]['base_session']['sha'] = 'unknown'
        path.write_text(json.dumps(data), encoding='utf-8')
        before = path.read_text(encoding='utf-8')
        assert coach.evaluate(g['id']) is None and coach._progress.text() == text('ev.identity_incomplete')
        assert path.read_text(encoding='utf-8') == before
    finally:
        view.close()


# ---------------------------------------------------------------- H2 · a failed read never replaces a saved evaluation
def test_a_failed_read_keeps_the_saved_evaluation_and_is_retried(tmp_path, qapp, monkeypatch):
    from stintoryx.ui.widgets.performance_coach_panel import PerformanceCoachPanel
    from stintoryx.ui.widgets.performance_coach_texts import text
    real_read = PerformanceCoachPanel._read
    view = base._view(tmp_path, monkeypatch)
    coach = view._coach_page
    try:
        coach.analyse_history()
        coach.analyse_session(0)
        coach.prepare()
        g = coach.set_goal(0)
        coach.evaluate(g['id'])
        saved = pc.load(tmp_path / 'race_training.json')[0]['goals'][0]['evaluation']
        assert saved['status'] in ('sustained', 'reached')
        good = PerformanceCoachPanel._read

        def failing(self, sessions, then):           # a3 times out in the isolated reader
            good(self, [s for s in sessions if s['sha'] != 'a3'], lambda: None)
            self.details['a3'] = None
            then()
        monkeypatch.setattr(PerformanceCoachPanel, '_read', failing)
        assert coach.evaluate(g['id']) is not None
        assert pc.load(tmp_path / 'race_training.json')[0]['goals'][0]['evaluation'] == saved
        assert text('ev.read_failed', files='a3.duckdb') in coach._progress.text() and coach.evaluation is None
        queued = []
        monkeypatch.setattr(coach, '_next_read', lambda: queued.extend(coach._queue))
        real_read(coach, [s for s in coach.rows if s['sha'] in ('a2', 'a3')], lambda: None)
        assert [s['sha'] for s in queued] == ['a3']                # the failed one is read again, the good one not
    finally:
        view.close()


def test_a_failed_lab_read_keeps_the_saved_segment_evaluation(tmp_path, qapp, monkeypatch):
    view = lab_tests._lab_view(tmp_path, monkeypatch)
    coach = view._coach_page
    try:
        coach.analyse_history()
        coach.analyse_session(0)
        coach.lab.analyse()
        coach.prepare()
        g = coach.set_goal(0)
        coach.evaluate(g['id'])
        saved = pc.load(tmp_path / 'race_training.json')[0]['goals'][0]['evaluation']
        assert saved['status'] == 'reached'
        later = [s for s in coach.rows if s['sha'] in ('a2', 'a3')]
        results = [(later[0], [], None), (later[1], None, 'read_failed')]   # a3: the lab read failed
        assert coach._finish_lab_evaluation(pc.load(tmp_path / 'race_training.json')[0]['goals'][0], later,
                                            results) is None
        assert pc.load(tmp_path / 'race_training.json')[0]['goals'][0]['evaluation'] == saved
    finally:
        view.close()


# ---------------------------------------------------------------- H3 · the Telemetry focus belongs to its own load
def test_the_telemetry_focus_is_bound_to_the_load_that_asked_for_it(tmp_path, qapp, monkeypatch):
    from PySide6.QtWidgets import QComboBox
    view = lab_tests._lab_view(tmp_path, monkeypatch)
    try:
        focused = []
        monkeypatch.setattr(view._telemetry._timeline, 'focus_interval', lambda a, b: focused.append((a, b)))
        view._open_race_moment(str(tmp_path / 'missing.duckdb'), 1.0, 2.0, 'Z1')    # cannot open: nothing kept
        assert view._race_focus is None and view._race_note is None
        view._race_focus, view._race_note = (12.0, 13.0), 'Z1'
        view._race_focus_path, view._telemetry_path = 'C:/x/A.duckdb', 'C:/x/B.duckdb'
        view._apply_race_focus({'track': 'x'})                                      # B loaded: A's focus is dropped
        assert focused == [] and view._race_focus is None and view._race_note is None
        combo = QComboBox()
        combo.addItems(['lap 1', 'lap 2'])
        view._telemetry._lap_combo = combo
        view._telemetry._lap_entries = [{'gps_span': (0.0, 10.0)}, {'gps_span': (10.0, 20.0)}]
        view._race_focus, view._race_focus_path, view._telemetry_path = (12.0, 13.0), 'C:/x/A.duckdb', 'C:/x/A.duckdb'
        view._apply_race_focus({'track': 'x'})
        assert combo.currentIndex() == 1 and focused[-1] == (12.0, 13.0)          # its lap first, then the segment
    finally:
        view.close()


# ---------------------------------------------------------------- M1 · coverage and totals
def test_coverage_starts_at_a_grid_point_every_lap_has_and_a_partial_total_is_not_shown():
    p0 = lab_tests.prof(lab_tests.synth(1, d0=0.0))
    p1 = lab_tests.prof(lab_tests.synth(2, d0=0.004))
    assert p1['d0'] == 0.0 and p1['grid']['t'][0] is None          # rounded origin, uncovered first grid point
    start, _end = pl.common([p0, p1])
    assert start == 5.0 and all(pl.time_at(p, start) is not None for p in (p0, p1))
    rows = pl.table([p0, p1] + [lab_tests.prof(lab_tests.synth(n)) for n in range(3, 6)])
    assert rows[0]['n'] == 5                                       # no lap left out of the first segment
    cand = lab_tests.prof(lab_tests.synth(3))
    assert pl.compare(p0, cand)['total'] is not None
    k = cand['starts'].index(cand['starts'][1])
    cand['tb'][k] = None                                           # one segment bound without coverage in this lap
    cand['grid']['t'][int(cand['starts'][1] // 5)] = None
    cand['grid']['t'][int(cand['starts'][1] // 5) + 1] = None
    cmp = pl.compare(p0, cand)
    assert any(r['delta'] is None for r in cmp['rows']) and cmp['total'] is None


# ---------------------------------------------------------------- M2/M7 · charts share one domain; the Engineer sees the pair on screen
def test_the_four_charts_share_one_domain_and_the_engineer_follows_the_pair(tmp_path, qapp, monkeypatch):
    view = lab_tests._lab_view(tmp_path, monkeypatch)
    coach, lab = view._coach_page, view._coach_page.lab
    try:
        coach.analyse_history()
        coach.analyse_session(0)
        lab.analyse()
        lab.focus('Z1')
        ranges = {c._x_range for c in lab._charts.values()}
        marks = {c._marks for c in lab._charts.values()}
        r = lab.segment()
        assert len(ranges) == 1 and len(marks) == 1 and marks.pop() == (r['from_m'], r['to_m'])
        lab._cand.setCurrentIndex(lab._cand.findData('s:6'))          # another lap on screen ...
        cmp_lines = [x[1] for x in pc.snapshot()['session'] if x[1].startswith(('Laboratorio, vuelta', 'Lab, lap'))]
        assert lab.cand['n'] == 6 and cmp_lines and all('#6 (a1.duckdb)' in x for x in cmp_lines)   # ... and here
    finally:
        view.close()


# ---------------------------------------------------------------- M4/M5 · reads: only what is needed, one at a time
def test_a_second_lab_read_is_refused_and_delivered_results_are_released(qapp, monkeypatch):
    from stintoryx.ui.widgets.performance_lab_panel import DrivingLabPanel
    lab = DrivingLabPanel()
    monkeypatch.setattr(lab._reader, 'start', lambda *a, **k: 1)
    first, second = [], []
    s = {'sha': 'a1', 'file': 'a1.duckdb', 'path': 'C:/x/a1.duckdb'}
    assert lab.read_profiles([(s, ['a1:x'])], first.append) is True
    assert lab.read_profiles([(s, ['a1:y'])], second.append) is False and lab._then is not None
    lab._on_read(1, [{'type': 'lab', 'file_sha256': 'a1', 'profiles': []}])
    assert first == [[(s, [], None)]] and second == [] and lab._results == [] and lab._jobs == []


def test_an_evaluation_asks_only_for_the_laps_a_block_can_use(tmp_path, qapp, monkeypatch):
    view = lab_tests._lab_view(tmp_path, monkeypatch)
    coach = view._coach_page
    try:
        coach.analyse_history()
        coach.analyse_session(0)
        coach.lab.analyse()
        coach.prepare()
        g = coach.set_goal(0)
        asked = []
        monkeypatch.setattr(coach.lab, '_usable_uids', lambda s, d: [f"{s['sha']}:u{k}" for k in range(30)])
        monkeypatch.setattr(coach.lab, 'read_profiles', lambda jobs, then, **kw: asked.extend(jobs) or True)
        coach.evaluate(g['id'])
        assert asked and all(len(uids) == 2 * pl.BLOCK for _s, uids in asked)
    finally:
        view.close()


# ---------------------------------------------------------------- M6 · a failed A/B jump keeps the previous pair
def test_a_failed_ab_jump_does_not_touch_the_previous_pair(tmp_path, qapp, monkeypatch):
    view = lab_tests._lab_view(tmp_path, monkeypatch)
    try:
        panel = view._session_panel.compare_panel
        panel._choices = [SimpleNamespace(lap_uid='known')]
        touched = []
        monkeypatch.setattr(panel, 'select', lambda side, uid: touched.append((side, uid)) or True)
        assert view._open_lab_ab('known', 'missing') is False and touched == []
    finally:
        view.close()

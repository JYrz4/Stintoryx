"""CODE-REVIEW-02: one regression test per defect confirmed from the second independent review (SYNTHETIC data). Each
test fails on 858bac3 and passes with the correction."""
import os

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.strategy import competition as comp  # noqa: E402
from stintoryx.engineering import race_engineer_session as ses  # noqa: E402
from stintoryx.strategy import strategy_v3 as sv  # noqa: E402
from tests.test_strategy_v3 import UTC0, _params, _race  # noqa: E402


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def setup(tmp_path):
    from tests.test_race_engineer_session import SVM, read_setup
    path = tmp_path / 'base.svm'
    path.write_text(SVM, encoding='utf-8')
    return read_setup(path)


# ------------------------------------------------------------------ C1 (P0) a paired axle change on one wheel only
def test_a_paired_axle_change_applied_on_one_side_is_not_the_planned_change(setup):
    from tests.test_race_engineer_session import _session
    change = {'code': 'x', 'item': 0, 'key': 'RideHeightSetting', 'section': 'FRONTLEFT', 'raw': '0', 'annotation': '',
              'direction': 'higher', 'risk': '', 'axle_paired': True, 'target': 1}
    ref = _session(setup, 'ref', times=[100.0, 100.2, 100.1, 100.3, 100.2], at='2026-11-01T10_00_00Z')
    fast = [99.2, 99.3, 99.1, 99.4, 99.3]
    one = ses.evaluate(ref, _session(setup, 'one', change={('FRONTLEFT', 'RideHeightSetting'): 1}, times=fast,
                                     at='2026-11-01T11_00_00Z'), [change], 'race')
    assert not one['attributable'] and 'changes_not_applied' in one['blocks'] and one['missing']
    both = ses.evaluate(ref, _session(setup, 'both', change={('FRONTLEFT', 'RideHeightSetting'): 1,
                                                             ('FRONTRIGHT', 'RideHeightSetting'): 1},
                                      times=fast, at='2026-11-01T11_00_00Z'), [change], 'race')
    assert both['attributable'] and both['missing'] == []
    loose = ses.evaluate(ref, _session(setup, 'loose', change={('FRONTLEFT', 'RideHeightSetting'): 2},
                                       times=fast, at='2026-11-01T11_00_00Z'), [dict(change, target=None)], 'race')
    assert 'changes_not_applied' in loose['blocks'] and '(partial)' in loose['missing'][0]   # no target: still both


# ------------------------------------------------------------------ C2 (P1) an A/B/A read for one test, a later test
def test_an_aba_read_for_one_test_never_lands_on_a_test_planned_meanwhile(tmp_path, qapp, monkeypatch):
    from tests.test_stabilization_01 import _evaluated_aba
    from stintoryx.ui.widgets.engineer_v3_texts import text
    view, s, p = _evaluated_aba(tmp_path, monkeypatch)
    coach = view._coach_page
    try:
        real = coach._detail_for
        held = []
        monkeypatch.setattr(coach, '_detail_for', lambda rows, then: held.append((rows, then)))
        first = dict(s.pending)
        p.evaluate()                                                  # T1: the runs are being read...
        s.pending = dict(first, id='fedcba987654')                    # ...and T2 is planned meanwhile
        real(*held[0])                                                # the reply of T1's read arrives
        assert p.measured is None and p._aba.text() == text('aba_stale')
        gen = p._gen
        p._legs['B'].setCurrentIndex(0)
        p.evaluate()                                                  # an early return also ends the older read
        assert p._gen == gen + 1
    finally:
        view.close()


# ------------------------------------------------------------------ C3 (P1) learning's final = the latest result
def test_learning_compares_the_plan_with_the_latest_result_never_the_longest(tmp_path, qapp, monkeypatch):
    from stintoryx.sessions import race_analysis as ra
    from tests.test_competition_center import _view
    from tests.test_competition_center_02 import PAST, _iso, _outputs, _xml
    view = _view(tmp_path)
    bar = view._competition
    try:
        e = bar.new_event()
        long_ = ra.analyze(_xml(tmp_path / 'long.xml', PAST, laps=30, stop_lap=10), 'Race')
        short = ra.analyze(_xml(tmp_path / 'short.xml', PAST + 86400, laps=25, stop_lap=10), 'Race')   # reloaded earlier
        ref = comp.race_ref(short)
        plan = {'id': 'p', 'frozen_at': _iso(PAST - 3600), 'outputs': _outputs(), 'provenance': {}}
        bar.current = dict(e, race=ref)
        bar._mine = lambda: ([dict(e, race=ref, plans=[plan])], None)
        seen = []
        real = comp.review_plan
        monkeypatch.setattr(comp, 'review_plan', lambda pl, a: seen.append(a['summary']['laps']) or real(pl, a))
        item = {'summaries': [comp.race_summary(long_), comp.race_summary(short)],
                'races': [comp.slim(long_), comp.slim(short)]}
        assert bar.learning_from(item)['events'] == 1 and seen == [25]
        tie = dict(comp.race_summary(long_), start_utc=PAST + 86400)  # two results with the same start: undecided
        seen.clear()
        assert bar.learning_from(dict(item, summaries=[tie, comp.race_summary(short)]))['events'] == 0 and seen == []
    finally:
        view.close()


# ------------------------------------------------------------------ C4 (P1) two stops each in its window, one stint too long
def test_two_stops_inside_their_windows_with_a_stint_over_capacity_are_not_inside():
    plan = {'outputs': {'laps': 20, 'stops': 2, 'max_stint': 8, 'lap_s': 90.0, 'nrg_per_lap': None,
                        'formation_laps': 0, 'safety_laps': 0, 'stints': [6, 7, 7],
                        'pit_windows': [[1, 4, 8], [2, 12, 16]]}, 'provenance': {}}
    rows = [r for r in comp.review_plan(plan, _race(UTC0, laps=20, stops=(4, 16)))['rows'] if r['key'] == 'pit_window']
    assert rows[0]['inside'] is True
    assert rows[1]['inside'] is False and rows[1]['stint_over'] == 12        # 4 -> 16: 12 laps, capacity 8
    ok = [r for r in comp.review_plan(plan, _race(UTC0, laps=20, stops=(6, 13)))['rows'] if r['key'] == 'pit_window']
    assert all(r['inside'] for r in ok)


# ------------------------------------------------------------------ C5 (P1) another identity on the selector
def test_choosing_another_identity_drops_the_previous_evidence_and_preparation(qapp):
    from stintoryx.ui.widgets.strategy_v3_panel import StrategyV3Panel
    panel = StrategyV3Panel()
    try:
        rows = [{'source': 'lmu', 'session': 'Race', 'car_type': c, 'track': t, 'path': f'X:/{c}.xml'}
                for c, t in (('Oreca 07', 'Algarve International Circuit'), ('Ferrari 499P', 'Fuji Speedway'))]
        panel.races = lambda: rows
        panel.refresh_identities()
        panel.items = sv.evidence_from_results({'a.xml': _race(UTC0)})
        panel._show_evidence()
        panel._recompute()
        panel._fields['laps'].setText('40')
        panel._fields['fuel_budget'].setText('100')
        assert panel.prepare() and panel.prep
        panel._identity.setCurrentIndex(1 - panel._identity.currentIndex())
        assert panel.items == [] and panel.params is None and panel.prep is None
        assert panel.freeze() in (None, False)
    finally:
        panel.close()


# ------------------------------------------------------------------ C6 (P2) closing the view ends its readers
def test_closing_the_engineer_view_ends_the_segment_extraction_and_the_history_scan(tmp_path, qapp):
    from tests.test_competition_center import _view
    view = _view(tmp_path)
    calls = []
    view._segments.cancel = lambda silent=False: calls.append('segments')
    view._session_panel._reader.cancel = lambda silent=False: calls.append('history')
    view._segment_rid = 3
    view.shutdown()
    assert 'segments' in calls and 'history' in calls and view._segment_rid is None
    opened = []
    view._open_telemetry_for_session = lambda *a, **k: opened.append(a)
    view._on_segment(3, [{'type': 'result', 'result': {'path': __file__}}])
    assert opened == []                                              # a late extraction never reopens Telemetry
    view.close()


# ------------------------------------------------------------------ C7 (P1) the frozen pace includes the saving cost
def test_the_frozen_pace_is_the_one_with_the_declared_saving_cost():
    p = _params(fuel=(1.0, 1.0, 1.0), ve=(2.0, 2.0, 2.0), pace=(89.0, 90.0, 91.0))
    t = {'laps': 40, 'fuel_budget_pct': 100.0, 've_budget_pct': 100.0, 'saving_cost_s_per_lap': 5.0}
    saving = sv.evaluate(p, t, 0, 'balanced', saving_pct=10.0)
    assert sv.outputs(p, t, saving)['lap_s'] == pytest.approx(95.0)
    assert sv.outputs(p, t, sv.evaluate(p, t, 1, 'balanced'))['lap_s'] == pytest.approx(90.0)

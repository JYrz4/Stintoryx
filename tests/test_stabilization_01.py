"""STABILIZATION-01: one regression test per defect confirmed from the independent audit (SYNTHETIC data; the real-data
flows are the documented demonstration). Each test fails on b44d524 and passes with the correction."""
import json
import os

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.engineering import race_engineer_session as ses  # noqa: E402
from stintoryx.strategy import strategy_v3 as sv  # noqa: E402
from tests.test_strategy_v3 import UTC0, _params, _race  # noqa: E402


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


# ------------------------------------------------------------------ Engineer V3: A/B/A attribution
def _evaluated_aba(tmp_path, monkeypatch):
    """The ENGINEER-V3 cycle up to an evaluated A/B/A of the pending test (B carries the change)."""
    from tests.test_engineer_v3 import _v3_view
    view = _v3_view(tmp_path, monkeypatch)
    s, coach, p = view._session, view._coach_page, view._v3
    coach.analyse_history()
    coach.analyse_session(0)
    coach.lab.analyse()
    s._feel.setPlainText('Subvira en la entrada')
    s.interpret()
    p.diagnose()
    p.prepare()
    assert p.to_session() and s.pending
    rows = coach.rows
    rows[1]['setup'] = 'candidate'
    for leg, k in (('A', 0), ('B', 1), ('A2', 2)):
        p._legs[leg].setCurrentIndex(p._legs[leg].findData(rows[k]['sha']))
    p._feel.setCurrentIndex(p._feel.findData('better'))
    p.evaluate()
    assert p.measured is not None
    s._verdict.setCurrentIndex(s._verdict.findData('better'))
    s._decision.setCurrentIndex(s._decision.findData('keep'))
    return view, s, p


def test_keep_never_stamps_an_aba_of_another_test_onto_the_pending_one(tmp_path, qapp, monkeypatch):
    """P0-1: an A/B/A evaluated for one test is not saved under a later test (another id or other changes)."""
    from stintoryx.ui.widgets.engineer_v3_texts import text
    view, s, p = _evaluated_aba(tmp_path, monkeypatch)
    try:
        first = dict(s.pending)
        s.pending = dict(first, id='fedcba987654')                    # another pending test
        assert p.keep() is False and p.measured is None and p._status.text() == text('aba_stale')
        assert s.v3_measured is None or s.v3_measured.get('session_id') != 'fedcba987654'
        s.pending = dict(first, changes=[dict(c, key='RearAntiSwaySetting') for c in first['changes']])
        p.evaluate()                                                  # evaluated for THESE changes: kept
        s.pending = first
        assert p.keep() is False                                      # ...but the test's changes are other ones
        p.evaluate()
        assert p.keep() and s.pending is None
        stored = json.loads((tmp_path / 'race_engineer_sessions.json').read_text(encoding='utf-8'))['sessions'][0]
        assert stored['id'] == first['id'] and stored['result']['measured']['kind'] == 'aba'
        assert 'for_test' not in stored['result']['measured']
    finally:
        view.close()


@pytest.fixture
def setup(tmp_path):
    from tests.test_race_engineer_session import SVM, read_setup
    path = tmp_path / 'base.svm'
    path.write_text(SVM, encoding='utf-8')
    return read_setup(path)


def test_a_change_applied_the_other_way_is_not_the_planned_change(setup):
    """P0-2: with a known target index, the run must carry exactly that index (not the opposite step)."""
    from stintoryx.engineering import race_engineer_coach as coach
    from tests.test_race_engineer_session import _session
    parsed = ses.parse_sensations('Subvira en la entrada')
    change = ses.package(ses.propose(parsed['items'], setup, coach.validate_profile({})))[0]
    raw = int(change['raw'])
    planned = dict(change, target=raw + 1)
    ref = _session(setup, 'ref', times=[100.0, 100.2, 100.1, 100.3, 100.2], at='2026-11-01T10_00_00Z')
    fast = [99.2, 99.3, 99.1, 99.4, 99.3]
    key = ('SUSPENSION', 'FrontAntiSwaySetting')
    wrong = ses.evaluate(ref, _session(setup, 'w', change={key: raw - 1}, times=fast, at='2026-11-01T11_00_00Z'),
                         [planned], 'race')
    assert not wrong['attributable'] and 'changes_not_applied' in wrong['blocks']
    assert wrong['missing'] and f'#{raw + 1}' in wrong['missing'][0]
    right = ses.evaluate(ref, _session(setup, 'r', change={key: raw + 1}, times=fast, at='2026-11-01T11_00_00Z'),
                         [planned], 'race')
    assert right['attributable'] and right['missing'] == []
    # without a known target (ordinal mapping) the earlier rule is unchanged
    assert ses.evaluate(ref, _session(setup, 'o', change={key: raw - 1}, times=fast, at='2026-11-01T11_00_00Z'),
                        [dict(change, target=None)], 'race')['missing'] == []


# ------------------------------------------------------------------ Competition: the plan prior to the FIRST sitting
def _bar_v1(tmp_path, frozen_ts):
    from stintoryx.strategy import competition as comp
    from tests.test_strategy_v3 import _bar_with_v3_plan
    view, bar, e, plan = _bar_with_v3_plan(tmp_path)
    from datetime import datetime, timezone
    v1 = {k: v for k, v in plan.items() if k != 'strategy'}
    v1.update(id='v1', frozen_at=datetime.fromtimestamp(frozen_ts, timezone.utc).isoformat(), engine='v1')
    return view, bar, dict(e, plans=[v1]), comp


def test_a_plan_frozen_during_the_pause_of_a_resumed_race_is_not_a_forecast(tmp_path, qapp):
    """P0-3: first sitting at T, plan frozen at T+30 min, the resumed sitting at T+60 min is the linked result."""
    first_utc = UTC0
    view, bar, e, comp = _bar_v1(tmp_path, first_utc + 1800)
    try:
        resumed = _race(first_utc + 3600, file='resumed.xml', start_et=72.4)
        e = dict(e, race=comp.race_ref(resumed))
        panel = view._session_panel.analysis_panel
        panel.races = [{'source': 'lmu', 'session': 'Race', 'car_type': 'Oreca 07', 'car': 'Car #7',
                        'track': 'Algarve International Circuit', 'path': f'X:/results/{f}', 'file': f, 'time': t}
                       for f, t in (('first.xml', 'a'), ('resumed.xml', 'b'))]
        sent = []
        bar._v3_reader.start = lambda req, **kw: sent.append(req) or 5
        from stintoryx.ui.widgets.strategy_v3_texts import text as v3_text
        assert bar._review_lines(e, resumed)[-1] == v3_text('rv3.chain_reading')
        assert sent[0]['strategy'] is None and len(sent[0]['races']) == 2
        bar._on_v3_review(5, [{'type': 'review', 'eligibility': 'ok', 'first_start_utc': first_utc,
                               'final': 'resumed.xml', 'slim': comp.slim(resumed)}])
        from stintoryx.ui.widgets.competition_plan_texts import text as plan_text
        assert bar._review_lines(e, resumed) == [plan_text('rv2.posterior')]
        # a single result of that car and circuit: no reader, the linked start decides (unchanged)
        panel.races = panel.races[1:]
        sent.clear()
        lines = bar._review_lines(e, resumed)
        assert sent == [] and lines != [plan_text('rv2.posterior')]   # the linked start is after the freeze
    finally:
        view.close()


def test_the_core_reader_gives_a_chain_without_a_strategy():
    """The reader's chain-only review (v1 plans): first sitting and final, never a V3 evaluation."""
    import io
    import sys
    a = _race(UTC0, file='a.xml', laps=30, stops=(13,))
    b = _race(UTC0 + 86400, file='b.xml', laps=40, redrive=(20, 1.5))
    old_in, old_out, old_read = sys.stdin, sys.stdout, sv._read
    sys.stdin = io.StringIO(json.dumps({'mode': 'review', 'races': [], 'me': 'X:/results/b.xml', 'strategy': None}) + '\n')
    sys.stdout = io.StringIO()
    sv._read = lambda races, me=None: ({'a.xml': a, 'b.xml': b}, [], None)
    try:
        sv.main()
        item = json.loads(sys.stdout.getvalue().splitlines()[0])
    finally:
        sys.stdin, sys.stdout, sv._read = old_in, old_out, old_read
    assert item['eligibility'] == 'ok' and item['first_start_utc'] == UTC0 and item['final'] == 'b.xml'
    assert 'review' not in item and item['slim']['race']['file'] == 'b.xml'


# ------------------------------------------------------------------ Reconstruction
def test_the_reconstruction_sends_every_result_and_the_reader_counts_what_it_left_out(tmp_path, qapp):
    """P0-5: 61 results: the file on screen is the 61st; the reader (not the interface) applies the limit."""
    from stintoryx.telemetry import race_multi as rm
    from tests.test_race_data_02 import _resumed, _story_with
    an, _a, _b = _resumed()
    panel, story = _story_with(tmp_path, an, [])
    try:
        sent = []
        story._chain.start = lambda payload, **kw: sent.append(payload) or 1
        story._chain.cancel = lambda silent=False: None
        panel.races = [{'source': 'lmu', 'session': 'Race', 'car': story.analysis['race']['vehicle'], 'track': 'Algarve',
                        'path': f'X:/r{k:02d}.xml'} for k in range(60)] + [
            {'source': 'lmu', 'session': 'Race', 'car': story.analysis['race']['vehicle'], 'track': 'Algarve',
             'path': 'X:/' + story.analysis['race']['file']}]
        assert story.rebuild_sittings()
        assert len(sent[0]['races']) == 61 and sent[0]['me'] == 'X:/' + story.analysis['race']['file']
        assert len(sent[0]['races']) - rm.MAX_RACES == 1        # what main() reports as 'truncated'
    finally:
        panel.stop()
        panel.close()


def test_an_undecided_final_drops_the_reconstructed_timeline(tmp_path, qapp):
    """P1-6: after a rebuild with a final, a rebuild that cannot decide it goes back to the file on screen."""
    from tests.test_race_data_02 import _rec, _resumed, _story_with
    an, a_laps, b_laps = _resumed()
    ra = _rec('X:/a.duckdb', 'shaA', UTC0 + 60, a_laps[1:9])
    rb = _rec('X:/b.duckdb', 'shaB', UTC0 + 86400 + 60, b_laps[5:11])
    panel, story = _story_with(tmp_path, an, [ra, rb])
    try:
        story.analysis = panel.analysis = an['a.xml']          # sitting A on screen
        story._chain_gen, story._chain_t = story._gen, 0.0
        assert story._on_multi(1, [{'type': 'chain', 'analyses': an, 'errors': []}])['final'] == 'b.xml'
        story._chain_gen = story._gen
        m = story._on_multi(1, [{'type': 'chain', 'analyses': an,
                                 'errors': [{'file': 'broken.xml', 'reason': 'read_failed'}]}])
        assert m['final'] is None and story._race is story.analysis and story._tel_by_key == {}
        tel = story.tel_of(7)
        assert tel is None or tel['path'] != 'X:/b.duckdb'     # never B's re-driven lap 7
    finally:
        panel.stop()
        panel.close()


# ------------------------------------------------------------------ Coach and Lab
def test_a_coach_lap_button_opens_its_own_recording(tmp_path, qapp, monkeypatch):
    """P1-7: a lap button of session A, pressed while B is being read, opens A's recording."""
    from tests import test_performance_lab as lab_tests
    view = lab_tests._lab_view(tmp_path, monkeypatch)
    coach = view._coach_page
    try:
        coach.analyse_history()
        coach.analyse_session(0)
        first = coach.current['path']
        button = next((b for b in coach._lap_buttons if b.property('lap')), None)
        if button is None:
            pytest.skip('no opportunity with a lap in the synthetic session')
        monkeypatch.setattr(coach, '_read', lambda sessions, then: None)   # session B stays "being read"
        coach.details.pop(coach.rows[1]['sha'], None)
        coach.analyse_session(1)
        assert coach.current['path'] != first and not button.isVisible()
        got = []
        coach.open_lap.connect(lambda path, a, b: got.append(path))
        coach._open(button.property('lap'))
        assert got == [first]
    finally:
        view.close()


def test_the_lab_of_another_car_is_not_diagnosis_evidence(tmp_path, qapp, monkeypatch):
    """P1-8: same circuit, but the Lab recording's car is incompatible with the Base: no Lab evidence."""
    from tests.test_engineer_v3 import _v3_view
    view = _v3_view(tmp_path, monkeypatch)
    s, coach, p = view._session, view._coach_page, view._v3
    try:
        coach.analyse_history()
        coach.analyse_session(0)
        coach.lab.analyse()
        assert p._lab_diag() is not None
        real = s.context_for_sha
        monkeypatch.setattr(s, 'context_for_sha', lambda sha: dict(real(sha), telemetry='incompatible',
                                                                     checks=[('class', 'mismatch')]))
        assert p._lab_diag() is None
    finally:
        view.close()


# ------------------------------------------------------------------ Strategy V3
def test_one_fuel_sample_never_makes_a_plan_robust():
    """P1-9: without a measured range (high use), the high-demand check cannot pass: TIGHT at best."""
    one = _params(fuel=(None, 2.0, None))
    one['fuel_pct'].update(low=None, high=None, kind='insufficient', n=1)
    a = sv.evaluate(one, {'laps': 40, 'fuel_budget_pct': 100.0}, 0, 'balanced')
    assert a['feasible'] == 'tight' and 'range_na_fuel' in a['why']
    assert sv.evaluate(_params(fuel=(1.9, 2.0, 2.1)), {'laps': 40, 'fuel_budget_pct': 100.0}, 0,
                       'balanced')['feasible'] == 'robust'


def test_the_tyre_limit_holds_in_the_high_demand_scenario():
    """P1-10: 25 min, stop 60 s, pace 80/90 s, 8 laps per set: 8+8 at base, 8+10 when fast -> never robust."""
    p = _params(pace=(80.0, 90.0, 95.0), fuel=(0.5, 0.5, 0.5), loss=(60.0, 60.0, 60.0))
    t = {'minutes': 25, 'fuel_budget_pct': 100.0, 'tyre_limit_laps': 8}
    a = sv.evaluate(p, t, 1, 'balanced')
    assert a['laps']['base'] == 16 and a['laps']['high'] == 18
    assert a['stints'] == [8, 8] and a['feasible'] == 'tight' and 'tyre_limit_high' in a['why']
    e = sv.evaluate(p, t, 1, 'balanced', tyre_every=1)
    assert e['feasible'] != 'robust'


def test_frozen_stop_windows_keep_every_stint_within_its_budget():
    """P1-11: 39 laps, 50 % budget, 2.5 %/lap and 2.5 % measured start extra: the first stint holds 19, not 20."""
    p = _params(fuel=(2.5, 2.5, 2.5))
    p['start_extra_fuel_pct'] = dict(p['fuel_pct'], low=2.5, base=2.5, high=2.5)
    t = {'laps': 39, 'fuel_budget_pct': 50.0}
    a = sv.evaluate(p, t, 1, 'balanced')
    assert a['stints'] == [19, 20]
    o = sv.outputs(p, t, a)
    (stop, earliest, latest), = o['pit_windows']
    assert stop == 1 and latest == 19 and earliest == 19
    for lap in range(earliest, latest + 1):                     # every stop lap inside the window fits
        assert lap * 2.5 + 2.5 <= 50.0 and (39 - lap) * 2.5 <= 50.0


def test_the_frozen_energy_use_is_the_one_with_the_declared_saving():
    """P1-12: base 2 %/lap, 10 % saving -> the plan's target is 1.8 %/lap (what feasibility used)."""
    p = _params(fuel=(1.0, 1.0, 1.0), ve=(2.0, 2.0, 2.0))
    t = {'laps': 40, 'fuel_budget_pct': 100.0, 've_budget_pct': 100.0, 'saving_cost_s_per_lap': 0.1}
    a = sv.evaluate(p, t, 0, 'balanced', saving_pct=10.0)
    assert sv.outputs(p, t, a)['nrg_per_lap'] == pytest.approx(1.8)
    assert sv.outputs(p, t, sv.evaluate(p, t, 1, 'balanced'))['nrg_per_lap'] == pytest.approx(2.0)

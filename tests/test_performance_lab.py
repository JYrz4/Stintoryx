"""PERFORMANCE-COACH-02: the driving lab. SYNTHETIC D1 laps (no recording is read; the real-data run is the documented
demonstration). Covers the cases of the independent design review: uncovered lap ends, shifted bounds, overlapping
pedals, ties, an isolated fast lap, incomplete blocks, the record version and the Engineer's segment quantity."""
import json
import os

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.engineering import engineer_evidence as ee
from stintoryx.driving import performance_coach as pc
from stintoryx.driving import performance_lab as pl

L = 2400.0
ZONES = (560.0, 1580.0)


def _profile_fn(bp, vmin, overlap, rebrake):
    """Speed (km/h), brake and throttle as functions of Lap Dist for one lap. Each corner's minimum sits at a fixed
    place (its zone + 120 m); `bp` is where this lap starts braking for it, so braking earlier = a longer braking."""
    def at(d):
        v, b, g = 290.0, 0.0, 1.0
        for z, (p, lo, c) in enumerate(zip(bp, vmin, (x + 120 for x in ZONES))):
            if p <= d < c:                            # braking: speed falls linearly with distance to the corner
                f = (d - p) / (c - p)
                v, b, g = 290 - (290 - lo) * f, 0.9, (0.3 if overlap and d > c - 20 else 0.0)
            elif c <= d < c + 30:                     # mid-corner at the minimum, maintenance throttle
                v, b, g = lo, (0.6 if rebrake and z == 0 and c + 10 <= d < c + 20 else 0.0), 0.3
            elif c + 30 <= d < c + 330:               # acceleration back to top speed
                f = (d - c - 30) / 300
                v, b, g = lo + (290 - lo) * f, 0.0, min(1.0, 0.3 + f * 3)
        return v, b, g
    return at


def synth(n, bp=ZONES, vmin=(110.0, 140.0), d0=0.0, end=L, spike=None, overlap=False, rebrake=False, hz=10.0):
    """A D1-shaped verified lap: samples [t, Lap Dist, m/s, brake, throttle] on a `hz` grid from Lap Dist d0."""
    at = _profile_fn(bp, vmin, overlap, rebrake)
    step, d, t, fine = 0.25, d0, 0.0, [(0.0, d0)]
    while d < end:
        v = at(d)[0] / 3.6
        d += step
        t += step / v
        fine.append((t, d))
    samples, k, i = [], 0, 0
    while k / hz <= fine[-1][0]:
        tk = k / hz
        while fine[i + 1][0] < tk:
            i += 1
        (ta, da), (tb, db) = fine[i], fine[i + 1]
        dk = da + (db - da) * (tk - ta) / (tb - ta) if tb > ta else da
        v, b, g = at(dk)
        if spike is not None and abs(dk - spike) < 4:
            b = 0.5                                   # one-sample brake blip: not a braking event
        samples.append([round(tk, 5), round(dk, 3), round(v / 3.6, 4), b, g])
        k += 1
    return {'lap_number': n, 'complete_lap_verified': True, 'verification_status': 'verified',
            'lap_uid': f'complete_lap:{n}:{n}000-{n}090', 'recorded_lap_time_s': round(samples[-1][0], 3),
            'gps_start_s': n * 100.0, 'gps_end_s': n * 100.0 + samples[-1][0], 'samples': samples}


STARTS = pl.bounds(ZONES)


def prof(lap):
    return pl.lap_profile(lap, STARTS, ZONES)


# ------------------------------------------------------------------------------------------------ measurement
def test_segments_run_inside_the_common_coverage_and_add_up():
    laps = [prof(synth(1, d0=3.0, end=L - 4)), prof(synth(2, d0=0.0, end=L))]
    end = min(p['length_m'] for p in laps) // 5 * 5               # the last grid point both laps reach
    assert pl.common(laps) == (5.0, end) and end <= L - 4
    assert pl.interp([0.0, 1.0], [0.0, 1.0], 2.0) is None and pl.time_at(laps[0], 1.0) is None
    segs = pl.segments(laps)
    assert segs[0][1] == 5.0 and segs[-1][2] == end and [s[0] for s in segs] == ['S0', 'Z1', 'Z2']
    for p in laps:
        assert sum(pl.seg_times(p, segs)) == pytest.approx(pl.time_at(p, end) - pl.time_at(p, 5.0), abs=1e-3)
    # the same lap sampled at 10 and 20 Hz gives the same segment times: interpolated crossings, not sample steps
    fast = prof(synth(3, hz=20.0))
    slow = prof(synth(3, hz=10.0))
    for a, b in zip(pl.seg_times(fast, segs), pl.seg_times(slow, segs)):
        assert a == pytest.approx(b, abs=0.01)


def test_a_lap_braking_earlier_in_one_zone_loses_time_only_there():
    ref, cand = prof(synth(1)), prof(synth(2, bp=(560.0, 1540.0)))
    cmp = pl.compare(ref, cand)
    rows = {r['seg']: r for r in cmp['rows']}
    assert abs(rows['Z1']['delta']) < pl.NOISE_S / 2 and rows['Z2']['delta'] > 0.1
    assert rows['Z2']['worst'] in ('approach', 'braking') and not rows['Z2']['pedals_equal']
    assert cmp['total'] == pytest.approx(sum(r['delta'] for r in cmp['rows']), abs=1e-6)
    s, e = rows['Z2']['from_m'], rows['Z2']['to_m']
    assert pl.gps_window(cand, s, e) == (round(200.0 + pl.time_at(cand, s), 3), round(200.0 + pl.time_at(cand, e), 3))
    assert pl.delta_series(ref, cand, s, e)[-1][1] == pytest.approx(rows['Z2']['delta'], abs=0.01)
    other = prof(synth(3, end=L * 0.9))                      # another track length: never compared
    assert pl.compare(ref, other) is None


def test_phases_need_held_crossings_and_read_overlap_and_rebraking():
    p = prof(synth(1, spike=300.0))
    z1 = p['phases'][0]
    assert z1['brake_m'] == pytest.approx(560, abs=10) and z1['release_m'] > z1['brake_m']
    assert z1['min_kmh'] == pytest.approx(110, abs=5) and z1['gas_m'] >= z1['release_m'] and not z1['rebrake']
    o = prof(synth(2, overlap=True))['phases'][0]            # throttle before the brake is released
    assert o['corner_s'] >= 0 and o['gas_m'] >= o['release_m']
    r = prof(synth(3, rebrake=True))['phases'][0]
    assert r['rebrake']
    profiles = [prof(synth(n, rebrake=(n == 3))) for n in range(1, 7)]
    assert 3 not in pl.metric_values(profiles, 'Z1', 'min_kmh') and 1 in pl.metric_values(profiles, 'Z1', 'min_kmh')


def test_lap_profile_refuses_unverified_or_reversing_laps():
    lap = synth(1)
    assert pl.lap_profile(dict(lap, complete_lap_verified=False), STARTS, ZONES) == {'error': 'not_complete'}
    bad = dict(lap, samples=[list(s) for s in lap['samples']])
    bad['samples'][50][1] = bad['samples'][49][1]
    assert pl.lap_profile(bad, STARTS, ZONES) == {'error': 'distance_not_increasing'}


# ------------------------------------------------------------------------------------------------ statistics
def test_spearman_uses_average_ranks_so_input_order_cannot_make_a_signal():
    xs, ys = [1, 1, 2, 3, 4, 4], [5, 3, 4, 6, 8, 7]
    order = [5, 2, 0, 4, 1, 3]
    assert pl.spearman(xs, ys) == pytest.approx(pl.spearman([xs[i] for i in order], [ys[i] for i in order]))
    assert pl.spearman([1, 2, 3, 4], [1, 2, 3, 4]) is None           # fewer than 5 pairs


def _flat(n, t):
    """A minimal profile of one 100 m segment driven in t seconds."""
    return {'n': n, 'starts': [0.0], 'zone_at': [], 'tb': [0.0], 'd0': 0.0, 'length_m': 100.0, 'phases': [],
            'grid': {'step': 5.0, 't': [t * k / 20 for k in range(21)]}}


def test_one_isolated_fast_lap_is_not_an_opportunity():
    rows = pl.table([_flat(1, 10.0)] + [_flat(n, 10.12) for n in range(2, 6)])
    assert rows[0]['fast'] == pytest.approx(10.12) and rows[0]['gap'] == pytest.approx(0) and not rows[0]['opportunity']
    rows = pl.table([_flat(n, 10.0) for n in range(1, 4)] + [_flat(n, 10.3) for n in range(4, 8)])
    assert rows[0]['gap'] == pytest.approx(0.3) and rows[0]['opportunity']
    assert pl.table([_flat(n, 10.0 + n / 100) for n in range(1, 5)])[0]['fast'] is None   # under 5 laps: no reference


def test_a_phase_that_follows_the_segment_time_is_a_validated_correlation_and_a_drill_focus():
    # later braking in Z1 = faster segment, alternating so it is not the lap order
    shifts = [0, 30, 10, 40, 5, 35, 15, 25, 20, 45, 2, 38]
    profiles = [prof(synth(n, bp=(560.0 + s, 1580.0))) for n, s in enumerate(shifts, 1)]
    d = pl.diagnose(profiles)
    z1 = next(t for t in d['top'] if t['seg'] == 'Z1')
    c = next(c for c in z1['corr'] if c['metric'] == 'brake_m')
    assert c['rho'] < -0.9 and c['validated'] and c['fast'] > c['slow'] and z1['assoc'] == 'undetermined'
    assert d['theoretical'] <= min(p['span_s'] if 'span_s' in p else 1e9 for p in profiles) or d['theoretical'] > 0
    drills = pl.drills(d, profiles, {'sha': 'a1', 'date': '2026-11-01T10'})
    dz = next(x for x in drills if x['zone'] == 'Z1')
    assert dz['metric'] == 'zone_time' and dz['category'] == 'braking' and dz['focus']['metric'] == 'brake_m'
    assert dz['levels'][0] > dz['levels'][1] > dz['levels'][2] >= dz['reference']
    assert dz['success'] == {'laps': 5, 'need': 3} and dz['lab']['starts'] == STARTS


def test_a_segment_that_follows_the_lap_order_gives_no_driving_drill():
    profiles = [prof(synth(n, bp=(560.0 + 4 * (12 - n), 1580.0))) for n in range(1, 13)]   # faster every lap
    d = pl.diagnose(profiles)
    z1 = next(t for t in d['top'] if t['seg'] == 'Z1')
    assert z1['assoc'] == 'lap_order'
    assert all(x['zone'] != 'Z1' for x in pl.drills(d, profiles, {'sha': 'a1', 'date': 'd'}))


# ------------------------------------------------------------------------------------------------ goals
def _goal(target=10.05, baseline=10.2):
    return {'metric': 'zone_time', 'target': target, 'baseline': baseline,
            'lab': {'starts': [0.0], 'zone_at': [], 'from_m': 0.0, 'to_m': 100.0, 'length_m': 100.0}}


def test_a_block_needs_five_laps_and_three_successes_on_the_goals_own_bounds():
    g = _goal()
    three = pl.goal_block(g, [_flat(1, 10.0), _flat(2, 10.0), _flat(3, 10.3)])     # the review's counterexample
    assert three == {'value': 10.0, 'success': 2, 'n': 3, 'complete': False, 'met': False}
    five = pl.goal_block(g, [_flat(n, t) for n, t in enumerate([10.0, 10.3, 10.0, 10.04, 10.3, 9.9], 1)])
    assert five['n'] == 5 and five['success'] == 3 and five['met']                 # lap 6 is outside the block
    moved = dict(g, lab=dict(g['lab'], starts=[5.0]))
    assert pl.goal_block(moved, [_flat(n, 10.0) for n in range(1, 6)])['n'] == 0    # other bounds: not measured


@pytest.mark.parametrize('rows, status, why', [
    ([], 'insufficient', 'no_session'),
    ([dict(value=10.0, success=2, n=3, complete=False, met=False, comparable=True)] * 2, 'insufficient', 'too_few_laps'),
    ([dict(value=10.0, success=5, n=5, complete=True, met=True, comparable=False)] * 2, 'insufficient', 'not_comparable'),
    ([dict(value=10.0, success=4, n=5, complete=True, met=True, comparable=True)], 'improved', 'one_session'),
    ([dict(value=10.0, success=4, n=5, complete=True, met=True, comparable=True)] * 2, 'reached', None),
    ([dict(value=10.3, success=0, n=5, complete=True, met=False, comparable=True)] * 2, 'worse', None),
    ([dict(value=10.2, success=1, n=5, complete=True, met=False, comparable=True)] * 2, 'not_improved', None),
])
def test_only_complete_comparable_blocks_certify_a_goal(rows, status, why):
    rows = [dict(r, date=f'2026-11-0{k}', sha=str(k)) for k, r in enumerate(rows, 2)]
    ev = pl.evaluate(_goal(), rows)
    assert (ev['status'], ev['why']) == (status, why)


def test_the_trend_only_describes():
    assert pl.trend([10.3, 10.2]) is None
    assert pl.trend([10.3, 10.2, 10.1])['label'] == 'improving' and pl.trend([10.1, 10.12, 10.11])['label'] == 'flat'


def test_certifying_needs_weather_and_setup_known_and_equal():
    ident = {'car': 'c', 'car_class': 'k', 'layout': 'l'}
    a = {'identity': ident, 'type': 'Practice', 'weather': 'Despejado', 'setup': 'abc'}
    assert pc.certifiable(a, dict(a)) == 'ok'
    assert pc.certifiable(a, dict(a, setup='xyz')) == 'setup'
    assert pc.certifiable(a, dict(a, setup=None)) == 'setup_unknown'
    assert pc.certifiable(a, dict(a, weather=None)) == 'weather_unknown'
    assert pc.certifiable(a, dict(a, type='Race')) == 'session_type'


def test_the_training_record_moves_to_version_2_keeping_goals_and_an_unknown_version_is_left_untouched(tmp_path):
    path = tmp_path / 'training.json'
    old = {'kind': pc.KIND, 'version': 1, 'goals': [{'id': 'old1', 'driver': 'Piloto', 'metric': 'lap_spread'}]}
    path.write_text(json.dumps(old), encoding='utf-8')
    s = {'sha': 'a1', 'file': 'a1.duckdb', 'date': '2026-11-01T10', 'weather': 'Despejado', 'setup': 'abc'}
    drill = {'category': 'braking', 'metric': 'zone_time', 'zone': 'Z1', 'at_m': 560.0, 'sector': None, 'laps': 5,
             'reference': 13.17, 'baseline': 13.37, 'target': 13.27, 'levels': [13.27, 13.27, 13.22], 'level': 1,
             'success': {'laps': 5, 'need': 3}, 'focus': None, 'ref_lap': {'laps': [1, 2, 3], 'sha': 'a1', 'date': 'd'},
             'lab': {'starts': STARTS, 'zone_at': list(ZONES), 'from_m': 410.0, 'to_m': 1430.0, 'span': [5.0, 2395.0],
                     'length_m': L}}
    g = pc.create_goal('Piloto', False, {'car': 'c', 'car_class': 'k', 'layout': 'l'}, 'Practice', drill, s, path)
    data = json.loads(path.read_text(encoding='utf-8'))
    assert data['version'] == 2 and [x['id'] for x in data['goals']] == ['old1', g['id']]
    assert g['lab']['starts'] == STARTS and g['base_session']['setup'] == 'abc' and g['levels'][2] == 13.22
    up = pc.update_goal(g['id'], path, level=2, target=13.27, evaluation=None)
    assert up['level'] == 2
    future = json.dumps({'kind': pc.KIND, 'version': 3, 'goals': []})
    path.write_text(future, encoding='utf-8')
    assert pc.load(path)[1] == 'foreign'
    with pytest.raises(ValueError):
        pc.create_goal('Piloto', False, {'car': 'c', 'car_class': 'k', 'layout': 'l'}, 'Practice', drill, s, path)
    assert path.read_text(encoding='utf-8') == future


# ------------------------------------------------------------------------------------------------ Engineer
def test_the_engineer_verifies_segment_time_and_refuses_it_as_a_lap_loss():
    row = {'seg': 'Z4', 'median': 15.896, 'fast': 15.618, 'gap': 0.278, 'from_m': 1743.0, 'to_m': 2520.0}
    facts = [{'id': 'F1', 'data': [ee.from_segment(row)]}]
    ok = {'kind': 'calculated', 'text': 'En el tramo Z4 pierdes 0.278 s frente a tus vueltas rápidas.', 'sources': ['F1']}
    assert ee.check(ok, facts) is None
    lap = {'kind': 'calculated', 'text': 'Pierdes 0.278 s por vuelta frente a tus vueltas rápidas.', 'sources': ['F1']}
    assert ee.check(lap, facts) == 'segment_scope'              # no segment named: read as the lap's loss
    wrong = {'kind': 'calculated', 'text': 'En el tramo Z4 pierdes 0.9 s.', 'sources': ['F1']}
    assert ee.check(wrong, facts) == 'loss_value'
    scoped = {'kind': 'calculated', 'text': 'El tramo pierde 0.278 s por vuelta.', 'sources': ['F1']}
    assert ee.check(scoped, facts) is None
    whole = {'kind': 'calculated', 'text': 'En la vuelta pierdes 0.278 s por los tramos.', 'sources': ['F1']}
    assert ee.check(whole, facts) == 'segment_scope'           # CODEX-UI-REVIEW-01: given as the lap's loss
    total = {'kind': 'calculated', 'text': 'En Z4 pierdes 0.278 s en el total de la vuelta.', 'sources': ['F1']}
    assert ee.check(total, facts) == 'segment_scope'
    other = {'kind': 'calculated', 'text': 'En Z5 pierdes 0.278 s.', 'sources': ['F1']}
    assert ee.check(other, facts) == 'segment_scope'           # another segment than the cited evidence


def test_the_engineer_rejects_an_unscoped_segment_loss():
    row = {'seg': 'Z4', 'median': 15.896, 'fast': 15.618, 'gap': 0.278, 'from_m': 1743.0, 'to_m': 2520.0}
    ev = ee.from_segment(row)
    assert ee._check_sentence('pierdes 0.278 s por vuelta', ev) == 'segment_scope'
    assert ee._check_sentence('en z4 pierdes 0.278 s', ev) is None


# ------------------------------------------------------------------------------------------------ reader
def test_the_reader_reads_each_file_once_and_never_aligns_an_unverified_distance(tmp_path, monkeypatch):
    import io
    from stintoryx.sessions import race_catalog_async as rca
    from stintoryx.telemetry import race_duckdb
    f = tmp_path / 'x.duckdb'
    f.write_bytes(b'x')
    laps = [synth(1), synth(2)]
    calls = []

    def fake_preview(path, include_visual=False):
        calls.append(path)
        return {'driving_analysis': {'distance_origin_verified': state['origin'], 'laps': laps}}
    state = {'origin': True}
    monkeypatch.setattr(race_duckdb, 'read_preview', fake_preview)
    monkeypatch.setattr(race_duckdb, '_digest', lambda p: bytes.fromhex('ab' * 32))
    req = {'mode': 'lab', 'zone_at': list(ZONES), 'requests': [
        {'path': str(f), 'sha256': 'ab' * 32, 'lap_uids': [laps[0]['lap_uid'], laps[1]['lap_uid'], 'complete_lap:9:x']},
        {'path': str(f), 'sha256': 'cd' * 32, 'lap_uids': [laps[0]['lap_uid']]}]}
    out = io.StringIO()
    rca.run_lab(req, out)
    items = [json.loads(x) for x in out.getvalue().splitlines() if '"lab"' in x]
    assert len(calls) == 1 and items[1]['error'] == 'file_changed'
    assert [p['n'] for p in items[0]['profiles']] == [1, 2] and items[0]['missing'] == ['complete_lap:9:x']
    assert items[0]['profiles'][0]['starts'] == STARTS
    state['origin'] = False
    out = io.StringIO()
    rca.run_lab(dict(req, requests=req['requests'][:1]), out)
    assert json.loads([x for x in out.getvalue().splitlines() if '"lab"' in x][0])['error'] == 'distance_origin_unverified'


# ------------------------------------------------------------------------------------------------ interface
@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


SHIFT = {'a1': [0, 45, 0, 45, 40, 0], 'a2': [40, 38, 42, 36, 44, 40], 'a3': [41, 39, 43, 37, 40, 42]}


def _lab_view(tmp_path, monkeypatch):
    """The Entrenador flow of PERFORMANCE-COACH-01's tests, with the lab's isolated reader answered by SYNTHETIC
    D1 laps (later braking in Z1 = faster), one per catalogue lap of each session."""
    from tests import test_performance_coach as base
    from stintoryx.ui.widgets.performance_lab_panel import DrivingLabPanel

    def fake_profiles(self, jobs, then, starts=None, zone_at=None):
        zone_at = list(self.zone_at if zone_at is None else zone_at)
        st_ = starts or pl.bounds(zone_at)
        out = []
        for s, uids in jobs:
            profs = []
            for u in uids:
                n = int(u.split(':complete_lap:')[1].split(':')[0])
                lap = synth(n, bp=(560.0 + SHIFT[s['sha']][n - 1], 1580.0))
                lap['lap_uid'] = u.split(s['sha'] + ':')[1]
                profs.append(dict(pl.lap_profile(lap, st_, zone_at), uid=lap['lap_uid']))
            out.append((s, profs, None))
        then(out)
        return True
    monkeypatch.setattr(DrivingLabPanel, 'read_profiles', fake_profiles)
    return base._view(tmp_path, monkeypatch)


def test_the_lab_cycle_history_compare_investigate_train_evaluate_remember(tmp_path, qapp, monkeypatch):
    from stintoryx.ui.widgets.performance_coach_texts import text
    from stintoryx.ui.widgets.performance_lab_texts import text as lab_text
    view = _lab_view(tmp_path, monkeypatch)
    coach = view._coach_page
    lab = coach.lab
    try:
        assert not lab._btn.isEnabled()
        coach.analyse_history()                                          # select history
        coach.analyse_session(0)
        assert lab._btn.isEnabled() and lab.session['sha'] == 'a1'
        z = next(k for k, o in enumerate(coach.opps) if o['kind'] == 'zone')
        coach._opps.setCurrentRow(z)
        coach.show_section('drills')                                     # COACH-03: opportunities live there
        assert coach._btn_investigate.isVisibleTo(coach)
        assert coach.investigate()                                       # investigate from the opportunity
        assert lab.diag and lab.segment()['seg'] == coach.opps[z]['zone']
        assert lab._table.rowCount() == len(lab.diag['rows']) and lab.cmp is not None   # compare laps
        assert lab.ref['n'] == 1 and lab.cand['n'] == lab.diag['median_lap'] and lab._charts['v']._series  # by LMU time
        assert lab._charts['delta']._series
        lab.focus('Z1')
        opened = []
        coach.open_segment.connect(lambda *a: opened.append(a))
        win = lab._open(lab.cand)
        assert opened and opened[0][0] == 'C:/x/a1.duckdb' and opened[0][1:3] == win and 'Z1' in opened[0][3]
        assert lab_text('summary').split('{')[0] in lab._summary.text()
        assert 'Z1' in lab._diagnosis.text() and 'INDETERMINADA' in lab._diagnosis.text()   # 6 laps: no correlation (n < 8)
        plan = coach.prepare()                                           # prepare the training
        assert plan[0]['metric'] == 'zone_time' and plan[0]['zone'] == 'Z1'
        assert 'nivel 1/3' in coach._drills.item(0).text() and plan[0]['focus'] is None and plan[0]['category'] == 'consistency'
        g = coach.set_goal(0)
        assert g['metric'] == 'zone_time' and g['lab']['from_m'] == lab.segment()['from_m']
        coach.evaluate(g['id'])                                          # evaluate: a2 and a3 brake later
        ev = coach.evaluation
        assert ev['status'] == 'reached' and [r['sha'] for r in ev['rows']] == ['a2', 'a3']
        assert all(r['complete'] and r['comparable'] for r in ev['rows'])
        coach.show_section('drills')                                     # COACH-03: back to the exercises
        assert text('st.reached') in coach._progress.text() and coach._btn_level.isVisibleTo(coach)
        up = coach.level_up(g['id'])
        assert up['level'] == 2 and up['target'] == g['levels'][1]
        coach.remember(g['id'], 'Frenar más tarde en Z1 sin pasarme.')     # keep the conclusion
        kept = pc.load(tmp_path / 'race_training.json')[0]
        assert kept['version'] == 2 and kept['goals'][0]['conclusion'].startswith('Frenar')
        snap = pc.snapshot()                                             # the Engineer reads it, with its identity
        seg = [x for x in snap['session'] if len(x) > 2 and x[2][0]['q'] == 'segment_time']
        assert seg and snap['identity']['layout'] == 'Fuji Speedway'
        assert any(x[2][0]['q'] == 'goal_distance' for x in snap['goals'])
    finally:
        view.close()


def test_lab_navigation_notes_telemetry_and_needs_the_catalogue_for_ab(tmp_path, qapp, monkeypatch):
    from stintoryx.ui.widgets.performance_lab_texts import text as lab_text
    view = _lab_view(tmp_path, monkeypatch)
    try:
        coach = view._coach_page
        coach.analyse_history()
        coach.analyse_session(0)
        coach.lab.analyse()
        focused = []
        monkeypatch.setattr(view._telemetry._timeline, 'focus_interval', lambda a, b: focused.append((a, b)))
        view._race_focus, view._race_note = (1.0, 2.0), 'Z1 · Vuelta 4'
        view._race_focus_path = view._telemetry_path = 'C:/x/a1.duckdb'      # the load this focus was bound to
        view._apply_race_focus({'track': 'x'})
        qapp.processEvents()
        assert focused == [(1.0, 2.0)] and 'Z1 · Vuelta 4' in view._telemetry._status.text()
        assert view._open_lab_ab('a1:complete_lap:4:4000-4090', 'a1:complete_lap:3:3000-3090') is False
        assert coach.lab._status.text() == lab_text('ab_failed')
        assert coach.lab._open_ab() is not None
    finally:
        view.close()


@pytest.mark.parametrize('size', [(2560, 1440), (3840, 2160)])
def test_the_lab_fits_at_1440p_and_4k(tmp_path, qapp, monkeypatch, size):
    view = _lab_view(tmp_path, monkeypatch)
    try:
        view.resize(*size)
        view.show()
        view._pages.setCurrentWidget(view._coach_scroll)
        coach = view._coach_page
        coach.analyse_history()
        coach.analyse_session(0)
        coach.lab.analyse()
        coach.show_section('lab')                                        # COACH-03: the lab has its own section
        qapp.processEvents()
        assert view.height() <= size[1]
        for chart in coach.lab._charts.values():
            assert chart.height() >= 170 and chart.width() >= 400
        assert coach.lab._table.height() >= 240
        assert coach.lab.minimumSizeHint().width() <= 1400    # the lab never widens the Entrenador page
        for b in (coach.lab._btn, coach.lab._btn_cand, coach.lab._btn_ab):
            assert b.isVisible() and b.width() >= b.minimumSizeHint().width()
    finally:
        view.close()


# ------------------------------------------------------------------------------------- final review (Codex) regressions
def test_one_recording_under_two_paths_is_one_session_and_certifies_once():
    from tests import test_performance_coach as base
    a = base._entry('a1', '2026-11-01T10', base.T)
    b = json.loads(json.dumps(a))
    idx = {'files': {'C:/x/one.duckdb': a, 'C:/y/copy.duckdb': b}}
    assert len(pc.sessions(idx, base.KEY, 'Practice')) == 1
    row = dict(value=10.0, success=4, n=5, complete=True, met=True, comparable=True, date='d', sha='same')
    assert pl.evaluate(_goal(), [row, dict(row)])['status'] == 'improved'


def test_a_setup_change_during_a_session_blocks_certifying():
    ident = {'car': 'c', 'car_class': 'k', 'layout': 'l'}
    a = {'identity': ident, 'type': 'Practice', 'weather': 'Despejado', 'setup': 'abc'}
    assert pc.certifiable(a, dict(a, setup_changed=['VM_BRAKE_BALANCE'])) == 'setup_changed'
    assert pc.certifiable(dict(a, setup_changed=['VM_REAR_WING']), dict(a)) == 'setup_changed'


def test_coverage_comes_from_the_grid_not_from_the_rounded_length():
    p = prof(synth(1))
    p2 = dict(p, length_m=round(p['length_m'] / 5) * 5 + 0.0)      # a rounded length beyond the last grid point
    s, e = pl.common([p2])
    assert pl.time_at(p2, e) is not None and e <= p['length_m']


def test_a_rebrake_starting_just_before_flat_out_is_flagged():
    t = [k / 10 for k in range(40)]
    d = [k * 5.0 for k in range(40)]
    v = [50.0] * 40
    b = [0.0] * 40
    g = [1.0] * 40
    for k in range(5, 10):
        b[k], g[k] = 0.9, 0.0                    # braking
    for k in range(10, 14):
        g[k] = 0.4                               # throttle picked up
    b[14], g[14] = 0.2, 0.4                      # braking again ...
    b[15], g[15] = 0.2, 0.96                     # ... while the flat-out crossing begins
    for k in range(16, 40):
        g[k] = 0.96
    ph = pl._phase(t, d, v, b, g, 25.0, 0.0, 195.0)
    assert ph['full_m'] == 75.0 and ph['rebrake']


def test_the_comparison_uses_the_bounds_both_laps_cover():
    short, long_ = prof(synth(1, end=L - 15)), prof(synth(2))     # 0.6 %: same track, shorter coverage
    cmp = pl.compare(long_, short)
    last = cmp['rows'][-1]
    assert last['to_m'] <= short['length_m'] and pl.gps_window(short, last['from_m'], last['to_m']) is not None
    assert pl.gps_window(long_, last['from_m'], last['to_m']) is not None


def test_the_reader_refuses_a_file_replaced_before_its_own_check(tmp_path, monkeypatch):
    import io
    from stintoryx.sessions import race_catalog_async as rca
    from stintoryx.telemetry import race_duckdb
    f = tmp_path / 'x.duckdb'
    f.write_bytes(b'x')
    digests = iter([bytes.fromhex('ab' * 32), bytes.fromhex('cd' * 32)])       # before / after the read
    monkeypatch.setattr(race_duckdb, '_digest', lambda p: next(digests))
    monkeypatch.setattr(race_duckdb, 'read_preview', lambda p, include_visual=False: {
        'driving_analysis': {'distance_origin_verified': True, 'laps': [synth(1)]}})
    out = io.StringIO()
    rca.run_lab({'mode': 'lab', 'zone_at': list(ZONES), 'requests': [
        {'path': str(f), 'sha256': 'ab' * 32, 'lap_uids': [synth(1)['lap_uid']]}]}, out)
    assert json.loads([x for x in out.getvalue().splitlines() if '"lab"' in x][0])['error'] == 'file_changed'


def test_late_answers_never_land_on_another_level_session_or_identity(tmp_path, qapp, monkeypatch):
    view = _lab_view(tmp_path, monkeypatch)
    coach = view._coach_page
    lab = coach.lab
    try:
        coach.analyse_history()
        coach.analyse_session(0)
        lab.analyse()
        coach.prepare()
        g = coach.set_goal(0)
        old = dict(g)
        pc.update_goal(g['id'], coach.training_path, level=2, target=g['levels'][1])    # level moved meanwhile
        assert coach._finish_lab_evaluation(old, [], []) is None
        assert pc.load(coach.training_path)[0]['goals'][0]['evaluation'] is None
        # a history reference whose details arrive after another session was analysed
        pending = []
        lab.read_detail = lambda sessions, then: pending.append(then)
        lab._history = [dict(lab.session, sha='other', weather=lab.session['weather'])]
        assert lab.use_history_reference()
        coach.analyse_session(1)                                            # another session
        pending[0]({'other': coach.details.get('a1')})                     # late: dropped, no IndexError
        assert lab.history_ref is None
        # evidence of the analysed session is published only under its own identity
        coach.analyse_session(0)
        lab.analyse()
        coach.current = dict(coach.current, identity=dict(coach.current['identity'], layout='Algarve'))
        coach._publish()
        assert pc.snapshot()['session'] == [] and pc.snapshot()['drills'] == []
    finally:
        view.close()


def test_the_history_reference_is_the_best_lap_after_the_exclusions(tmp_path, qapp, monkeypatch):
    view = _lab_view(tmp_path, monkeypatch)
    coach = view._coach_page
    lab = coach.lab
    try:
        coach.analyse_history()
        coach.analyse_session(0)
        lab.analyse()
        a2, a3 = coach.rows[1], coach.rows[2]
        jobs = []
        monkeypatch.setattr(type(lab), 'read_profiles', lambda self, j, then, starts=None, zone_at=None: jobs.append(j))
        det = {'a2': {'laps': [l for l in coach.details.get('a1')['laps'] if l['n'] != 1]},   # a2 lap 1 excluded
               'a3': {'laps': [l for l in coach.details.get('a1')['laps'] if l['n'] == 5]}}
        lab.read_detail = lambda sessions, then: then({s['sha']: det[s['sha']] for s in sessions})
        assert {s['sha'] for s in lab.use_history_reference()} == {'a2', 'a3'}
        (s, uids), = jobs[0]
        # T = 90.8 (lap 1, excluded), 90.9 (lap 5) ...: lap 5 wins, from whichever session lists it first
        assert uids[0].endswith(':complete_lap:5:5000-5090')
    finally:
        view.close()

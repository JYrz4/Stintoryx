"""PIT-WALL-02 (advanced strategy): resources with spread, plan, situations, recommendations, alerts, replay and the
panel. SYNTHETIC lines only (labelled); the real-capture replay is the documented demonstration."""
import os

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx import live
from stintoryx.strategy import pit_wall as pw
from stintoryx.live.hub import LiveHub


def _feed(lines, upto=None):
    hub = LiveHub()
    for item in lines:
        hub.ingest(item)
        if upto is not None and item.get('type') == 'standings' and item['cars'][0]['laps'] >= upto:
            break
    return hub


# ------------------------------------------------------------------------------------------------ spread / resources
def test_the_band_is_the_observed_spread_and_needs_two_laps():
    assert pw.band([5.0]) is None
    assert pw.band([5.0, 6.0, 7.0]) == (5.0, 6.0, 7.0, 'min_max')
    lo, med, hi, kind = pw.band([(n, 5.0 + n / 10) for n in range(1, 13)])
    assert kind == 'p10_p90' and lo < med < hi and len(pw.values_recent([(n, 1.0) for n in range(30)])) == pw.BAND_LAPS


def test_resources_need_laps_then_give_ve_limit_window_and_spread():
    lines = list(pw.scenario('consumption_rises'))
    assert pw.resources(_feed(lines, upto=1))['status'] == 'need_laps'
    r = pw.resources(_feed(lines, upto=6))
    assert r['status'] == 'ready' and r['limit'] == 've' and set(r['resources']) == {'ve'}   # fuel not given: absent
    ve = r['resources']['ve']
    assert ve['use']['low'] <= ve['use']['median'] <= ve['use']['high'] and ve['laps_left']['low'] <= ve['laps_left']['high']
    assert r['stops']['median'] >= 1 and r['window']['median'][0] <= r['window']['median'][1]


def test_a_resource_given_but_not_measured_makes_the_call_indeterminate():
    hub = _feed(list(pw.scenario('save_to_finish')), upto=6)
    hub.frame['frame']['fuel_l'] = 40.0                   # a level with no per-lap use measured
    r = pw.resources(hub)
    assert r['unknown'] == ['fuel'] and pw._save(r) is None
    codes = [s['code'] for s in pw.situations(hub, r, None)]
    assert 'indeterminate' in codes and 'save_to_skip' not in codes


def test_the_driven_part_of_the_current_lap_is_not_counted_again():
    hub = _feed(list(pw.scenario('save_to_finish')), upto=6)
    hub._track_m = 4000.0
    hub.cars[0]['lap_dist'] = 2000.0
    r = pw.resources(hub)
    assert r['need'] == pytest.approx(r['to_go'] - 0.5)


def test_within_a_lap_of_the_flag_no_stop_or_no_stop_call_is_given():
    hub = _feed(list(pw.scenario('save_to_finish')), upto=6)
    r = pw.resources(hub)
    r['resources']['ve']['laps_left'] = {'low': r['need'] - 0.5, 'median': r['need'] + 0.2, 'high': r['need'] + 0.6}
    codes = [s['code'] for s in pw.situations(hub, r, None)]
    assert 'finish_marginal' in codes and 'stop_needed' not in codes


# ------------------------------------------------------------------------------------------------ plan
def _plan(**o):
    from stintoryx.strategy import strategy_v3 as sv
    base = {'stops': 1, 'stints': [16, 8], 'pit_windows': [[1, 14, 16]], 'nrg_per_lap': 5.5, 'lap_s': 100.0,
            'formation_laps': 0}
    return {'id': 'p', 'engine': sv.VERSION, 'outputs': dict(base, **o)}


def test_the_plan_is_compared_on_ve_and_its_window_is_shifted_by_formation_laps():
    hub = _feed(list(pw.scenario('plan_unreachable')), upto=6)
    r = pw.resources(hub)
    pv = pw.plan_view(r, _plan(), 0)
    assert pv['ve_vs_plan']['off'] and pv['stint'] == dict(pv['stint'], plan_max=16, reachable=False)
    assert pv['next_window'] == [14, 16] and not pv['formation_assumed']
    shifted = pw.plan_view(r, _plan(formation_laps=2, stints=[18, 8], pit_windows=[[1, 16, 18]]), 0)
    assert shifted['next_window'] == [14, 16] and shifted['formation_assumed'] and shifted['stint']['plan_max'] == 16
    bad = pw.plan_view(r, _plan(formation_laps=2, pit_windows=[[1, 2, 3]]), 0)
    assert bad['window_invalid'] and bad['next_window'] is None
    codes = {s['code'] for s in pw.situations(hub, r, pw.plan_view(r, _plan(), 0))}
    assert {'plan_consumption_high', 'plan_stint_unreachable'} <= codes


def test_only_a_v3_plan_of_this_car_and_circuit_in_a_race_is_used():
    from stintoryx.strategy import strategy_v3 as sv
    event = {'demo': False, 'car': 'Ferrari 499P', 'track': 'Fuji Speedway',
             'plans': [{'id': 'old', 'outputs': {}}, {'id': 'v3', 'engine': sv.VERSION, 'outputs': {}}]}
    frame = {'car': 'Ferrari 499P', 'track': 'Fuji Speedway', 'session_kind': 'Race'}
    plan, why = pw.plan_for(event, frame)
    assert plan['id'] == 'v3' and why is None
    assert pw.plan_for(event, dict(frame, session_kind='Practice')) == (None, 'not_a_race')
    assert pw.plan_for(event, dict(frame, track='Algarve International Circuit'))[1] == 'other_track'
    assert pw.plan_for(dict(event, plans=[{'id': 'old', 'outputs': {}}]), frame) == (None, 'no_v3_plan')
    assert pw.plan_for(None, frame) == (None, 'no_event')


def test_pit_loss_from_evidence_only_when_it_was_measured():
    assert pw.evidence_loss({'strategy': {'params': {'stop_loss_s': {'base': 44, 'low': 43, 'high': 46,
                                                                       'kind': 'measured'}}}})['base'] == 44
    assert pw.evidence_loss({'strategy': {'params': {'stop_loss_s': {'base': 44, 'kind': 'declared'}}}}) is None


# ------------------------------------------------------------------------------------------------ alerts
def _rec(code='window_open', level='P1', **data):
    return {'code': code, 'level': level, 'action': pw.ACTIONS[code], 'why': [{'data': data}]}


def test_an_alert_is_raised_once_while_its_condition_holds_and_again_after_it_cleared():
    book = pw.AlertBook()
    assert len(book.offer([_rec(stop=1, first=4, last=9)], 0)) == 1
    assert book.offer([_rec(stop=1, first=5, last=9)], 10) == [] and book.suppressed['duplicate'] == 1  # same stop
    assert book.offer([_rec(stop=1, first=5, last=9)], 100) == [] and book.active == []                # expired
    book.offer([], 110)                                                                                 # cleared
    assert len(book.offer([_rec(stop=1, first=6, last=9)], 120)) == 1                                   # news again
    assert len(book.offer([_rec(stop=1, first=6, last=9), _rec(stop=2, first=20, last=24)], 121)) == 0  # same code: gap
    book.offer([], 130)
    assert book.offer([_rec(stop=1, first=6, last=9)], 140) == [] and book.suppressed['interval'] >= 1  # flapping
    assert len(book.offer([_rec(stop=2, first=20, last=24)], 300)) == 1                                 # another stop


def test_the_rate_limit_spares_p0_and_retries_the_rest():
    book = pw.AlertBook()
    recs = [_rec('plan_consumption_high', 'P2', plan=5, median=6, rel=9), _rec('plan_stint_unreachable', 'P2', plan=16),
            _rec('plan_window_differs', 'P2', plan=[1, 2]), _rec('plan_extra_stops', 'P2', n=1),
            _rec('finish_marginal', 'P2', limit='ve'), _rec('yellow_flag', 'P0')]
    new = book.offer(recs, 0)
    assert [a['level'] for a in new].count('P0') == 1 and len(new) == 5 and book.suppressed['rate'] == 1
    assert len(book.offer(recs, 61)) == 1                   # the deferred one comes later, once


# ------------------------------------------------------------------------------------------------ the wall
def test_the_wall_is_inactive_outside_live_and_when_stale_and_starts_over_per_session():
    lines = list(pw.scenario('plan_unreachable'))
    hub = _feed(lines, upto=6)
    wall = pw.PitWall(hub)
    now = hub.frame_ns / 1e9
    assert wall.update(now)['state'] == 'live' and wall.book.history
    assert wall.update(now + 5)['state'] == 'inactive' and wall.book.active == []        # data older than 500 ms
    hub.ingest(dict(lines[1], state='PAUSED'))
    assert wall.update(now)['why'] == 'PAUSED'
    hub.ingest(dict(lines[1], state='LIVE'))
    hub.session_uid = 'other'
    wall.update(now)
    assert wall._session == 'other' and all(a['at'] == now for a in wall.book.history)


def test_radio_signals_are_context_and_never_pit_wall_alerts():
    assert not set(pw.CONTEXT) & set(pw.STRATEGY)
    rec = pw.recommend({'status': 'need_laps'}, [pw._sit('yellow_flag', 'P0', 'measured')], None)[0]
    assert rec['context'] and rec['code'] not in pw.STRATEGY


# ------------------------------------------------------------------------------------------------ replay
@pytest.mark.parametrize('name, expected', [
    ('consumption_rises', {'stop_needed', 'window_open', 'last_lap_range'}),
    ('plan_unreachable', {'plan_consumption_high', 'plan_stint_unreachable', 'window_open'}),
    ('save_to_finish', {'save_to_skip', 'window_open'}),
])
def test_synthetic_scenarios_replay_with_their_alerts_once(name, expected):
    out = pw.replay(pw.scenario(name), pw.synthetic_plan(name))
    codes = [a['code'] for a in out['alerts']]
    assert expected <= set(codes) and out['coverage'] == 'synthetic' and out['evidence'] == 'synthetic'
    assert codes.count('window_open') <= 2 and out['suppressed']['duplicate'] > 0


def test_a_result_replay_feeds_ve_only_and_never_fuel():
    analysis = {'race': {'file': 'r.xml', 'minutes': 30, 'car': 'c', 'car_class': 'Hyper', 'track': 'Fuji'},
                'laps': [{'lap': n, 'time_s': 100.0, 'p': 3, 've_pct': 100 - 7 * n, 've_used_pct': 7.0,
                          'fuel_pct': 90 - 5 * n, 'fuel_used_pct': 5.0, 'pit': False} for n in range(1, 11)]}
    lines = list(pw.results_lines(analysis))
    frames = [x['frame'] for x in lines if x['type'] == 'frame']
    assert all(f['fuel_l'] is None for f in frames)
    out = pw.replay(lines)
    assert out['coverage'] == 'player_laps' and any(a['code'] == 'stop_needed' for a in out['alerts'])


def test_the_cli_replays_a_scenario_without_the_game(capsys):
    import json
    assert pw.main(['replay', '--scenario', 'save_to_finish']) == 0
    out = json.loads(capsys.readouterr().out)
    assert out['evidence'] == 'synthetic' and out['timeline']
    assert live.LIVE_BLOCKED is True and live.APP_SESSION_GRANTS is False


# ------------------------------------------------------------------------------------------------ panel
@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_the_live_panel_shows_one_wall_call_on_both_screens_and_nothing_outside_live(qapp):
    from stintoryx.ui.widgets.race_live_panel import RaceLivePanel
    from stintoryx.ui.widgets.race_live_texts import text
    panel = RaceLivePanel()
    try:
        panel.source = 'demo'                         # as start_demo sets it (no reader started here)
        lines = list(pw.scenario('plan_unreachable'))
        for item in lines:
            panel._on_item(item)
            if item.get('type') == 'standings' and item['cars'][0]['laps'] >= 10:
                break
        panel._wall_tick(panel.hub.frame_ns / 1e9)
        panel.open_window()                           # opened later: it shows the current call at once
        call = panel.dashboard._lines['wall'].text()
        assert call.startswith(text('wall', call='')[:10]) and call == panel.window.dashboard._lines['wall'].text()
        assert panel.dashboard._lines['wall_alerts'].text()
        panel._wall_tick(panel.hub.frame_ns / 1e9 + 2)                      # no new data: stale, cleared
        assert panel.dashboard._lines['wall'].text() == '' and panel.window.dashboard._lines['wall'].text() == ''
        panel._on_item(dict(lines[1], state='PAUSED'))
        panel._wall_tick(panel.hub.frame_ns / 1e9)
        assert panel.dashboard._lines['wall'].text() == ''
        panel._on_item(dict(lines[1], state='LIVE'))
        panel._wall_dirty = True
        panel._wall_tick(panel.hub.frame_ns / 1e9)
        assert panel.dashboard._lines['wall'].text()
        panel.stop()                                  # a stopped source leaves no call on either screen
        assert panel.dashboard._lines['wall'].text() == '' and panel.window.dashboard._lines['wall'].text() == ''
    finally:
        panel.stop()
        if panel.window is not None:
            panel.window.close()
        panel.close()


# ------------------------------------------------------------------------------------------------ Codex final review
def _fake_hub(fuel, ve, to_go, lap_dist=0.0, done=10):
    """A hub whose facts are given: fuel / ve = (level, use per lap, capacity)."""
    from types import SimpleNamespace as NS
    from stintoryx.strategy.race_strategy_telemetry import ResourceUse
    res = lambda r: ResourceUse('ready', tuple((n, r[1]) for n in range(1, 8)), r[1], ()) if r else         ResourceUse('not_available', (), None, ())
    hub = NS(_pace=NS(fuel=res(fuel), energy=res(ve), lap_times=tuple((n, 100.0) for n in range(1, 8))),
             frame={'frame': {'fuel_l': fuel and fuel[0], 'fuel_capacity_l': fuel and fuel[2],
                              've': ve and ve[0] / 100, 'lap': done}},
             _track_m=4000.0, cars=[{'is_player': True, 'lap_dist': lap_dist}])
    hub._player_row = lambda: hub.cars[0]
    hub.race_view = lambda: {'target': {'laps_to_go': to_go}, 'pitstops': 0}
    hub.live_strategy = lambda: {'status': 'ready', 'laps': 7, 'last_lap': None, 'laps_left': None,
                                 'session_laps': to_go, 'lap_s': 100.0}
    return hub


def test_every_resource_sets_its_stops_and_the_windows_intersect():
    # fuel: 1 lap left, 20-lap stints; VE: 3 laps left, 10-lap stints; 20 laps to go -> VE needs two stops
    r = pw.resources(_fake_hub((2.0, 2.0, 40.0), (30.0, 10.0, 100.0), 20))
    assert r['limit'] == 'fuel' and r['stops']['median'] == 2
    assert r['window']['median'] == [11, 11]                 # fuel runs out on lap 11; VE would allow up to 13


def test_the_window_counts_from_the_true_position_on_the_lap():
    # 10 laps done, 75 % of lap 11 driven, half a lap of VE left: the stop can still be at the end of lap 11
    r = pw.resources(_fake_hub(None, (5.0, 10.0, 100.0), 9, lap_dist=3000.0))
    assert r['need'] == pytest.approx(8.25) and r['window']['median'] == [11, 11]


def test_an_active_alert_shows_the_current_window():
    book = pw.AlertBook()
    book.offer([_rec(stop=1, first=6, last=9)], 0)
    book.offer([_rec(stop=1, first=6, last=8)], 5)
    assert len(book.history) == 1 and book.active[0]['rec']['why'][0]['data']['last'] == 8


def test_the_replay_decides_after_the_lap_frame_and_standings_in_the_reader_order():
    lines = list(pw.scenario('save_to_finish'))
    kinds = [x['type'] if x['type'] != 'event' else x['event'] for x in lines[2:5]]
    assert kinds == ['LAP_COMPLETED', 'frame', 'standings']   # the reader's own order
    out = pw.replay(lines)
    assert out['timeline'] and all(row['lap'] is not None for row in out['timeline'])


def test_a_result_replay_keeps_its_lap_limit_and_a_log_its_lap_length(tmp_path):
    analysis = {'race': {'file': 'r.xml', 'minutes': None, 'laps_setting': 12, 'car': 'c', 'car_class': 'H',
                         'track': 'Fuji'},
                'laps': [{'lap': n, 'time_s': 100.0, 'p': 1, 've_pct': 100 - 10 * n, 've_used_pct': 10.0}
                         for n in range(1, 6)]}
    frames = [x['frame'] for x in pw.results_lines(analysis) if x['type'] == 'frame']
    assert all(f['max_laps'] == 12 for f in frames)
    out = pw.replay(pw.results_lines(analysis))
    assert any(a['code'] == 'stop_needed' for a in out['alerts'])
    import json
    from stintoryx.live import race_log
    log = tmp_path / 'x.jsonl'
    rows = [{'t': 'session', 'format': race_log.LOG_FORMAT, 'w': 1.0},
            {'t': 'snap', 'w': 2.0, 'lap': 1, 'track_m': 4400.0, 'frame': {'lap': 1}, 'cars': [{'lap_dist': 30.0}]}]
    log.write_text(''.join(json.dumps(r) + chr(10) for r in rows), encoding='utf-8')
    got = [x for x in pw.log_lines(log) if x['type'] == 'track_m']
    assert got == [{'type': 'track_m', 'value': 4400.0}]

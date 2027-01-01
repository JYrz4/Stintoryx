"""PIT-WALL-01: the app's per-session confirmation never opens LMU_Data by itself, and the panel shows only the
channels accredited in G1-G3b, never values of an unconfirmed or incompatible source. No test opens the game's
mapping: a fake view over an in-memory layout, or a client whose start() is recorded."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from stintoryx import live
from stintoryx.live import __main__ as reader
from stintoryx.live import layout as L
from stintoryx.live.synthetic import Writer
from stintoryx.live.win32_view import BufferView

ROOT = Path(__file__).resolve().parents[1]
GAME = {'mapping': 'LMU_Data', 'session_confirmed': True}


def test_confirmation_alone_cannot_open_the_game_mapping(monkeypatch):
    assert live.LIVE_BLOCKED is True and live.APP_SESSION_GRANTS is False     # the shipped state
    with pytest.raises(ValueError, match='live_blocked'):
        reader.validate(GAME)
    out = subprocess.run([sys.executable, '-B', '-m', 'stintoryx.live'], input=json.dumps(GAME) + '\n',
                         capture_output=True, text=True, cwd=ROOT, timeout=60)
    assert out.returncode == 2 and json.loads(out.stdout.splitlines()[0])['reason'] == 'live_blocked'
    monkeypatch.setattr(live, 'APP_SESSION_GRANTS', True)                    # the owner's switch, for this test
    for bad in ({'mapping': 'LMU_Data'}, {'mapping': 'LMU_Data', 'session_confirmed': 'yes'},
                {'mapping': 'LMU_Data', 'session_confirmed': 1}):
        with pytest.raises(ValueError, match='live_blocked'):
            reader.validate(bad)
    assert reader.validate(GAME)['granted'] is True
    assert reader.validate({'mapping': 'Stintoryx-Test-x'})['granted'] is False
    assert live.LIVE_BLOCKED is True                                          # validate never lifts the gate


def test_a_granted_session_reads_with_game_evidence(monkeypatch):
    data = L.SharedMemoryLayout()
    w = Writer(data)
    w.session()
    w.clock(10.0)
    w.cars([{'slot': 3, 'is_player': True}])
    w.telemetry([3], 3)
    w.player(3, elapsed=10.0, speed=50, tyre_c=(70.0,) * 4, wear=(0.9,) * 4, ve=0.5)
    monkeypatch.setattr(live, 'APP_SESSION_GRANTS', True)
    request = reader.validate(dict(GAME, max_seconds=0.3))
    monkeypatch.setattr(live, 'LIVE_BLOCKED', False)                          # what main() does in its own process
    monkeypatch.setattr(reader, 'check_headers', lambda folder: 'ok')
    lines = []
    reader.run(request, lines.append, view_factory=lambda name: BufferView(data))
    frames = [x for x in lines if x['type'] == 'frame']
    assert frames and all(x['evidence'] == 'game' for x in frames)
    wheel = frames[-1]['frame']['wheels'][0]
    assert wheel['inner_c'] == 70.0 and wheel['carcass'] == 65.0 and wheel['brake_c'] == 400.0


def ingest(panel, item):
    return panel.hub.ingest(dict(item, contract=live.CONTRACT))


def _panel(monkeypatch, grants):
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from stintoryx.ui.widgets import race_live_panel as rlp
    monkeypatch.setattr(live, 'APP_SESSION_GRANTS', grants)
    panel = rlp.RaceLivePanel()
    started = []
    monkeypatch.setattr(panel._client, 'start', lambda payload, *a: started.append(payload))
    return panel, started


def test_connect_asks_every_time_and_sends_only_a_session_request(monkeypatch):
    panel, started = _panel(monkeypatch, False)
    assert not panel._btn_game.isEnabled()                                    # shipped: no connection from the app
    panel, started = _panel(monkeypatch, True)
    assert panel._btn_game.isEnabled()
    assert panel.connect_game(confirm=lambda: False) is False and started == []
    assert panel.connect_game(confirm=lambda: True) is True
    assert started == [{'mapping': 'LMU_Data', 'session_confirmed': True, 'race_log': True, 'hz': 50, 'frame_hz': 30,
                        'standings_hz': 5}] and panel.source == 'game' and not panel.synthetic
    assert live.LIVE_BLOCKED is True                                          # the app process never lifts it
    panel.stop()


def _frame(**wheel):
    base = {'inner_c': 69.6, 'temp_c': 48.4, 'carcass': 75.4, 'pressure_kpa': 164.1, 'wear': 0.997, 'brake_c': 301.0}
    f = {'speed_mps': 80.0, 'rpm': 7000.0, 'max_rpm': 8500.0, 'throttle': 1.0, 'brake': 0.0, 'gear': 6, 'lap': 1,
         'sector': 2, 'place': 1, 'delta_best': None, 'fuel_l': 38.8, 've': 0.472, 'battery': 0.5, 'tc': 4,
         'abs': 0, 'motor_map': 4, 'weather': {'track_c': 16.4, 'air_c': 21.0, 'raining': 0.0, 'wet_avg': 0.0},
         'wheels': [dict(base, **wheel)] * 4}
    return {'type': 'frame', 'state': 'LIVE', 'capture_ns': 1, 'session_uid': 'u', 'evidence': 'game', 'frame': f}


def test_dashboard_shows_accredited_channels_and_hides_invalid_states(monkeypatch):
    panel, _ = _panel(monkeypatch, True)
    panel.source = 'game'
    ingest(panel, {'type': 'status', 'state': 'LIVE', 'reason': '', 'capture_ns': 1, 'evidence': 'game'})
    ingest(panel, _frame())
    ingest(panel, {'type': 'standings', 'capture_ns': 1, 'session_uid': 'u', 'cars': [
        {'place': 1, 'driver': 'J', 'car_class': 'Hyper', 'laps': 2, 'gap_leader_s': 0.0, 'last_s': 92.088,
         'in_pits': False, 'is_player': True}]})
    panel._dirty = panel._standings_dirty = True
    panel._render()
    fl = panel.dashboard._lines['FL'].text()
    assert '69.6' in fl and '75.4' in fl and '99.7' in fl and '301' in fl and '48.4' not in fl   # inner, not surface
    assert '47.2' in panel.dashboard._lines['fuel'].text()                                        # VE as %
    assert panel._table.rowCount() == 1 and 'G1–G3b' in panel._note.text() and 'DEMO' not in panel._note.text()
    panel.source = 'demo'
    panel._render()
    assert panel._note.text().startswith('DEMO')               # the demo never claims LMU measurements
    panel.source = 'game'
    ingest(panel, _frame(inner_c=None))
    panel._dirty = True
    panel._render()
    assert '48.4' not in panel.dashboard._lines['FL'].text()          # no surface fallback for the tread
    assert panel.dashboard._lines['strategy'].text().endswith('(0 de 2).') or 'of 2' in panel.dashboard._lines['strategy'].text()
    for state in ('CONFLICT', 'INCOMPATIBLE', 'PAUSED', 'MENU', 'DISCONNECTED'):
        ingest(panel, {'type': 'status', 'state': state, 'reason': 'x', 'capture_ns': 2, 'evidence': 'game'})
        panel._dirty = True
        panel._render()
        assert panel.dashboard._lines['FL'].text() == '' and panel._table.rowCount() == 0, state
    panel.stop()


# ----------------------------------------------------------------------------------------------- PIT-WALL-02
def _demo_hub(laps):
    from tests.test_live_source import _hub_from_demo
    return _hub_from_demo(laps=laps)


def test_race_view_class_rivals_history_and_rival_stops():
    hub = _demo_hub(8)
    r = hub.race_view()
    assert r['class'] == 'Hypercar' and r['class_cars'] == 2 and r['cars'] == 4 and r['class_place'] == 1
    assert r['ahead'] is None and r['behind']['driver'] == 'Rival A' and r['behind']['laps_diff'] == 0
    assert r['behind']['gap_s'] > 0 and r['behind']['pace_s'] > 90 and r['behind']['pitstops'] == 1
    assert [p[2] for p in r['positions']] == [1] * len(r['positions']) and len(r['positions']) >= 7
    kinds = [e['event'] for e in hub.events if e['event'].startswith('RIVAL_PIT')]
    assert kinds[:2] == ['RIVAL_PIT_ENTER', 'RIVAL_PIT_EXIT']               # MEASURED in_pits transitions


def test_a_car_on_another_lap_is_shown_by_laps_never_as_seconds():
    hub = _demo_hub(3)
    me = next(c for c in hub.cars if c['is_player'])
    rival = next(c for c in hub.cars if c['driver'] == 'Rival A')
    rival.update(laps_behind_leader=1, laps=me['laps'] - 1, gap_leader_s=99.0)
    behind = hub.race_view()['behind']
    assert behind['gap_s'] is None and behind['laps_diff'] == -1


def test_target_stops_window_and_pit_loss_only_after_a_measured_stop():
    early, late = _demo_hub(4).race_view()['target'], _demo_hub(8).race_view()['target']
    assert early['pit_loss_s'] is None                                       # no stop of yours yet: NOT AVAILABLE
    assert late['pit_loss_s'] is not None                                    # measured from your stop on lap 6/7
    for t in (early, late):
        assert t['laps_to_go'] > 0 and t['stops'] >= 1 and t['need']['fuel'] > 0 and t['need']['ve'] > 0
        assert t['window'] is None or t['window'][0] <= t['window'][1]
    hub = _demo_hub(1)
    assert hub.race_view()['target'] is None                                 # fewer than 2 counted laps


def test_laps_to_the_flag_follow_the_leader_on_track():
    from stintoryx.live.hub import LiveHub
    hub = LiveHub()
    me = {'slot': 1, 'is_player': True, 'place': 5, 'lap_dist': 2000.0, 'finish': 0}
    lead = {'slot': 2, 'place': 1, 'lap_dist': 3600.0, 'finish': 0}
    hub.cars, hub._track_m = [me, lead], 4000.0
    hub._rival[2] = {'times': [90.0, 90.0, 90.0]}
    # leader: 9 s to the line, flag at 9 + 2 * 90 = 189 s; you: 50 s to the line, then 2 more laps of 100 s
    assert hub._timed_laps({'remaining_s': 100.0, 'phase': 5}, 100.0) == 3
    assert hub._timed_laps({'remaining_s': -1.0, 'phase': 5}, 100.0) == 1               # time up: this lap ends it
    lead['finish'] = 1
    assert hub._timed_laps({'remaining_s': -50.0, 'phase': 5}, 100.0) == 1
    me['finish'] = 1
    assert hub._timed_laps({'remaining_s': -50.0, 'phase': 5}, 100.0) == 0
    hub.cars = []
    assert hub._timed_laps({'remaining_s': 250.0}, 100.0) == 3                          # no positions: your pace only
    assert hub._timed_laps({'remaining_s': -5.0, 'phase': 8}, 100.0) is None


def test_second_screen_is_compact_and_hides_invalid_states(monkeypatch):
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from stintoryx.ui.widgets.race_live_panel import LiveWindow
    hub = _demo_hub(8)
    w = LiveWindow()
    w.dashboard.show_frame(hub, hub.frame_ns)
    lines = w.dashboard._lines
    assert 'FL' not in lines and 'P1/2 en Hypercar' in lines['race'].text() and 'Rival A' in lines['behind'].text()
    assert 'ESTIMACIÓN' in lines['target'].text()
    hub.ingest({'type': 'status', 'state': 'CONFLICT', 'reason': 'two_players', 'capture_ns': 1,
                'contract': live.CONTRACT})
    w.dashboard.show_frame(hub, hub.frame_ns)
    assert all(not lines[k].text() for k in ('race', 'ahead', 'behind', 'target'))

"""RADIO-TEXT-01: deterministic scenarios on SYNTHETIC events through the real LiveHub and RadioDispatcher."""
import time

from stintoryx import live
from stintoryx.live.hub import CriticalZone, LiveHub, radio_level
from stintoryx.radio.dispatcher import RadioDispatcher, RadioPolicy

YELLOW = {'event': 'FLAG_CHANGE', 'yellow_state': 1, 'sector_flags': [0, 1, 0], 'blue': False}
CLEAR = {'event': 'FLAG_CHANGE', 'yellow_state': 0, 'sector_flags': [0, 0, 0], 'blue': False}
PENALTY = {'event': 'PENALTY', 'count': 1}
LIMITS = {'event': 'TRACK_LIMITS', 'steps': 1}


def _put(hub, **item):
    return hub.ingest(dict(item, contract=live.CONTRACT))


def _hub():
    hub = LiveHub()
    _put(hub, type='frame', session_uid='u', capture_ns=1, frame={'speed_mps': 60.0, 'lap': 3, 'in_pits': False})
    _put(hub, type='status', state='LIVE', reason='')
    return hub


def _event(hub, data, t):
    _put(hub, **dict(data, type='event', session_uid='u', capture_ns=int(t * 1e9)))


def _rival(hub, t, **car):
    hub.pending_radio.append(dict({'event': 'RIVAL_PIT_ENTER', 'same_class': True, 'driver': 'Rival', 'slot': 1,
                                   'capture_ns': int(t * 1e9)}, **car))


def _codes(frame):
    return {m.code for m in frame.messages} if frame else set()


def _run(hub, ticks):
    radio, out = RadioDispatcher(RadioPolicy(voice_enabled=False)), []
    for t in ticks:
        decision = radio.process(hub.radio_frame(t))
        if decision:
            assert decision.speak is False                    # VOICE_DISABLED: text only
            out.append((t, decision.code))
    return out


def test_simultaneous_messages_leave_by_priority_and_the_oldest_expire():
    hub = _hub()
    for data in (LIMITS, PENALTY, YELLOW):
        _event(hub, data, 100.0)
    _rival(hub, 100.0)
    said = _run(hub, [100.0 + k * 0.5 for k in range(30)])
    assert [c for _t, c in said] == ['yellow_flag', 'penalty', 'rival_pit_enter']      # track limits expired unseen
    assert said[0][0] == 100.0 and radio_level(95) == 'P0' and radio_level(60) == 'P1'


def test_suppression_resumes_within_ttl_and_never_replays_a_long_corner():
    hub = _hub()
    _event(hub, YELLOW, 10.0)
    _event(hub, PENALTY, 10.0)
    _rival(hub, 10.0)
    assert _codes(hub.radio_frame(10.0, 'heavy')) == {'yellow_flag'}
    assert _codes(hub.radio_frame(10.5, True)) == {'yellow_flag', 'penalty'}             # P1 interrupts a normal corner
    assert 'rival_pit_enter' in _codes(hub.radio_frame(11.0, False))                     # resumes after the corner
    assert _codes(hub.radio_frame(15.1, False)) == set()                                 # 5 s later: dropped, no backlog


def test_critical_zone_hysteresis_chained_corners_and_missing_channels():
    zone = CriticalZone()
    calm = {'brake': 0.0, 'steering': 0.0}
    assert zone.update(calm, 0.0) is False
    assert zone.update({'brake': 0.7, 'steering': 0.0}, 1.0) == 'heavy'
    assert zone.update({'brake': 0.3, 'steering': 0.0}, 2.0) is True
    assert zone.update(calm, 3.0) is True and zone.update(calm, 3.7) is True             # 0.7 s calm: not yet
    assert zone.update({'brake': 0.0, 'steering': 0.3}, 3.75) is True                    # next corner restarts it
    assert zone.update(calm, 4.0) is True and zone.update(calm, 4.5) is True
    assert zone.update(calm, 4.81) is False
    assert zone.update({'brake': None, 'steering': 0.0}, 5.0) is True                    # unknown is never a straight
    assert zone.update({}, 9.0) is True


def test_repeats_are_held_back_and_a_cleared_flag_is_withdrawn():
    hub = _hub()
    _event(hub, YELLOW, 20.0)
    _event(hub, YELLOW, 21.0)
    assert len(hub.radio_frame(21.0).messages) == 1
    _event(hub, CLEAR, 21.5)
    assert _codes(hub.radio_frame(21.5)) == set()
    _event(hub, YELLOW, 22.0)                                                            # a new yellow is news again
    assert _codes(hub.radio_frame(22.0)) == {'yellow_flag'}


def test_strategy_is_an_estimate_needs_three_laps_and_is_withdrawn_when_invalid():
    hub = _hub()
    ready = {'status': 'ready', 'laps': 3, 'laps_left': 1.2, 'limit': 've', 'last_lap': 5, 'stop_needed': True}
    hub.live_strategy = lambda: ready
    hub.race_view = lambda: {'target': {'window': [4, 5]}}
    frame = hub.radio_frame(30.0)
    assert _codes(frame) == {'last_lap_range', 'stop_window'}
    assert all(m.message_es.startswith('Estimación') and m.message_en.startswith('Estimate') for m in frame.messages)
    assert all(len(m.message_es.split()) <= 10 for m in frame.messages)
    assert len(hub.radio_frame(30.1).messages) == 2                                     # not queued twice in the lap
    hub.live_strategy = lambda: dict(ready, laps_left=9.0, last_lap=None)
    assert _codes(hub.radio_frame(30.2)) == set()                                       # no longer true: discarded
    hub.live_strategy = lambda: dict(ready, laps=2)
    assert _codes(hub.radio_frame(40.0)) == set()


def test_real_race_sector_flag_values_are_not_a_yellow():
    hub = _hub()
    for t, flags in enumerate(([3, 11, 11], [2, 1, 11], [2, 1, 2])):             # seen in a real race without yellows
        _event(hub, {'event': 'FLAG_CHANGE', 'yellow_state': 0, 'sector_flags': flags, 'blue': False, 'phase': 5}, 80.0 + t)
    _event(hub, dict(YELLOW, phase=8), 83.0)                                     # the session is already over
    assert _codes(hub.radio_frame(83.0)) == set()


def test_strategy_messages_are_said_once_per_stint():
    hub = _hub()
    ready = {'status': 'ready', 'laps': 3, 'laps_left': 4.0, 'limit': 've', 'last_lap': 9, 'stop_needed': True}
    hub.live_strategy = lambda: ready
    hub.race_view = lambda: {'target': {'window': [5, 9]}}
    assert _codes(hub.radio_frame(90.0)) == {'stop_window'}
    hub.frame['frame']['lap'] = 4
    assert len(hub.radio_frame(90.1).messages) == 1 and len(hub._radio_queue) == 1      # the next lap adds nothing
    hub.live_strategy = lambda: dict(ready, laps_left=1.0, stop_needed=None)
    assert 'last_lap_range' not in _codes(hub.radio_frame(90.2))                        # the race is ending: no advice


def test_nothing_old_survives_a_pause_or_conflict():
    for state in ('STALE', 'PAUSED', 'MENU', 'CONFLICT', 'INCOMPATIBLE', 'DISCONNECTED'):
        hub = _hub()
        _event(hub, YELLOW, 50.0)
        hub.radio_frame(50.0)
        _event(hub, PENALTY, 50.1)
        _put(hub, type='status', state=state, reason='x')
        assert hub.radio_frame(50.2) is None
        _put(hub, type='frame', session_uid='u', capture_ns=2, frame={'speed_mps': 60.0, 'lap': 3})
        _put(hub, type='status', state='LIVE', reason='')
        assert _codes(hub.radio_frame(50.3)) == set(), state


def test_incomplete_rivals_and_two_stops_at_once():
    hub = _hub()
    _rival(hub, 60.0, driver=None, slot=1)
    _rival(hub, 60.0, driver='B', slot=2)
    _rival(hub, 60.0, driver='Other class', slot=3, same_class=False)
    frame = hub.radio_frame(60.0)
    assert len({m.event_id for m in frame.messages}) == 2
    assert {m.message_en for m in frame.messages} == {'— enters the pits', 'B enters the pits'}


def _panel():
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from stintoryx.ui.widgets.race_live_panel import LiveWindow, RaceLivePanel
    panel = RaceLivePanel()
    panel.hub, panel.source, panel.window = _hub(), 'demo', LiveWindow()
    panel.hub.frame['frame'].update(brake=0.0, steering=0.0)
    return panel


def test_panel_strips_history_second_screen_and_connection_notice():
    panel = _panel()
    from stintoryx.ui.widgets.race_live_texts import text
    _event(panel.hub, YELLOW, 70.0)
    panel._radio_tick(70.0)
    for lines in (panel.dashboard._lines, panel.window.dashboard._lines):
        assert lines['radio_urgent'].text().startswith('P0 · ')
    assert panel._log.item(0).text().count('P0 · ') == 1
    panel._radio_tick(76.1)
    assert panel.dashboard._lines['radio_urgent'].text() == ''                          # shown for a limited time
    panel._source_failed(1, 'silent')
    panel._radio_tick(77.0)
    assert panel.window.dashboard._lines['radio_urgent'].text() == text('tech_lost')    # NEXO's notice, not the game's
    _put(panel.hub, type='frame', session_uid='u', capture_ns=3, frame={'speed_mps': 60.0, 'lap': 3, 'brake': 0.0,
                                                                        'steering': 0.0})
    _put(panel.hub, type='status', state='LIVE', reason='')
    panel._radio_tick(78.0)
    assert panel.dashboard._lines['radio_urgent'].text() == ''                          # recovered


def test_a_tick_is_cheap_at_30_hz():
    panel = _panel()
    start = time.perf_counter()
    for k in range(1000):
        panel._radio_tick(100.0 + k / 30)
    assert (time.perf_counter() - start) / 1000 < 0.005

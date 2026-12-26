"""LIVE-ENGINEER-01: answers from accredited live facts (SYNTHETIC laps through the real LiveHub)."""
import re

from stintoryx import live
from stintoryx.live import engineer
from stintoryx.live.hub import LiveHub


def _lap(n, time=92.0, fuel=1.9, ve=2.6, tyre=80.0, brake=(400.0, 400.0, 300.0, 300.0), **extra):
    four = lambda values: {'values': [{'avg': v, 'first': v, 'last': v, 'min': v, 'max': v} for v in values]}
    return dict({'lap_uid': f'u:{n}', 'lap_number': n, 'lap_time_s': time, 'time_source': 'lmu_lap_time', 'complete': True,
                 'pit': False, 'invalidated': False, 'count_flag': 2, 'impacts': 0,
                 'sectors': {'s1': 30.0, 's2': 32.0 + (n % 2) * 0.4, 's3': 30.0, 'status': 'ok'},
                 'channels': {'Fuel Level': {'values': [{'first': 90 - n * fuel, 'last': 90 - (n + 1) * fuel}]},
                              'Virtual Energy': {'values': [{'first': 90 - n * ve, 'last': 90 - (n + 1) * ve}]},
                              'TyresTempCentre': four([tyre] * 4), 'TyresCarcassTemp': four([tyre + 5] * 4),
                              'TyresPressure': four([165.0] * 4), 'Brakes Temp': four(brake),
                              'Tyres Wear': {'values': [{'first': 90.0, 'last': 89.8}] * 4}}}, **extra)


WHEEL = {'inner_c': 81.5, 'carcass': 86.5, 'pressure_kpa': 166.0, 'wear': 0.91, 'brake_c': 420.0}


def _hub(laps=(), state='LIVE', **frame):
    hub = LiveHub()
    data = dict({'speed_mps': 70.0, 'lap': 8, 'fuel_l': 41.25, 've': 0.5125, 'fuel_capacity_l': 110.0, 'remaining_s': 3000.0,
                 'max_laps': 2147483647, 'wheels': [dict(WHEEL)] * 4}, **frame)
    hub.ingest({'type': 'frame', 'session_uid': 'u', 'capture_ns': 1, 'frame': data, 'contract': live.CONTRACT})
    hub.ingest({'type': 'status', 'state': state, 'reason': '', 'contract': live.CONTRACT})
    hub.laps = list(laps)
    return hub


def _keys(result):
    return [line['key'] for line in result['lines']]


def test_nothing_is_answered_outside_live():
    for state in ('STALE', 'PAUSED', 'MENU', 'CONFLICT', 'INCOMPATIBLE', 'DISCONNECTED'):
        result = engineer.answer(_hub([_lap(n) for n in range(8)], state), 'energy')
        assert result['status'] == 'abstain' and _keys(result) == ['not_live']
    assert engineer.answer(_hub(), 'setup')['status'] == 'abstain'


def test_energy_numbers_come_from_the_strategy_and_stay_an_estimate():
    hub = _hub([_lap(n) for n in range(1, 8)])
    s = hub.live_strategy()
    lines = {l['key']: l for l in engineer.answer(hub, 'energy')['lines']}
    assert lines['now_fuel']['values']['fuel'] == 41.25 and lines['now_ve']['values']['ve'] == 51.2
    assert lines['now_fuel']['label'] == 'measured' and lines['use_ve']['label'] == 'calculated'
    assert lines['use_fuel']['values']['value'] == round(s['fuel_per_lap'], 3)
    limit = lines[f"range.{s['limit']}"]['values']
    assert limit == {'laps_left': round(s['laps_left'], 1), 'last_lap': s['last_lap']}
    assert lines['rec_stop_estimate']['kind'] == 'recommendation'


def test_missing_data_abstains_instead_of_filling_in():
    energy = engineer.answer(_hub([_lap(1)], fuel_l=None), 'energy')
    assert 'now_fuel' not in _keys(energy) and 'need_counted_laps' in _keys(energy)
    tyres = engineer.answer(_hub(wheels=[dict(WHEEL, carcass=None)] * 4), 'tyres')
    assert 'now_carcass_na' in _keys(tyres) and 'need_trend_laps' in _keys(tyres)
    car = _keys(engineer.answer(_hub([_lap(n) for n in range(5)]), 'car'))
    assert 'damage_na' in car and 'no_side_difference' in car
    assert 'standings_na' in _keys(engineer.answer(_hub(), 'race'))
    assert 'no_brake_points' in _keys(engineer.answer(_hub([_lap(n) for n in range(6)]), 'driving'))


def test_a_repeated_trend_keeps_every_cause_open_and_never_names_a_setup_change():
    laps = [_lap(n, tyre=t) for n, t in enumerate((80, 80, 80, 84, 85, 86), 1)]
    result = engineer.answer(_hub(laps), 'tyres')
    lines = {l['key']: l for l in result['lines']}
    assert lines['trend.tyre_front']['values'] == {'from_value': 80.0, 'to_value': 85.0, 'delta': 5.0, 'laps': 6}
    assert lines['causes_open']['kind'] == 'hypothesis' and lines['rec_watch']['kind'] == 'recommendation'
    assert not any('setup' in key or 'svm' in key for key in lines)


def test_one_odd_lap_or_normal_scatter_is_not_a_trend():
    assert engineer.trend([92.0, 92.1, 92.0, 92.1, 96.0, 92.0], 0.3) is None
    assert engineer.trend([92.0, 93.0, 92.0, 93.0, 92.1, 93.1], 0.3) is None
    assert engineer.trend([92.0] * 5, 0.3) is None


def test_invalid_and_pit_laps_do_not_count():
    laps = [_lap(1), _lap(2, pit=True), _lap(3, invalidated=True), _lap(4, count_flag=1), _lap(5, complete=False)]
    assert [l['lap_number'] for l in engineer.counted_laps(_hub(laps))] == [1]


def test_every_answer_renders_in_both_languages_with_only_its_own_numbers():
    from stintoryx.ui.widgets.race_live_texts import TEXTS
    laps = [_lap(n, tyre=80 + (n > 3) * 6, brake=(460.0, 400.0, 300.0, 300.0)) for n in range(1, 8)]
    hub = _hub(laps)
    hub.cars = [{'slot': 1, 'is_player': True, 'car_class': 'Hyper', 'place': 2, 'laps': 7, 'laps_behind_leader': 0,
                 'gap_leader_s': 3.0, 'pitstops': 0},
                {'slot': 2, 'car_class': 'Hyper', 'place': 1, 'laps': 7, 'laps_behind_leader': 0, 'gap_leader_s': 0.0,
                 'driver': None, 'pitstops': 1}]
    for topic in engineer.TOPICS:
        for line in engineer.answer(hub, topic)['lines']:
            for catalog in TEXTS.values():
                rendered = catalog[f"eng.{line['key']}"].format(**line['values'])
                template = re.sub(r'\{[^}]*\}', '', catalog[f"eng.{line['key']}"])
                numbers = set(re.findall(r'\d+(?:\.\d+)?', rendered)) - set(re.findall(r'\d+(?:\.\d+)?', template))
                allowed = ' '.join(str(v) for v in line['values'].values()) + ' ' + f"{line['values'].get('delta', 0):+}"
                assert all(n in allowed for n in numbers), (line, rendered)


def test_context_stale_contradictory_and_trace():
    hub = _hub([_lap(n) for n in range(1, 8)], car='Car A', track='Fuji', car_class='Hyper')
    result = engineer.answer(hub, 'energy', now_ns=1_000_000)
    assert result['context']['car'] == 'Car A' and result['context']['track'] == 'Fuji' and result['context']['age_ms'] == 1
    assert all(line['source'] for line in result['lines'] if line['kind'] == 'observation')
    assert _keys(engineer.answer(hub, 'energy', now_ns=3_000_000_000)) == ['stale_data']
    assert _keys(engineer.answer(_hub(fuel_l=500.0), 'energy')) == ['energy_invalid']
    assert _keys(engineer.answer(_hub(ve=1.4), 'energy')) == ['energy_invalid']


def test_snapshot_is_independent_of_the_live_hub():
    hub = _hub([_lap(n) for n in range(1, 8)])
    facts = engineer.snapshot(hub)
    hub.frame['frame']['fuel_l'] = 1.0
    hub.laps.clear()
    lines = {l['key']: l for l in engineer.answer(facts, 'energy')['lines']}
    assert lines['now_fuel']['values']['fuel'] == 41.25 and 'use_fuel' in lines


def _wait(panel, done):
    from PySide6.QtWidgets import QApplication
    import time
    end = time.monotonic() + 5
    while not done() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.005)
    assert done()


def _panel():
    from PySide6.QtWidgets import QApplication
    import time
    QApplication.instance() or QApplication([])
    from stintoryx.ui.widgets.race_live_panel import RaceLivePanel
    panel = RaceLivePanel()
    panel.hub = _hub([_lap(n) for n in range(1, 8)], car='Car A', track='Fuji')
    panel.hub.frame_ns = time.monotonic_ns()
    return panel


def test_panel_answers_off_thread_and_drops_an_old_answer():
    panel = _panel()
    panel._eng_buttons['energy'].click()
    _wait(panel, lambda: not panel._eng_worker.busy)
    assert 'Car A' in panel._eng_answer.text() and panel.dashboard._lines['radio_urgent'].text() == ''
    assert 'live_strategy' in panel._eng_answer.toolTip()
    panel.hub.frame['frame']['lap'] = 9
    panel._expire_answer()
    assert panel._eng_answer.text() == ''


def test_a_session_change_or_lost_source_discards_the_answer_in_flight():
    for change in ('session', 'state'):
        panel = _panel()
        panel.ask_engineer('tyres')
        if change == 'session':
            panel.hub.session_uid = 'other'
        else:
            panel.hub.ingest({'type': 'status', 'state': 'PAUSED', 'reason': 'x', 'contract': live.CONTRACT})
        _wait(panel, lambda: not panel._eng_worker.busy)
        assert panel._eng_answer.text() == ''


def test_simultaneous_questions_keep_only_the_latest():
    panel = _panel()
    for topic in ('energy', 'tyres', 'brakes'):
        panel.ask_engineer(topic)
    assert panel._eng_next == 'brakes'
    _wait(panel, lambda: not panel._eng_worker.busy and panel._eng_next is None and 'Frenos' in panel._eng_answer.text()
          or 'Brakes' in panel._eng_answer.text())

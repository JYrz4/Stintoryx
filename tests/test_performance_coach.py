"""PERFORMANCE-COACH-01: the performance coach. SYNTHETIC catalogue entries, stint results and D1 events
(tmp_path); no recording is read here (the real-data run is the documented demonstration)."""
import json
import os

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.driving import performance_coach as pc

CAR, CLASS, LAYOUT = 'AF Corse 2026 #83:WEC', 'Hyper', 'Fuji Speedway'
KEY = f'{CAR}|{CLASS}|{LAYOUT}|{LAYOUT}'   # car | class | circuit | layout (CODEX-UI-REVIEW-01)


def _lap(n, t, sha, verified=True, source='lmu_lap_time'):
    return {'lap_number': n, 'complete_lap_verified': verified, 'verification_status': 'verified' if verified else 'ambiguous',
            'time_source': source, 'recorded_lap_time_s': t, 'lap_uid': f'{sha}:complete_lap:{n}:{n}000-{n}090',
            'gps_start_s': n * 100.0, 'gps_end_s': n * 100.0 + t, 'fuel_used_l': 2.0}


def _entry(sha, date, times, kind='Practice', car=CAR, weather='Despejado', extra_laps=(), setup=None):
    laps = [_lap(n, t, sha) for n, t in enumerate(times, 1)] + list(extra_laps)
    return {'session': {'file_sha256': sha, 'file_name': f'{sha}.duckdb', 'file_path': f'C:/x/{sha}.duckdb',
                        'track_layout': LAYOUT, 'circuit_id': LAYOUT, 'car_name': car, 'car_class': CLASS,
                        'session_type': kind, 'session_date': date, 'laps': laps,
                        'raw_metadata': {'WeatherConditions': weather},
                        'car_setup': {'values': setup or {'VM_REAR_WING': [11, 'P12'], 'VM_FUEL_LEVEL': [77, '0.8']}}}}


def _index(*entries):
    return {'files': {e['session']['file_sha256']: e for e in entries}}


T = [90.8, 91.1, 91.0, 91.3, 90.9, 91.2]


def test_history_keeps_one_identity_and_session_type_and_excludes_what_cannot_be_compared():
    idx = _index(_entry('a1', '2026-11-01T10', T, extra_laps=[_lap(9, 95.0, 'a1', verified=False),
                                                             _lap(10, 91.0, 'a1', source='gps_time')]),
                 _entry('a2', '2026-11-02T10', T + [99.0]),                     # 99 s > 107 % of 90.8: excluded
                 _entry('b1', '2026-11-03T10', T, kind='Race'),
                 _entry('c1', '2026-11-03T11', T, car='AF Corse 2026 #83:LM'))  # another LMU entry: another identity
    ids = pc.identities(idx)
    assert [i['key'] for i in ids][0] == KEY and len(ids) == 2 and ids[0]['sessions'] == 3
    rows = pc.sessions(idx, KEY, 'Practice')
    assert [r['sha'] for r in rows] == ['a1', 'a2']
    assert sorted(w for _n, w in rows[0]['excluded']) == ['no_lap_time', 'partial'] and len(rows[0]['laps']) == 6
    assert rows[1]['excluded'] == [(7, 'slow')] and max(l['t'] for l in rows[1]['laps']) == 91.3
    evo = pc.evolution(rows)
    assert evo[0]['best'] == 90.8 and evo[0]['median'] == pytest.approx(91.05) and evo[0]['spread'] is not None
    assert pc.comparable(rows[0], rows[1]) == 'ok'
    race = pc.sessions(idx, KEY, 'Race')[0]
    assert pc.comparable(rows[0], race) == 'session_type'
    assert pc.comparable(rows[0], dict(rows[1], weather='Lluvia')) == 'weather'
    other = pc.sessions(idx, f'AF Corse 2026 #83:LM|{CLASS}|{LAYOUT}|{LAYOUT}')[0]
    assert pc.comparable(rows[0], other) == 'identity'


def test_the_setup_fingerprint_ignores_fuel_and_pit_plans():
    a = pc.setup_print({'values': {'VM_REAR_WING': [11, 'P12'], 'VM_FUEL_LEVEL': [77, '0.8']}})
    b = pc.setup_print({'values': {'VM_REAR_WING': [11, 'P12'], 'VM_FUEL_LEVEL': [10, '0.1'], 'VM_PITSTOP_1': [3, '']}})
    c = pc.setup_print({'values': {'VM_REAR_WING': [10, 'P11']}})
    assert a == b != c and pc.setup_print(None) is None


# ------------------------------------------------------------------------------------------- one session in detail
def _stint(sha, laps):
    """laps: [(n, sectors, brake_events, temp, pit, impacts)] -> a race_stint result (SYNTHETIC)."""
    return {'file_sha256': sha, 'laps': [
        {'lap_uid': f'complete_lap:{n}:{n}000-{n}090', 'lap_number': n, 'pit': pit, 'impacts': imp, 'detached': False,
         'sectors': dict(zip(('s1', 's2', 's3'), sec), status='ok') if sec else {'status': 'missing'},
         'channels': {'Track Temperature': {'values': [{'avg': temp}]}},
         'driving': {'brake': brakes, 'accel': []}} for n, sec, brakes, temp, pit, imp in laps]}


def _brake(m, min_kmh, gas=0.4, peak=0.9):
    return {'m': m, 'entry_kmh': 250.0, 'min_kmh': min_kmh, 'gas_s': gas, 'peak': peak}


def _session_with(times, sectors, zone_min, temps=None, sha='a1', date='2026-11-01T10'):
    entry = _entry(sha, date, times)
    s = pc.sessions(_index(entry), KEY)[0]
    laps = [(n, sectors[n - 1], [_brake(560 + (n % 3), zone_min[n - 1]), _brake(1580, 213.0)],
             (temps or [30.0] * len(times))[n - 1], False, 0) for n in range(1, len(times) + 1)]
    return s, _stint(sha, laps)


SECT = [(32.3, 25.0, 33.5), (32.5, 25.2, 33.4), (32.4, 25.1, 33.5), (32.6, 25.3, 33.4), (32.3, 25.0, 33.6),
        (32.5, 25.2, 33.5)]
ZMIN = [77.0, 84.0, 83.0, 85.0, 78.0, 84.5]       # the two fastest laps (1, 5) carry ~7 km/h less at Z1


def test_detail_laps_match_the_catalogue_and_drop_pits_impacts_and_other_files():
    s, stint = _session_with(T, SECT, ZMIN)
    stint['laps'][1]['pit'] = True
    stint['laps'][2]['impacts'] = 1
    laps, excluded = pc.detail_laps(stint, s)
    assert [l['n'] for l in laps] == [1, 4, 5, 6] and sorted(excluded) == [(2, 'pit'), (3, 'impact')]
    assert laps[0]['sectors'] == [32.3, 25.0, 33.5] and laps[0]['track_c'] == 30.0
    assert pc.detail_laps(dict(stint, file_sha256='zz'), s) == ([], [])     # a stint of another file is not this one


def test_zones_and_opportunities_describe_repeated_losses_against_your_own_best():
    s, stint = _session_with(T, SECT, ZMIN)
    laps, _ = pc.detail_laps(stint, s)
    zs = pc.zones(laps)
    assert [(z['id'], z['at_m'], len(z['laps'])) for z in zs] == [('Z1', 561, 6), ('Z2', 1580, 6)]
    ops = pc.opportunities(laps, zs)
    assert ops[0]['kind'] == 'consistency' and ops[0]['size'] == pytest.approx(0.25)
    sec1 = next(o for o in ops if o.get('sector') == 1)
    assert sec1['class'] == 'execution' and sec1['size'] == pytest.approx(0.15) and sec1['losing'] == 4
    z1 = next(o for o in ops if o['kind'] == 'zone')
    assert (z1['zone'], z1['metric'], z1['best']) == ('Z1', 'min_kmh', 77.5) and z1['gap_fast'] < 0
    assert not any(o.get('zone') == 'Z2' for o in ops)                      # identical in every lap: nothing to say
    assert pc.opportunities(laps[:2], zs) == []                             # too few laps: no claim


def test_a_value_that_follows_the_lap_order_is_conditions_not_driving():
    times = [92.0, 91.8, 91.6, 91.4, 91.2, 91.0]                           # steadily faster: fuel, tyres or track
    sect = [(33.0 - k * 0.2, 25.0, 34.0) for k in range(6)]
    s, stint = _session_with(times, sect, [80.0] * 6)
    laps, _ = pc.detail_laps(stint, s)
    ops = pc.opportunities(laps, pc.zones(laps))
    assert ops[0]['class'] == 'conditions' and ops[0]['why'] == 'lap_order'
    sec1 = next(o for o in ops if o.get('sector') == 1)
    assert sec1['class'] == 'conditions'
    assert all(d['category'] == 'consistency' for d in pc.drills(ops))       # conditions never become a driving drill


def test_drills_are_short_measurable_and_follow_the_drivers_priorities():
    s, stint = _session_with(T, SECT, ZMIN)
    laps, _ = pc.detail_laps(stint, s)
    ops = pc.opportunities(laps, pc.zones(laps))
    plan = pc.drills(ops, {'priorities': ['mid_stability', 'rotation']})
    cats = [d['category'] for d in plan]
    assert cats[0] == 'rotation' and 'apex' not in cats and len(set(cats)) == len(cats)   # one exercise, not twice
    apex = plan[0]
    assert apex['laps'] == 5 and apex['reference'] == 77.5 and apex['baseline'] == pytest.approx(6.0)   # 83.5 vs 77.5
    assert apex['target'] == pc.NOISE['min_kmh']
    assert pc.drills(ops, {})[0]['category'] in pc.CATEGORIES


# ------------------------------------------------------------------------------------------- progress
GOAL = {'metric': 'min_kmh', 'baseline': 6.5, 'target': 1.0, 'at_m': 561, 'reference': 77.5}


@pytest.mark.parametrize('after,status,why', [
    ([], 'insufficient', 'no_session'),
    ([{'date': 'd', 'sha': 's', 'value': 3.0, 'n': 2}], 'insufficient', 'too_few_laps'),
    ([{'date': 'd', 'sha': 's', 'value': 3.0, 'n': 6}], 'improved', 'one_session'),
    ([{'date': 'd1', 'sha': 's', 'value': 3.0, 'n': 6}, {'date': 'd2', 'sha': 't', 'value': 6.4, 'n': 6}], 'not_improved', None),
    ([{'date': 'd1', 'sha': 's', 'value': 3.0, 'n': 6}, {'date': 'd2', 'sha': 't', 'value': 2.0, 'n': 6}], 'sustained', None),
    ([{'date': 'd1', 'sha': 's', 'value': 0.5, 'n': 6}, {'date': 'd2', 'sha': 't', 'value': 0.8, 'n': 6}], 'reached', None),
    ([{'date': 'd1', 'sha': 's', 'value': 9.0, 'n': 6}, {'date': 'd2', 'sha': 't', 'value': 8.0, 'n': 6}], 'worse', None),
    ([{'date': 'd1', 'sha': 's', 'value': None, 'n': 6}], 'insufficient', 'too_few_laps'),
])
def test_progress_is_sustained_only_when_it_repeats_beyond_the_noise(after, status, why):
    ev = pc.evaluate(GOAL, after)
    assert (ev['status'], ev['why']) == (status, why)


def test_metric_values_measure_distance_to_the_reference_in_a_later_session():
    s, stint = _session_with(T, SECT, [77.0, 78.0, 77.5, 78.5, 77.0, 78.0], sha='a3', date='2026-11-05T10')
    laps, _ = pc.detail_laps(stint, s)
    zs = pc.zones(laps)
    assert pc.metric_value(GOAL, laps, zs) == pytest.approx(0.25)
    assert pc.metric_value(dict(GOAL, at_m=3000), laps, zs) is None                     # zone not repeated there
    assert pc.metric_value({'metric': 'sector_median', 'sector': 2}, laps, zs) == pytest.approx(25.15)
    assert pc.metric_value({'metric': 'lap_spread'}, laps[:2], zs) is None


def test_goals_are_the_drivers_kept_apart_and_never_overwritten_when_damaged(tmp_path):
    path = tmp_path / 'training.json'
    s, _ = _session_with(T, SECT, ZMIN)
    drill = {'category': 'apex', 'metric': 'min_kmh', 'zone': 'Z1', 'at_m': 561, 'sector': None, 'laps': 5,
             'baseline': 6.5, 'target': 1.0, 'reference': 77.5}
    g = pc.create_goal('Piloto', False, s['identity'], 'Practice', drill, s, path)
    pc.create_goal('Ana', False, s['identity'], 'Practice', drill, s, path)
    with pytest.raises(ValueError, match='demo'):
        pc.create_goal('Piloto', True, s['identity'], 'Practice', drill, s, path)
    with pytest.raises(ValueError, match='driver'):
        pc.create_goal(' ', False, s['identity'], 'Practice', drill, s, path)
    data, error = pc.load(path)
    assert error is None and [x['id'] for x in pc.goals_for(data, ' piloto ')] == [g['id']]
    assert pc.goals_for(data, 'Piloto', 'other|key|x') == []
    assert g['reference'] == 77.5 and g['base_session']['sha'] == 'a1'
    done = pc.update_goal(g['id'], path, conclusion='Frenar antes me dio más paso por curva.', closed='2026-11-19')
    assert done['conclusion'].startswith('Frenar') and pc.load(path)[0]['goals'][0]['closed'] == '2026-11-19'
    with pytest.raises(ValueError):
        pc.update_goal(g['id'], path, baseline=0)
    path.write_text('{roto', encoding='utf-8')
    with pytest.raises(ValueError):
        pc.create_goal('Piloto', False, s['identity'], 'Practice', drill, s, path)
    assert path.read_text(encoding='utf-8') == '{roto'


# ------------------------------------------------------------------------------------------- interface
@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _later_stint(sha, zmin):
    return _stint(sha, [(n, SECT[n - 1], [_brake(560, zmin[n - 1]), _brake(1580, 213.0)], 30.0, False, 0)
                        for n in range(1, 7)])


def _view(tmp_path, monkeypatch):
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    from stintoryx.ui.widgets.performance_coach_panel import PerformanceCoachPanel
    idx = _index(_entry('a1', '2026-11-01T10', T), _entry('a2', '2026-11-06T10', T), _entry('a3', '2026-11-07T10', T),
                 _entry('r1', '2026-11-02T10', T, kind='Race'))
    (tmp_path / 'race_driver_profile.json').write_text(json.dumps({'priorities': ['mid_stability']}), encoding='utf-8')
    stints = {'a1': _session_with(T, SECT, ZMIN)[1], 'a2': _later_stint('a2', [77.0, 78.0, 77.5, 78.5, 77.0, 78.0]),
              'a3': _later_stint('a3', [77.5, 77.0, 78.0, 77.5, 77.0, 78.0])}

    def fake_read(self, sessions, then):        # the isolated reader, answered with the SYNTHETIC stints
        for s in sessions:
            laps, excluded = pc.detail_laps(stints[s['sha']], s)
            self.details[s['sha']] = {'laps': laps, 'excluded': excluded, 'zones': pc.zones(laps)}
        then()
    monkeypatch.setattr(PerformanceCoachPanel, '_read', fake_read)
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    # the History panel owns this index (it rewrites it when it starts); the coach only reads it
    (tmp_path / 'race_catalog_index.json').write_text(json.dumps(idx), encoding='utf-8')
    view._session._driver.setText('Piloto')
    view._session.refresh_setup()
    view._coach_page.reload()
    return view


def test_the_whole_flow_from_history_to_a_remembered_conclusion(tmp_path, qapp, monkeypatch):
    from stintoryx.ui.widgets.performance_coach_texts import text
    view = _view(tmp_path, monkeypatch)
    coach = view._coach_page
    try:
        assert coach._identity.count() == 1 and text('who', driver='Piloto') == coach._who.text()
        rows = coach.analyse_history()                                       # 1 · Analizar historial
        assert [r['sha'] for r in rows] == ['a1', 'a2', 'a3'] and coach._table.rowCount() == 3
        assert 'MEDIDO' in coach._summary.text() and coach._history_chart.series
        coach.analyse_session(0)                                             # 2 · Detectar oportunidad
        assert coach.opps and coach._opps.count() == len(coach.opps) and 'Z1' in coach._session_text.text()
        z = next(k for k, o in enumerate(coach.opps) if o['kind'] == 'zone')
        coach._opps.setCurrentRow(z)
        coach.show_section('drills')                                         # COACH-03: opportunities live there
        shown = [b for b in coach._lap_buttons if b.isVisibleTo(coach)]
        assert shown
        opened = []
        coach.open_lap.connect(lambda *a: opened.append(a))
        shown[0].click()
        assert opened and opened[0][0] == 'C:/x/a1.duckdb'
        plan = coach.prepare()                                               # 3 · Preparar entrenamiento
        assert plan[0]['category'] == 'apex' and '77.5' in coach._drills.item(0).text()
        g = coach.set_goal(0)                                                # 4 · objetivo
        assert g and coach._goals.count() == 1 and (tmp_path / 'race_training.json').exists()
        coach._table.clearSelection()
        coach._table.selectRow(0)
        from PySide6.QtCore import QItemSelectionModel
        coach._table.selectionModel().select(coach._table.model().index(1, 0),
                                             QItemSelectionModel.Select | QItemSelectionModel.Rows)
        assert coach.compare() == 'ok' and 'Sector 1' in coach._compare.text()   # comparar resultados
        coach.evaluate(g['id'])                                              # 5 · Evaluar progreso
        ev = coach.evaluation
        assert ev['status'] in ('sustained', 'reached') and [r['sha'] for r in ev['rows']] == ['a2', 'a3']
        assert text(f"st.{ev['status']}") in coach._progress.text()
        coach.remember(g['id'], 'Entrar más despacio en Z1 me da mejores vueltas.')   # 6 · Recordar
        kept = pc.load(tmp_path / 'race_training.json')[0]['goals'][0]
        assert kept['closed'] and kept['conclusion'].startswith('Entrar') and kept['evaluation']['status'] == ev['status']
        assert 'Entrar más despacio' in coach._goals.item(0).text()
    finally:
        view.close()


def test_the_engineer_reads_the_coach_only_for_the_same_circuit(tmp_path, qapp, monkeypatch):
    from stintoryx.engineering import engineer_chat as chat
    view = _view(tmp_path, monkeypatch)
    try:
        view._coach_page.analyse_history()
        view._coach_page.analyse_session(0)
        f = {'driver': 'Piloto', 'setup': {'name': 'b.svm', 'car': 'x', 'track': 'Fuji'}}
        t = chat.Conversation().ask('¿cómo va mi entrenamiento?', f)
        assert t['intents'] == ['coach'] and t['page'] == 'coach' and t['lines'][0]['key'] == 'coach_head'
        assert any(l['key'] == 'raw' and 'Constancia' in l['text'] for l in t['lines'])
        other = chat.Conversation().ask('¿cómo va mi entrenamiento?', dict(f, setup=dict(f['setup'], track='Algarve')))
        assert [l['key'] for l in other['lines']] == ['coach_other']
        view._open_engineer_page('coach')
        assert view._pages.currentWidget() is view._coach_scroll
    finally:
        view.close()


def test_demo_mode_and_a_missing_catalogue_say_so(tmp_path, qapp, monkeypatch):
    from stintoryx.ui.widgets.performance_coach_texts import text
    view = _view(tmp_path, monkeypatch)
    try:
        view._session._demo.setChecked(True)
        view._session.refresh_setup()
        coach = view._coach_page
        assert coach._who.text() == text('demo') and coach._identity.count() == 0
        assert not coach._btn_history.isEnabled() and coach.set_goal(0) is None
        (tmp_path / 'race_catalog_index.json').unlink()
        view._session._demo.setChecked(False)
        view._session.refresh_setup()
        assert coach._summary.text() == text('no_index')
    finally:
        view.close()


@pytest.mark.parametrize('size', [(2560, 1440), (3840, 2160)])
def test_the_coach_fits_at_1440p_and_4k(tmp_path, qapp, monkeypatch, size):
    view = _view(tmp_path, monkeypatch)
    try:
        view.resize(*size)
        view.show()
        view._pages.setCurrentWidget(view._coach_scroll)
        coach = view._coach_page
        coach.analyse_history()
        coach.analyse_session(0)
        coach.prepare()
        qapp.processEvents()
        assert view.height() <= size[1]
        coach.show_section('evolution')                                      # COACH-03: one section at a time
        qapp.processEvents()
        for b in (coach._btn_history, coach._btn_session):
            assert b.isVisible() and b.width() >= b.minimumSizeHint().width()
        assert coach._history_chart.height() >= 150 and coach._laps_chart.height() >= 150
        coach.show_section('drills')
        qapp.processEvents()
        for b in (coach._btn_plan, coach._btn_goal, coach._btn_eval):
            assert b.isVisible() and b.width() >= b.minimumSizeHint().width()
    finally:
        view.close()

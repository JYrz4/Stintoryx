"""The Engineer's answers about the driver's own data, over the existing engines.

Synthetic catalogue and injected readers only: no real recordings, results or settings are touched.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from stintoryx import i18n
from stintoryx.strategy import competition
from stintoryx.engineering import engineer_cycle
from stintoryx.engineering import engineer_v4
from stintoryx.driving import performance_coach as pc
from stintoryx.engineering.driver_answers import DriverAnswers, Context, Sources


@pytest.fixture(autouse=True)
def spanish():
    before = i18n.current_language()
    i18n.set_current_language('es-ES')
    yield
    i18n.set_current_language(before)
    engineer_cycle.publish(None)
    engineer_v4.publish(None)
    pc.publish(None)


def _lap(n, t, sha, gps0, fuel=None, energy=None, verified=True):
    return {'lap_number': n, 'complete_lap_verified': verified, 'verification_status': 'verified' if verified else 'partial',
            'time_source': 'lmu_lap_time', 'recorded_lap_time_s': t, 'lap_uid': f'{sha}:{n}', 'gps_start_s': gps0,
            'gps_end_s': gps0 + t, 'duration_s': t, 'distance_m': 4500.0, 'start_m': 0.0, 'end_m': 4500.0,
            'fuel_used_l': fuel, 'fuel_status': 'ok' if fuel is not None else 'not_available',
            'energy_used_pct': energy, 'energy_status': 'ok' if energy is not None else 'not_available'}


def _session(tmp, name, car, cls, circuit, kind, date, times, weather='Despejado', setup='A', fuel=None):
    sha = (name * 8)[:64].ljust(64, '0')
    path = tmp / f'{name}.duckdb'
    path.write_bytes(b'x')
    laps = [_lap(k + 1, t, sha, 100.0 * (k + 1), fuel) for k, t in enumerate(times)]
    return str(path), {'session': {
        'file_sha256': sha, 'file_name': path.name, 'file_path': str(path), 'track_layout': circuit,
        'circuit_id': circuit, 'car_name': car, 'car_class': cls, 'session_type': kind, 'session_date': date,
        'raw_metadata': {'WeatherConditions': weather}, 'car_setup': {'values': {'VM_WING': [0, setup]}},
        'laps': laps, 'data_status': 'VERIFIED_READY'}, 'size': 1, 'mtime_ns': 1}


FUJI, MONZA = 'Fuji Speedway', 'Autodromo Nazionale Monza'
CAR83, CAR50, CAR58 = 'AF Corse 2026 #83:WEC', 'Ferrari AF Corse 2026 #50:WEC', 'Garage 59 2026 #58:WEC'


def _catalog(tmp):
    files = dict([
        _session(tmp, 'a1', CAR83, 'Hyper', FUJI, 'Practice', '2026-11-03T14_30_00Z', [90.5, 90.9, 91.2], fuel=1.9),
        _session(tmp, 'a2', CAR83, 'Hyper', FUJI, 'Practice', '2026-11-05T14_30_00Z', [90.1, 90.3, 90.4], fuel=1.8),
        _session(tmp, 'a3', CAR83, 'Hyper', FUJI, 'Race', '2026-11-06T18_00_00Z', [91.5, 91.7, 92.0], weather='Lluvia'),
        _session(tmp, 'b1', CAR50, 'Hyper', FUJI, 'Practice', '2026-11-07T10_00_00Z', [89.9, 90.0, 90.2]),
        _session(tmp, 'c1', CAR58, 'GT3', MONZA, 'Practice', '2026-11-08T10_00_00Z', [108.0, 108.4, 108.9]),
        _session(tmp, 'c2', CAR58, 'GT3', MONZA, 'Practice', '2026-11-09T10_00_00Z', [107.5, 107.9, 108.1],
                 setup='B'),
    ])
    path = tmp / 'race_catalog_index.json'
    path.write_text(json.dumps({'kind': 'x', 'version': 1, 'files': files}), encoding='utf-8')
    return path


RACES = [
    {'source': 'lmu', 'path': 'r1.xml', 'file': 'r1.xml', 'session': 'Race', 'start_ts': 1763400000, 'track': FUJI,
     'car': CAR83, 'car_type': 'Ferrari 499P', 'course': FUJI, 'car_class': 'Hyper', 'position': 7,
     'class_position': 5, 'class_size': 13, 'laps': 20, 'stops': 1, 'finish': 'Finished Normally', 'log': None},
    {'source': 'lmu', 'path': 'r2.xml', 'file': 'r2.xml', 'session': 'Race', 'start_ts': 1763300000, 'track': MONZA,
     'car': CAR58, 'car_type': 'McLaren 720S LMGT3 Evo', 'course': MONZA, 'car_class': 'GT3', 'position': 3,
     'class_position': 3, 'class_size': 15, 'laps': 18, 'stops': 0, 'finish': 'DNF', 'log': None},
]


class FakeRun:
    def __init__(self, races=RACES, evidence=None):
        self.calls, self.races, self.evidence = [], races, evidence or {'items': [], 'errors': [], 'incomplete': None}

    def __call__(self, operation, payload, timeout):
        self.calls.append(operation)
        if operation == 'race_list':
            return {'races': list(self.races), 'skipped': {}}
        return self.evidence


@pytest.fixture
def make(tmp_path):
    def build(run=None, events=None, results='R'):
        events_path = tmp_path / 'race_events.json'
        if events is not None:
            events_path.write_text(json.dumps({'kind': competition.KIND, 'version': 1, 'events': events}),
                                   encoding='utf-8')
        src = Sources(index_path=_catalog(tmp_path), results_dir=results, log_folder=tmp_path / 'logs',
                      events_path=events_path, run=run or FakeRun(), engineer_log=tmp_path / 'eng.json',
                      journal_path=tmp_path / 'trials.json', training_path=tmp_path / 'training.json',
                      plans_path=tmp_path / 'plans.json')
        return DriverAnswers(src, live_blocked=True)
    return build


def _kinds(reply):
    return [k for k, _t in reply.lines]


def _text(reply):
    return reply.markdown()


# -- intents and conversation ------------------------------------------------------------------------------------------
@pytest.mark.parametrize('text', ['hola qué tal', 'por qué subvira mi coche en curvas lentas', 'abrir Discord',
                                  'explícame el subviraje', 'escribe un poema',
                                  # review fix: a data word inside a general question stays the AI's
                                  '¿qué estrategia de neumáticos conviene con lluvia en general?',
                                  '¿qué resultados da bajar el alerón trasero?',
                                  'qué es el ritmo de carrera en el automovilismo'])
def test_general_chat_is_not_taken(make, text):
    assert make().ask(text) is None


def test_help_and_global_sessions_without_focus(make):
    a = make()
    assert 'MEDIDO' in _text(a.ask('¿qué puedes hacer?'))
    r = a.ask('mis últimas sesiones')
    assert r.intent == 'sessions' and all(k == 'MEASURED' for k in _kinds(r))
    assert a.context.ident is None                       # a global list never fixes a focus
    assert r.links and r.links[0]['target']['page'] == 'telemetry'


def test_ambiguous_circuit_asks_and_number_selects(make):
    a = make()
    r = a.ask('mejor vuelta en Fuji')
    assert r.intent == 'choice' and CAR83 in _text(r) and CAR50 in _text(r)
    r = a.ask('2')
    assert r.intent == 'best'
    chosen = a.context.ident['car']
    other = CAR50 if chosen == CAR83 else CAR83
    assert chosen in r.title and other not in _text(r)   # one identity per answer
    assert any(l['target']['page'] == 'lap' for l in r.links)


def test_number_names_the_car_and_switch_is_announced(make):
    a = make()
    r = a.ask('mejor vuelta en Fuji con el #83')
    assert r.intent == 'best' and '1:30.100' in _text(r) and 'MEDIDO' in _text(r)
    r = a.ask('y en Monza?')                               # follow-up keeps the question, changes the identity
    assert r.intent == 'best' and 'Contexto cambiado' in r.context and CAR58 in r.title
    assert CAR83 not in ''.join(t for _k, t in r.lines)


def test_model_name_is_never_guessed(make):
    r = make().ask('mejor vuelta con el Ferrari 499P')
    assert 'NOT_AVAILABLE' in _kinds(r) and 'no graba el modelo' in _text(r)


def test_session_type_follow_up_and_no_cross_type_mixing(make):
    a = make()
    a.ask('ritmo en Fuji #83')
    r = a.ask('y en carrera?')
    assert a.context.kind == 'Race' and r.intent == 'pace'
    assert 'Práctica' not in ''.join(t for _k, t in r.lines)
    r = a.ask('ritmo en todas las sesiones')
    assert a.context.kind is None and 'Práctica' in _text(r) and 'Carrera' in _text(r)


def test_progress_labels_attribution_honestly(make):
    a = make()
    r = a.ask('¿he mejorado en Fuji #83?')
    lines = dict((t.split(':')[0], k) for k, t in r.lines if k == 'CALCULATED')
    assert 'Práctica' in lines                              # same setup + weather: CALCULATED comparable
    assert any('Comparable de verdad' in t for _k, t in r.lines)
    r = a.ask('¿he mejorado en Monza?')                    # setup A -> B: never attributed
    assert 'HYPOTHESIS' in _kinds(r) and 'reglaje distinto' in _text(r)


def test_compare_and_fuel(make):
    a = make()
    r = a.ask('compara las dos últimas en Monza')
    assert r.intent == 'compare' and any(l['target']['page'] == 'ab' for l in r.links)
    r = a.ask('consumo en Fuji #83')
    assert 'combustible 1.80' in _text(r) or 'combustible 1.90' in _text(r) or 'combustible 1.85' in _text(r)
    assert 'NOT_AVAILABLE' in _kinds(r)                     # energy never credited in the synthetic laps


def test_why_and_context_and_reset(make):
    a = make()
    assert a.ask('por qué') is None                          # nothing to explain yet: goes to the AI as before
    a.ask('mejor vuelta en Monza')
    r = a.ask('¿de dónde sale?')
    assert r.intent == 'why' and 'catálogo del Historial' in _text(r)
    assert CAR58 in _text(a.ask('qué contexto'))
    a.ask('olvida el contexto')
    assert a.context.ident is None and a.context.last is None


def test_catalog_missing_is_not_available(tmp_path):
    a = DriverAnswers(Sources(index_path=tmp_path / 'nope.json', run=FakeRun()), live_blocked=True)
    r = a.ask('mejor vuelta en Fuji')
    assert r.intent == 'error' and 'NOT_AVAILABLE' in _kinds(r)


# -- races, strategy, pages ----------------------------------------------------------------------------------------
def test_races_filter_by_name_and_by_focus(make):
    run = FakeRun()
    a = make(run=run)
    r = a.ask('carreras en Monza')
    assert CAR58 in _text(r) and CAR83 not in _text(r) and 'no terminó' in _text(r)
    a.ask('mejor vuelta en Fuji #83')
    r = a.ask('mis últimas carreras')                        # the focus: same circuit AND same entry
    assert CAR83 in _text(r) and CAR58 not in _text(r)
    assert any(l['target']['page'] == 'races' for l in r.links)
    a.ask('todas mis carreras')
    assert run.calls.count('race_list') == 1                 # cached by the folders' signature


def test_strategy_groups_by_model_and_circuit(make):
    run = FakeRun(races=RACES + [dict(RACES[0], path='r3.xml', car_type='BMW M Hybrid V8', car='BMW M Team WRT #20')])
    a = make(run=run)
    r = a.ask('estrategia para 30 minutos en Fuji')
    assert r.intent == 'choice' and 'Ferrari 499P' in _text(r) and 'BMW' in _text(r)
    r = a.ask('1')
    assert r.intent == 'strategy' and 'strategy_evidence' in run.calls
    assert 'NOT_AVAILABLE' in _kinds(r)                      # no evidence items: every parameter says so
    assert r.links[0]['target'] == {'page': 'strategy', 'identity': list(a.context.strategy)}
    r = a.ask('estrategia con el BMW en Fuji')
    assert 'Contexto cambiado' in r.context and 'BMW' in r.title


def test_strategy_identity_never_survives_a_focus_switch(make):
    """Review fix: after the focus moves to Monza, a bare «estrategia» must not reuse the Fuji strategy."""
    a = make()
    r = a.ask('estrategia en Fuji con el Ferrari 499P')
    assert 'Ferrari 499P' in r.title
    a.ask('mejor vuelta en Monza')
    r = a.ask('estrategia')
    assert 'Ferrari' not in r.title and 'McLaren' in r.title and a.context.strategy[1] == MONZA
    a.ask('estrategia en Fuji con el Ferrari 499P')
    assert a.context.ident is None                        # the newest naming wins over a focus on Monza
    assert a.ask('y para 30 minutos?').intent == 'strategy' and 'Ferrari' in a.context.strategy[0]
    a.ask('mejor vuelta en Fuji')                          # an open choice about Fuji keeps the Fuji strategy
    assert a.context.strategy is not None


def test_strategy_evidence_runs_strategy_v3(make, monkeypatch):
    from stintoryx.strategy import strategy_v3 as sv
    seen = {}

    def params(items):
        seen['items'] = items
        p = {k: {'kind': 'na', 'unit': 's', 'base': None, 'low': None, 'high': None, 'n': 0, 'races': 0}
             for k in ('pace_s', 've_pct', 'fuel_pct', 'stop_loss_s', 'stint_laps', 'trend_s_per_lap')}
        p['pace_s'] = {'kind': 'measured', 'unit': 's', 'base': 92.0, 'low': 91.0, 'high': 93.0, 'n': 40, 'races': 2}
        return dict(p, identity=('Ferrari 499P', FUJI, FUJI), minutes=30)
    monkeypatch.setattr(sv, 'parameters', params)
    monkeypatch.setattr(sv, 'prepare', lambda p, t: {
        'alternatives': [{'id': 'x', 'stops': 1, 'stints': [10, 9], 'base': {'laps': 19}, 'feasible': 'robust'}],
        'ranked': ['x'], 'best': 'x'})
    r = make(run=FakeRun(evidence={'items': [{'evidence': {}}], 'errors': [], 'incomplete': None})).ask(
        'estrategia en Fuji con el Ferrari 499P')
    assert seen['items'] == [{'evidence': {}}]
    assert 'ASSUMPTION' in _kinds(r) and '1 parada(s)' in _text(r) and 'la de esas carreras en LMU' in _text(r)


def test_page_snapshots_keep_their_own_identity(make):
    a = make()
    assert 'NOT_AVAILABLE' in _kinds(a.ask('qué dice el Ingeniero'))
    engineer_cycle.publish(['MEDIDO · 3 vueltas verificadas'])
    engineer_v4.publish({'identity': ('Jon', False, 'base.svm'), 'pending': None,
                         'topics': {'dossier': [('MEASURED', 'Fuji, 3 tandas')]}})
    r = a.ask('qué dice el Ingeniero')
    assert 'base.svm' in _text(r) and 'MEASURED' in _kinds(r) and 'No se mezcla' in _text(r)
    pc.publish({'identity': {'car': CAR58, 'car_class': 'GT3', 'layout': MONZA, 'circuit': MONZA},
                'lines': ['Mejor 1:47.500'], 'session': [('CALCULATED', 'mediana 1:48.0')], 'drills': [], 'goals': []})
    a.ask('mejor vuelta en Fuji #83')
    r = a.ask('qué dice el Entrenador')
    assert 'Ojo: el Entrenador muestra' in _text(r) and 'CALCULATED' in _kinds(r)


def test_live_is_blocked(make):
    r = make().ask('¿qué pasa en directo?')
    assert 'LIVE_BLOCKED' in _text(r) and r.links[0]['target']['page'] == 'live'


def _event(driver, demo, name):
    return {'id': name, 'created': '2026-11-01', 'updated': '2026-11-01', 'driver': driver, 'car': CAR83,
            'track': FUJI, 'name': name, 'demo': demo, 'inputs': {}, 'base': None, 'race': None, 'plans': [],
            'evidence': [], 'conclusions': []}


def test_competition_never_mixes_drivers_or_modes(make):
    a = make(events=[_event('Jon', False, 'real1'), _event('Ana', False, 'ana1'), _event('Jon', True, 'demo1')])
    r = a.ask('mis eventos')
    assert 'varios pilotos' in _text(r)
    r = a.ask('mis eventos, piloto: Jon')
    assert 'real1' in _text(r) and 'demo1' not in _text(r) and 'ana1' not in _text(r)
    r = a.ask('mis eventos en modo demo')
    assert 'demo1' in _text(r) and 'real1' not in _text(r)


def test_isolated_worker_lists_races_of_an_empty_folder(tmp_path):
    from stintoryx.core.isolated_read import run_isolated
    data = run_isolated('race_list', {'results_dir': str(tmp_path), 'log_folder': str(tmp_path)}, timeout=60)
    assert data == {'races': [], 'skipped': {}}


def test_open_link_validates_and_uses_existing_navigation(tmp_path):
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    calls = []
    rec = tmp_path / 'a.duckdb'
    rec.write_bytes(b'x')
    fake = SimpleNamespace(
        _ENGINEER_PAGES=RaceEngineerView._ENGINEER_PAGES, _coach_page=SimpleNamespace(),
        _open_race_moment=lambda *a: calls.append(('moment', a)),
        _open_telemetry_for_session=lambda p: calls.append(('telemetry', p)),
        _open_engineer_page=lambda p, s='': calls.append(('engineer', p)),
        _open_lab_ab=lambda a, b: calls.append(('ab', a, b)) or True,
        _open_strategy_evidence=lambda i: calls.append(('strategy', i)),
        _open_phase=lambda p: calls.append(('phase', p)))
    go = lambda t: RaceEngineerView.open_link(fake, t)
    assert not go({'page': 'telemetry', 'path': str(tmp_path / 'missing.duckdb')})
    assert not go({'page': 'telemetry', 'path': str(Path(__file__))})            # not a recording
    assert not go({'page': 'lap', 'path': str(rec), 'start': 5, 'end': 1})
    assert not go({'page': 'nowhere'}) and not go('x')
    assert go({'page': 'lap', 'path': str(rec), 'start': 1, 'end': 5, 'note': 'V3'})
    assert go({'page': 'strategy', 'identity': ['Ferrari 499P', FUJI]})
    assert go({'page': 'engineer', 'sub': 'evil'}) and go({'page': 'races'}) and go({'page': 'coach', 'key': 'k'})
    assert calls == [('moment', (str(rec), 1.0, 5.0, 'V3')), ('strategy', ('Ferrari 499P', FUJI)),
                     ('engineer', 'session'), ('phase', 'analyse'), ('engineer', 'coach')]

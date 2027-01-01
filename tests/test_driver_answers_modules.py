"""APP-INTEGRATION-02: the central chat queries the Engineer's memory, the Journal, the Coach's engine and the
declared Strategy plans directly, one identity / driver / mode at a time. Synthetic stores in tmp only."""
from __future__ import annotations

import json

import pytest

from stintoryx.strategy import competition
from stintoryx.driving import performance_coach as pc
from stintoryx.strategy import strategy_v3 as sv
from stintoryx.engineering.driver_answers import DriverAnswers, Sources
from stintoryx.sessions import HistoryStore
from stintoryx.sessions.models import Identity, Note, Session, SetupTrial
from tests.test_driver_answers import CAR83, FUJI, MONZA, RACES, FakeRun, _catalog, _kinds, _text, spanish  # noqa: F401


def _test(driver, car, track, created, verdict='better', demo=False, attributable=False, sensations=None):
    measured = {'status': 'measured', 'attributable': True, 'measure': {'verdict': 'better'}} if attributable else None
    return {'id': created[-6:], 'created': created, 'context': [driver, car, track], 'objective': 'race',
            'changes': [{'key': 'RearWing', 'section': 'BODYAERO', 'direction': 'up', 'raw': '5', 'annotation': ''}],
            'result': {'verdict': verdict, 'decision': 'keep', 'measured': measured}, 'demo': demo,
            'sensations': sensations, 'items': []}


class Run(FakeRun):
    def __init__(self, coach=None, **kw):
        super().__init__(**kw)
        self.coach, self.payloads = coach, []

    def __call__(self, operation, payload, timeout):
        if operation == 'coach_session':
            self.calls.append(operation)
            self.payloads.append(payload)
            return self.coach
        return super().__call__(operation, payload, timeout)


@pytest.fixture
def make(tmp_path):
    def build(run=None, log=(), events=None, goals=(), plans=None):
        (tmp_path / 'eng.json').write_text(json.dumps({'version': 1, 'sessions': list(log), 'track_prefs': {}}),
                                           encoding='utf-8')
        if events is not None:
            (tmp_path / 'ev.json').write_text(json.dumps({'kind': competition.KIND, 'version': 1, 'events': events}),
                                              encoding='utf-8')
        (tmp_path / 'tr.json').write_text(json.dumps({'kind': pc.KIND, 'version': 2, 'goals': list(goals)}),
                                          encoding='utf-8')
        if plans is not None:
            (tmp_path / 'pl.json').write_text(json.dumps({'kind': 'nexo.strategy_plans', 'version': 1, 'plans': plans}),
                                              encoding='utf-8')
        src = Sources(index_path=_catalog(tmp_path), results_dir='R', log_folder=tmp_path / 'logs',
                      events_path=tmp_path / 'ev.json', run=run or Run(), engineer_log=tmp_path / 'eng.json',
                      journal_path=tmp_path / 'journal.json', training_path=tmp_path / 'tr.json',
                      plans_path=tmp_path / 'pl.json')
        return DriverAnswers(src, live_blocked=True)
    return build


LOG = [_test('Jon', 'Ferrari 499P', 'Fuji', '2026-11-10T10:00:00', attributable=True, sensations='subvira en lentas'),
       _test('Ana', 'Ferrari 499P', 'Fuji Speedway', '2026-11-11T10:00:00', verdict='worse'),
       _test('Jon', 'LMP2 Oreca_07', 'Lemans', '2026-11-12T10:00:00', demo=True)]


def test_engineer_from_a_fresh_chat_reads_its_memory_directly(make):
    a = make(log=LOG[:1])
    r = a.ask('qué dice el Ingeniero')                      # no page opened, no snapshot published
    assert r.intent == 'memory' and 'no está abierta' in _text(r)
    kinds = _kinds(r)
    assert {'REPORTED', 'MEASURED', 'RECOMMENDATION', 'CALCULATED'} <= set(kinds)
    assert 'respaldado por vueltas' in _text(r) and 'subvira en lentas' in _text(r)
    assert r.links[0]['target'] == {'page': 'engineer', 'sub': 'memory'}
    assert a.context.memory == ('Ferrari 499P', 'Fuji', 'Jon')


def test_memory_never_mixes_driver_mode_or_circuit(make):
    a = make(log=LOG)
    r = a.ask('¿qué setups he probado?')
    assert r.intent == 'choice'                              # Jon and Ana both have Fuji tests
    r = a.ask('¿qué setups he probado? piloto: Jon')
    assert r.intent == 'memory' and 'Jon' in r.context and 'peor' not in _text(r)
    assert 'modo DEMO' in _text(r) or 'DEMO' in _text(r)     # the demo record is announced, not shown
    assert 'Oreca' not in _text(r)
    r = a.ask('y las conclusiones? piloto: Ana')
    assert a.context.memory[2] == 'Ana' and 'peor' in _text(r) and 'subvira' not in _text(r)
    r = a.ask('qué setups he probado en modo demo, piloto: Jon')
    assert 'Oreca' in _text(r) and 'Ferrari' not in _text(r)


def test_memory_follows_the_chat_focus_and_is_dropped_on_switch(make):
    a = make(log=LOG[:2])
    a.ask('mejor vuelta en Fuji #83')
    a.ask('piloto: Jon')
    r = a.ask('qué setups he probado')
    assert r.intent == 'memory' and a.context.memory is not None
    a.ask('mejor vuelta en Monza')
    assert a.context.memory is None                          # another circuit: another memory
    r = a.ask('qué setups he probado')
    assert 'NOT_AVAILABLE' in _kinds(r) and 'Monza' in _text(r) and 'Ferrari 499P · Fuji' not in r.title


COACH = {'laps': 3, 'excluded': [], 'zones': 2,
         'opps': [{'kind': 'consistency', 'class': 'execution', 'metric': 'lap_spread', 'value': 0.2, 'best': 91.5,
                   'median': 91.7, 'size': 0.2},
                  {'kind': 'zone', 'zone': 'Z1', 'at_m': 450, 'class': 'conditions', 'why': 'lap_order',
                   'metric': 'brake_m', 'value': 120.0, 'best': 112.0, 'n': 3}],
         'drills': [{'category': 'braking', 'metric': 'brake_m', 'zone': 'Z1', 'at_m': 450, 'sector': None, 'laps': 5,
                     'baseline': 8.0, 'target': 5.0}],
         'goals': {'g1': 0.2}}
GOAL = {'id': 'g1', 'created': '2026-11-03', 'driver': 'Jon', 'demo': False,
        'identity': {'car': CAR83, 'car_class': 'Hyper', 'circuit': FUJI, 'layout': FUJI}, 'type': 'Practice',
        'category': 'consistency', 'metric': 'lap_spread', 'zone': None, 'at_m': None, 'sector': None, 'laps': 8,
        'reference': None, 'baseline': 0.5, 'target': 0.1,
        'base_session': {'sha': 'x', 'file': 'a1.duckdb', 'date': '2026-11-03T14_30_00Z'}, 'closed': None}


def test_diagnosis_to_exercise_to_goal_evaluation_with_the_coach_engine(make):
    run = Run(coach=COACH)
    a = make(run=run, goals=[GOAL])
    r = a.ask('analiza mi última sesión en Fuji #83, piloto: Jon')
    assert r.intent == 'diagnose' and run.calls.count('coach_session') == 1
    assert run.payloads[0]['session']['file'] == 'a3.duckdb' and run.payloads[0]['goals'][0]['id'] == 'g1'
    kinds = _kinds(r)
    assert 'CALCULATED' in kinds and 'HYPOTHESIS' in kinds and 'RECOMMENDATION' in kinds
    assert 'mejor, aún sin repetir' in _text(r)              # pc.evaluate over the new session, one row
    r = a.ask('¿qué debo entrenar?')
    assert r.intent == 'training' and 'frenada' in _text(r)
    assert run.calls.count('coach_session') == 1             # same file, same goals: cached
    r = a.ask('qué dice el Entrenador')
    assert r.intent == 'coach' and 'no está abierta' in _text(r)


def test_coach_goals_stay_real_and_of_their_driver(make):
    run = Run(coach=COACH)
    a = make(run=run, goals=[GOAL])
    a.ask('analiza mi última sesión en Fuji #83, piloto: Ana')
    assert run.payloads[-1]['goals'] == []
    a.ask('analiza mi última sesión en Fuji #83 en modo demo, piloto: Jon')
    assert run.payloads[-1]['goals'] == []


def _strategy(monkeypatch):
    seen = {}

    def params(items):
        p = {k: {'kind': 'na', 'unit': 's', 'base': None, 'low': None, 'high': None, 'n': 0, 'races': 0}
             for k in ('pace_s', 've_pct', 'fuel_pct', 'stop_loss_s', 'stint_laps', 'trend_s_per_lap')}
        p['pace_s'] = {'kind': 'measured', 'unit': 's', 'base': 92.0, 'low': 91.0, 'high': 93.0, 'n': 40, 'races': 2}
        return dict(p, identity=('Ferrari 499P', FUJI, FUJI), minutes=30)

    def prepare(p, t):
        seen['target'] = dict(t)
        return {'alternatives': [{'id': 'x', 'stops': 1, 'stints': [10, 9], 'base': {'laps': 19}, 'feasible': 'robust'}],
                'ranked': ['x'], 'best': 'x'}
    monkeypatch.setattr(sv, 'parameters', params)
    monkeypatch.setattr(sv, 'prepare', prepare)
    return seen


def _event(demo=False, target=None):
    plan = {'id': 'p1', 'frozen_at': '2026-11-20T10:00:00Z', 'strategy': {'target': target}} if target else None
    return {'id': 'e1', 'created': '2026-11-01', 'updated': '2026-11-01', 'driver': 'Jon', 'car': 'Ferrari 499P',
            'track': FUJI, 'name': 'WEC 6h', 'demo': demo, 'inputs': {}, 'base': None, 'race': None,
            'plans': [plan] if plan else [], 'evidence': [], 'conclusions': []}


EV = Run(evidence={'items': [{'evidence': {}}], 'errors': [], 'incomplete': None})


def test_strategy_takes_the_frozen_plan_instead_of_100_percent(make, monkeypatch):
    seen = _strategy(monkeypatch)
    target = {'minutes': 360, 'fuel_budget_pct': 95.0, 'fuel_reserve_pct': 2.0, 'formation_laps': 1}
    a = make(run=EV, events=[_event(target=target)])
    r = a.ask('estrategia en Fuji con el Ferrari 499P, piloto: Jon')
    assert seen['target']['minutes'] == 360 and seen['target']['fuel_budget_pct'] == 95.0
    assert seen['target']['formation_laps'] == 1 and 'WEC 6h' in _text(r) and 'la de tu plan' in _text(r)
    a.ask('y para 30 minutos?')
    assert seen['target']['minutes'] == 30 and seen['target']['fuel_reserve_pct'] == 2.0   # length said wins
    a.ask('estrategia en Fuji con el Ferrari 499P en modo demo')
    assert seen['target']['fuel_budget_pct'] == 100.0        # a DEMO chat never takes a REAL plan


def test_strategy_takes_a_saved_plan_of_the_circuit_without_litres(make, monkeypatch):
    seen = _strategy(monkeypatch)
    inputs = {'circuit': 'Fuji Speedway', 'race_mode': 'laps', 'race_laps': '40', 'formation_laps': '1',
              'tyre_stint_limit_laps': '26', 'fuel_stint_budget_l': '75', 'fuel_reserve_l': '2'}
    plans = [{'id': 'f' * 32, 'name': 'Fuji 40', 'created_at': '2026-11-10T13:39:51+00:00',
              'updated_at': '2026-11-10T13:39:51+00:00', 'inputs': inputs}]
    r = make(run=EV, plans=plans).ask('estrategia en Fuji con el Ferrari 499P')
    t = seen['target']
    assert t['laps'] == 40 and t['formation_laps'] == 1 and t['tyre_limit_laps'] is None   # car-dependent: not taken
    assert t['fuel_budget_pct'] == 100.0 and t['fuel_reserve_pct'] == 0.0     # litres never become %
    assert 'Fuji 40' in _text(r) and 'ASSUMPTION' in _kinds(r)


def test_journal_by_circuit_and_mode(make, tmp_path):
    a = make()
    path = tmp_path / 'journal.json'
    path.write_text(json.dumps({'version': 1, 'trials': [
        {'time': '2026-11-13T16:40:00+00:00', 'base': 'b.svm', 'base_hash': 'h', 'candidate_hash': '',
         'change': 'DRIVELINE/DiffPreloadSetting: 22 -> 21', 'symptom': 'En Fuji subvira', 'result': 'same',
         'decision': 'keep', 'base_track': 'Fuji', 'demo': True}]}), encoding='utf-8')
    store = HistoryStore(path)
    for sid, track in (('11111111-1111-4111-8111-111111111111', 'Fuji Speedway'), ('22222222-2222-4222-8222-222222222222', 'Monza')):
        store.add_session(Session(sid, car=Identity('Ferrari 499P', 'user'), track=Identity(track, 'user'),
                                  kind='practice', started_at='2026-11-14T10:00:00+00:00'))
    store.add_note(Note('33333333-3333-4333-8333-333333333333', '11111111-1111-4111-8111-111111111111', 'feedback', 'el coche rota mejor'))
    store.add_trial(SetupTrial('44444444-4444-4444-8444-444444444444', '11111111-1111-4111-8111-111111111111', ('RearWing',), True, 'subvira', 'mejor', 'keep'))
    a.ask('mejor vuelta en Fuji #83')
    r = a.ask('mi diario')
    assert r.intent == 'journal' and 'rota mejor' in _text(r) and 'Monza' not in _text(r)
    assert 'univariable' in _text(r) and 'DiffPreload' not in _text(r)        # the demo trial stays out of REAL
    r = a.ask('mi diario en modo demo')
    assert 'DiffPreload' in _text(r) and 'rota mejor' not in _text(r)
    assert r.links[0]['target'] == {'page': 'engineer', 'sub': 'diary'}


def test_help_keeps_an_open_choice_and_why_after_an_error(make, tmp_path):
    a = make()
    assert a.ask('mejor vuelta en Fuji').intent == 'choice'
    a.ask('¿qué puedes hacer?')
    assert a.ask('1').intent == 'best'                       # CHAT-CORE-02 minor: «ayuda» closed the choice
    (tmp_path / 'race_catalog_index.json').write_text('{broken', encoding='utf-8')
    assert a.ask('y el ritmo?').intent == 'error'
    r = a.ask('¿de dónde sale?')
    assert r is None or r.intent != 'why'                    # never explains the answer before the failure


def test_driver_or_mode_alone_is_acknowledged(make):
    a = make()
    r = a.ask('piloto: Ana')                                 # CHAT-CORE-02 crashed here (context called wrongly)
    assert r.intent == 'context' and 'Ana' in _text(r)
    r = a.ask('modo demo')
    assert r.intent == 'context' and 'DEMO' in _text(r)
    r = a.ask('modo real')
    assert r.intent == 'context' and 'REAL' in _text(r)


def test_personal_questions_are_taken_and_definitions_are_not(make):
    a = make(log=LOG[:1])
    assert a.ask('what should I practise?') is not None
    assert a.ask('what have I learnt about setups? driver: Jon').intent == 'memory'
    assert a.ask('qué es un ejercicio de frenada') is None   # a definition stays the AI's
    assert a.ask('explícame el diario de un ingeniero en general') is None


def test_isolated_worker_coach_session_fails_closed_on_a_missing_file(tmp_path):
    from stintoryx.core.isolated_read import run_isolated
    with pytest.raises(Exception):
        run_isolated('coach_session', {'session': {'path': str(tmp_path / 'none.duckdb'), 'sha': 'x', 'file': 'n',
                                                   'laps': []}, 'goals': []}, timeout=60)

"""ENGINEER-V4: intake, dossier, physics, test card, area metrics, ledger, tier with disputes, conversation and the panel
flow. SYNTHETIC data (tmp_path); the real-data run is the documented demonstration."""
import os

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.engineering import engineer_chat as chat
from stintoryx.engineering import engineer_v3 as v3
from stintoryx.engineering import engineer_v4 as v4
from stintoryx.engineering import race_engineer_session as ses


# ------------------------------------------------------------------------------------------------ intake
@pytest.mark.parametrize('words, feel, said', [
    ('Con el cambio frena mejor', 'better', 'better'),
    ('Con B la tracción es peor', 'worse', 'worse'),
    ('Tras el cambio lo noto igual', 'same', 'same'),
    ('Con el cambio no mejoró', None, 'not_better'),          # a negated "better" is not "better"
    ('With the change it brakes better', 'better', 'better'),
    ('After the change it is not better', None, 'not_better'),
])
def test_a_test_report_is_read_as_subjective_and_never_as_a_new_complaint(words, feel, said):
    got = v4.intake(words)
    assert got['reports'] and got['reports'][0]['feel'] == feel and got['reports'][0]['said'] == said
    assert got['sensations']['items'] == []


def test_mixed_areas_never_collapse_into_one_feeling():
    got = v4.intake('Con el cambio frena mejor, pero con el cambio la tracción es peor')
    assert [r['feel'] for r in got['reports']] == ['better', 'worse']
    assert got['reports'][0]['areas'] == ['braking'] and 'traction' in got['reports'][1]['areas']
    assert v4.report_feel(got['reports']) is None
    assert v4.report_feel(v4.intake('Con el cambio frena mejor')['reports']) == 'better'


def test_goals_complaints_and_other_topics_are_told_apart():
    got = v4.intake('Quiero ser constante en carrera y priorizo la frenada. Subvira en la entrada. Me falta combustible')
    assert got['goals'] == ['race', 'consistency'] and got['areas'] == ['braking']
    assert [i['symptom'] for i in got['sensations']['items']] == ['understeer']
    assert got['other'] == ['strategy'] and got['reports'] == []
    assert v4.intake('')['read'] is False
    assert v4.intake('La carrera fue larga')['goals'] == []      # no wish stated: not a goal


# ------------------------------------------------------------------------------------------------ dossier / physics
def test_the_dossier_says_what_is_missing_and_never_fills_it():
    rows = v4.dossier({'driver': 'Piloto', 'setup': {'name': 'b.svm', 'car': 'x', 'track': 'Fuji'}, 'lab_other': True,
                       'linked': {'file': 'r.duckdb', 'telemetry': 'incompatible'}, 'goals': ['race']})
    by = {r['source']: r for r in rows}
    assert by['driver']['status'] == 'available' and by['setup']['cls'] == 'measured'
    assert by['lab']['status'] == 'other_context' and by['linked']['status'] == 'other_context'
    assert by['history']['status'] == 'missing' and by['history']['cls'] == 'na'
    assert by['goals']['cls'] == 'declared'
    assert set(v4.missing(rows)) >= {'lab', 'linked', 'history', 'traits', 'style', 'ranges', 'sessions'}


def test_physics_is_a_rule_and_the_next_evidence_is_a_discriminating_check():
    assert v4.physics('understeer_entry')['mechanism'] == 'front_saturates_turn_in'
    assert v4.physics('nope') is None
    d = {'category': 'insufficient', 'evidence': [('subjective', 'sensation', {}), ('measured', 'relation.contradicts', {})]}
    assert v4.next_evidence(d, False) == ['run_lab', 'say_where', 'aba_test']
    d = {'category': 'driving', 'evidence': [('subjective', 'sensation', {})]}
    assert v4.next_evidence(d, True) == ['link_recording', 'compare_fast_slow', 'aba_test']


# ------------------------------------------------------------------------------------------------ test card
def _rec(target=22, status='inside', code='oversteer_entry'):
    return {'option': 0, 'code': code, 'param': 'RearBrakeSetting', 'section': 'CONTROLS', 'raw': '21',
            'direction': 'bias_rearward', 'risk': 'entry_stability', 'tier': 'exploratory', 'blocked': None,
            'mapping': {'target_raw': target}, 'limits': {'min': 0, 'max': 28, 'status': status},
            'effect': v3.EFFECT.get(code) and {'metric': v3.EFFECT[code][0], 'direction': v3.EFFECT[code][1]},
            'segments': ['Z1'], 'area': 'braking'}


def test_the_card_names_change_criteria_questions_and_what_voids_it():
    card = v4.test_card(_rec(), v3.protocol('braking'))
    assert card['hypothesis']['to'] == 22 and card['hypothesis']['range'] == [0, 28] and not card['exploratory']
    assert card['expect'] == {'metric': 'brake_m', 'direction': 'higher'} and 'metric_opposite' in card['refute']
    assert card['questions'] == list(v4.QUESTIONS['braking']) and 'a_not_base' in card['void']
    assert card['segments'] == ['Z1'] and card['laps'] == 3
    blind = v4.test_card(_rec(target=None, status='no_target'), v3.protocol('braking'))
    assert blind['hypothesis']['to'] is None and blind['exploratory']             # never a made-up number


def test_a_is_the_base_only_when_its_recording_carries_the_base_values():
    change = {'key': 'RearBrakeSetting', 'section': 'CONTROLS', 'raw': '21'}
    assert v4.a_is_base([change], {'values': {'VM_BRAKE_BALANCE': [21, '52:48', 0, 28]}}) is True
    assert v4.a_is_base([change], {'values': {'VM_BRAKE_BALANCE': [19, '51:49', 0, 28]}}) is False
    assert v4.a_is_base([change], {'values': {}}) is None


# ------------------------------------------------------------------------------------------------ area metrics
def _prof(n, brake_m, gas_m=900.0, full_m=1000.0, zone_at=(600.0,)):
    phase = {'brake_m': brake_m, 'entry_kmh': 200.0, 'release_m': brake_m + 60, 'min_kmh': 90.0, 'corner_s': 1.2,
             'gas_m': gas_m, 'full_m': full_m, 'exit_kmh': None, 'rebrake': False}
    return {'n': n, 'zone_at': list(zone_at), 'phases': [phase]}


def test_area_metrics_compare_b_with_both_a_legs_beyond_spread_drift_and_floor():
    profs = {'A': [_prof(k, 560 + k % 2) for k in range(5)], 'B': [_prof(k, 575 + k % 2) for k in range(5)],
             'A2': [_prof(k, 561 + k % 2) for k in range(5)]}
    segs = [('S0', 0, 400), ('Z1', 400, 1500)]
    rows = v4.area_metrics(profs, segs, 'braking', expected={'metric': 'brake_m', 'direction': 'higher'})
    brake = next(r for r in rows if r['metric'] == 'brake_m')
    assert brake['moved'] == 'higher' and brake['hypothesis'] == 'as_expected' and brake['margin'] >= v4.FLOOR['m']
    assert v4.metric_summary(rows) == 'as_expected'
    # drift: A2 moved as far as B -> within the margin, never "as expected"
    drift = dict(profs, A2=[_prof(k, 575 + k % 2) for k in range(5)])
    rows = v4.area_metrics(drift, segs, 'braking', expected={'metric': 'brake_m', 'direction': 'higher'})
    assert next(r for r in rows if r['metric'] == 'brake_m')['moved'] == 'same' and v4.metric_summary(rows) == 'within_noise'
    few = dict(profs, B=profs['B'][:2])
    assert {r['moved'] for r in v4.area_metrics(few, segs, 'braking')} == {'too_few'}
    assert v4.metric_summary([]) == 'not_measured'


def test_segments_of_another_segmentation_are_never_reused():
    assert v4.watch_segments(['Z2'], [600.0, 1500.0], [600.0, 1500.0]) == {'Z2'}
    assert v4.watch_segments(['Z2'], [600.0, 1400.0], [600.0, 1500.0]) is None
    assert v4.watch_segments(['Z2'], None, [600.0]) is None


# ------------------------------------------------------------------------------------------------ attribution (V3 fix)
LEG = {'identity': {'car': 'c', 'car_class': 'Hyper', 'layout': 'Fuji', 'circuit': 'Fuji'}, 'type': 'Practice',
       'weather': 'Despejado', 'setup_changed': []}
LEGS = {'A': dict(LEG, setup='base', date='1'), 'B': dict(LEG, setup='cand', date='2'), 'A2': dict(LEG, setup='base', date='3')}
AB = {'status': 'measured', 'measure': {'verdict': 'same'}, 'missing': [], 'unplanned': []}
BA = {'status': 'measured', 'missing': [], 'unplanned': []}


def _t(a, b, a2):
    return {'Z1': {'A': [a] * 5, 'B': [b] * 5, 'A2': [a2] * 5}}


def test_a_feeling_alone_never_becomes_an_attributable_worse():
    r = v3.aba(LEGS, _t(13.30, 13.31, 13.32), 'worse')
    assert r['verdict'] == 'contradicts'                                   # the V3 verdict for the screen stays
    m = v3.measured_record(r, AB, [{'key': 'RearBrakeSetting', 'target': 22}], ba=BA)
    assert not m['attributable'] and 'feel_only' in m['blocks']


def test_attribution_needs_a_verified_direction_and_a_verified_revert():
    good = v3.aba(LEGS, _t(13.30, 13.10, 13.32), 'better')
    assert v3.measured_record(good, AB, [{'key': 'k', 'target': 22}], ba=BA)['attributable']
    m = v3.measured_record(good, AB, [{'key': 'k', 'target': None}], ba=BA)
    assert not m['attributable'] and 'direction_unverified' in m['blocks']
    m = v3.measured_record(good, AB, [{'key': 'k', 'target': 22}])
    assert not m['attributable'] and 'revert_unverified' in m['blocks']
    m = v3.measured_record(good, AB, [{'key': 'k', 'target': 22}], ba=dict(BA, unplanned=['x: 1 -> 2']))
    assert not m['attributable']


# ------------------------------------------------------------------------------------------------ ledger and tier
def _session(sid, created, attributed=None, verdict='better', run='r1', changes=None):
    measured = {'status': 'measured', 'kind': 'aba', 'run': {'sha': run},
                'attributable': attributed is not None, 'measure': {'verdict': attributed or 'not_measured'}}
    return {'id': sid, 'created': created, 'objective': 'race', 'setup': {'name': 'b.svm'},
            'changes': changes or [{'key': 'RearBrakeSetting', 'section': 'CONTROLS', 'direction': 'bias_rearward',
                                    'raw': '21', 'target': 22}],
            'result': {'verdict': verdict, 'decision': 'keep', 'measured': measured, 'applied': 'all'}}


def test_the_ledger_keeps_every_conclusion_in_order_and_disputes_instead_of_overwriting():
    hist = [_session('b', '2026-11-02', 'worse', 'worse', run='r2'), _session('a', '2026-11-01', 'better', run='r1')]
    book = v4.ledger(hist)
    e = book[('RearBrakeSetting', 'bias_rearward', 'CONTROLS')]
    assert [x['id'] for x in e['entries']] == ['a', 'b'] and e['status'] == 'disputed'
    assert v4.ledger(hist[1:])[('RearBrakeSetting', 'bias_rearward', 'CONTROLS')]['status'] == 'backed'
    assert v4.ledger([_session('c', '1', None)])[('RearBrakeSetting', 'bias_rearward', 'CONTROLS')]['status'] == 'measured_only'
    assert v4.ledger([], truncated=True) == {}


def test_the_same_recorded_run_counts_once():
    hist = [_session('a', '1', 'better', run='same'), _session('b', '2', 'worse', 'worse', run='same')]
    e = v4.ledger(hist)[('RearBrakeSetting', 'bias_rearward', 'CONTROLS')]
    assert [x['repeat'] for x in e['entries']] == [False, True] and e['status'] == 'backed'


def test_tier_never_backs_a_disputed_change_and_keeps_its_three_values():
    agrees = {'status': 'agrees'}
    o = {'blocked': None, 'previous': [{'attributed': 'better'}]}
    assert ses.tier(o, agrees) == 'backed'
    assert ses.tier(dict(o, previous=[{'attributed': 'better'}, {'attributed': 'worse'}]), agrees) == 'exploratory'


def test_refuted_and_disputed_changes_go_last_but_stay_shown():
    opts = [{'key': 'A', 'section': 'S', 'direction': 'up', 'axle_paired': False},
            {'key': 'B', 'section': 'S', 'direction': 'up', 'axle_paired': False}]
    recs = [{'option': 0, 'blocked': None, 'area': 'braking'}, {'option': 1, 'blocked': None, 'area': 'traction'}]
    book = {('A', 'up', 'S'): {'status': 'refuted', 'entries': []}}
    out = v4.annotate(recs, opts, book, areas=['traction'])
    assert [r['option'] for r in out] == [1, 0] and out[0]['priority'] == 1 and out[0]['goal_area']


# ------------------------------------------------------------------------------------------------ conversation
F = {'driver': 'Piloto', 'demo': False, 'setup': {'name': 'b.svm', 'car': 'c', 'track': 'Fuji'}, 'pending': {'id': 't1'}}


def test_a_reported_result_is_heard_for_the_pending_test_and_never_goes_to_a_model():
    conv = chat.Conversation()
    turn = conv.ask('Con el cambio frena mejor', F)
    assert turn['intents'][0] == 'test_report' and turn['report'] == {
        'feel': 'better', 'reports': turn['report']['reports'], 'pending': 't1'}
    assert turn['lines'][0]['kind'] == 'subjective' and turn['lines'][-1]['key'] == 'v4_report_fill'
    assert any(i in v4.INTENTS for i in turn['intents'])                 # the panel keeps it away from the model
    mixed = conv.ask('Con el cambio frena mejor pero con el cambio la tracción es peor', F)
    assert mixed['report']['feel'] is None and mixed['lines'][-1]['key'] == 'v4_report_areas'
    none = conv.ask('Con el cambio frena mejor', dict(F, pending=None))
    assert none['lines'][-1]['key'] == 'v4_report_no_test'


def test_goals_and_v4_topics_answer_only_from_the_same_context():
    conv = chat.Conversation()
    turn = conv.ask('Quiero ser constante en carrera', F)
    assert turn['intents'] == ['goals'] and turn['goals'] == {'goals': ['race', 'consistency'], 'areas': []}
    v4.publish(None)
    assert conv.ask('¿Qué sabemos de este cambio?', F)['lines'][0]['key'] == 'v4_none'
    v4.publish({'identity': ('piloto', False, 'b.svm', 'c', 'Fuji'), 'topics': {'knowledge': [('calculated', 'CALCULADO · x')]}})
    try:
        assert conv.ask('¿Qué sabemos?', F)['lines'] == [chat._raw('calculated', 'CALCULADO · x')]
        other = dict(F, setup=dict(F['setup'], name='other.svm'))
        assert chat.Conversation().ask('¿Qué sabemos?', other)['lines'][0]['key'] == 'v4_none'
        assert chat.Conversation().ask('¿Cómo lo pruebo?', F)['lines'][0]['key'] == 'v4_no_test_plan'
    finally:
        v4.publish(None)


# ------------------------------------------------------------------------------------------------ interface
@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_engineer_v4_panel_dossier_physics_card_metrics_and_chat(tmp_path, qapp, monkeypatch):
    from tests.test_engineer_v3 import _v3_view
    from stintoryx.ui.widgets.engineer_v3_texts import text
    view = _v3_view(tmp_path, monkeypatch)
    s, coach, p, cyc = view._session, view._coach_page, view._v3, view._cycle
    try:
        coach.analyse_history()
        coach.analyse_session(0)
        coach.lab.analyse()
        s._feel.setPlainText('Subvira en la entrada')
        s.interpret()
        cyc.ask('Quiero ser constante en carrera y priorizo la rotación')      # DECLARED in the chat
        assert p.goals == {'goals': ['race', 'consistency'], 'areas': ['rotation']}
        p.diagnose()
        assert 'Expediente' in p._dossier.text() and 'a1.duckdb' in p._dossier.text()
        assert 'REGLA (posible mecanismo' in p._diag.text() and 'Qué movería' in p._diag.text()
        assert 'Tu historial' in p._detail.text()
        p.prepare()
        assert 'Tarjeta de prueba' in p._proto.text() and p.card['questions']
        assert p.to_session() and s.pending['plan'].get('card', {}).get('area') == p.card['area']
        assert s.pending['plan']['laps'] == p.card['laps']                       # the card shown is the plan kept
        cyc.ask('Con el cambio rota mejor')                                     # SUBJECTIVE, for this pending test
        assert p._feel.currentData() == 'better' and 'SUBJETIVO' in p._status.text()
        assert cyc.ask('¿Cómo lo pruebo?')['lines'][0]['text'].startswith(text('proto', area='x', kind='x', laps=0,
                                                                                segments='', measures='',
                                                                                ask_area='x')[:10])
        rows = coach.rows
        rows[1]['setup'] = 'candidate'
        for leg, k in (('A', 0), ('B', 1), ('A2', 2)):
            p._legs[leg].setCurrentIndex(p._legs[leg].findData(rows[k]['sha']))
        p.evaluate()
        assert p.result.get('metrics') is not None and p.result['area'] == p.card['area']
        assert p.result['reports'][0]['text'] == 'Con el cambio rota mejor'
        assert not p.measured['attributable'] and 'revert_unverified' in p.measured['blocks']
        assert text('v4.metrics', area=text(f"area.{p.card['area']}"), summary=text(
            f"v4.ms.{p.result['metric_summary']}")) in p._aba.text()
    finally:
        view.close()
        v4.publish(None)


def test_area_metrics_of_an_unclean_test_are_marked_descriptive(tmp_path, qapp, monkeypatch):
    from tests.test_engineer_v3 import _v3_view
    from stintoryx.ui.widgets.engineer_v3_texts import text
    view = _v3_view(tmp_path, monkeypatch)
    p = view._v3
    try:
        p.result = {'verdict': 'undecided', 'reasons': ['setup_changed'], 'segments': {}, 'clean': False,
                    'metrics': [], 'metric_summary': 'as_expected', 'area': 'braking'}
        p._show_aba()
        assert text('v4.metrics_unclean') in p._aba.text()
    finally:
        view.close()


# ------------------------------------------------------------------------------------------------ Codex final review
def test_a_question_is_not_a_report_and_a_coordinated_clause_keeps_b():
    assert v4.intake('¿Frena mejor con el cambio?')['reports'] == []
    got = v4.intake('Con B frena mejor, pero la tracción es peor')
    assert [r['feel'] for r in got['reports']] == ['better', 'worse'] and v4.report_feel(got['reports']) is None
    assert v4.intake('Con B frena mejor. La salida subvira')['sensations']['items']   # a new sentence is a remark


def test_a_feeling_alone_leaves_no_measured_verdict():
    r = v3.aba(LEGS, _t(13.30, 13.31, 13.32), 'worse')
    m = v3.measured_record(r, AB, [{'key': 'k', 'target': 22}], ba=BA)
    assert m['measure']['verdict'] == 'not_measured' and m['aba']['feel'] == 'worse'


def test_v4_turns_never_reach_the_model_even_as_history(tmp_path, qapp, monkeypatch):
    from tests.test_engineer_v3 import _v3_view
    view = _v3_view(tmp_path, monkeypatch)
    cyc = view._cycle
    seen = []
    monkeypatch.setattr(chat, 'MODEL_AVAILABLE', True)              # the public tree ships without prompts
    monkeypatch.setattr(chat, 'model_job', lambda provider, q, base, topics, history, *a, **k: seen.append(history))
    monkeypatch.setattr(cyc._worker, 'start', lambda job, *a: 1)
    cyc.provider = lambda: (object(), None)
    try:
        cyc.ask('Con el cambio frena mejor')
        assert seen == []                                            # the V4 turn itself: engine only
        cyc.ask('¿cómo fue la última prueba?')
        assert seen and all('Con el cambio' not in q for q, _a in seen[-1])
    finally:
        view.close()


def test_a_chat_feeling_is_never_read_for_another_test(tmp_path, qapp, monkeypatch):
    from tests.test_engineer_v3 import _v3_view
    view = _v3_view(tmp_path, monkeypatch)
    p, s = view._v3, view._session
    try:
        s.pending = {'id': 't1', 'changes': [], 'plan': {}}
        assert p.suggest_feel({'feel': 'worse', 'reports': [], 'pending': 't1'}) and p._feel.currentData() == 'worse'
        p.suggest_feel({'feel': None, 'reports': [], 'pending': 't1'})          # a mixed report clears it
        assert p._feel.currentData() is None
        p.suggest_feel({'feel': 'worse', 'reports': [], 'pending': 't1'})
        s.pending = {'id': 't2', 'changes': [], 'plan': {}}
        p.evaluate()                                                         # another test: the suggestion is gone
        assert p._feel.currentData() is None
    finally:
        s.pending = None
        view.close()


def test_runs_off_the_base_circuit_are_never_this_base_evidence(tmp_path, qapp, monkeypatch):
    from tests.test_engineer_v3 import _v3_view
    view = _v3_view(tmp_path, monkeypatch)
    p = view._v3
    try:
        leg = {'identity': {'circuit': 'Fuji Speedway', 'layout': 'Fuji Speedway'}}
        assert p._legs_on_base({'A': leg, 'B': leg, 'A2': leg})
        other = {'identity': {'circuit': 'Algarve International Circuit', 'layout': 'Algarve'}}
        assert not p._legs_on_base({'A': leg, 'B': other, 'A2': leg})
    finally:
        view.close()

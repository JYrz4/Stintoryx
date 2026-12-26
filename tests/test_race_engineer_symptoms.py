"""ENG-SYM: every symptom keeps its own context, and the engine evaluates each one separately."""
import json
import os
import sys
import threading
import types

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.engineering import race_ai_engineer as ai
from stintoryx.engineering import race_engineer_coach as coach
from stintoryx.engineering import race_engineer_session as ses
from stintoryx.setups.race_engineer import read_setup
from tests.test_race_engineer_session import SVM


@pytest.fixture
def setup(tmp_path):
    p = tmp_path / 'base.svm'
    p.write_text(SVM, encoding='utf-8')
    return read_setup(p)


def _ctx(text, track=None):
    return [(i['symptom'], i['phases'], i['speed'], i['conditions']) for i in ses.parse_sensations(text, track)['items']]


@pytest.mark.parametrize('text,expected', [
    ('Subvira en las curvas rápidas y sobrevira en las lentas.',
     [('understeer', [], 'high', []), ('oversteer', [], 'low', [])]),
    ('Subvira en las rápidas y sobrevira en la salida.',                      # no speed lent to the oversteer
     [('understeer', [], 'high', []), ('oversteer', ['exit'], None, [])]),
    ('Con neumáticos fríos subvira en la entrada. Sobrevira en la salida.',  # no condition lent either
     [('understeer', ['entry'], None, ['tyres_cold']), ('oversteer', ['exit'], None, [])]),
    ('En las lentas, subvira en la entrada y sobrevira en la salida.',       # said before both: for both
     [('understeer', ['entry'], 'low', []), ('oversteer', ['exit'], 'low', [])]),
])
def test_each_symptom_keeps_its_own_context(text, expected):
    assert _ctx(text) == expected
    assert not any(i.get('conflict') for i in ses.parse_sensations(text)['items'])   # different contexts


def test_same_speed_and_place_without_a_phase_is_still_a_contradiction():
    items = ses.parse_sensations('Subvira y sobrevira en las rápidas.')['items']
    assert all(i.get('conflict') for i in items)


# -- the engine loop, with a scripted engine that records what each run receives ------------------------------
class _Engine:
    def __init__(self, link, cancel_after=None):
        self.link, self.seen, self.cancel_after = link, [], cancel_after

    def prepare(self, context, source_id, session_id):
        return {'context': context}

    def diagnose(self, state, report, origin, cancel, timeout):
        items = self.link.HOST['parse'](report)['items']
        band = state['context'].speed_band
        self.seen.append(([(i['symptom'], i['phases'], i['speed']) for i in items], band))
        it = items[0]
        issue = None
        if it.get('conflict'):
            verdict = 'ABSTAIN/SYMPTOM_UNCONFIRMED'
        elif it['symptom'] == 'understeer' and band == 'HIGH':
            issue, verdict = 'HIGH_SPEED_UNDERSTEER', 'ABSTAIN/INSUFFICIENT_EVIDENCE'
        elif it['symptom'] == 'oversteer' and band == 'LOW' and 'exit' in it['phases']:
            issue, verdict = 'LOW_SPEED_EXIT_OVERSTEER', 'ABSTAIN/INSUFFICIENT_EVIDENCE'
        else:
            verdict = 'ABSTAIN/SYMPTOM_UNCONFIRMED'
        self.link.last_audit['bridge'] = {'status': 'LINKED' if issue else 'ASK', 'e2': {'used': True}}
        if self.cancel_after and len(self.seen) >= self.cancel_after:
            cancel.set()
        status, reason = verdict.split('/')
        hyp = {'issue': issue, 'phase': 'X', 'axle': 'Y'} if issue else None
        return {'stage': 'DIAGNOSED', 'diagnosis': {
            'result': {'payload': {'status': status, 'reason': reason, 'hypothesis': hyp}},
            'runtime': {'status': 'EXECUTED', 'cleanup_confirmed': True, 'origin': 'SCRIPTED_TEST'}}}


def _scripted(monkeypatch, tmp_path, setup, cancel_after=None):
    art = tmp_path / 'art'
    art.mkdir()
    (art / 'lmu_setup_catalogue.json').write_text(json.dumps({'sources': {'svm_1': {'sha256': setup.digest}}}),
                                                  encoding='utf-8')
    link = types.ModuleType('fakeeng.host_link')
    link.HOST, link.last_audit = {}, {}
    link.register = lambda parse, identity: link.HOST.update(parse=parse, identity=identity)
    pkg = types.ModuleType('fakeeng')
    engine = _Engine(link, cancel_after)
    pkg.make_engine = lambda *a, **k: engine
    adapter = types.ModuleType('nexo_offline_engineer.host_contract_adapter')
    adapter.adapt_for_host = lambda engine, state, bind: {}
    phase2 = types.ModuleType('nexo_offline_engineer.phase2_pipeline')
    phase2.DrivingContext = lambda **kw: types.SimpleNamespace(**kw)
    for name, mod in (('fakeeng', pkg), ('fakeeng.host_link', link),
                      ('nexo_offline_engineer.host_contract_adapter', adapter),
                      ('nexo_offline_engineer.phase2_pipeline', phase2)):
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.setattr(ai, '_package', lambda config: pkg)
    monkeypatch.setattr(ai, '_ENGINES', {})
    factory = ai.job_factory({'artifacts_dir': str(art), 'e2_source': ''}, lambda: [setup])
    return factory, engine


def _run(factory, setup, text, answers=()):
    track = setup.track_identity[0]
    items = ai.effective_reading(text, answers, track)[0]['items']
    ctx = ai.context(setup, 'practice', items, None, words=text)
    bind = ai.binding(('Piloto', setup.car, track), setup, {'id': 'abcdef123456'}, ctx)
    return ai.guard(factory(bind, ctx, text, answers=answers)(threading.Event(), 90)), ctx


def test_the_engine_evaluates_each_symptom_with_only_its_own_speed(monkeypatch, tmp_path, setup):
    factory, engine = _scripted(monkeypatch, tmp_path, setup)
    res, ctx = _run(factory, setup, 'Subvira en las curvas rápidas y sobrevira en la salida de las lentas.')
    assert ctx['speed_band'] == 'UNKNOWN'                        # the query as a whole has no single band
    assert engine.seen == [([('understeer', [], 'high')], 'HIGH'), ([('oversteer', ['exit'], 'low')], 'LOW')]
    per = res['per_symptom']
    assert [(r['symptom'], r['speed'], r['hypothesis']['issue']) for r in per] == [
        ('understeer', 'high', 'HIGH_SPEED_UNDERSTEER'), ('oversteer', 'low', 'LOW_SPEED_EXIT_OVERSTEER')]
    assert res['hypothesis']['issue'] == 'HIGH_SPEED_UNDERSTEER'  # top level = first remark (contract shape)
    att = ai.attachment(res, {'host_session_id': 'abcdef123456'})
    assert [r['hypothesis']['issue'] for r in att['per_symptom']] == ['HIGH_SPEED_UNDERSTEER', 'LOW_SPEED_EXIT_OVERSTEER']


def test_a_symptom_without_its_own_speed_is_never_given_the_other_ones(monkeypatch, tmp_path, setup):
    factory, engine = _scripted(monkeypatch, tmp_path, setup)
    res, _ = _run(factory, setup, 'Subvira en las rápidas y sobrevira en la salida.')
    assert engine.seen[1] == ([('oversteer', ['exit'], None)], 'UNKNOWN')
    assert res['per_symptom'][1]['hypothesis'] is None and res['per_symptom'][1]['bridge'] == 'ASK'
    # the answer completes ONLY that symptom, and only then it gets a hypothesis
    parsed = ses.parse_sensations('Subvira en las rápidas y sobrevira en la salida.')
    ask = {'code': 'phase:oversteer', 'item': 1}
    assert ask not in parsed['asks']                              # it has a phase: nothing to ask about it
    res, _ = _run(factory, setup, 'Subvira en las rápidas y sobrevira en la salida de las lentas.')
    assert [r['speed'] for r in res['per_symptom']] == ['high', 'low']


def test_two_symptoms_with_different_conditions_and_independent_answers(monkeypatch, tmp_path, setup):
    factory, engine = _scripted(monkeypatch, tmp_path, setup)
    text = 'Con neumáticos fríos subvira; con calientes sobrevira.'
    parsed = ses.parse_sensations(text)
    answers = [(parsed['asks'][0], 'en el vértice de las rápidas')]
    parsed = ses.answer(parsed, *answers[0])
    answers.append((parsed['asks'][0], 'al salir de las lentas'))
    res, _ = _run(factory, setup, text, answers)
    assert engine.seen == [([('understeer', ['mid'], 'high')], 'HIGH'), ([('oversteer', ['exit'], 'low')], 'LOW')]
    assert [r['conditions'] for r in res['per_symptom']] == [['tyres_cold'], ['tyres_hot']]
    assert res['bridge']['answers'] == 2


def test_an_unresolved_contradiction_is_reported_per_symptom_never_guessed(monkeypatch, tmp_path, setup):
    factory, engine = _scripted(monkeypatch, tmp_path, setup)
    res, _ = _run(factory, setup, 'Subvira y sobrevira a la vez al salir de las curvas rápidas.')
    assert all(r['hypothesis'] is None for r in res['per_symptom']) and len(res['per_symptom']) == 2


def test_cancel_between_symptoms_leaves_the_rest_not_evaluated(monkeypatch, tmp_path, setup):
    factory, engine = _scripted(monkeypatch, tmp_path, setup, cancel_after=1)
    res, _ = _run(factory, setup, 'Subvira en las curvas rápidas y sobrevira en la salida de las lentas.')
    assert len(engine.seen) == 1 and [r['status'] for r in res['per_symptom']][1] == 'not_evaluated'


def test_one_symptom_with_evidence_goes_first_and_balance_changes_never_pile_up(setup):
    parsed = ses.parse_sensations('Subvira en la entrada y sobrevira en la salida.')
    opts = ses.propose(parsed['items'], setup, coach.validate_profile({}))
    for o in opts:
        o['tier'] = 'backed' if o['item'] == 1 and o is next(x for x in opts if x['item'] == 1) else 'exploratory'
    pkg = ses.package(opts)
    assert [o['item'] for o in pkg] == [1] and pkg[0]['tier'] == 'backed'       # measured + proven first
    assert all('interferes' in o['notes'] for o in opts if o['item'] == 0)


def test_session_page_shows_one_outcome_per_symptom_and_debriefs_the_planned_context(setup, tmp_path):
    import time
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from stintoryx.ui.widgets.race_coach_texts import text
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    sent = []

    def stub(bind, ctx, report, answers=()):
        sent.append((report, [r for _, r in answers], ctx['speed_band']))

        def job(cancel, timeout):
            return {'status': 'DIAGNOSED', 'verdict': 'ABSTAIN/INSUFFICIENT_EVIDENCE', 'fallback': False,
                    'hypothesis': {'issue': 'HIGH_SPEED_UNDERSTEER', 'phase': 'MID_APEX', 'axle': 'FRONT'},
                    'summary': [], 'bridge': {'linker': 'host_bridge', 'status': 'LINKED', 'e2_used': True,
                                              'answers': len(answers)},
                    'per_symptom': [
                        {'item': 0, 'symptom': 'understeer', 'phases': ['mid'], 'speed': 'high', 'conditions': [],
                         'status': 'DIAGNOSED', 'verdict': 'ABSTAIN/INSUFFICIENT_EVIDENCE', 'bridge': 'LINKED',
                         'hypothesis': {'issue': 'HIGH_SPEED_UNDERSTEER', 'phase': 'MID_APEX', 'axle': 'FRONT'}},
                        {'item': 1, 'symptom': 'oversteer', 'phases': [], 'speed': None, 'conditions': [],
                         'status': 'DIAGNOSED', 'verdict': 'ABSTAIN/SYMPTOM_UNCONFIRMED', 'bridge': 'ASK',
                         'hypothesis': None}],
                    'runtime': {'origin': 'SCRIPTED_TEST', 'elapsed_ms': 5, 'cleanup_confirmed': True}}
        return job

    def wait(cond):
        end = time.perf_counter() + 10
        while time.perf_counter() < end and not cond():
            app.processEvents()
            time.sleep(0.01)
    try:
        page = view._session
        page._log_path, page._journal_path = tmp_path / 's.json', tmp_path / 'j.json'
        view.load_setup(tmp_path / 'base.svm')
        page._driver.setText('Piloto')
        page._demo.setChecked(True)
        page.ai_job, page._ai_avail = stub, None
        words = 'Subvira en el vértice de las rápidas. Con neumáticos fríos se me va la cola.'
        page._feel.setPlainText(words)
        page.interpret()
        page._reply.setText('al salir de las lentas')
        page.answer_question()
        page.run_ai_feel()
        wait(lambda: not page._ai.busy and page._feel_ai)
        shown = page._ai_feel.text()
        assert text('ses.ai.per_symptom', n=2) in shown and text('ses.ai.r.ask') in shown
        assert 'HIGH_SPEED' not in shown and shown.count('•') == 2
        cancelled = {'item': 0, 'symptom': 'understeer', 'phases': ['mid'], 'speed': 'high', 'status': 'CANCELLED',
                     'verdict': 'ABSTAIN/PARAMETER_UNKNOWN', 'bridge': 'LINKED',
                     'hypothesis': {'issue': 'HIGH_SPEED_UNDERSTEER', 'phase': 'MID_APEX', 'axle': 'FRONT'}}
        assert text('ses.ai.sym.cancelled') in page._symptom_line(cancelled)      # never shown as a result
        over = next(n for n, o in enumerate(page.options) if o['item'] == 1)
        from PySide6.QtCore import Qt
        page._list.item(over).setCheckState(Qt.Checked)
        page.plan_test()
        assert page.pending['answers'][0]['text'] == 'al salir de las lentas'
        # debrief without notes: the PLANNED words and answers, not whatever the box says now
        page._feel.setPlainText('Ahora sobrevira en la entrada.')
        page.run_ai()
        wait(lambda: not page._ai.busy)
        assert sent[-1][0] == words and sent[-1][1] == ['al salir de las lentas']
        # debrief with the run's own report: that report alone, never the old answers
        page._notes.setText('Ahora subvira menos en las rápidas.')
        page.run_ai()
        wait(lambda: not page._ai.busy)
        assert sent[-1] == ('Ahora subvira menos en las rápidas.', [], 'HIGH')
    finally:
        view.close()

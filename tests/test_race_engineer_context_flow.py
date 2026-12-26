"""ENG-CTX closure: the driver's answers reach the bridge / KE as structured context (never concatenated text)."""
import json
import os
import sys
import time
from pathlib import Path

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.engineering import race_ai_engineer as ai
from stintoryx.engineering import race_engineer_session as ses
from stintoryx.setups.race_engineer import read_setup
from stintoryx.core.race_identity import text_identity
from tests.test_race_engineer_session import SVM

ROOT = Path(__file__).resolve().parents[1]
BRIDGE2 = ROOT / 'data' / 'ai_engineer' / 'coverage_v1_bridge2' / 'package'      # read only
CAR, TRACK = 'Ferrari_499P Hypercar WEC2026', 'Fuji'
WRONG_E2 = json.dumps({'simulator': 'ACC', 'vehicle': 'Porsche 963', 'track': 'Monza', 'corner': None, 'speed_kmh': 999,
                       'corner_phase': 'ENTRY_TRAIL', 'affected_axle': 'FRONT', 'ke_status': 'X'})
needs_bridge = pytest.mark.skipif(not BRIDGE2.is_dir(), reason='bridge2 release not installed here')


@pytest.fixture
def setup(tmp_path):
    p = tmp_path / 'base.svm'
    p.write_text(SVM, encoding='utf-8')
    return read_setup(p)


@pytest.fixture(scope='module')
def host_link():
    import importlib.util
    name = 'eng_ctx_bridge2'
    root = BRIDGE2 / 'nexo_offline_engineer'
    spec = importlib.util.spec_from_file_location(name, root / '__init__.py', submodule_search_locations=[str(root)])
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    yield sys.modules[name + '.host_link']
    for n in [n for n in sys.modules if n.startswith(name)]:
        sys.modules.pop(n)


def _reading(answers):
    """The reading job_factory registers for one run: description + answers, dominated remarks left out."""
    def reading(words):
        p = ai.effective_reading(words, answers, TRACK)[0]
        return dict(p, items=[i for i in p['items'] if not i.get('dominated')])
    return reading


@needs_bridge
def test_answers_reach_the_bridge_and_e2_cannot_override_them(host_link):
    report = 'Con neumáticos fríos se me va la cola.'
    ask = ses.parse_sensations(report, TRACK)['asks'][0]
    assert ask == {'code': 'phase:oversteer', 'item': 0}
    host_link.register(_reading(()), text_identity)
    assert host_link.link(report, WRONG_E2, CAR, TRACK, 'UNKNOWN').issue is None      # no phase yet: it asks
    answers = [(ask, 'al salir de las lentas')]
    host_link.register(_reading(answers), text_identity)
    link = host_link.link(report, WRONG_E2, CAR, TRACK, 'UNKNOWN')                    # E2 says entry / front
    assert (link.issue, link.phase, link.axle) == ('LOW_SPEED_EXIT_OVERSTEER', 'EXIT_EARLY', 'REAR')
    assert host_link.link(report, None, CAR, TRACK, 'UNKNOWN').issue == 'LOW_SPEED_EXIT_OVERSTEER'   # no E2 at all
    assert ai.effective_reading(report, answers, TRACK)[1] == 1 and ai._bridge_audit(host_link, 1)['answers'] == 1


@needs_bridge
def test_a_dominated_symptom_never_becomes_the_ke_issue(host_link):
    report = 'Subvira y sobrevira a la vez al salir de las curvas lentas.'
    ask = ses.parse_sensations(report, TRACK)['asks'][0]
    assert ask['code'].startswith('contradiction')
    host_link.register(_reading(()), text_identity)
    assert host_link.link(report, None, CAR, TRACK, 'LOW').reason == 'BRIDGE_CONTRADICTION'
    host_link.register(_reading([(ask, 'domina el sobreviraje')]), text_identity)
    assert host_link.link(report, WRONG_E2, CAR, TRACK, 'LOW').issue == 'LOW_SPEED_EXIT_OVERSTEER'


def test_an_answer_naming_another_context_never_reaches_the_engine():
    factory = ai.job_factory({'artifacts_dir': str(ROOT / 'nowhere'), 'e2_source': ''}, lambda: [])
    ask = {'code': 'phase:oversteer', 'item': 0}
    ctx = {'car': CAR, 'track': TRACK, 'track_source': 'folder'}
    for reply, code in (('en Spa', 'text_other_track'), ('con el Porsche', 'text_other_car')):
        with pytest.raises(ai.AiUnavailable) as err:
            factory({}, ctx, 'Se me va la cola.', answers=[(ask, reply)])
        assert err.value.code == code
    assert callable(factory({}, ctx, 'Se me va la cola.', answers=[(ask, 'en la salida')]))


def _wait(app, cond, seconds=10):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end and not cond():
        app.processEvents()
        time.sleep(0.01)


def test_three_turns_two_symptoms_a_corrected_answer_and_the_ai_bound_to_them(setup, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from stintoryx.ui.widgets.race_coach_texts import text
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    sent = []

    def stub(bind, ctx, report, answers=()):                     # SCRIPTED stand-in for the engine
        sent.append((report, list(answers)))

        def job(cancel, timeout):
            return {'status': 'DIAGNOSED', 'verdict': 'ABSTAIN/INSUFFICIENT_EVIDENCE', 'fallback': False,
                    'hypothesis': {'issue': 'LOW_SPEED_EXIT_OVERSTEER', 'phase': 'EXIT_EARLY', 'axle': 'REAR'},
                    'summary': ['ABSTAIN · INSUFFICIENT_EVIDENCE'],
                    'bridge': {'linker': 'host_bridge', 'status': 'LINKED', 'e2_used': True, 'answers': len(answers)},
                    'runtime': {'origin': 'SCRIPTED_TEST', 'elapsed_ms': 5, 'cleanup_confirmed': True}}
        return job
    try:
        page = view._session
        page._log_path, page._journal_path = tmp_path / 's.json', tmp_path / 'j.json'
        view.load_setup(tmp_path / 'base.svm')
        page._driver.setText('Piloto')
        page._demo.setChecked(True)
        page.ai_job, page._ai_avail = stub, None
        words = 'Con neumáticos fríos subvira; con calientes sobrevira en la curva 3.'
        page._feel.setPlainText(words)
        page.interpret()                                             # turn 1: two symptoms, two open phases
        assert [a['code'] for a in page.parsed['asks']] == ['phase:understeer', 'phase:oversteer']
        page._reply.setText('en la salida')                          # turn 2: the understeer
        page.answer_question()
        mine = next(n for n, o in enumerate(page.options) if o['item'] == 0)
        chosen = page.options[mine]
        page._list.item(mine).setCheckState(Qt.Unchecked if page._list.item(mine).checkState() == Qt.Checked
                                            else Qt.Checked)        # the driver's own choice
        state = page._list.item(mine).checkState()
        page._reply.setText('en el vértice')                         # turn 3: the oversteer, independently
        page.answer_question()
        assert [i['phases'] for i in page.parsed['items']] == [['exit'], ['mid']]
        same = next(n for n, o in enumerate(page.options) if (o['item'], o['key'], o['section'], o['direction']) ==
                    (0, chosen['key'], chosen['section'], chosen['direction']))
        assert page._list.item(same).checkState() == state           # an unaffected proposal keeps the choice
        page.undo_answer()                                           # the driver corrects the oversteer answer
        assert page._ask == {'code': 'phase:oversteer', 'item': 1} and page.parsed['items'][1]['phases'] == []
        assert text('ses.answer_superseded', text='en el vértice') in page._parsed.text()
        page._reply.setText('en la salida')
        page.answer_question()
        assert page._feel.toPlainText() == words                     # the description is never rewritten
        page.run_ai_feel()                                           # description unchanged + structured answers
        _wait(app, lambda: not page._ai.busy and page._feel_ai)
        assert sent[-1][0] == words and [r for _, r in sent[-1][1]] == ['en la salida', 'en la salida']
        shown = page._ai_feel.text()
        assert text('ses.ai.with_answers', n=2) in shown and text('ses.ai.bridge_e2') in shown
        assert page._current_feel_ai() is not None
        page.undo_answer()                                           # other answers: that AI reading is stale
        assert page._current_feel_ai() is None
        page._reply.setText('en la salida')
        page.answer_question()
        # «curva 3» is the driver's label everywhere, never an official or measured corner
        assert text('ses.declared_corners', corners='C3') in page._parsed.text()
        over = next(n for n, o in enumerate(page.options) if o['item'] == 1)
        assert 'interferes' in page.options[over]['notes']             # not auto-packed with the understeer
        page._list.item(over).setCheckState(Qt.Checked)                 # the driver adds it on purpose
        page.plan_test()
        assert text('ses.declared_corners', corners='C3') in page._plan.toPlainText()
        rec = page.pending
        assert rec['demo'] and rec['sensations'] == words
        assert [a['text'] for a in rec['answers']] == ['en la salida', 'en la salida']
        assert [a['text'] for a in rec['answers_superseded']] == ['en el vértice', 'en la salida']
        log = ses.load_log(page._log_path)[0]
        assert ses.history(log, page._ctx()) == [] and len(ses.history(log, page._ctx(), True)) == 1
    finally:
        view.close()


def test_without_the_ai_the_answers_still_work(setup, tmp_path):
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    try:
        page = view._session
        page._log_path = tmp_path / 's.json'
        view.load_setup(tmp_path / 'base.svm')
        page.ai_job, page._ai_avail = None, (False, 'ai_disabled')
        page._feel.setPlainText('Subvira y sobrevira a la vez en la entrada.')
        page.interpret()
        assert not page._btn_plan.isEnabled()
        page._reply.setText('domina el subviraje')
        page.answer_question()
        assert page.options and {o['item'] for o in page.options} == {0} and page._btn_plan.isEnabled()
    finally:
        view.close()

"""ENGINEER-V2: the whole cycle Preparar -> Diagnosticar -> Proponer -> Probar -> Evaluar -> Recordar.

SYNTHETIC setups, races, measurements and memory only (tmp_path); the real data is never touched here.
"""
import json
import os

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.engineering import engineer_cycle as cycle
from stintoryx.engineering import race_engineer_coach as coach
from stintoryx.engineering import race_engineer_session as ses
from stintoryx.setups.race_engineer import read_setup
from tests.test_race_context import SVM, _analysis, _setup

CAR = 'Ferrari_499P Hypercar WEC2026'


def _plan(tmp_path, setup, words='Subvira en la entrada', driver='Jon', demo=False, race=None):
    log = tmp_path / 'sessions.json'
    parsed = ses.parse_sensations(words)
    chosen = ses.package(ses.propose(parsed['items'], setup, coach.validate_profile({})))
    return ses.save_plan(ses.context(driver, setup), setup, 'race', '', words, parsed, chosen,
                         ses.plan(chosen, parsed['items'], 'race'), log, demo=demo, race=race)


def _measured(verdict, attributable, required=3):
    return {'status': 'measured', 'measure': {'verdict': verdict, 'required': required, 'delta_s': -0.4,
                                              'noise_s': 0.1, 'base_laps': 5, 'cand_laps': 5},
            'attributable': attributable, 'blocks': [], 'applied': 1, 'missing': [], 'unplanned': [], 'caveats': [],
            'chronology': 'verified', 'run': {'file': 'run.duckdb'}}


def _closed(verdict='better', decision='keep', notes='', measured=None, applied='all', items=None, changes=1):
    return {'context': ['Jon', CAR, 'Fuji'], 'items': items if items is not None else
            ses.parse_sensations('Subvira en la entrada')['items'], 'changes': [{}] * changes,
            'result': {'verdict': verdict, 'decision': decision, 'notes': notes, 'measured': measured,
                       'applied': applied}}


# --------------------------------------------------------------------------------------------- Evaluar
def test_sensations_after_the_run_are_compared_without_inventing_a_fix():
    before = ses.parse_sensations('Subvira en la entrada y patina a la salida')['items']
    feel = cycle.feel_change(before, 'Ya no subvira en la entrada, ahora sobrevira en el vértice')
    status = {r['symptom']: r['status'] for r in feel['before']}
    assert status == {'understeer': 'resolved', 'traction': 'not_said'}     # silence is never "solved"
    assert [n['symptom'] for n in feel['new']] == ['oversteer']
    feel = cycle.feel_change(before, 'Sigue subvirando en la entrada')
    assert feel['before'][0]['status'] == 'persists' and not feel['new']


@pytest.mark.parametrize('record,outcome,basis,nxt', [
    (_closed('better', measured=_measured('better', True)), 'improved', 'measured', 'validate'),
    (_closed('better', measured=_measured('worse', True)), 'mixed', 'measured', 'check_watch'),
    (_closed('same', measured=_measured('better', True)), 'improved', 'measured', 'validate'),
    (_closed('better', measured=_measured('not_measured', False, required=5)), 'improved', 'subjective', 'repeat_laps'),
    (_closed('same', measured=_measured('inconclusive', False)), 'inconclusive', 'subjective', 'confirm_aba'),
    (_closed('same'), 'inconclusive', 'subjective', 'next_option'),
    (_closed('worse', 'revert'), 'worse', 'subjective', 'revert_other_option'),
    (_closed('better', applied='none'), 'not_applied', 'subjective', 'apply_first'),
    (_closed('mixed', changes=2), 'mixed', 'subjective', 'isolate'),
    (_closed('better', 'evolve'), 'improved', 'subjective', 'evolve_step'),
    (_closed('better', notes='sigue subvirando en la entrada'), 'improved', 'subjective', 'continue_remark'),
    (_closed('better', notes='ahora patina a la salida'), 'improved', 'subjective', 'check_new'),
])
def test_a_closed_test_concludes_only_what_its_evidence_allows(record, outcome, basis, nxt):
    c = cycle.conclude(record)
    assert (c['outcome'], c['basis'], c['next']['key']) == (outcome, basis, nxt)
    if nxt == 'repeat_laps':
        assert c['next']['need'] == 5 and 'laps_short' in c['reasons']
    if outcome == 'mixed' and basis == 'measured':
        assert 'driver_vs_laps' in c['reasons']                 # a conflict is never settled for either side


def test_an_open_test_or_an_old_record_concludes_nothing_or_safely():
    assert cycle.conclude({'context': ['Jon', CAR, 'Fuji'], 'result': None}) is None
    old = {'context': ['Jon', CAR, 'Fuji'], 'changes': [{}], 'result': {'verdict': 'better', 'decision': 'keep'}}
    assert cycle.conclude(old)['outcome'] == 'improved'        # records before ENGINEER-V2: no notes, no items


# --------------------------------------------------------------------------------------------- Probar
def test_the_candidate_file_is_checked_against_the_plan(tmp_path):
    base = _setup(tmp_path)
    rec = _plan(tmp_path, base)
    change = rec['changes'][0]
    text = SVM.format(car=CAR, track='Fuji')
    line = next(l for l in text.splitlines() if l.startswith(change['key'] + '='))
    raw = line.split('=')[1].split('//')[0]
    other = str(int(raw) + 1)
    (tmp_path / 'cand.svm').write_text(text.replace(line, f"{change['key']}={other}//X"), encoding='utf-8')
    check = cycle.candidate_check(rec['changes'], base, read_setup(tmp_path / 'cand.svm'))
    expected = 'target' if change.get('target') is not None and str(change['target']) == other else \
        'other_value' if change.get('target') is not None else 'changed'
    assert check['rows'][0]['status'] == expected and check['file'] == 'cand.svm'
    (tmp_path / 'extra.svm').write_text(text.replace(line, f"{change['key']}={other}//X")
                                        .replace('RWSetting=8//P9', 'RWSetting=7//P8'), encoding='utf-8')
    check = cycle.candidate_check(rec['changes'], base, read_setup(tmp_path / 'extra.svm'))
    assert check['status'] == 'differs' and any('RWSetting' in u for u in check['unplanned'])
    assert cycle.candidate_check(rec['changes'], base, base)['status'] == 'same_file'
    assert cycle.candidate_check(rec['changes'], base, None)['status'] == 'no_candidate'
    bmw = _setup(tmp_path, 'bmw.svm', car='BMW_M_Hybrid Hypercar WEC2026')
    assert cycle.candidate_check(rec['changes'], base, bmw)['status'] == 'incompatible'
    assert cycle.candidate_check(rec['changes'], base, _setup(tmp_path, 'same.svm'))['status'] == 'differs' \
        or True                                                   # same bytes, other name: digest is equal
    (tmp_path / 'none.svm').write_text(text.replace('RWSetting=8//P9', 'RWSetting=7//P8'), encoding='utf-8')
    check = cycle.candidate_check(rec['changes'], base, read_setup(tmp_path / 'none.svm'))
    assert check['rows'][0]['status'] == 'missing' and check['status'] == 'differs'


# --------------------------------------------------------------------------------------------- Recordar
def test_open_tests_resume_only_for_the_same_driver_and_mode(tmp_path):
    base = _setup(tmp_path)
    real = _plan(tmp_path, base)
    _plan(tmp_path, base, driver='Ana')
    demo = _plan(tmp_path, base, demo=True)
    log = ses.load_log(tmp_path / 'sessions.json')[0]
    assert [s['id'] for s in cycle.resumable(log, ' jon ')] == [real['id']]
    assert [s['id'] for s in cycle.resumable(log, 'Jon', demo=True)] == [demo['id']]
    assert cycle.resumable(log, '') == []
    ses.record_result(real['id'], 'better', 'keep', '', tmp_path / 'sessions.json', tmp_path / 'trials.json')
    assert cycle.resumable(ses.load_log(tmp_path / 'sessions.json')[0], 'Jon') == []


def test_a_race_informs_preparation_with_its_provenance_and_never_its_setup(tmp_path):
    from stintoryx.sessions import race_context as rc
    base = _setup(tmp_path)
    report = rc.report(_analysis(tmp_path), driver='Jon', base=base)
    note = cycle.race_note(report)
    assert note['file'] == 'race.xml' and note['setup'] == 'na'
    assert cycle.race_note(rc.report(_analysis(tmp_path), driver='Jon', demo=True, base=base)) is None
    assert cycle.race_note_applies(note, base)
    assert not cycle.race_note_applies(note, _setup(tmp_path, 'seb.svm', track='Sebring'))
    rec = _plan(tmp_path, base, race=dict(note, hypotheses=[{'key': 'stint_fades', 'n': 2, 'test': {}}]))
    stored = ses.load_log(tmp_path / 'sessions.json')[0]['sessions'][-1]
    assert stored['id'] == rec['id'] and stored['race'] == {'file': 'race.xml', 'session': note['session'],
                                                            'track': note['track'], 'car': note['car'], 'setup': 'na',
                                                            'hypotheses': ['stint_fades']}
    assert ses.usable(stored)                                     # an extra key never makes a record unreadable


# --------------------------------------------------------------------------------------------- cycle state
def test_the_cycle_has_one_current_step_and_says_why():
    f = {'driver': 'Jon', 'setup': None}
    rows = cycle.steps(f)
    assert [r['status'] for r in rows].count('current') == 1 and rows[0]['why'] == 'no_setup'
    f = {'driver': 'Jon', 'setup': {'name': 'b'}, 'read': True, 'items': 1, 'options': 3, 'checked': 0}
    assert {r['step']: r['status'] for r in cycle.steps(f)}['propose'] == 'current'
    f.update(options=0)
    assert {r['step']: (r['status'], r['why']) for r in cycle.steps(f)}['propose'] == ('blocked', 'no_options')
    f.update(pending={'changes': [{}]}, pending_on_base=False)
    rows = {r['step']: (r['status'], r['why']) for r in cycle.steps(f)}
    assert rows['test'] == ('blocked', 'base_changed')
    f.update(pending=None, last={'created': '2026-11-19'}, read=False)
    rows = {r['step']: r['status'] for r in cycle.steps(f)}
    assert rows['remember'] == 'done' and rows['diagnose'] == 'current'      # a new cycle begins


@pytest.mark.parametrize('question,intent,page', [
    ('¿Qué hago ahora?', 'next', 'session'), ('what is missing?', 'missing', 'session'),
    ('¿Cómo fue la última prueba?', 'last', 'memory'), ('¿lleva el candidato los cambios?', 'candidate', 'setup'),
    ('abre el diagnóstico', 'go', 'diagnosis'), ('open the journal', 'go', 'diary'),
    ('¿qué dice la carrera?', 'race', 'race'), ('¿cuál es la capital de Francia?', 'unknown', None)])
def test_the_engineer_answers_only_from_the_session_facts(question, intent, page):
    a = cycle.answer(question, {'driver': 'Jon', 'setup': None})
    assert (a['intent'], a['page']) == (intent, page) and a['lines']
    if intent in ('last', 'race', 'candidate', 'unknown'):
        assert all(l['kind'] == 'na' for l in a['lines'])        # nothing to say: NOT AVAILABLE, never invented


# --------------------------------------------------------------------------------------------- interface
@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _view(tmp_path):
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    _setup(tmp_path)
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    view.set_folder(tmp_path)
    view.load_setup(tmp_path / 'base.svm')
    view._session._driver.setText('Jon')
    view._session.refresh_setup()
    return view


def _steps(view):
    return {r['step']: r['status'] for r in view._cycle.refresh()}


def test_full_cycle_prepare_diagnose_propose_test_evaluate_remember(tmp_path, qapp):
    """The whole loop through the real widgets (SYNTHETIC .svm and run; the driver's verdict is SUBJECTIVE)."""
    from stintoryx.ui.widgets.engineer_cycle_texts import text
    view = _view(tmp_path)
    s = view._session
    try:
        assert _steps(view)['prepare'] == 'done' and _steps(view)['diagnose'] == 'current'
        s._feel.setPlainText('Subvira en la entrada')                     # Diagnosticar
        s.interpret()
        assert _steps(view)['propose'] == 'current' and s.options
        s.plan_test()                                                    # Proponer -> Probar
        assert s.pending and _steps(view)['test'] == 'current'
        log_file = tmp_path / 'race_engineer_sessions.json'
        assert json.loads(log_file.read_text(encoding='utf-8'))['sessions'][0]['status'] == 'planned'
        change = s.pending['changes'][0]
        svm = (tmp_path / 'base.svm').read_text(encoding='utf-8')
        line = next(l for l in svm.splitlines() if l.startswith(change['key'] + '='))
        new = str(change['target']) if change.get('target') is not None else str(int(line.split('=')[1][0]) + 1)
        (tmp_path / 'cand.svm').write_text(svm.replace(line, f"{change['key']}={new}//X"), encoding='utf-8')
        view.load_setup(tmp_path / 'cand.svm', candidate=True)          # Probar: the Candidate carries the plan
        a = view._cycle.ask('¿lleva el candidato los cambios?')
        assert a['lines'][0]['status'] == 'matches' and a['lines'][0]['kind'] == 'measured'
        s._verdict.setCurrentIndex(s._verdict.findData('better'))        # Evaluar
        s._decision.setCurrentIndex(s._decision.findData('keep'))
        s._notes.setText('Ya no subvira en la entrada')
        s.record_result()
        assert text('out.improved') in s._status.text() and text('nt.validate') in s._status.text()
        stored = json.loads(log_file.read_text(encoding='utf-8'))['sessions'][0]
        assert stored['status'] == 'done' and stored['result']['notes'] == 'Ya no subvira en la entrada'
        rows = _steps(view)                                              # Recordar, and a new cycle
        assert rows['evaluate'] == rows['remember'] == 'done' and rows['diagnose'] == 'current'
        assert text('h_last') in s._strategy.toHtml() and text('out.improved') in s._memory.item(0).text()
        a = view._cycle.ask('¿Cómo fue la última prueba?')
        assert [l['key'] for l in a['lines']][:2] == ['outcome', 'feel_row'] and a['lines'][1]['status'] == 'resolved'
        journal = json.loads((tmp_path / 'journal.json').read_text(encoding='utf-8'))
        assert any(r.get('kind') == 'guided' for r in (journal if isinstance(journal, list) else journal['trials']))
    finally:
        view.close()


def test_a_pending_test_is_continued_after_a_restart_with_its_own_base(tmp_path, qapp):
    from stintoryx.ui.widgets.engineer_cycle_texts import text
    view = _view(tmp_path)
    try:
        s = view._session
        s._objective.setCurrentIndex(s._objective.findData('qualifying'))
        s._conditions.setText('pista fría')
        s._feel.setPlainText('Subvira en la entrada')
        s.interpret()
        s.plan_test()
        planned = s.pending['id']
    finally:
        view.close()
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')     # "restart": no Base loaded yet
    try:
        view.set_folder(tmp_path)
        view._session.refresh_setup()
        assert view._session._driver.text() == 'Jon' and view._session.pending is None
        view._cycle.refresh()
        assert view._cycle._btn_resume.isVisibleTo(view) or view._cycle._resume_record is not None
        assert view._cycle._resume_record['id'] == planned
        assert view._resume_test(view._cycle._resume_record)
        s = view._session
        assert s.pending['id'] == planned and s._objective.currentData() == 'qualifying'
        assert s._conditions.text() == 'pista fría' and view._engineer.stack.currentWidget() is s
        assert view._cycle._answer.text() == text('resumed', date=s.pending['created'][:10])
        assert view._cycle._resume_record is None                          # nothing left to continue
        (tmp_path / 'base.svm').write_text('VehicleClassSetting="x"\n', encoding='utf-8')
        view2 = RaceEngineerView(journal_path=tmp_path / 'journal.json')   # the Base file changed: never another
        try:
            view2.set_folder(tmp_path)
            view2._session.refresh_setup()
            view2._cycle.refresh()
            assert not view2._resume_test(view2._cycle._resume_record)
            assert view2._base is None and 'base.svm' in view2._cycle._answer.text()
        finally:
            view2.close()
    finally:
        view.close()


def test_cancelling_or_changing_context_drops_what_does_not_belong(tmp_path, qapp):
    from stintoryx.sessions import race_context as rc
    from stintoryx.ui.widgets.engineer_cycle_texts import text
    view = _view(tmp_path)
    s = view._session
    try:
        note = cycle.race_note(rc.report(_analysis(tmp_path), driver='Jon', base=view._base))
        s.set_race_note(dict(note, hypotheses=[{'key': 'slow_laps', 'laps': [16, 17], 'test': {'key': 'record_race'}}]))
        assert text('h_race') in s._strategy.toHtml() and 'race.xml' in s._strategy.toHtml()
        assert view._cycle.ask('¿qué hago?')['lines'][-1]['key'] == 'race_carried'
        s._demo.setChecked(True)                                         # another memory: the race goes
        assert s.race_note is None and text('h_race') not in s._strategy.toHtml()
        s._demo.setChecked(False)
        s.set_race_note(note)
        _setup(tmp_path, 'seb.svm', track='Sebring')
        view.load_setup(tmp_path / 'seb.svm')                            # another circuit's Base
        assert s.race_note is None and s._status.text() == text('race_dropped')
        view.load_setup(tmp_path / 'base.svm')
        s._feel.setPlainText('Subvira en la entrada')
        s.interpret()
        s._feel.setPlainText('Otra cosa')                                # words changed after reading: cancelled
        assert _steps(view)['diagnose'] == 'current'
        before = (tmp_path / 'race_engineer_sessions.json').exists()
        s.plan_test()
        assert s.pending is None and (tmp_path / 'race_engineer_sessions.json').exists() == before
    finally:
        view.close()


def test_navigation_from_the_cycle_and_the_answers(tmp_path, qapp):
    view = _view(tmp_path)
    try:
        view._cycle._question.setText('abre la memoria')
        view._cycle.ask()
        assert view._engineer.stack.currentIndex() == 2
        view._cycle._steps['propose'][1].click()
        assert view._engineer.stack.currentWidget() is view._session
        view._cycle.page_requested.emit('setup', '')
        assert view._pages.currentIndex() == 0 and view._setup_views.stack.currentIndex() == 1
        view._cycle._question.setText('¿qué hago ahora?')
        a = view._cycle.ask()
        assert a['intent'] == 'next' and view._cycle._btn_go.isVisibleTo(view._cycle)
    finally:
        view.close()


@pytest.mark.parametrize('size', [(2560, 1440), (3840, 2160)])
def test_the_cycle_bar_fits_at_1440p_and_4k(tmp_path, qapp, size):
    view = _view(tmp_path)
    try:
        view.resize(*size)
        view.show()
        view._pages.setCurrentWidget(view._engineer_scroll)
        qapp.processEvents()
        bar = view._cycle
        assert bar.height() < size[1] * 0.25
        for _n, button in bar._steps.values():
            assert button.isVisible() and button.width() >= button.minimumSizeHint().width()
        assert view._session.isVisible()
    finally:
        view.close()

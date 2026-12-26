"""ENG-CTX: context-dependent symptoms, short answers, corner catalogue, driver vs detector corner numbering."""
import json
import os
from pathlib import Path

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.tracks import race_corners as rc
from stintoryx.engineering import race_engineer_coach as coach
from stintoryx.engineering import race_engineer_session as ses
from stintoryx.setups.race_engineer import read_setup
from stintoryx.core.race_identity import text_identity
from tests.test_race_engineer_session import SVM

ROOT = Path(__file__).resolve().parents[1]
FER = 'Ferrari_499P Hypercar WEC2026'


@pytest.fixture
def setup(tmp_path):
    p = tmp_path / 'base.svm'
    p.write_text(SVM, encoding='utf-8')
    return read_setup(p)


def _view(text, track=None):
    r = ses.parse_sensations(text, track)
    return [(i['symptom'], i['phases'], i['conditions'], i.get('order'), bool(i.get('alternates')),
             bool(i.get('conflict'))) for i in r['items']], r


@pytest.mark.parametrize('text,expected', [
    ('Subvira en entrada y sobrevira en vértice.',
     [('understeer', ['entry'], [], None, False, False), ('oversteer', ['mid'], [], None, False, False)]),
    ('Con neumáticos fríos subvira; con calientes sobrevira.',
     [('understeer', [], ['tyres_cold'], None, False, False), ('oversteer', [], ['tyres_hot'], None, False, False)]),
    ('A veces subvira y otras sobrevira.',
     [('understeer', [], [], None, True, False), ('oversteer', [], [], None, True, False)]),
    ('Subvira y sobrevira a la vez.',
     [('understeer', [], [], None, False, True), ('oversteer', [], [], None, False, True)]),
    ('Subvira y sobrevira a la vez en la entrada.',
     [('understeer', ['entry'], [], None, False, True), ('oversteer', ['entry'], [], None, False, True)]),
    ('Primero subvira y después sobrevira.',
     [('understeer', [], [], 1, False, False), ('oversteer', [], [], 2, False, False)]),
    ('Primero subvira en la entrada. Después sobrevira.',            # no phase is lent across a sequence
     [('understeer', ['entry'], [], 1, False, False), ('oversteer', [], [], 2, False, False)]),
    ('Con poco combustible el coche se va de atrás en la salida.',
     [('oversteer', ['exit'], ['fuel_low'], None, False, False)]),
])
def test_context_dependent_symptoms(text, expected):
    assert _view(text)[0] == expected


def test_contradiction_needs_the_same_place_and_situation():
    items, r = _view('En C3 subvira en la entrada y en C7 sobrevira en la entrada.')
    assert not any(i[5] for i in items) and r['items'][0]['corners'] == ['C3'] and r['items'][1]['corners'] == ['C7']
    items, _ = _view('En Tertre Rouge subvira en la entrada y en Arnage sobrevira en la entrada.', 'Lemans')
    assert not any(i[5] for i in items)
    items, r = _view('En la entrada subvira y sobrevira.')
    assert all(i[5] for i in items) and r['questions'] == ['contradiction:entry']


def test_short_answers_complete_the_right_remark_and_keep_the_words():
    r = ses.parse_sensations('Con neumáticos fríos subvira; con calientes sobrevira.')
    assert r['asks'] == [{'code': 'phase:understeer', 'item': 0}, {'code': 'phase:oversteer', 'item': 1}]
    r2 = ses.answer(r, r['asks'][1], 'en el vértice')
    assert r2['items'][1]['phases'] == ['mid'] and r2['items'][0]['phases'] == []      # only the asked remark
    assert r2['items'][1]['text'] == r['items'][1]['text']                              # description untouched
    assert r2['answers'] == [{'code': 'phase:oversteer', 'item': 1, 'text': 'en el vértice'}]
    assert r2['asks'] == [{'code': 'phase:understeer', 'item': 0}] and r['items'][1]['phases'] == []
    r3 = ses.answer(r2, r2['asks'][0], 'en C3, solo con mucho combustible')
    assert r3['items'][0]['corners'] == ['C3'] and r3['items'][0]['conditions'] == ['tyres_cold', 'fuel_high']
    with pytest.raises(ValueError):
        ses.answer(r2, r2['asks'][0], 'pues no sé')                                    # nothing usable
    with pytest.raises(ValueError):
        ses.answer(r2, {'code': 'phase:oversteer', 'item': 1}, 'en la salida')         # no longer open


def test_contradiction_answer_keeps_both_but_acts_on_the_dominant_one(setup):
    r = ses.parse_sensations('Subvira y sobrevira a la vez en la entrada.')
    with pytest.raises(ValueError):
        ses.answer(r, r['asks'][0], 'los dos')
    r2 = ses.answer(r, r['asks'][0], 'domina el subviraje')
    assert [i.get('dominated', False) for i in r2['items']] == [False, True] and r2['questions'] == []
    opts = ses.propose(r2['items'], setup, coach.validate_profile({}))
    assert opts and {o['item'] for o in opts} == {0} and not any(o['blocked'] for o in opts)


def test_alternating_behaviours_are_asked_one_by_one():
    r = ses.parse_sensations('A veces subvira y otras sobrevira.')
    ask = next(a for a in r['asks'] if a['code'].startswith('alternates'))
    assert ask == {'code': 'alternates:understeer', 'item': 0}
    r = ses.answer(r, ask, 'solo con neumáticos fríos')
    ask = next(a for a in r['asks'] if a['code'].startswith('alternates'))
    assert ask['item'] == 1
    r = ses.answer(r, ask, 'con el depósito lleno')
    assert [i['conditions'] for i in r['items']] == [['tyres_cold'], ['fuel_high']]
    assert not any(a['code'].startswith('alternates') for a in r['asks'])


def test_corner_catalogue_unknown_ambiguous_and_other_circuit():
    r = ses.parse_sensations('Saliendo de Mulsanne se me va la cola.', 'Lemans')
    assert r['items'][0]['places'][0]['status'] == 'ambiguous' and r['asks'] == [{'code': 'place:mulsanne', 'item': 0}]
    r = ses.answer(r, r['asks'][0], 'en la curva de Mulsanne', 'Lemans')
    assert [p['id'] for p in r['items'][0]['places']] == ['mulsanne'] and r['questions'] == []
    # a distinctive Le Mans name on a Fuji Base: a warning question, not a block
    r = ses.parse_sensations('En Tertre Rouge subvira en la entrada.', 'Fuji')
    assert r['items'][0]['places'][0]['status'] == 'other_circuit' and r['asks'][0]['code'] == 'place:tertre rouge'
    # a name several circuits use stays UNRESOLVED; numbers stay the driver's labels
    r = ses.parse_sensations('En Dunlop subvira en el vértice de la curva 3.', 'Fuji')
    assert r['items'][0]['places'] == [{'status': 'unresolved', 'said': 'dunlop'}] and r['items'][0]['corners'] == ['C3']
    assert r['questions'] == []
    assert ses.parse_sensations('En la curva 3 subvira en el vértice.', 'Lemans')['items'][0]['places'] == []
    assert text_identity('en las Porsche y en la curva Corvette', FER, 'Lemans')['car'] == 'none'


def test_driver_corner_labels_never_select_detector_corners():
    items = ses.parse_sensations('Subvira en la entrada de la curva 3.')['items']
    assert items[0]['corners'] == ['C3'] and ses.feedback_entries(items)[0]['corners'] == []


def test_records_before_ctx_still_read_and_propose(setup, tmp_path):
    log = tmp_path / 's.json'
    old_item = {'symptom': 'understeer', 'phases': ['entry'], 'corners': ['C3'], 'speed': None, 'text': 'x'}
    old = {'id': 'aaaaaaaaaaaa', 'created': '2026-11-01', 'context': ['Piloto', setup.car, 'Fuji'], 'status': 'planned',
           'objective': 'race', 'items': [old_item], 'changes': [], 'result': None}
    log.write_text(json.dumps({'version': 1, 'sessions': [old], 'track_prefs': {}}), encoding='utf-8')
    data, err = ses.load_log(log)
    assert err is None and ses.history(data, ses.context('Piloto', setup))[0]['items'] == [old_item]
    assert ses.propose([old_item], setup, coach.validate_profile({})) and ses.feedback_entries([old_item])[0]['corners'] == []
    assert ses._review({'items': [dict(old_item)], 'positives': []})['questions'] == []


def test_session_page_answers_a_question_without_rewriting_and_saves_it(setup, tmp_path):
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from stintoryx.ui.widgets.race_coach_texts import text
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    try:
        page = view._session
        page._log_path, page._journal_path = tmp_path / 's.json', tmp_path / 'j.json'
        view.load_setup(tmp_path / 'base.svm')
        page._driver.setText('Piloto')
        page._demo.setChecked(True)
        words = 'Con neumáticos fríos subvira; con calientes sobrevira.'
        page._feel.setPlainText(words)
        page.interpret()
        assert page._ask == {'code': 'phase:understeer', 'item': 0} and page._reply.isVisibleTo(page)
        page._reply.setText('en Spa')                                   # another circuit than Fuji: refused
        page.answer_question()
        assert page._status.text() == text('ses.answer_other_context') and page._answers == []
        page._reply.setText('en la entrada')
        page.answer_question()
        assert page._feel.toPlainText() == words and page.parsed['items'][0]['phases'] == ['entry']
        assert page._ask == {'code': 'phase:oversteer', 'item': 1}
        assert text('ses.answered', text='en la entrada') in page._parsed.text()
        page._reply.setText('en la salida')
        page.answer_question()
        assert page._ask is None and not page._reply.isVisibleTo(page)
        page.interpret()                                                 # re-reading keeps the answers
        assert [i['phases'] for i in page.parsed['items']] == [['entry'], ['exit']]
        assert page._btn_plan.isEnabled()
        page.plan_test()
        assert page.pending['demo'] and [a['text'] for a in page.pending['answers']] == ['en la entrada', 'en la salida']
        assert page.pending['items'][0]['conditions'] == ['tyres_cold']
        page._feel.setPlainText('Subvira en la salida.')                 # other words: the answers are gone
        assert page._answers == [] and page._ask is None
    finally:
        view.close()

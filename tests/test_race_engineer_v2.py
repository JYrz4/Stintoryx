"""ENG-V2: natural wording and contradictions, what was applied, other circuits, adopted AI reading, plain AI text."""
import json
import os

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.engineering import race_ai_engineer as ai
from stintoryx.engineering import race_engineer_coach as coach
from stintoryx.engineering import race_engineer_session as ses
from stintoryx.setups.race_engineer import read_setup, read_trials
from tests.test_race_engineer_session import SVM


@pytest.fixture
def setup(tmp_path):
    p = tmp_path / 'base.svm'
    p.write_text(SVM, encoding='utf-8')
    return read_setup(p)


def _items(text):
    return [(i['symptom'], i['phases'], i['speed']) for i in ses.parse_sensations(text)['items']]


@pytest.mark.parametrize('text,expected', [
    ('El coche rota demasiado a la entrada y tengo que corregir.', [('oversteer', ['entry'], None)]),
    ('Le cuesta rotar en las curvas lentas, sobre todo en el vértice.', [('understeer', ['mid'], 'low')]),
    ('Pierdo motricidad a la salida de las horquillas.', [('traction', ['exit'], 'low')]),
    ('Saliendo de Mulsanne el coche coletea al acelerar.', [('oversteer', ['exit'], None)]),
    ('En las curvas de alta el coche flota de atrás en el apoyo.', [('oversteer', ['mid'], 'high')]),
    ('En la frenada de la recta el coche culea y se pone de lado.', [('braking_instability', ['entry'], None)]),
    ('El tren delantero no tiene agarre al entrar en las lentas.', [('understeer', ['entry'], 'low')]),
    ("It doesn't understeer anymore.", []),
])
def test_driving_vocabulary(text, expected):
    assert _items(text) == expected


def test_contradiction_in_one_phase_is_asked_and_left_out_of_the_package(setup):
    parsed = ses.parse_sensations('Subvira y sobrevira a la vez en la entrada.')
    assert {i['symptom'] for i in parsed['items']} == {'understeer', 'oversteer'}
    assert all(i.get('conflict') for i in parsed['items']) and parsed['questions'] == ['contradiction:entry']
    opts = ses.propose(parsed['items'], setup, coach.validate_profile({}))
    assert opts and all(o['blocked'] == 'contradiction' for o in opts) and ses.package(opts) == []
    assert {ses.tier(o, None) for o in opts} == {'blocked'}
    # different phases are two real symptoms, not a contradiction
    parsed = ses.parse_sensations('En la entrada subvira, pero en la salida se va de atrás.')
    assert not any(i.get('conflict') for i in parsed['items']) and parsed['questions'] == []
    opts = ses.propose(parsed['items'], setup, coach.validate_profile({}))
    assert {o['item'] for o in opts} == {0, 1}                     # both remarks get their own options
    assert len(ses.package(opts)) == 1                             # ENG-SYM: one balance change per run
    assert all('interferes' in o['notes'] for o in opts if o['item'] == 1)


def test_any_other_lmu_car_named_is_another_car_and_a_brand_alone_is_not():
    from stintoryx.core.race_identity import text_identity
    fer, bmw = 'Ferrari_499P Hypercar WEC2026', 'BMW_M_Hybrid Hypercar WEC2026'
    assert text_identity('Con el Porsche en Fuji se me va de atrás', fer, 'Fuji')['car'] == 'other'
    for words in ('el Peugeot 9X8', 'con el Lambo', 'el Corvette', 'el Ferrari 296 GT3', 'el BMW M4'):
        assert text_identity(words, fer if 'Ferrari' not in words else bmw, 'Fuji')['car'] == 'other', words
    # a brand alone never confirms the model (and is not another car either)
    f296 = 'GT3 Ferrari_296_LMGT3 WEC2026'
    for words, base in (('con el Ferrari', fer), ('con el Ferrari', f296), ('con el BMW', bmw),
                        ('el Porsche', 'Porsche_963 Hypercar WEC2026')):
        assert text_identity(words, base, 'Fuji')['car'] == 'unconfirmed', (words, base)
    assert text_identity('con el Ferrari', bmw, 'Fuji')['car'] == 'other'          # another brand
    # different models of the same brand are different cars, both ways
    assert text_identity('el Ferrari 296', fer, 'Fuji')['car'] == 'other'
    assert text_identity('el Ferrari 499P', f296, 'Fuji')['car'] == 'other'
    assert text_identity('el Porsche 911', 'Porsche_963 Hypercar WEC2026', 'Fuji')['car'] == 'other'
    assert text_identity('el Ferrari, el 499P', fer, 'Fuji')['car'] == 'ok'        # the model decides
    base = type('S', (), {'car': fer, 'track_identity': ('Fuji', 'folder')})()
    assert ai.check_words('con el Ferrari subvira', base)['car'] == 'unconfirmed'   # context kept, not blocked
    with pytest.raises(ai.AiUnavailable):
        ai.check_words('con el Porsche subvira', base)
    assert text_identity('el BMW M4', bmw, 'Fuji')['car'] == 'other'
    assert text_identity('el BMW M Hybrid V8', bmw, 'Fuji')['car'] == 'ok'
    assert text_identity('se me va la cola', fer, 'Fuji')['car'] == 'none'
    assert text_identity('en las curvas Porsche y la chicane Ford', bmw, 'Lemans')['car'] == 'none'
    assert text_identity('en Enzo e Dino Ferrari', bmw, 'Imola')['car'] == 'none'
    assert text_identity('saliendo de las Porsche Curves con el Ferrari 499P', fer, 'Lemans')['car'] == 'ok'
    assert text_identity('en la Ford chicane', 'Ford_Mustang_LMGT3 GT3 WEC2026', 'Lemans')['car'] == 'none'


def _closed(log, journal, setup, ctx, verdict, applied):
    parsed = ses.parse_sensations('Subvira en la entrada')
    chosen = ses.package(ses.propose(parsed['items'], setup, coach.validate_profile({})))
    rec = ses.save_plan(ctx, setup, 'race', 'lluvia', 'Subvira en la entrada', parsed, chosen,
                        ses.plan(chosen, parsed['items'], 'race'), log)
    ses.record_result(rec['id'], verdict, 'revert', '', log, journal, applied=applied)
    return chosen[0]


def test_a_worse_change_counts_only_if_it_was_applied_and_is_explained(setup, tmp_path):
    log, journal = tmp_path / 's.json', tmp_path / 'j.json'
    ctx = ses.context('Piloto', setup)
    first = _closed(log, journal, setup, ctx, 'worse', 'none')
    data, _ = ses.load_log(log)
    again = ses.propose(ses.parse_sensations('Subvira en la entrada')['items'], setup, coach.validate_profile({}),
                        history=ses.history(data, ctx))
    tried = next(o for o in again if o['key'] == first['key'])
    assert tried['previous'][0]['applied'] == 'none' and tried['previous'][0]['conditions'] == 'lluvia'
    assert ses.package(again)[0]['key'] == first['key']          # not applied: it proves nothing against it
    _closed(log, journal, setup, ctx, 'worse', 'all')
    data, _ = ses.load_log(log)
    again = ses.propose(ses.parse_sensations('Subvira en la entrada')['items'], setup, coach.validate_profile({}),
                        history=ses.history(data, ctx))
    assert ses.package(again)[0]['key'] != first['key']          # applied and worse: left out
    row = read_trials(journal)[-1]
    assert row['evidence']['applied'] == 'all' and row['evidence']['conditions'] == 'lluvia'
    with pytest.raises(ValueError):
        ses.record_result('x' * 12, 'worse', 'revert', '', log, journal, applied='maybe')


def test_other_circuits_inform_but_never_rank(setup, tmp_path):
    log, journal = tmp_path / 's.json', tmp_path / 'j.json'
    elsewhere_ctx = ('Piloto', setup.car, 'Circuit de la Sarthe')
    first = _closed(log, journal, setup, elsewhere_ctx, 'worse', 'all')
    data, _ = ses.load_log(log)
    ctx = ses.context('Piloto', setup)                             # Fuji
    assert ses.history(data, ctx) == [] and len(ses.history_elsewhere(data, ctx)) == 1
    assert ses.history_elsewhere(data, ctx, demo=True) == []
    items = ses.parse_sensations('Subvira en la entrada')['items']
    opts = ses.propose(items, setup, coach.validate_profile({}), history=ses.history(data, ctx),
                       elsewhere=ses.history_elsewhere(data, ctx))
    tried = next(o for o in opts if o['key'] == first['key'])
    assert tried['elsewhere'][0]['track'] == 'Circuit de la Sarthe' and tried['previous'] == []
    assert ses.package(opts)[0]['key'] == first['key']


def test_records_before_v2_still_read(setup, tmp_path):
    log = tmp_path / 's.json'
    old = {'id': 'aaaaaaaaaaaa', 'created': '2026-11-01', 'context': ['Piloto', setup.car, 'Fuji'], 'status': 'done',
           'objective': 'race', 'changes': [{'key': 'FrontAntiSwaySetting', 'section': 'SUSPENSION',
                                              'direction': 'softer', 'axle_paired': False}],
           'result': {'verdict': 'worse', 'decision': 'revert', 'notes': '', 'time': '2026-11-01'}}
    log.write_text(json.dumps({'version': 1, 'sessions': [old], 'track_prefs': {}}), encoding='utf-8')
    data, err = ses.load_log(log)
    assert err is None
    opts = ses.propose(ses.parse_sensations('Subvira en la entrada')['items'], setup, coach.validate_profile({}),
                       history=ses.history(data, ses.context('Piloto', setup)))
    prev = [p for o in opts for p in o['previous']]
    assert prev and prev[0]['applied'] is None and ses.counts_as_worse(prev[0])   # unknown = as before V2


def test_ai_hypothesis_becomes_a_remark_only_through_its_guarded_fields():
    item = ai.hypothesis_item({'issue': 'LOW_SPEED_EXIT_OVERSTEER', 'phase': 'EXIT_EARLY', 'axle': 'REAR'}, 'texto')
    assert item == {'symptom': 'oversteer', 'phases': ['exit'], 'corners': [], 'speed': 'low', 'text': 'texto',
                    'origin': 'ai'}
    assert ai.hypothesis_item({'issue': 'HIGH_SPEED_UNDERSTEER', 'phase': 'MID_APEX'}, '')['phases'] == ['mid']
    assert ai.hypothesis_item({'issue': 'STRAIGHT_LINE_BRAKING_INSTABILITY'}, '')['symptom'] == 'braking_instability'
    assert ai.hypothesis_item(None, '') is None and ai.hypothesis_item({'issue': 'SOMETHING'}, '') is None
    assert ai.reason({'verdict': 'ABSTAIN/INSUFFICIENT_EVIDENCE'}) == 'INSUFFICIENT_EVIDENCE' and ai.reason({}) == ''


def test_session_page_adopts_the_ai_reading_and_explains_the_engine_plainly(setup, tmp_path):
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    from stintoryx.ui.widgets.race_session_panel import _identity
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    try:
        page = view._session
        view.load_setup(tmp_path / 'base.svm')
        page._driver.setText('Piloto')
        words = 'algo raro pasa con el coche'
        page._feel.setPlainText(words)
        page.interpret()
        assert page.parsed['items'] == [] and page.options == []
        att = ai.attachment(ai.guard({'verdict': 'ABSTAIN/INSUFFICIENT_EVIDENCE', 'summary': [
            'ABSTAIN · INSUFFICIENT_EVIDENCE', 'FRONT/FrontAntiSwaySetting: OBSERVED_AVAILABILITY_UNVERIFIED'],
            'hypothesis': {'issue': 'LOW_SPEED_ENTRY_UNDERSTEER', 'phase': 'ENTRY_TRAIL', 'axle': 'FRONT'},
            'runtime': {'origin': 'E2_LOCAL'}}), {'host_session_id': 'abcdef123456'})
        page._feel_ai = (att, words, _identity(page._setup()))
        page._sync()
        assert page._can_adopt()
        plain = '\n'.join(page._ai_plain(att))
        assert 'INSUFFICIENT_EVIDENCE' not in plain and 'OBSERVED_AVAILABILITY' not in plain and plain
        from stintoryx.ui.widgets.race_coach_texts import text
        assert text('ses.ai.reads_bridge', label=text('label.hypothesis'), what='x')[:20] not in plain
        bridged = dict(att, bridge={'linker': 'host_bridge', 'status': 'LINKED', 'e2_used': True})
        assert text('ses.ai.bridge_e2') in page._ai_plain(bridged)            # never shown as the model's own
        assert text('ses.ai.r.ask') in page._ai_plain(dict(att, bridge={'linker': 'host_bridge', 'status': 'ASK'}))
        page.adopt_ai_reading()
        assert page.parsed['items'][-1]['origin'] == 'ai' and page.options
        assert all(o['tier'] == 'exploratory' for o in page.options)        # the AI never accredits
        assert not page._can_adopt()
        page._feel.setPlainText('otras palabras')                           # other words: the adoption is gone
        page.interpret()
        assert page.parsed['items'] == []
    finally:
        view.close()


def test_session_page_never_offers_a_contradictory_or_stale_package(setup, tmp_path):
    """V2-QA: a contradiction is not selectable, other words clear the proposals, an earlier pending plan is
    labelled as earlier, and test-mode saves say they are a demonstration only."""
    from PySide6.QtCore import Qt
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
        page._feel.setPlainText('Subvira y sobrevira a la vez en la entrada.')
        page.interpret()
        assert page.options and all(o['tier'] == 'blocked' for o in page.options)
        rows = [page._list.item(i) for i in range(page._list.count())]
        assert all(r.checkState() == Qt.Unchecked and not r.flags() & Qt.ItemIsEnabled for r in rows)
        assert not page._btn_plan.isEnabled()
        page.plan_test()
        assert page.pending is None                                  # nothing planned from a contradiction
        page._feel.setPlainText('Subvira en la entrada.')               # edited, not read yet
        assert page.options == [] and page._list.count() == 0 and not page._btn_plan.isEnabled()
        page.interpret()
        assert page._btn_plan.isEnabled()
        page.plan_test()
        assert page.pending and page.pending.get('demo')
        assert page._status.text() == text('ses.planned_demo')
        assert page._plan.toPlainText().startswith(text('ses.plan_pending_head', date=page.pending['created'][:10],
                                                        words='Subvira en la entrada.'))
        page._feel.setPlainText('En la salida se va de atrás.')
        page.interpret()
        assert page.options and not page._btn_plan.isEnabled()       # earlier plan still open
        assert text('ses.pending_other', date=page.pending['created'][:10]) in page._parsed.text()
        page.record_result()
        assert page._status.text().startswith(text('ses.recorded_demo', decision='')[:40])
        assert read_trials(page._journal_path, demo=True) and not read_trials(page._journal_path)
    finally:
        view.close()

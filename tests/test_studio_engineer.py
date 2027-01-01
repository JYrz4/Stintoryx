"""The engineer's station: whole flows over the real engine, with synthetic recordings and setups."""
from hashlib import sha256

import pytest

from tests.test_stintoryx_studio import studio, wait_for  # noqa: F401  (fixture)


@pytest.fixture
def station(studio):
    view, _settings = studio
    view.resize(1600, 960)
    view.navigate('engineer')
    assert view.stack.currentWidget() is view.engineer
    return view, view.engineer


def base(view, tmp_path):
    from tests.test_race_engineer_session import SVM
    svm = tmp_path / 'synthetic-base.svm'
    svm.write_text(SVM.replace('Test_Car Hypercar', 'SYNTHETIC GT3'), encoding='utf-8')
    view.race.load_setup(svm)
    return svm


def titles(page, group):
    return [row[0] for row in page._problems()[group]]


def press(page, turn, name):
    next(callback for label, callback in turn.offers if label == name)()


def test_useful_without_setup_recording_or_model(station):
    view, page = station
    page.say('El coche subvira en las curvas lentas')
    assert page.talk.ask.text().endswith('?')                    # asks only for what is missing
    assert page.chosen == 0 and len(titles(page, 'Activos')) == 1
    turns = len(page.talk.turns)
    page.say('En la entrada')
    assert len(page.talk.turns) == turns + 1 and not page.talk.ask.text()
    assert page.ses.parsed['items'][0]['phases'] == ['entry']
    assert page.hypotheses.rows and all(kind != 'measured' for kind, *_ in page.hypotheses.rows)
    assert not page.ses.options and 'reglaje Base' in page.detail.text()
    page.say('¿Qué toca ahora?')
    assert page.talk.turns[-1].lines.text() and len(titles(page, 'Activos')) == 1       # asking notes nothing


def test_denials_and_corrections_are_respected(station):
    view, page = station
    page.say('Subvira en la entrada de las curvas lentas')
    page.say('Le falta tracción a la salida')
    assert len(titles(page, 'Activos')) == 2
    page.say('En realidad ya no subvira')
    turn = page.talk.turns[-1]
    assert not turn.lines.text() and len(titles(page, 'Activos')) == 2                  # it asks before touching anything
    press(page, turn, 'Retirarlo')
    assert [i['symptom'] for i in page._live()] == ['traction']
    assert len(titles(page, 'Descartados')) == 1 and 'ubvira' not in page.ses._feel.toPlainText()
    page.bring_back(page.withdrawn[0])
    assert {i['symptom'] for i in page._live()} == {'traction', 'understeer'} and not page.withdrawn
    page.open_words(True)
    page.words.setPlainText('Sobrevira al salir de las curvas lentas')
    page.save_words()
    assert [i['symptom'] for i in page._live()] == ['oversteer']


def test_a_question_that_describes_the_car_is_not_taken_as_a_feeling(station):
    view, page = station
    page.say('¿Por qué subvira en la entrada de las curvas lentas?')
    assert not page._live()
    turn = page.talk.turns[-1]
    if turn.offers:
        press(page, turn, 'Anotar como sensación')
        assert len(page._live()) == 1


def test_trial_from_the_words_to_the_memory(station, tmp_path):
    view, page = station
    svm = base(view, tmp_path)
    digest = sha256(svm.read_bytes()).digest()
    page.driver.setText('Piloto sintético')
    page.write(page.driver, page.ses._driver)
    page.say('Subvira en la entrada de las curvas lentas')
    page.sync()
    recs = page._recommendations()
    assert recs and page.step == 'choose' or page.step == 'plan'
    kinds = [kind for kind, *_ in page.detail.rows]
    assert 'expected' in kinds and 'validated' not in kinds and kinds.index('measured') < kinds.index('expected')
    usable = next(n for n, r in recs if not r['blocked'])
    page.pick(usable)
    page.prepare()
    assert page.ses.pending and page.pending_pane.isVisibleTo(page.trial) and not titles(page, 'Activos')
    assert titles(page, 'Por comprobar')
    page.say('Ahora subvira menos en la entrada de las curvas lentas')
    page.sync()
    assert page.outcome[1].currentIndex() == -1 and not page.keep_button.isEnabled()    # never answered for the driver
    page.outcome[1].setCurrentIndex(page.ses._verdict.findData('better'))
    page.outcome[1].activated.emit(page.outcome[1].currentIndex())
    page.outcome[2].setCurrentIndex(page.ses._decision.findData('keep'))
    page.outcome[2].activated.emit(page.outcome[2].currentIndex())
    page.sync()
    assert page.keep_button.isEnabled()
    page.keep()
    assert page.ses.pending is None and page.ses._past[0]['result']['verdict'] == 'better'
    assert page.last.rows[0][0] == 'said'                        # nothing measured: a declared result is never validated
    assert page.tests.rows[0][0] == 'said' and len(page.ses._past) == 1
    assert sha256(svm.read_bytes()).digest() == digest


def test_runs_compared_in_the_station_read_as_the_engine_says(studio, tmp_path, monkeypatch):
    from stintoryx.ui.studio.engineer import Station
    from stintoryx.ui.studio.native import NativeBridge
    from stintoryx.ui.widgets.engineer_v3_texts import text
    from tests.test_engineer_v3 import _v3_view
    race = _v3_view(tmp_path, monkeypatch)
    page = Station(NativeBridge(race), lambda *_: None, lambda *_: None)
    page.resize(1600, 960)
    page.show()
    try:
        page.say('Subvira en la entrada')
        page.sync()
        page.pick(next(n for n, r in page._recommendations() if not r['blocked']))
        page.prepare()
        race._coach_page.analyse_history()
        page.v3.refresh()
        page.sync()
        assert page.ses.pending and page.evaluate_button.isVisibleTo(page)
        rows = race._coach_page.rows
        rows[1]['setup'] = 'candidate'
        for leg, k in (('A', 0), ('B', 1), ('A2', 2)):
            page.v3._legs[leg].setCurrentIndex(page.v3._legs[leg].findData(rows[k]['sha']))
        page.evaluate()
        assert page.v3.result['verdict'] == 'supports'
        assert page.reading.rows[0][0] == 'calculated' and text('aba.supports') in page.reading.rows[0][1]
        page.outcome[1].setCurrentIndex(page.ses._verdict.findData('better'))
        page.outcome[1].activated.emit(page.outcome[1].currentIndex())
        page.outcome[2].setCurrentIndex(page.ses._decision.findData('keep'))
        page.outcome[2].activated.emit(page.outcome[2].currentIndex())
        page.keep()
        stored = page.ses._past[0]['result']['measured']
        assert stored['aba']['verdict'] == 'supports' and not stored['attributable']
        assert page.last.rows[0][0] == 'said'               # a favourable reading nobody can attribute is not validated
    finally:
        page.close()
        race.close()


def test_open_recording_is_used_and_leads_to_its_stretch(station, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    from stintoryx.sessions.race_catalog import inspect_real_session
    from tests.test_engineer_intelligence import partial_db
    view, page = station
    recording = partial_db(tmp_path / 'synthetic-a.duckdb')
    session = inspect_real_session(recording)
    base(view, tmp_path)
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *_: (str(recording), ''))
    view.home.open_file.click()
    wait_for(lambda: view.data.phase in ('ready', 'partial'))
    context = {'telemetry': 'compatible', 'link': 'none'}
    monkeypatch.setattr(page.ses, '_linked_context', lambda: (session, context))
    monkeypatch.setattr(page.ses, '_recording_lines', lambda: ['MEDIDO · dato de la tanda'])
    monkeypatch.setattr(page.ses, '_measured_result', lambda: {'corners': [], 'driving_review': {'items': [
        {'code': 'variable_brake_start', 'zones': [{'start_m': 400.0, 'spread_m': 12.0}]}]}})
    view.navigate('engineer')
    page.sync()
    row = page.evidence.rows[-1]
    assert page.evidence.rows[0][0] == 'measured' and [name for name, _ in row[2:]] == [
        'Ver la frenada del metro 400', 'Abrir la grabación']
    row[2][1]()
    assert view.page == 'telemetry'


def test_memory_is_read_corrected_and_forgotten(station):
    view, page = station
    page.show_area('memory')
    page.new_note.setText('Prefiero el coche estable')
    page.add_note()
    store, demo = page._store(), page.ses._is_demo()
    note = store.items(demo, 'note')[0]
    page.edit_note(note['id'])
    page.save_note(note['id'], 'Prefiero que rote')
    assert store.items(demo, 'note')[0]['text'] == 'Prefiero que rote'
    page.forget(note['id'])
    assert store.items(demo, 'note')                             # the first click only asks
    page.forget(note['id'])
    assert not store.items(demo, 'note')


def test_words_of_a_model_stay_apart_from_the_engine(station):
    view, page = station
    turn = page.talk.add('¿Por qué?')
    turn.answer('MEDIDO · 82 vueltas\n\nPuede ser la trazada')
    assert turn.lines.text() == '82 vueltas' and turn.worded.text() == 'Puede ser la trazada'
    assert turn.model.isVisibleTo(turn)
    turn.answer('MEDIDO · 82 vueltas')
    assert not turn.model.isVisibleTo(turn)


def test_every_width_reaches_every_area_and_the_detail_is_still_there(station):
    view, page = station
    for width, mode in ((940, 's'), (1280, 'm'), (1600, 'l')):
        view.resize(width, 760)
        page.arrange()
        assert page.mode == mode
        for key, part in (('talk', page.talk), ('situation', page.situation), ('trial', page.trial), ('memory', page.memory)):
            page.reach(key)
            assert part.isVisible(), (width, key)
    view.bridge.open_engineer('session')
    assert view.stack.currentWidget() is view.native_area and view.station_button.isVisible()
    view.station_button.click()
    assert view.stack.currentWidget() is page


def test_every_label_of_the_engine_gets_its_kind():
    from stintoryx.ui.studio.evidence import quiet, read, read_all
    assert read('MEDIDO · 12 m') == ('measured', '12 m')
    assert read('CALCULADO Frenos, media') == ('calculated', 'Frenos, media')
    assert read('- HIPÓTESIS: falta apoyo') == ('hypothesis', 'falta apoyo')
    assert read('PRUEBA PROPUESTA (HIPÓTESIS) · ala')[0] == 'hypothesis'
    assert read('REGLA (posible mecanismo): al girar')[0] == 'rule'
    assert [k for k, _ in read_all(['Repaso (CALCULADO, 40 vueltas): mira', '· a 1828 m', 'Otra cosa'])] == ['calculated', 'calculated', None]
    assert quiet('FALTAN DATOS: no se mide') == 'Faltan datos: no se mide' and quiet('ABS: más') == 'ABS: más'
    assert read('Sin etiqueta') == (None, 'Sin etiqueta')

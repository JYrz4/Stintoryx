"""COMPETITION-CENTER-01: one event through Preparar -> Competir -> Analizar.

SYNTHETIC setups, strategy inputs and LMU result only (tmp_path); the En directo stream used is the DEMO one.
"""
import json
import os

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.strategy import competition as comp
from tests.test_race_context import _analysis, _setup

INPUTS = {'circuit': 'Fuji', 'race_laps': '20', 'fuel_l_per_lap': '3.0', 'fuel_stint_budget_l': '40',
          'race_mode': 'laps', 'nrg_status': 'unknown', 'fuel_source': 'manual', 'lap_source': 'manual'}


# ------------------------------------------------------------------------------------------- the event file
def test_events_are_kept_per_driver_and_mode_and_only_inputs_are_stored(tmp_path):
    path = tmp_path / 'events.json'
    base = _setup(tmp_path)
    real = comp.create('Piloto', False, base, INPUTS, path=path)
    comp.create('Piloto', True, base, INPUTS, path=path)
    comp.create('Ana', False, base, INPUTS, path=path)
    data, error = comp.load(path)
    assert error is None and len(data['events']) == 3
    assert [e['id'] for e in comp.events_for(data, ' piloto ', False)] == [real['id']]
    assert all(e['demo'] for e in comp.events_for(data, 'Piloto', True))
    assert real['car'] == base.car and real['track'] == 'Fuji' and real['race'] is None
    assert set(real['inputs']) <= set(INPUTS) | set(comp.clean_inputs({})) and 'result' not in real
    with pytest.raises(ValueError):
        comp.update(real['id'], path, status='done')                 # only inputs or the linked race
    with pytest.raises(ValueError):
        comp.create('', False, base, INPUTS, path=path)
    with pytest.raises(ValueError):
        comp.update('nope', path, inputs=INPUTS)


@pytest.mark.parametrize('content,error', [('{not json', 'unreadable'),
                                           (json.dumps({'kind': 'other', 'version': 1, 'events': []}), 'foreign')])
def test_a_damaged_or_foreign_file_is_never_overwritten(tmp_path, content, error):
    path = tmp_path / 'events.json'
    path.write_text(content, encoding='utf-8')
    assert comp.load(path)[1] == error
    with pytest.raises(ValueError, match=error):
        comp.create('Piloto', False, _setup(tmp_path), INPUTS, path=path)
    assert path.read_text(encoding='utf-8') == content


# ------------------------------------------------------------------------------------------- identity
def test_an_event_only_fits_its_driver_mode_car_and_circuit(tmp_path):
    base = _setup(tmp_path)
    e = comp.create('Piloto', False, base, INPUTS, path=tmp_path / 'e.json')
    assert comp.fits(e, base, 'piloto', False) == 'ok'
    assert comp.fits(e, base, 'Ana', False) == 'other_driver'
    assert comp.fits(e, base, 'Piloto', True) == 'other_mode'
    assert comp.fits(e, None, 'Piloto', False) == 'no_base'
    assert comp.fits(e, _setup(tmp_path, 'b.svm', car='BMW_M_Hybrid Hypercar WEC2026'), 'Piloto', False) == 'other_car'
    assert comp.fits(e, _setup(tmp_path, 's.svm', track='Sebring'), 'Piloto', False) == 'other_track'
    race = _analysis(tmp_path)['race']
    assert comp.race_fits(e, race) == 'ok'
    assert comp.race_fits(dict(e, demo=True), race) == 'demo'          # a real result never feeds a DEMO event
    assert comp.race_fits(e, dict(race, car='BMW M Hybrid V8')) == 'other_car'
    assert comp.race_fits(e, dict(race, track='Sebring', course='Sebring')) == 'other_track'
    assert comp.race_fits(e, dict(race, car='')) == 'unknown_car'
    assert comp.live_fits(e, {'source': None}) == 'off'
    assert comp.live_fits(e, {'source': 'demo', 'car': base.car, 'track': 'Fuji'}) == 'demo'
    assert comp.live_fits(e, {'source': 'game', 'car': 'Ferrari 499P', 'track': 'Fuji Speedway'}) == 'ok'
    assert comp.live_fits(e, {'source': 'game', 'car': None, 'track': None}) == 'waiting'
    assert comp.live_fits(e, {'source': 'game', 'car': 'Toyota GR010', 'track': 'Fuji'}) == 'other_car'
    assert comp.live_fits(dict(e, demo=True), {'source': 'game', 'car': 'x', 'track': 'y'}) == 'other_mode'


# ------------------------------------------------------------------------------------------- evidence and review
def test_evidence_feeds_lap_and_energy_but_never_fuel_litres(tmp_path):
    ev = comp.evidence(_analysis(tmp_path))
    new = comp.evidence_inputs(INPUTS, ev)
    assert new['average_lap_seconds'] == f"{ev['lap_s']:.3f}" and new['lap_source'] == 'estimated'
    assert new['nrg_pct_per_lap'] == f"{ev['ve_per_lap']:.2f}" and new['nrg_status'] == 'unknown'   # no budget
    assert comp.evidence_inputs(dict(INPUTS, nrg_stint_budget_pct='100'), ev)['nrg_status'] == 'confirmed'
    assert new['fuel_l_per_lap'] == INPUTS['fuel_l_per_lap']          # % of tank is not litres
    empty = comp.evidence({'race': {'file': 'x.xml'}, 'strategy': {'lines': []}, 'laps': []})
    assert not empty['usable'] and comp.evidence_inputs(INPUTS, empty) == INPUTS


def test_the_review_compares_without_inventing_missing_values(tmp_path):
    a = _analysis(tmp_path)
    rows = {r['key']: r for r in comp.review({'laps': 8, 'stops': 0, 'lap_s': 90.0, 'nrg_per_lap': None,
                                              'max_stint': 10}, a)}
    assert rows['laps']['delta'] == 0 and rows['laps']['kind'] == 'measured'
    assert rows['stops']['actual'] == 1 and rows['stops']['delta'] == 1
    assert rows['lap_s']['kind'] == 'calculated' and rows['lap_s']['delta'] == pytest.approx(1.0)
    assert rows['nrg_per_lap']['kind'] == 'na' and rows['nrg_per_lap']['delta'] is None


def test_phases_follow_the_event_live_and_linked_race():
    assert [p['status'] for p in comp.phases(None, 'off', False)] == ['current', 'todo', 'todo']
    e = {'id': 'x'}
    assert [p['status'] for p in comp.phases(e, 'off', False)] == ['current', 'todo', 'todo']
    assert [p['status'] for p in comp.phases(e, 'demo', False)] == ['done', 'current', 'todo']
    assert comp.phases(e, 'other_car', False)[1] == {'phase': 'compete', 'status': 'blocked', 'why': 'live_other_car'}
    assert [p['status'] for p in comp.phases(e, 'off', True)] == ['done', 'done', 'current']


# ------------------------------------------------------------------------------------------- interface
@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _view(tmp_path):
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    _setup(tmp_path)
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    view.load_setup(tmp_path / 'base.svm')
    view._session._driver.setText('Piloto')
    view._session.refresh_setup()
    view._strategy._apply_inputs(INPUTS)
    return view


def test_full_flow_prepare_compete_analyse_and_next(tmp_path, qapp):
    view = _view(tmp_path)
    bar = view._competition
    try:
        assert bar._btn_new.isEnabled() and not bar._btn_save.isEnabled()
        event = bar.new_event()                                          # Preparar
        stored = json.loads((tmp_path / 'race_events.json').read_text(encoding='utf-8'))['events']
        assert [e['id'] for e in stored] == [event['id']] and stored[0]['inputs']['race_laps'] == '20'
        assert '20' in bar._detail.text() and [r['status'] for r in bar.refresh()][0] == 'current'
        view._live.source = 'demo'                                       # Competir: the DEMO stream is never this race
        rows = bar.refresh()
        assert rows[1]['why'] == 'live_demo' and rows[1]['status'] == 'current'
        view._live.source = None
        a = _analysis(tmp_path)                                          # Analizar
        view._session_panel.analysis_panel.show_analysis(a)
        assert bar._btn_use.isEnabled() and bar._btn_link.isEnabled() and not bar._btn_next.isEnabled()
        assert bar.use_evidence()
        assert view._strategy._raw_inputs()['average_lap_seconds'] == '91.000'
        assert view._strategy._raw_inputs()['lap_source'] == 'estimated'
        assert bar.save_strategy()['inputs']['average_lap_seconds'] == '91.000'
        linked = bar.link_race()
        assert linked['race']['file'] == 'race.xml' and not bar._btn_link.isEnabled()
        rows = bar.refresh()
        assert [r['status'] for r in rows] == ['done', 'done', 'current']
        # COMPETITION-CENTER-02: no plan was frozen before the race, so there is no prediction to compare
        from stintoryx.ui.widgets.competition_plan_texts import text as plan_text
        assert bar.review_lines == [] and plan_text('rv2.none') in bar._detail.text()
        bar._btn_engineer.click()                                        # the existing Engineer > Race
        assert view._engineer.stack.currentWidget() is view._race_context
        nxt = bar.prepare_next()                                         # the next race, with what was measured
        assert nxt['id'] != event['id'] and nxt['race'] is None
        assert nxt['inputs']['nrg_pct_per_lap'] == '2.50' and nxt['inputs']['nrg_status'] == 'unknown'
        assert bar.current['id'] == nxt['id']
        events = json.loads((tmp_path / 'race_events.json').read_text(encoding='utf-8'))['events']
        assert len(events) == 2 and events[0]['race']['file'] == 'race.xml'     # the earlier event is kept
    finally:
        view.close()


def test_an_event_continues_after_a_restart(tmp_path, qapp):
    view = _view(tmp_path)
    try:
        view._competition.new_event()
    finally:
        view.close()
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    try:
        view._session._driver.setText('Piloto')
        view._session.refresh_setup()                                   # restart: the driver's last event opens
        assert view._competition.current is not None
        assert view._strategy._raw_inputs()['race_laps'] == '20'
        assert 'no_base' in view._competition._fit() and not view._competition._btn_save.isEnabled()
        view.load_setup(tmp_path / 'base.svm')
        assert view._competition._fit() == 'ok' and view._competition._btn_save.isEnabled()
    finally:
        view.close()


def test_incompatible_context_blocks_saving_and_linking(tmp_path, qapp):
    view = _view(tmp_path)
    bar = view._competition
    try:
        event = bar.new_event()
        _setup(tmp_path, 'bmw.svm', car='BMW_M_Hybrid Hypercar WEC2026')
        view.load_setup(tmp_path / 'bmw.svm')
        assert bar._fit() == 'other_car' and not bar._btn_save.isEnabled() and bar.save_strategy() is None
        view.load_setup(tmp_path / 'base.svm')
        view._session_panel.analysis_panel.show_analysis(dict(_analysis(tmp_path)))
        view._session._demo.setChecked(True)                              # another mode: that event is not shown
        bar.refresh()
        assert bar.current is None and bar._events.count() == 1
        bar.new_event()
        view._session_panel.analysis_panel.show_analysis(_analysis(tmp_path))
        assert not bar._btn_link.isEnabled() and bar.link_race() is None   # a DEMO event never takes a real race
        view._session._demo.setChecked(False)
        bar.refresh()
        assert bar.current['id'] == event['id']
        a = _analysis(tmp_path)
        a['race'] = dict(a['race'], track='Sebring', course='Sebring')
        view._session_panel.analysis_panel.show_analysis(a)
        assert not bar._btn_use.isEnabled() and not bar.use_evidence()
    finally:
        view.close()


def test_phase_buttons_open_the_existing_pages(tmp_path, qapp):
    view = _view(tmp_path)
    try:
        bar = view._competition
        bar._phases['prepare'][1].click()
        assert view._pages.currentWidget() is view._strategy
        bar._phases['compete'][1].click()
        assert view._pages.currentWidget() is view._telemetry_page
        assert view._telemetry_page.stack.currentWidget() is view._live
        bar._phases['analyse'][1].click()
        assert view._session_panel._views.currentWidget() is view._session_panel.analysis_panel
    finally:
        view.close()


@pytest.mark.parametrize('size', [(2560, 1440), (3840, 2160)])
def test_the_bar_fits_at_1440p_and_4k(tmp_path, qapp, size):
    view = _view(tmp_path)
    try:
        view._competition.new_event()
        view.resize(*size)
        view.show()
        qapp.processEvents()
        bar = view._competition
        assert bar.height() < size[1] * 0.2
        for button in (*[b for _n, b in bar._phases.values()], bar._btn_new, bar._btn_save):
            assert button.isVisible() and button.width() >= button.minimumSizeHint().width()
    finally:
        view.close()

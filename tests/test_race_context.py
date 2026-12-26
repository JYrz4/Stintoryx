"""ENGINEER-CONTEXT-01: the Engineer on one analysed race (SYNTHETIC races, setups and memory only)."""
import json
import os
import time
from pathlib import Path

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.sessions import race_analysis as ra
from stintoryx.sessions import race_context as rc
from stintoryx.engineering import race_engineer_coach as coach
from stintoryx.engineering import race_engineer_session as ses
from stintoryx.setups.race_engineer import read_setup
from tests.test_race_analysis import _logged, race_xml

SVM = """VehicleClassSetting="{car}"
TrackName="{track}"
[SUSPENSION]
FrontAntiSwaySetting=4//P5
RearAntiSwaySetting=2//P3
[REARWING]
RWSetting=8//P9
[CONTROLS]
TractionControlMapSetting=4//4
"""


def _setup(tmp_path, name='base.svm', car='Ferrari_499P Hypercar WEC2026', track='Fuji'):
    path = tmp_path / name
    path.write_text(SVM.format(car=car, track=track), encoding='utf-8')
    return read_setup(path)


def _analysis(tmp_path, **kwargs):
    a = ra.analyze(race_xml(tmp_path / 'race.xml', **kwargs), 'Race')
    a['race'].update(car='Ferrari 499P', track='Fuji Speedway', course='Fuji Speedway')
    return a


def _memory(tmp_path, setup, driver='Piloto', demo=False, result=True):
    log = tmp_path / 'sessions.json'
    parsed = ses.parse_sensations('Subvira en la entrada')
    chosen = ses.package(ses.propose(parsed['items'], setup, coach.validate_profile({})))
    rec = ses.save_plan(ses.context(driver, setup), setup, 'race', '', 'Subvira en la entrada', parsed, chosen,
                        ses.plan(chosen, parsed['items'], 'race'), log, demo=demo)
    if result:
        ses.record_result(rec['id'], 'better', 'keep', 'mejor', log, tmp_path / 'trials.json')
    return ses.load_log(log)[0]


# ------------------------------------------------------------------------------------------------ identity
@pytest.mark.parametrize('kwargs,expected', [({}, 'linked'), ({'demo': True}, 'demo'), ({'base': None}, 'no_base'),
                                             ({'car': 'BMW_M_Hybrid Hypercar WEC2026'}, 'other_car'),
                                             ({'track': 'Sebring'}, 'other_track')])
def test_the_memory_is_linked_only_for_the_same_driver_mode_car_and_circuit(tmp_path, kwargs, expected):
    a = _analysis(tmp_path)
    base = kwargs.get('base', _setup(tmp_path, car=kwargs.get('car', 'Ferrari_499P Hypercar WEC2026'),
                                     track=kwargs.get('track', 'Fuji')))
    ident = rc.identity(a, 'Piloto', kwargs.get('demo', False), base)
    assert ident['memory'] == expected and ident['mode'] == ('demo' if kwargs.get('demo') else 'real')
    assert ident['setup'] == 'na'                              # LMU never says which setup was used


def test_a_car_that_cannot_be_confirmed_is_never_linked(tmp_path):
    a = _analysis(tmp_path)
    a['race']['car'] = 'Ferrari'                               # a brand alone is not a model
    assert rc.identity(a, 'Piloto', False, _setup(tmp_path))['memory'] == 'unknown_car'


def test_real_memory_is_shown_and_demo_memory_never_reaches_a_real_race(tmp_path):
    base = _setup(tmp_path)
    a = _analysis(tmp_path)
    demo_only = _memory(tmp_path / 'demo' if (tmp_path / 'demo').mkdir() is None else tmp_path, base, demo=True)
    report = rc.report(a, driver='Piloto', base=base, log=demo_only)
    assert [i['key'] for i in report['sections']['memory']] == ['memory_empty']
    real = _memory(tmp_path, base)
    report = rc.report(a, driver='Piloto', base=base, log=real)
    test = report['sections']['memory'][0]
    assert test['kind'] == 'subjective' and test['verdict'] == 'better' and test['decision'] == 'keep'
    assert rc.report(a, driver='Otro', base=base, log=real)['sections']['memory'][0]['key'] == 'memory_empty'
    assert rc.report(a, driver='Piloto', demo=True, base=base, log=real)['sections']['memory'][0]['key'] == 'memory_demo'


def test_a_pending_test_is_pointed_out(tmp_path):
    base = _setup(tmp_path)
    report = rc.report(_analysis(tmp_path), driver='Piloto', base=base, log=_memory(tmp_path, base, result=False))
    assert report['pending'] is not None and report['sections']['memory'][0]['verdict'] is None


# ------------------------------------------------------------------------------------------------ explanations
def test_every_item_has_a_kind_and_physical_causes_are_never_stated(tmp_path):
    report = rc.report(_analysis(tmp_path, incidents=[(300.0, 'Me', 400.0, 'Behind')]), driver='Piloto',
                       base=_setup(tmp_path))
    kinds = {i['kind'] for items in report['sections'].values() for i in items}
    assert kinds <= {'measured', 'calculated', 'subjective', 'hypothesis', 'na', 'coach'}
    assert report['sections']['car'] == [{'kind': 'na', 'key': 'car_none', 'file': None}]
    assert all(h['kind'] == 'hypothesis' and h['test'] for h in report['hypotheses'])
    json.dumps(report, allow_nan=False)


def test_a_partial_race_gives_no_consistency_or_strategy_but_still_reports_what_exists(tmp_path):
    a = _analysis(tmp_path, me_laps=3, stop_lap=None, finish='DNF')
    report = rc.report(a, driver='Piloto', base=_setup(tmp_path))
    assert report['sections']['consistency'] == [{'kind': 'na', 'key': 'few_laps', 'n': 2}]   # laps 2 and 3
    assert {'kind': 'na', 'key': 'strategy_few_laps'} in report['sections']['stops']
    assert report['sections']['positions'][0]['key'] == 'start_finish'


def test_hypotheses_come_with_the_test_that_would_check_them(tmp_path):
    a = _analysis(tmp_path)
    a['strategy']['lines'].append({'key': 've_load', 'evidence': 'calculated', 'start_pct': 26.0, 'need_pct': 48.0,
                                   'per_lap_pct': 2.4, 'laps': 20, 'class_start_pct': 72.0, 'end_pct': 0.4})
    a['stints'][1]['trend_s_per_lap'] = 0.2
    a['laps'][6]['time_s'] += 3.0                              # one slow lap with nothing recorded on it
    report = rc.report(a, driver='Piloto', base=_setup(tmp_path), words='la trasera se va en la salida')
    keys = {h['key']: h for h in report['hypotheses']}
    assert keys['ve_load_short']['test'] == {'key': 'start_with', 'pct': 51, 'laps': 20}
    assert keys['stint_fades']['test']['key'] == 'record_stint'      # no recording: record it first
    assert keys['slow_laps']['laps'] == [7] and keys['remarks_unchecked']['test']['key'] == 'record_remarks'
    recorded = rc.report(a, driver='Piloto', base=_setup(tmp_path), words='la trasera se va en la salida',
                         telemetry={'status': 'not_analyzed', 'file': 'race.duckdb'})
    assert {h['key']: h['test']['key'] for h in recorded['hypotheses']}['stint_fades'] == 'diagnose_stint'
    assert recorded['sections']['car'][0]['key'] == 'car_not_analyzed'


def test_slow_laps_with_a_contact_are_a_coincidence_not_an_unexplained_loss(tmp_path):
    a = _analysis(tmp_path, incidents=[(200.0, 'Me', 300.0, 'Behind')])
    lap = next(l for l in a['laps'] if l['et_start'] <= 200.0 <= l['et'])
    lap['time_s'] += 3.0
    report = rc.report(a, driver='Piloto', base=_setup(tmp_path))
    slow = [i for i in report['sections']['consistency'] if i['key'] == 'slow_lap']
    assert slow == [{'kind': 'measured', 'key': 'slow_lap', 'lap': lap['lap'], 'time_s': lap['time_s'],
                     'over_s': slow[0]['over_s'], 'contact': True}]
    assert 'slow_laps' not in {h['key'] for h in report['hypotheses']}


def test_remarks_are_subjective_and_say_when_they_cannot_be_checked(tmp_path):
    report = rc.report(_analysis(tmp_path), driver='Piloto', base=_setup(tmp_path),
                       words='Subvira en la entrada y la trasera se va en la salida')
    assert [(r['item']['symptom'], r['status']) for r in report['remarks']] == [('understeer', 'no_telemetry'),
                                                                                ('oversteer', 'no_telemetry')]
    assert rc.report(_analysis(tmp_path), words='')['remarks'] == []


def test_the_diagnosis_of_that_race_is_reused_as_it_is(tmp_path):
    report = rc.report(_analysis(tmp_path), driver='Piloto', base=_setup(tmp_path),
                       telemetry={'status': 'analyzed', 'file': 'race.duckdb', 'titles': ['MEDIDO · frena antes en C3']})
    assert report['sections']['car'] == [{'kind': 'coach', 'key': 'finding', 'text': 'MEDIDO · frena antes en C3'}]


def test_a_race_only_nexo_logged_still_gets_its_context(tmp_path):
    path, _race = _logged(tmp_path, laps=6)
    a = ra.analyze_log(path)
    report = rc.report(a, driver='Piloto', base=None)
    assert report['sections']['contacts'] == [{'kind': 'na', 'key': 'contacts_not_logged'}]
    assert report['identity']['memory'] == 'no_base' and report['identity']['race']['source'] == 'nexo'


# ------------------------------------------------------------------------------------------------ interface
@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _view(tmp_path, base_car='Ferrari_499P Hypercar WEC2026'):
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    _setup(tmp_path, car=base_car)
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    view.load_setup(tmp_path / 'base.svm')
    view._session._driver.setText('Piloto')
    view._session.refresh_setup()
    return view


def test_race_analysis_opens_the_engineer_on_that_race_and_back(tmp_path, qapp):
    from stintoryx.ui.widgets.race_analysis_texts import text
    view = _view(tmp_path)
    try:
        assert len(view._engineer.buttons()) == 5                 # the existing four sub-pages stay first
        analysis_panel = view._session_panel.analysis_panel
        analysis_panel.show_analysis(_analysis(tmp_path))
        assert analysis_panel._btn_engineer.isEnabled() and analysis_panel.ask_engineer()
        ctx = view._race_context
        assert view._pages.currentWidget() is view._engineer_scroll and view._engineer.stack.currentWidget() is ctx
        assert 'race.xml' in ctx._id.text() and text('ctx.mem.linked') in ctx._id.text()
        html = ctx._view.toHtml()
        assert text('ctx.sec.pace') in html and text('ctx.label.na') in html and text('ctx.sec.hypotheses') in html
        assert not ctx._btn_tel.isEnabled()                       # no recording of this race
        ctx.back_requested.emit()
        assert view._pages.currentWidget() is view._history_scroll
        assert view._session_panel._views.currentWidget() is analysis_panel
    finally:
        view.close()


def test_a_context_change_is_followed_and_blocks_preparing_a_test(tmp_path, qapp):
    from stintoryx.ui.widgets.race_analysis_texts import text
    view = _view(tmp_path)
    try:
        ctx = view._race_context
        ctx.set_race(_analysis(tmp_path), [])
        ctx._words.setPlainText('Subvira en la entrada')
        view._session._demo.setChecked(True)
        ctx.refresh()
        assert ctx.report['identity']['memory'] == 'demo' and not ctx.prepare()
        assert ctx._status.text() == text('ctx.prepare_blocked', why=text('ctx.mem.demo'))
        assert view._session._feel.toPlainText() == ''
        view._session._demo.setChecked(False)
        view._session._driver.setText('Ana')
        view._session.refresh_setup()
        ctx._words.setPlainText('Subvira en la entrada')
        ctx.refresh()
        assert ctx.report['identity']['driver'] == 'Ana' and ctx.prepare()
        assert view._session._feel.toPlainText() == 'Subvira en la entrada'
        assert view._engineer.stack.currentWidget() is view._session
    finally:
        view.close()


def test_a_base_of_another_car_keeps_its_memory_out(tmp_path, qapp):
    view = _view(tmp_path, base_car='BMW_M_Hybrid Hypercar WEC2026')
    try:
        view._race_context.set_race(_analysis(tmp_path), [])
        assert view._race_context.report['identity']['memory'] == 'other_car'
        assert view._race_context.report['sections']['memory'][0]['key'] == 'memory_other_car'
    finally:
        view.close()


def test_the_recording_of_that_race_is_analysed_by_the_existing_diagnosis(tmp_path, qapp):
    view = _view(tmp_path)
    try:
        asked = []
        view._coach.analyze_paths = lambda paths, origin='user': asked.append(paths)
        ctx = view._race_context
        ctx.set_race(_analysis(tmp_path), ['X:/rec/race.duckdb'])
        assert ctx.report['telemetry'] == {'status': 'not_analyzed', 'file': 'race.duckdb'}
        assert ctx._btn_tel.isEnabled() and ctx.analyze_telemetry() and asked == [['X:/rec/race.duckdb']]
        ctx.set_race(_analysis(tmp_path), ['X:/a.duckdb', 'X:/b.duckdb'])
        assert ctx.report['telemetry']['status'] == 'many' and not ctx._btn_tel.isEnabled()
    finally:
        view.close()


@pytest.mark.parametrize('size', [(2560, 1440), (3840, 2160)])
def test_the_race_page_fits_1440p_and_4k(tmp_path, qapp, size):
    from stintoryx.ui.widgets.race_context_panel import RaceContextPanel
    panel = RaceContextPanel(lambda: ('Piloto', False, _setup(tmp_path)), lambda: {'sessions': [], 'track_prefs': {}},
                             object())
    try:
        panel.resize(*size)
        panel.show()
        panel.set_race(_analysis(tmp_path), [])
        qapp.processEvents()
        assert panel._view.toPlainText() and panel._view.width() > size[0] * 0.8
        assert panel.minimumSizeHint().width() <= size[0]
    finally:
        panel.close()

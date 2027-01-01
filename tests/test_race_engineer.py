from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import pytest
from stintoryx.setups.race_engineer import read_setup, compare_setups, record_trial, read_trials, MAX_BYTES

FIXTURE = Path(__file__).parent / 'fixtures/lmu/baseline.svm'


@pytest.fixture
def pair(tmp_path):
    a = tmp_path/'base.svm'
    b = tmp_path/'candidate.svm'
    a.write_bytes(FIXTURE.read_bytes())
    b.write_bytes(FIXTURE.read_bytes().replace(b'RWSetting=4',b'RWSetting=5'))
    return a,b


def test_parse_and_compare_read_only(pair):
    before = [p.read_bytes() for p in pair]
    a,b = map(read_setup,pair)
    assert a.car == 'Synthetic_GT3 WEC2025' and not a.track
    changes = compare_setups(a,b)
    assert len(changes) == 1
    assert changes[0][0].raw == '4' and changes[0][1].raw == '5'
    assert changes[0][0].section == 'REARWING'
    assert next(p for p in a.parameters if p.key == 'Notes').raw.endswith('not a comment"')
    assert [p.read_bytes() for p in pair] == before


@pytest.mark.parametrize('replacement', [b'',b'\x00',b'[GENERAL]\nA=1',
    b'VehicleClassSetting="Car"\n[GENERAL]\nA=1\nA=2',
    b'VehicleClassSetting="Car"\n[GENERAL]\nA="bad',b'x'*(MAX_BYTES+1)], ids=['empty','binary','no-car','duplicate','quote','oversize'])
def test_malformed_rejected(tmp_path,replacement):
    p=tmp_path/'bad.svm';p.write_bytes(replacement)
    with pytest.raises((ValueError,UnicodeError)):read_setup(p)
    assert p.read_bytes() == replacement


def test_missing_file_and_io_error(pair,monkeypatch):
    with pytest.raises(ValueError):read_setup(pair[0].with_name('missing.svm'))
    def fail(*args,**kwargs):raise PermissionError('synthetic')
    monkeypatch.setattr(Path,'open',fail)
    with pytest.raises(OSError):read_setup(pair[0])


@pytest.mark.parametrize('old,new', [('Synthetic_GT3','OtherCar'),('(123,0,0,0)','(124,0,0,0)')])
def test_incompatible(pair,old,new):
    pair[1].write_text(pair[1].read_text().replace(old,new))
    with pytest.raises(ValueError):compare_setups(*map(read_setup,pair))


def test_track_metadata_and_comment_only_changes(pair):
    for p in pair:p.write_text('TrackName="Synthetic Track"\n'+p.read_text())
    assert read_setup(pair[0]).track == 'Synthetic Track'
    pair[1].write_text(pair[1].read_text().replace('Synthetic Track','Other Track'))
    with pytest.raises(ValueError):compare_setups(*map(read_setup,pair))
    pair[1].write_text(pair[0].read_text().replace('170 kPa','171 kPa'))
    assert not compare_setups(*map(read_setup,pair))


def test_encoding(pair):
    pair[0].write_bytes(FIXTURE.read_bytes().replace(b'Synthetic baseline',b'Caf\xe9'))
    assert read_setup(pair[0]).car


def test_journal_roundtrip_and_concurrent_writers(pair,tmp_path):
    a,b=map(read_setup,pair);path=tmp_path/'journal.json'
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda n:record_trial(a,b,'symptom',str(n),'keep',path),range(8)))
    rows=read_trials(path)
    assert len(rows)==8 and rows[0]['base_hash']==a.digest
    assert not list(tmp_path.glob('*.tmp'))
    assert str(tmp_path) not in path.read_text()


@pytest.mark.parametrize('content', ['{broken','[]','{}','{"version":1,"trials":[0]}'])
def test_invalid_journal_preserved(pair,tmp_path,content):
    path=tmp_path/'journal.json';path.write_text(content)
    with pytest.raises(ValueError):record_trial(*map(read_setup,pair),'s','r','keep',path)
    assert path.read_text()==content


def test_failed_journal_write_preserves_data(pair,tmp_path,monkeypatch):
    import stintoryx.core.json_store as storage
    path=tmp_path/'journal.json';a,b=map(read_setup,pair)
    record_trial(a,b,'s','r','revert',path);before=path.read_bytes()
    monkeypatch.setattr(storage.os,'replace',lambda *args: (_ for _ in ()).throw(OSError('failure')))
    with pytest.raises(OSError):record_trial(a,b,'s','r','keep',path)
    assert path.read_bytes()==before
    assert not list(tmp_path.glob('*.tmp'))


def test_multiple_changes_or_blank_trial_rejected(pair,tmp_path):
    a,b=map(read_setup,pair)
    with pytest.raises(ValueError):record_trial(a,b,'','r','keep',tmp_path/'j.json')
    pair[1].write_text(pair[1].read_text().replace('Symmetric=1','Symmetric=0'))
    with pytest.raises(ValueError):record_trial(a,read_setup(pair[1]),'s','r','keep',tmp_path/'j.json')


@pytest.mark.parametrize('language',['es-ES','en-US'])
def test_ui_read_compare_save_and_failure(pair,tmp_path,language):
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QCoreApplication,QEvent
    from stintoryx.ui.i18n import current_language, set_current_language
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    app=QApplication.instance() or QApplication([])
    previous=current_language();set_current_language(language)
    panel=RaceEngineerView(journal_path=tmp_path/'j.json')
    before=[p.read_bytes() for p in pair]
    try:
        panel.set_folder(tmp_path)
        panel.load_setup(pair[0]);assert panel._table.rowCount()>1
        panel.load_setup(pair[1],True);assert panel._table.rowCount()==1 and panel._save.isEnabled()
        panel._symptom.setText('Synthetic symptom');panel._result.setText('Synthetic result')
        panel._save.click();assert panel._history.rowCount()==1
        assert [p.read_bytes() for p in pair]==before
        panel.load_setup(tmp_path/'missing.svm',True)
        assert not panel._save.isEnabled() and panel._table.rowCount()==0
        assert 'race.' not in panel._status.text()
        panel.set_folder(tmp_path/'missing');assert panel._folder is None
    finally:
        panel.close();panel.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)
        set_current_language(previous)


def test_ui_summary_survives_incompatible_candidate(pair,tmp_path):
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QCoreApplication,QEvent
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    app=QApplication.instance() or QApplication([])
    pair[1].write_text(pair[1].read_text().replace('Synthetic_GT3','Different_GT3'))
    panel=RaceEngineerView(journal_path=tmp_path/'journal.json')
    try:
        panel.load_setup(pair[0]);panel.load_setup(pair[1],True)
        assert 'Synthetic_GT3' in panel._summary.text()
        assert 'Different_GT3' in panel._summary.text()
        assert not panel._save.isEnabled()
        assert panel._table.rowCount()==0
        panel.set_folder(tmp_path)
        assert not panel._summary.text()
    finally:
        panel.close();panel.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)


def test_ui_raw_values_comments_and_column_limits(pair,tmp_path):
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QCoreApplication,QEvent
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    app=QApplication.instance() or QApplication([])
    pair[1].write_text(pair[1].read_text().replace('Example label, not calibrated','Candidate annotation'))
    panel=RaceEngineerView(journal_path=tmp_path/'journal.json')
    try:
        panel.resize(900,700);panel.show()
        panel.load_setup(pair[0]);panel.load_setup(pair[1],True);app.processEvents()
        assert panel._table.columnCount()==6
        assert panel._table.item(0,2).text()=='4'
        assert panel._table.item(0,3).text()=='5'
        assert panel._table.item(0,4).text()=='Example label, not calibrated'
        assert panel._table.item(0,5).text()=='Candidate annotation'
        assert all(panel._table.columnWidth(i)<=limit for i,limit in enumerate((150,240,190,190,280)))
        assert pair[0].name in panel._summary.text() and pair[1].name in panel._summary.text()
    finally:
        panel.close();panel.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)


def test_track_provenance_priority_and_conflicts(pair):
    from dataclasses import replace
    from stintoryx.setups.race_engineer import confirm_track
    setup=read_setup(pair[0])
    assert setup.track_identity == (pair[0].parent.name,'folder')
    confirmed=confirm_track(setup,'Circuit A')
    assert confirmed.track_identity == ('Circuit A','user') and setup.track == ''
    assert replace(setup,folder_track='').track_identity == ('','unknown')
    internal=replace(confirmed,track='Internal Circuit')
    assert internal.track_identity == ('Internal Circuit','internal')
    with pytest.raises(ValueError):confirm_track(internal,'Different Circuit')
    other=confirm_track(read_setup(pair[1]),'Circuit B')
    with pytest.raises(ValueError):compare_setups(confirmed,other)


def test_fuel_and_tyre_comment_only_differences(pair,tmp_path):
    for p in pair:
        p.write_text(p.read_text()+'\n[STRATEGY]\nFuelCapacitySetting=0//12.0l\n[TYRES]\nCompoundSetting=0//100% Medium\n')
    pair[1].write_text(pair[1].read_text().replace('12.0l','30.0l').replace('100% Medium','Medium'))
    a,b=map(read_setup,pair)
    comments=compare_setups(a,b,comments_only=True)
    assert [x.key for x,y in comments]==['FuelCapacitySetting','CompoundSetting']
    assert all(x.raw==y.raw=='0' for x,y in comments)
    assert len(compare_setups(a,b))==1
    row=record_trial(a,b,'s','r','keep',tmp_path/'trial.json')
    assert 'RWSetting' in row['change'] and row['base_track_source']=='folder'
    pair[1].write_text(pair[1].read_text().replace('RWSetting=5','RWSetting=4'))
    with pytest.raises(ValueError):record_trial(a,read_setup(pair[1]),'s','r','keep',tmp_path/'trial.json')


def test_five_internal_changes_cannot_record_trial(pair,tmp_path):
    for p in pair:
        p.write_text(p.read_text()+'\n[SYNTHETIC]\nOne=1\nTwo=1\nThree=1\nFour=1\n')
    pair[1].write_text(pair[1].read_text().replace('=1\n','=2\n'))
    a,b=map(read_setup,pair)
    assert len(compare_setups(a,b))>=5
    with pytest.raises(ValueError):record_trial(a,b,'s','r','keep',tmp_path/'trial.json')


def test_ui_comments_tabs_and_user_confirmation(pair,tmp_path,monkeypatch):
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QCoreApplication,QEvent
    from stintoryx.ui.widgets import race_engineer as ui
    app=QApplication.instance() or QApplication([])
    pair[1].write_text(pair[1].read_text().replace('170 kPa','Different annotation'))
    panel=ui.RaceEngineerView(journal_path=tmp_path/'j.json')
    try:
        panel.load_setup(pair[0]);panel.load_setup(pair[1],True)
        assert panel._table.rowCount()==1 and panel._comments.rowCount()==1
        assert panel._save.isEnabled()
        monkeypatch.setattr(ui.QInputDialog,'getItem',lambda *a,**k:('Circuit A',True))
        panel._confirm_track(False)
        assert panel._base.track_identity==('Circuit A','user')
        monkeypatch.setattr(ui.QInputDialog,'getItem',lambda *a,**k:('Circuit B',True))
        panel._confirm_track(True)
        assert not panel._save.isEnabled()
        assert panel._table.rowCount()==panel._comments.rowCount()==0
        panel.load_setup(pair[0])
        # ENG-A: the confirmation is kept (memory, per file + folder) and still marked as the driver's ('user')
        assert panel._base.track_identity==('Circuit A','user')
        monkeypatch.setattr(ui.QInputDialog,'getItem',lambda *a,**k:('le mans',True))
        panel._confirm_track(False)
        assert panel._base.track_identity==('Circuit de la Sarthe (Le Mans)','user')   # one name per circuit
    finally:
        panel.close();panel.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)


@pytest.mark.parametrize('language', ['es-ES', 'en-US'])
def test_strategy_navigation_themes_and_lifecycle(tmp_path, monkeypatch, language):
    from PySide6.QtWidgets import QApplication, QScrollArea
    from PySide6.QtCore import QCoreApplication, QEvent
    from shiboken6 import isValid
    from stintoryx.ui import appearance
    from stintoryx.ui import i18n
    from stintoryx.ui.widgets import race_engineer
    from tests.shell_window import apply_theme, build_window
    app = QApplication.instance() or QApplication([])
    previous_language = i18n.current_language()
    previous_sheet = app.styleSheet()
    monkeypatch.setattr(appearance, 'CONFIG_PATH', tmp_path / 'appearance.json')
    monkeypatch.setattr(race_engineer, 'JOURNAL_PATH', tmp_path / 'trials.json')
    window = build_window(tmp_path, language)
    page = window.race
    panel = page._strategy
    try:
        # RE-UX-UNIFY-01 + PERFORMANCE-COACH-01: Setup, Ingeniero, Telemetría, Entrenador, Estrategia, Radio, Historial
        assert page._pages.count() == 7 and page._pages.widget(3) is page._coach_scroll
        assert page._pages.tabText(4) == i18n.tr('race_nav.strategy') and page._pages.widget(4) is panel
        window._group.button(0).click()
        assert window._stack.currentWidget() is page
        page._pages.setCurrentWidget(panel)
        for key, value in dict(race_laps='25', fuel_l_per_lap='3',
                               fuel_stint_budget_l='50', fuel_reserve_l='5').items():
            panel._fields[key].setText(value)
        panel.calculate()
        assert panel._result.status_key == 'plan_partial'
        for theme in ('default', 'soft_light', 'cyberpunk'):
            apply_theme(app, theme)
            for width, height in ((900, 600), (1440, 940)):
                window.resize(width, height)
                app.processEvents()
                scroll = next(s for s in panel.findChildren(QScrollArea) if s.isVisible())   # the page shown
                assert scroll.widget().width() <= scroll.viewport().width()
                assert not scroll.widget().autoFillBackground()
                for label in panel._labels.values():
                    if label.isVisible():
                        assert label.height() >= label.heightForWidth(label.width())
                assert panel._scenario_table.rowCount() == 3
                assert not panel.grab().isNull()
                window._group.button(window._stack.indexOf(window.pc)).click()
                assert window._stack.currentWidget() is window.pc
                window._group.button(0).click()
                assert page._pages.currentWidget() is panel
                assert panel._result.status_key == 'plan_partial'
        assert not (tmp_path / 'trials.json').exists()
        assert page._table.rowCount() == page._comments.rowCount() == 0
    finally:
        window.close()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        app.setStyleSheet(previous_sheet)
        i18n.set_current_language(previous_language)
    assert not isValid(panel)


def test_aud03_same_trial_cannot_be_recorded_twice_but_a_different_one_can(pair, tmp_path):
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QCoreApplication, QEvent
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    QApplication.instance() or QApplication([])
    journal = tmp_path / 'j.json'
    panel = RaceEngineerView(journal_path=journal)
    try:
        panel.load_setup(pair[0])
        panel.load_setup(pair[1], True)
        panel._symptom.setText('Synthetic symptom')
        panel._result.setText('Synthetic result')
        assert panel._save.isEnabled()
        panel._save.click()
        assert len(read_trials(journal)) == 1 and panel._history.rowCount() == 1
        assert not panel._save.isEnabled()          # the recorded trial cannot be saved again
        panel._save.click()                          # second / double click: ignored
        panel._record()                              # any other trigger (shortcut, Enter) is refused too
        assert len(read_trials(journal)) == 1, 'identical trial recorded twice'
        panel._result.setText('Synthetic result, second run')   # a different trial
        assert panel._save.isEnabled()
        panel._result.setText('Synthetic result')               # back to the recorded one
        assert not panel._save.isEnabled()
        panel._decision.setCurrentIndex(1)                       # different decision = different trial
        assert panel._save.isEnabled()
        panel._save.click()
        rows = read_trials(journal)
        assert [r['decision'] for r in rows] == ['keep', 'revert'] and panel._history.rowCount() == 2
        assert not panel._save.isEnabled()
        reopened = RaceEngineerView(journal_path=journal)       # persistence across sessions
        assert reopened._history.rowCount() == 2
        reopened.close()
        reopened.deleteLater()
    finally:
        panel.close()
        panel.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_aud03_failed_save_keeps_save_available_and_records_nothing(pair, tmp_path):
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QCoreApplication, QEvent
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    QApplication.instance() or QApplication([])
    journal = tmp_path / 'j.json'
    journal.write_text('{"version": 1, "trials": "corrupt"}', encoding='utf-8')  # invalid journal on disk
    before = journal.read_bytes()
    panel = RaceEngineerView(journal_path=journal)
    try:
        panel.load_setup(pair[0])
        panel.load_setup(pair[1], True)
        panel._symptom.setText('Synthetic symptom')
        panel._result.setText('Synthetic result')
        panel._save.click()
        assert journal.read_bytes() == before        # nothing written over the invalid journal
        assert panel._save.isEnabled()               # retry stays possible once the journal is repaired
        journal.unlink()
        panel._save.click()
        assert len(read_trials(journal)) == 1 and not panel._save.isEnabled()
    finally:
        panel.close()
        panel.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

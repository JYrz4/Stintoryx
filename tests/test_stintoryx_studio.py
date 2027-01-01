"""Product integration of Studio over the same readers, flows and profile as the classic shell."""
from hashlib import sha256
from time import monotonic

import pytest


def wait_for(predicate, timeout=30):
    from PySide6.QtTest import QTest
    deadline = monotonic() + timeout
    while not predicate():
        assert monotonic() < deadline, "Timed out waiting for the native view"
        QTest.qWait(25)


@pytest.fixture
def studio(tmp_path, monkeypatch):
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication
    from stintoryx.core.settings_service import SettingsService
    from stintoryx.ui.studio import window

    app = QApplication.instance() or QApplication([])
    from stintoryx.ui.theme import COLORS
    old_colors = dict(COLORS)
    monkeypatch.setattr(window, 'USER_DIR', tmp_path)
    settings = SettingsService(tmp_path / 'config' / 'settings.json')
    settings.set('pc_monitor_enabled', False)
    settings.set('ui_language', 'es-ES')
    view = window.StudioWindow(settings)
    view.show()
    app.processEvents()
    try:
        yield view, settings
    finally:
        view.close()
        view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        COLORS.clear()
        COLORS.update(old_colors)
        from stintoryx.ui.studio.skin import COLORS as studio_colors
        studio_colors['accent'] = '#c7f477'


def test_standalone_recording_uses_native_selection_and_verified_laps(studio, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    from stintoryx import live
    from stintoryx.engineering.race_engineer_coach import VOICE_DISABLED
    from tests.test_race_duckdb import _build_lmu_multirate_recording

    view, _settings = studio
    recording = _build_lmu_multirate_recording(tmp_path / 'single.duckdb')
    digest = sha256(recording.read_bytes()).digest()
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *_: (str(recording), ''))
    assert live.LIVE_BLOCKED and not live.APP_SESSION_GRANTS and VOICE_DISABLED
    assert view.page == 'home' and view.data.phase == 'empty'

    view.home.open_file.click()
    assert view.page == 'telemetry' and view.stack.currentWidget() is view.native_area
    wait_for(lambda: len(view.data.laps) == 2)
    assert not view.race.history_panel._real_sessions
    assert view.home.best.text() == '0:05,000'

    view.telemetry_nav.group.button(2).click()
    assert view.stack.currentWidget() is view.analysis_area
    view.analysis.time.scrub.setValue(5000)
    assert view.analysis.time.inspector.time.text() != '—'
    view.show_panel('context')
    assert view.dock_inspector.time.text() == view.analysis.time.inspector.time.text()

    compare = view.analysis.laps.count() - 1
    assert view.race._telemetry._lap_entries[compare]['kind'] == 'comparison'
    view.analysis.laps.setCurrentIndex(compare)
    assert view.stack.currentWidget() is view.native_area and view.detail == 0
    assert sha256(recording.read_bytes()).digest() == digest


def test_deferred_refresh_is_coalesced_and_cancelled_on_close(studio, monkeypatch):
    from PySide6.QtTest import QTest

    view, _settings = studio
    calls = []
    monkeypatch.setattr(view, 'refresh', lambda force=False: calls.append(force))
    view.schedule_refresh()
    view.schedule_refresh()
    QTest.qWait(20)
    assert calls == [True]

    view.schedule_refresh()
    view.close()
    view.schedule_refresh()  # Signals emitted during shutdown must not restart the timer.
    QTest.qWait(20)
    assert calls == [True]


def test_shared_lmu_settings_garage_and_competition(studio, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QPushButton
    from tests.test_race_engineer_session import SVM
    from stintoryx.ui.stintoryx_texts import text

    view, settings = studio
    root = tmp_path / 'LMU'
    setups = root / 'UserData' / 'player' / 'Settings'
    setups.mkdir(parents=True)
    base, candidate = setups / 'base.svm', setups / 'candidate.svm'
    base.write_text(SVM, encoding='utf-8')
    candidate.write_text(SVM.replace('RWSetting=8//P9', 'RWSetting=9//P10'), encoding='utf-8')
    inputs = {file: sha256(file.read_bytes()).digest() for file in (base, candidate)}
    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', lambda *_: str(root))
    view.navigate('settings')
    choose_lmu = next(b for b in view.settings_page.findChildren(QPushButton) if b.text() == text('settings.lmu_choose'))
    choose_lmu.click()
    assert settings.get('lmu_install_path') == str(root)
    assert view.race.history_panel.lmu_folders.install().folder('setups') == setups
    assert view.race._folder == setups

    view.navigate('garage')
    for is_candidate, path, tab in ((False, base, 1), (True, candidate, 2)):
        view.garage_nav.group.button(tab).click()
        picker = view.race._pickers[is_candidate]
        assert picker.isVisible() and picker.findData(str(path)) >= 0
        picker.setCurrentIndex(picker.findData(str(path)))
        picker.activated.emit(picker.currentIndex())
    wait_for(lambda: view.data.base is not None and view.data.candidate is not None)
    view.garage_nav.group.button(0).click()
    view.garage.changed.setChecked(True)
    assert view.garage.table.rowCount() == 1
    view.garage.explore.click()
    assert view.page == 'garage' and view.detail == 0

    view.navigate('engineer')
    view.advanced_button.click()
    assert view.race._session._work.currentWidget() is view.race._session._advanced_scroll
    assert view.race._cycle.brief(view.race._session.cycle_facts())
    for _ in range(2):
        view.race._open_engineer_page('competition')
        assert view.layouts.docks['competition'].isVisible()
        view.layouts.docks['competition'].close()

    view.change_workspace('analysis')
    view.change_look('cian')
    assert view.layouts.save()
    from stintoryx.core import user_data
    backup = user_data.backup('test', dest_root=tmp_path / 'backups', source=tmp_path)
    assert ('config/studio.ini', 'ok') in user_data.verify(backup)
    assert all(sha256(file.read_bytes()).digest() == digest for file, digest in inputs.items())


def test_guided_workspaces_reflow_and_keep_the_test_flow(studio, tmp_path):
    from PySide6.QtCore import QPoint
    from PySide6.QtTest import QTest
    from tests.test_race_engineer_session import SVM

    view, _settings = studio
    base = tmp_path / 'base.svm'
    base.write_text(SVM, encoding='utf-8')
    digest = sha256(base.read_bytes()).digest()
    view.race.load_setup(base)
    view.resize(1024, 768)
    view.bridge.open_engineer('session')
    QTest.qWait(100)
    session = view.race._session
    assert view.race.width() <= view.native_area.viewport().width()
    assert session._work_narrow
    for grid, first, second in session._work_grids:
        assert grid.getItemPosition(grid.indexOf(first))[:2] == (0, 0)
        assert grid.getItemPosition(grid.indexOf(second))[:2] == (1, 0)

    session.show_step('diagnose')
    QTest.qWait(150)
    viewport = view.race._engineer_scroll.viewport()
    top = session._feel.mapTo(viewport, QPoint()).y()
    assert 0 <= top and top + session._feel.height() <= viewport.height()

    session._driver.setText('Piloto de prueba')
    session.refresh_setup()
    session._feel.setPlainText('Subvira en la entrada')
    session.interpret()
    assert session.options and session._list.count()
    session._btn_proposals.click()
    assert session._work.currentWidget() is session._trial_scroll
    session.plan_test()
    assert session.pending and session._btn_result.isEnabled()
    session.show_step('evaluate')
    QTest.qWait(50)
    assert session._work.currentWidget() is session._trial_scroll
    assert sha256(base.read_bytes()).digest() == digest

    view.resize(1600, 960)
    QTest.qWait(100)
    assert not session._work_narrow
    for grid, _first, second in session._work_grids:
        assert grid.getItemPosition(grid.indexOf(second))[:2] == (0, 1)


def test_strategy_results_and_saved_comparison_use_the_same_inputs(studio, tmp_path):
    from PySide6.QtCore import QPoint
    from stintoryx.strategy.race_strategy_plans import PlanStore

    view, _settings = studio
    view.navigate('strategy')
    panel = view.race._strategy
    panel._store = PlanStore(tmp_path / 'plans.json')
    for key, value in {'race_laps': '25', 'fuel_l_per_lap': '3',
                       'fuel_stint_budget_l': '50', 'fuel_reserve_l': '5'}.items():
        panel._fields[key].setText(value)
    panel._calculate_button.click()
    assert panel._result is not None
    assert panel._cards['stops'][1].text() == '1'
    first = panel._store.save('Plan A', panel._raw_inputs())
    panel._fields['fuel_l_per_lap'].setText('2.5')
    assert panel._result is None  # the old calculation must not remain current
    second = panel._store.save('Plan B', panel._raw_inputs())
    panel._refresh_library()
    panel._sections.stack.setCurrentIndex(3)
    panel._compare_a.setCurrentIndex(panel._compare_a.findData(first.id))
    panel._compare_b.setCurrentIndex(panel._compare_b.findData(second.id))
    panel._compare_plans()
    assert panel._compare_table.rowCount() and panel._compared
    panel._sections.stack.setCurrentIndex(0)
    input_scroll = panel._pre_split.widget(0)
    input_scroll.verticalScrollBar().setValue(input_scroll.verticalScrollBar().maximum())
    assert panel._calculate_button.isVisible()
    assert panel._calculate_button.mapTo(panel, QPoint()).y() < panel._pre_split.mapTo(panel, QPoint()).y()
    panel._calculate_button.click()
    assert panel._result is not None


def test_coach_opens_the_selected_recording_in_history(studio, tmp_path):
    from stintoryx.sessions.race_catalog import RealSessionInfo

    view, _settings = studio
    history = view.race._session_panel
    sessions = [RealSessionInfo(str(n), str(tmp_path / f'{n}.duckdb'), f'{n}.duckdb', 1, f'sha{n}',
                                'Fuji', 'Grand Prix', 'Coche', 'GT3', 'Practice', '2026-11-28',
                                100.0, 0, 0, []) for n in (1, 2)]
    history._apply_catalog(sessions)
    history._catalog_filter.setText('no coincide')
    assert history._real_sessions_table.isRowHidden(1)
    view.navigate('coach')
    view.race._coach_page.setup_link.open_catalog.emit('sha2')
    assert view.page == 'history'
    assert history._selected_real_session is sessions[1]
    assert not history._real_sessions_table.isRowHidden(1)

    view.navigate('coach')
    view.race._coach_page.setup_link.open_catalog.emit('missing')
    assert view.page == 'history'
    assert history._catalog_status.text()


def test_coach_reflows_history_and_training_at_different_widths(studio):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    view, _settings = studio
    view.resize(1024, 768)
    view.navigate('coach')
    coach = view.race._coach_page
    coach.show_section('evolution')
    QTest.qWait(150)
    assert all(splitter.orientation() == Qt.Vertical for splitter in coach._work_splitters), (
        coach.width(), coach.minimumSizeHint().width(), view.race._coach_scroll.viewport().width())
    assert coach.width() <= view.race._coach_scroll.viewport().width()
    assert coach._sections.width() <= coach.width()
    assert coach._work_splitters[0].width() <= coach._sections.width()
    assert coach._session_text.text()
    assert coach._btn_session.isVisible()
    coach._btn_to_drills.setVisible(True)
    coach._close_session()
    assert coach._btn_to_drills.isHidden()
    coach.show_section('drills')
    assert coach._btn_plan.isVisible() and coach._btn_goal.isVisible()

    view.resize(1600, 960)
    QTest.qWait(150)
    assert all(splitter.orientation() == Qt.Horizontal for splitter in coach._work_splitters)
    assert coach._sections.stack.currentWidget() is coach._section_pages['drills']


def test_engineer_studio_reads_partial_runs_with_worker_and_keeps_context(studio, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    from stintoryx.sessions.race_catalog import inspect_real_session
    from stintoryx.ui.widgets.race_coach_panel import ProfileDialog
    from tests.test_engineer_intelligence import partial_db
    from tests.test_race_engineer_session import SVM

    view, _settings = studio
    a = partial_db(tmp_path / 'synthetic-a.duckdb')
    b = partial_db(tmp_path / 'synthetic-b.duckdb', shift=.5)
    digests = {p: sha256(p.read_bytes()).digest() for p in (a, b)}
    entries = [inspect_real_session(path).to_dict() for path in (a, b)]
    assert all(x['partial_segment_count'] and not x['complete_lap_count'] for x in entries)
    svm = tmp_path / 'synthetic-base.svm'
    svm.write_text(SVM.replace('Test_Car Hypercar', 'SYNTHETIC GT3'), encoding='utf-8')
    digests[svm] = sha256(svm.read_bytes()).digest()
    view.race.load_setup(svm)
    view.navigate('engineer')
    s, engineer = view.race._session, view.race._v3
    dialog = ProfileDialog(view.race._coach.profile, view, context={'circuit': 'Fuji'})
    dialog._scopes.setCurrentIndex(next(i for i in range(1, dialog._scopes.count())
                                        if dialog._scopes.itemData(i)[0] == 'circuit'))
    dialog._stiff.setCurrentIndex(dialog._stiff.findData('stiff'))
    profile = dialog.profile()
    assert profile['scoped_preferences'] == [{'scope': 'circuit', 'circuit': 'Fuji', 'stiffness': 'stiff'}]
    view.race._coach.profile = profile  # isolate the test from any saved profile
    dialog.deleteLater()

    s._driver.setText('Piloto sintético')
    s._feel.setPlainText('Quiero probar la rotación en curvas lentas. Subvira al entrar en curvas lentas')
    s.interpret()
    assert engineer.diagnose() and engineer._prefs()['stiffness'] == 'stiff'
    engine_text = engineer._detail.text()
    assert 'Mantén fijos' in engine_text or 'HIPÓTESIS' in engine_text
    engineer.prepare()
    assert engineer.to_session() and s.pending
    short_tests = view.race._coach_page.short_tests
    short_tests.set_sessions(entries)
    engineer.refresh()
    for leg, rec in zip(('A', 'B'), entries):
        index = engineer._legs[leg].findData(rec['file_sha256'])
        assert index > 0
        engineer._legs[leg].setCurrentIndex(index)
    s.show_step('evaluate')
    engineer.evaluate()
    wait_for(lambda: engineer.measured is not None, timeout=25)
    result = engineer.result['short']['comparison']
    assert result['matched_maneuvers'] and not result['full_lap_validated']
    assert 'Intención DECLARADA' in engineer._aba.text() and 'Δ B−A' in engineer._aba.text()
    assert not engineer.measured['attributable']
    assert engineer._maneuver_links.count() >= 3
    engineer._follow_evidence(engineer._maneuver_links, 1)
    wait_for(lambda: getattr(view.race._telemetry, 'recording_sha', None) == entries[0]['file_sha256'], timeout=25)
    assert view.race._pages.currentWidget() is view.race._telemetry_page
    assert view.race._race_focus is None
    preview = view.race._telemetry
    preview._explore_toggle.setChecked(True)
    preview._explore_family.setCurrentIndex(preview._explore_family.findData('tyres'))
    preview._explore_channel.setCurrentText('TyresCompound')
    wait_for(lambda: (preview._explore_observation or {}).get('name') == 'TyresCompound', timeout=25)
    assert 'fase' in preview._explore_notice.text()
    assert preview._explore_observation['events']
    preview._explore_channel.setCurrentText('TyresTempCentre')
    wait_for(lambda: (preview._explore_observation or {}).get('name') == 'TyresTempCentre', timeout=25)
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *_: (str(b), ''))
    preview._compare_ranges.click()
    wait_for(lambda: 'pasadas independientes' in preview._explore_notice.text(), timeout=25)
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *_: (str(a), ''))
    preview._compare_ranges.click()
    wait_for(lambda: 'grabación distinta' in preview._explore_notice.text(), timeout=25)
    preview._explore_channel.setCurrentText('Tyres Wear')
    preview._cancel_exploration()
    assert not preview._explorer.running
    assert 'cancelada' in preview._explore_notice.text()
    preview._explore_toggle.setChecked(False)
    s._verdict.setCurrentIndex(s._verdict.findData('mixed'))
    s._decision.setCurrentIndex(s._decision.findData('keep'))
    assert engineer.keep()
    trial = s._past[0]['result']['trial_context']
    assert trial['legs']['A']['game_version'] == 'synthetic-1'
    assert trial['legs']['A']['conditions']['fuel_start_l'] == 50
    assert trial['maneuvers'][0]['context']['A']['Fuel Level']['values']['first'] == 50
    assert trial['grade'] in ('partial_directional_signal', 'correlated_observation')
    assert all(sha256(p.read_bytes()).digest() == digest for p, digest in digests.items())


def test_signature_appearance_and_workspace_layout_persist(studio):
    view, _settings = studio
    view.change_theme("silverstone")
    view.change_scale("large")
    view.change_look("cian")
    view.change_lanes(False)
    view.change_rail(True)
    assert view.analysis.time.lanes is False and view.wordmark.isHidden()
    assert view.layouts.settings.value("theme") == "silverstone"
    assert view.layouts.settings.value("text_scale") == "large"
    assert view.layouts.settings.value("accent") == "cian"
    view.change_workspace("analysis")
    assert view.analysis.time.lanes is True
    view.change_workspace("session")
    assert view.analysis.time.lanes is False
    view.restore_layouts()
    assert view.analysis.time.lanes is True

    from stintoryx.ui.studio.skin import THEMES, LOOKS, luminance, palette_for
    for theme in THEMES.values():
        for accent in LOOKS:
            palette = palette_for(theme, accent)
            luma = sorted(luminance(palette[key]) for key in ("accent", "bg_panel"))
            assert (luma[1] + .05) / (luma[0] + .05) >= 4.5


def test_theme_change_carries_the_sheets_baked_by_native_panels(studio):
    from PySide6.QtWidgets import QWidget
    from stintoryx.ui.studio.skin import COLORS
    view = studio[0] if isinstance(studio, tuple) else studio
    view.change_theme("apex")
    dark = {COLORS[key].lower() for key in ("bg_panel", "text", "text_dim", "border")}
    view.change_theme("silverstone")
    sheets = [child.styleSheet().lower() for child in view.findChildren(QWidget)]
    assert not [sheet for sheet in sheets if any(color in sheet for color in dark)]
    assert any(COLORS["text"].lower() in sheet for sheet in sheets)

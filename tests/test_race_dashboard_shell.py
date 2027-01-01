"""Race Engineer dashboard shell: accredited context only, navigation, themes, lifecycle."""
from pathlib import Path
import pytest

from tests.recordings import SAMPLES

FIXTURE = Path(__file__).parent / 'fixtures/lmu/baseline.svm'


@pytest.fixture
def pair(tmp_path):
    a, b = tmp_path / 'base.svm', tmp_path / 'candidate.svm'
    a.write_bytes(FIXTURE.read_bytes())
    b.write_bytes(FIXTURE.read_bytes().replace(b'RWSetting=4', b'RWSetting=5'))
    return a, b


@pytest.mark.parametrize('language', ['es-ES', 'en-US'])
def test_empty_states_cards_and_partial_track_source(tmp_path, pair, language):
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QCoreApplication, QEvent
    from stintoryx.setups.race_engineer import confirm_track
    from stintoryx.ui import i18n
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    app = QApplication.instance() or QApplication([])
    previous = i18n.current_language()
    i18n.set_current_language(language)
    view = RaceEngineerView(journal_path=tmp_path / 'trials.json')
    shell = view._shell
    try:
        assert shell._base_value.text() == shell._candidate_value.text() == shell._track_value.text() == '—'
        assert shell._base_hint.text() == i18n.tr('race.empty')
        view.load_setup(pair[0])
        assert shell._base_value.text() == view._base.name
        assert shell._base_hint.text() == view._base.car  # read from the SVM, not invented
        track, source = view._base.track_identity
        assert shell._track_value.text() == (track or i18n.tr('race.unknown_track'))
        assert shell._track_hint.text() == i18n.tr(f'race.source.{source}')
        assert source not in ('internal', 'user') and shell._track_hint.property('partial') == 'true'
        view.load_setup(pair[1], candidate=True)
        assert shell._candidate_value.text() == view._candidate.name
        view._base = confirm_track(view._base, 'Synthetic Ring')
        view._refresh()
        assert shell._track_value.text() == 'Synthetic Ring'
        assert shell._track_hint.text() == i18n.tr('race.source.user')
        assert shell._track_hint.property('partial') == 'false'
        view.load_setup(tmp_path / 'missing.svm')
        assert shell._base_value.text() == shell._candidate_value.text() == '—'
        view.load_setup(pair[0])
        view.set_folder(tmp_path)
        assert shell._base_value.text() == '—' and shell._track_value.text() == '—'
        assert not (tmp_path / 'trials.json').exists()
    finally:
        view.close()
        view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        i18n.set_current_language(previous)


@pytest.mark.parametrize('language', ['es-ES', 'en-US'])
def test_segmented_navigation_themes_sizes_and_shutdown(tmp_path, monkeypatch, language):
    from PySide6.QtWidgets import QApplication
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
    shell = page._shell
    try:
        buttons = shell.nav_buttons()
        assert [b.text() for b in buttons] == [page._pages.tabText(i) for i in range(page._pages.count())]
        assert not any(b.text().startswith(('race.', 'race_')) for b in buttons)  # translated, not keys
        assert not page._pages.tabBar().isVisible()
        window._group.button(0).click()
        for index, button in enumerate(buttons):
            button.click()
            assert page._pages.currentIndex() == index and button.isChecked()
        page._pages.setCurrentWidget(page._history_scroll)  # programmatic change keeps the row in sync
        assert buttons[page._pages.currentIndex()].isChecked()
        for theme in ('default', 'soft_light', 'cyberpunk'):
            apply_theme(app, theme)
            for width, height in ((900, 600), (1440, 940), (2560, 1440)):
                window.resize(width, height)
                app.processEvents()
                assert shell.width() <= page.width()
                for button in buttons:  # labels never clipped: the row reflows instead
                    assert button.width() >= button.sizeHint().width()
                for card, value in ((shell._base_card, shell._base_value),
                                    (shell._candidate_card, shell._candidate_value),
                                    (shell._track_card, shell._track_value)):
                    assert card.isVisible() and card.width() > 0
                    assert value.height() >= value.heightForWidth(value.width())
                assert not shell.grab().isNull()
                window._group.button(1).click()
                window._group.button(0).click()
                assert buttons[page._pages.currentIndex()].isChecked()
        assert not (tmp_path / 'trials.json').exists()
    finally:
        window.close()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        app.setStyleSheet(previous_sheet)
        i18n.set_current_language(previous_language)
    assert not isValid(shell)


@pytest.mark.parametrize('language', ['es-ES', 'en-US'])
def test_recording_identity_card_shows_only_declared_metadata(tmp_path, language):
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QCoreApplication, QEvent
    from stintoryx.ui import i18n
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    app = QApplication.instance() or QApplication([])
    previous = i18n.current_language()
    i18n.set_current_language(language)
    view = RaceEngineerView(journal_path=tmp_path / 'trials.json')
    shell = view._shell
    try:
        assert shell._recording_value.text() == '—'
        assert shell._recording_hint.text() == i18n.tr('race.telemetry.empty')
        full = {'car_name': 'Peugeot 9X8 #94:LM', 'car_class': 'Hyper', 'car_origin': 'VERIFIED',
                'circuit_id': 'Circuit de la Sarthe', 'circuit_origin': 'VERIFIED',
                'session_type': 'Practice', 'session_origin': 'VERIFIED'}
        view._telemetry.identity_changed.emit(full)
        assert shell._recording_value.text() == 'Circuit de la Sarthe'
        assert 'Peugeot 9X8 #94:LM (Hyper)' in shell._recording_hint.text()
        assert 'Practice' in shell._recording_hint.text()
        assert shell._recording_hint.property('partial') == 'false'
        assert i18n.tr('race.timeline.source_declared_car') in shell._recording_card.toolTip()
        # Not declared -> not shown, and flagged partial; never inferred from other fields.
        view._telemetry.identity_changed.emit(dict(full, car_origin='NOT_AVAILABLE'))
        assert 'Peugeot' not in shell._recording_hint.text()
        assert shell._recording_hint.property('partial') == 'true'
        view._telemetry.identity_changed.emit({'car_origin': 'NOT_AVAILABLE', 'circuit_origin': 'NOT_AVAILABLE'})
        assert shell._recording_value.text() == '—'
        assert shell._recording_hint.text() == i18n.tr('common.not_available')
        view._telemetry.identity_changed.emit(None)
        assert shell._recording_value.text() == '—'
    finally:
        view.close()
        view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        i18n.set_current_language(previous)


def test_recording_identity_real_sarthe_e2e_if_present(tmp_path):
    """Real LMU recording (read-only, SHA checked) feeds the header through the reader subprocess."""
    import hashlib, time
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QCoreApplication, QEvent
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    pytest.importorskip('duckdb')
    real = REAL_SARTHE
    if not real.is_file():
        pytest.skip('Real Sarthe recording not present')
    before = hashlib.sha256(real.read_bytes()).hexdigest()
    app = QApplication.instance() or QApplication([])
    view = RaceEngineerView(journal_path=tmp_path / 'trials.json')
    try:
        view._telemetry.load_file(real)
        end = time.monotonic() + 20
        while view._telemetry._process is not None and time.monotonic() < end:
            app.processEvents()
            time.sleep(.01)
        assert view._telemetry._process is None
        assert view._shell._recording_value.text() == 'Circuit de la Sarthe'
        view._telemetry.load_file(tmp_path / 'missing.duckdb')
        end = time.monotonic() + 20
        while view._telemetry._process is not None and time.monotonic() < end:
            app.processEvents()
            time.sleep(.01)
        assert view._shell._recording_value.text() == '—'  # failed read clears the identity
    finally:
        view._telemetry.stop()
        view.close()
        view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    assert hashlib.sha256(real.read_bytes()).hexdigest() == before


REAL_SARTHE = SAMPLES / 'Circuit de la Sarthe_P_2026-11-08T20_15_27Z.duckdb'


def _wait_reader(app, telemetry):
    import time
    end = time.monotonic() + 20
    while telemetry._process is not None and time.monotonic() < end:
        app.processEvents()
        time.sleep(.01)
    assert telemetry._process is None


@pytest.mark.parametrize('language', ['es-ES', 'en-US'])
def test_history_to_analyze_loads_exact_recording_and_replaces_stale_data(tmp_path, language):
    """Wave D e2e: Historial selection -> Analizar -> same file, identity, timeline; switching replaces all."""
    import hashlib
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QCoreApplication, QEvent
    from stintoryx.ui import i18n
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    from tests.test_race_duckdb import _build_lmu_multirate_recording
    pytest.importorskip('duckdb')
    if not REAL_SARTHE.is_file():
        pytest.skip('Real Sarthe recording not present')
    before = hashlib.sha256(REAL_SARTHE.read_bytes()).hexdigest()
    synthetic = _build_lmu_multirate_recording(tmp_path / 'fuji_synthetic.duckdb', float_noise=True)
    app = QApplication.instance() or QApplication([])
    previous = i18n.current_language()
    i18n.set_current_language(language)
    view = RaceEngineerView(journal_path=tmp_path / 'trials.json')
    history, telemetry, shell = view._session_panel, view._telemetry, view._shell
    loaded = []
    original_load = telemetry.load_file
    telemetry.load_file = lambda path: (loaded.append(Path(path)), original_load(path))[1]
    try:
        view.resize(1440, 940)
        view.show()
        assert history._real_sessions == []  # nothing scanned until the user chooses files
        history._custom_files = [REAL_SARTHE, synthetic]
        history._refresh_real_catalog()
        _wait_catalog(app, history)
        names = [s.file_name for s in history._real_sessions]
        assert names == [REAL_SARTHE.name, synthetic.name]
        for row, expected in ((0, REAL_SARTHE), (1, synthetic)):
            view._pages.setCurrentWidget(history)
            history._real_sessions_table.selectRow(row)
            app.processEvents()
            assert Path(history._selected_real_session.file_path) == expected.resolve()
            history._btn_analyze_session.click()
            assert view._pages.currentWidget() is view._telemetry_page and view._telemetry_page.stack.currentWidget() is telemetry
            _wait_reader(app, telemetry)
            assert loaded[-1] == expected.resolve()
            assert telemetry._filename == expected.name and expected.name in telemetry._status.text()
            if expected is REAL_SARTHE:
                assert shell._recording_value.text() == 'Circuit de la Sarthe'
                assert telemetry._timeline.plots and telemetry._event_nav._list.count() == 11
            else:
                # Synthetic Fuji recording: identity and events fully replaced, nothing stale.
                assert shell._recording_value.text() == 'Fuji Speedway'
                assert 'Sarthe' not in shell._recording_hint.text()
                assert telemetry._event_nav._list.count() != 11
                assert telemetry._lap_combo.count() >= 3
        assert [p.name for p in loaded] == [REAL_SARTHE.name, synthetic.name]
    finally:
        telemetry.stop()
        view.close()
        view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        i18n.set_current_language(previous)
    assert hashlib.sha256(REAL_SARTHE.read_bytes()).hexdigest() == before


def test_catalog_never_compares_on_missing_identity_or_time():
    """HOST fix: two undeclared circuits ('N/A' == 'N/A') or missing GPS spans never become eligible."""
    from stintoryx.sessions.race_catalog import RealLapInfo, RealSessionInfo, evaluate_comparison_eligibility
    from stintoryx.ui.i18n import tr
    na = tr('race_catalog.not_available')

    # Fixture migrated to the D1 contract (owner-approved): each side is a distinct recording
    # (own file SHA-256) whose lap is identified by lap_uid and verified; checks are unchanged.
    def session(circuit, layout, gps=(0.0, 90.0), sha='a' * 64):
        laps = [RealLapInfo(lap_number=1, complete_lap_verified=True, duration_s=90.0, distance_m=4500.0,
                            start_m=0.0, end_m=4500.0, gps_start_s=gps[0], gps_end_s=gps[1],
                            verification_status='verified', verification_note='',
                            lap_uid=f'{sha}:complete_lap:1:0-90000')]
        return RealSessionInfo(session_id=circuit, file_path='x', file_name='x.duckdb', file_size_bytes=1,
                               file_sha256=sha, circuit_id=circuit, track_layout=layout, car_name='c',
                               car_class='k', session_type='P', session_date='d', gps_duration_s=90.0,
                               complete_lap_count=1, partial_segment_count=0, laps=laps,
                               data_status='VERIFIED_READY', status_reason='', raw_metadata={})
    uid = lambda s: s.laps[0].lap_uid
    eligible = lambda a, b: evaluate_comparison_eligibility(a, uid(a), b, uid(b)).eligible
    other = 'b' * 64
    assert not eligible(session(na, na), session(na, na, sha=other))
    assert not eligible(session('Fuji', na), session('Fuji', na, sha=other))
    assert not eligible(session('Fuji', 'GP', (None, None)), session('Fuji', 'GP', sha=other))
    assert eligible(session('Fuji', 'GP'), session('Fuji', 'GP', sha=other))


def test_shell_compact_mode_keeps_values_and_hides_prose(tmp_path):
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QCoreApplication, QEvent
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    app = QApplication.instance() or QApplication([])
    view = RaceEngineerView(journal_path=tmp_path / 'trials.json')
    shell = view._shell
    try:
        view.show()
        view.resize(900, 600)
        app.processEvents()
        assert not shell._notice.isVisible() and not shell._base_hint.isVisible()
        assert shell._base_value.isVisible() and shell.toolTip() == shell._notice.text()
        view.resize(1440, 1200)
        app.processEvents()
        assert shell._notice.isVisible() and shell._base_hint.isVisible()
    finally:
        view.close()
        view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_primary_action_and_telemetry_compact_mode(tmp_path):
    """Analyze uses the house AccentButton; short windows fold telemetry prose into a tooltip."""
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QCoreApplication, QEvent
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    app = QApplication.instance() or QApplication([])
    view = RaceEngineerView(journal_path=tmp_path / 'trials.json')
    telemetry = view._telemetry
    try:
        assert view._session_panel._btn_analyze_session.objectName() == 'AccentButton'
        assert not view._session_panel._btn_analyze_session.styleSheet()
        view.show_telemetry()   # STINT-01: Telemetría = Vueltas | Stint
        view.show()
        view.resize(900, 600)
        app.processEvents()
        assert telemetry.height() < telemetry.COMPACT_HEIGHT
        assert not telemetry._notice.isVisible() and telemetry._notice.text() in telemetry._header.toolTip()
        view.resize(1440, 1300)
        app.processEvents()
        assert telemetry._notice.isVisible() and not telemetry._header.toolTip()
    finally:
        view.close()
        view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def _wait_catalog(app, panel, seconds=30):
    """RE-UX-02 A: the catalog is read asynchronously in a reader process."""
    import time
    end = time.monotonic() + seconds
    while panel.catalog_loading and time.monotonic() < end:
        app.processEvents()
        time.sleep(.01)
    assert not panel.catalog_loading

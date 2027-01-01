"""Offline UI integration uses only private temporary journals and synthetic data."""
import re

import pytest
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QCoreApplication, QEvent
from shiboken6 import isValid
from stintoryx.ui import i18n
from stintoryx.ui.widgets.race_engineer import RaceEngineerView


@pytest.fixture
def page(tmp_path):
    app = QApplication.instance() or QApplication([])
    original_language = i18n.current_language()
    view = RaceEngineerView(journal_path=tmp_path/'journal.json')
    yield view
    view.close(); view.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    assert not isValid(view)
    i18n.set_current_language(original_language)


def test_history_manual_save_reopen_and_no_implicit_write(page):
    panel = page._session_panel
    assert not page._journal.exists()
    panel._car.setText('Synthetic Car'); panel._track.setText('Synthetic Track')
    panel.create_session(); sid = panel._session_id
    assert panel.store.get_session(sid).car.origin == 'user'
    panel._lap_status.setCurrentIndex(2); panel._seconds.setValue(90.5); panel.add_lap()
    panel._lap_status.setCurrentIndex(1); panel.add_lap()
    panel._note.setText('<b>literal feedback</b>'); panel.add_note()
    panel.refresh()
    assert panel._laps.rowCount() == 2 and panel._notes.rowCount() == 1
    assert panel._laps.item(1,2).text() == '—'
    assert panel._notes.item(0,0).text() == '<b>literal feedback</b>'
    assert panel.store.list_laps(sid)[0].duration_s == 90.5
    assert not page._strategy._result


def test_history_errors_safe_and_previous_data_retained(page, monkeypatch):
    from stintoryx.sessions import HistoryError
    panel = page._session_panel; panel.create_session()
    before = page._journal.read_bytes()
    def fail(*args): raise HistoryError('PRIVATE_SYNTHETIC_ERROR')
    monkeypatch.setattr(panel.store, 'add_lap', fail)
    panel.add_lap()
    assert 'PRIVATE' not in panel._status.text()
    assert panel._status.text() == i18n.tr('race_history.error')
    assert page._journal.read_bytes() == before


def test_variability_updates_and_excludes_partial_laps(page):
    panel = page._session_panel; panel.create_session()
    assert i18n.tr('race_variability.insufficient_complete_laps_for_variability') in panel._variability.text()
    panel._lap_status.setCurrentIndex(2)
    for seconds in (100, 102, 104, 106):
        panel._seconds.setValue(seconds); panel.add_lap()
    assert '4.000' in panel._variability.text()
    assert '1, 2, 3, 4' in panel._variability.text()
    panel._lap_number.setValue(6);panel._lap_status.setCurrentIndex(1);panel.add_lap()
    assert i18n.tr('race_variability.record_number_gaps') in panel._variability.text()
    assert i18n.tr('race_variability.non_complete_laps_excluded') in panel._variability.text()
    panel.create_session()
    assert '4.000' not in panel._variability.text()


def setup_evidence_fixture(page):
    from pathlib import Path
    from dataclasses import replace
    from stintoryx.setups.race_engineer import read_setup
    from stintoryx.sessions import Session, Identity, LapRecord, new_id
    setup = read_setup(Path(__file__).parent/'fixtures/lmu/baseline.svm')
    page._base = setup
    page._candidate = replace(setup, digest='b'*64, parameters=tuple(
        replace(p,raw='5') if p.key == 'RWSetting' else p for p in setup.parameters))
    sessions = []
    for times in ((100,102),(99,101)):
        s = Session(new_id(),Identity(setup.car,'user'),Identity('Synthetic Track','user'))
        page._session_store.add_session(s); sessions.append(s)
        for n,t in enumerate(times,1):page._session_store.add_lap(LapRecord(s.session_id,n,'verified_complete',t))
    panel = page._setup_panel;panel.refresh()
    panel._base.setCurrentIndex(panel._base.findData(sessions[0].session_id))
    panel._candidate.setCurrentIndex(panel._candidate.findData(sessions[1].session_id))
    panel._symptom.setText('Synthetic symptom');panel._feedback.setText('Synthetic feedback')
    panel._association.setChecked(True);panel._conditions.setChecked(True)
    return panel,sessions


def test_setup_evidence_save_uses_same_journal_and_keeps_noncausal_notice(page):
    import json
    panel,sessions = setup_evidence_fixture(page)
    panel.evaluate()
    assert panel._evidence.comparison_available
    assert panel._evidence.median_delta_seconds == -1
    assert i18n.tr('race_setup.cautions') in panel._status.text()
    panel.save()
    assert panel._status.text() == i18n.tr('race_setup.saved')
    journal = json.loads(page._journal.read_text())
    assert not journal.get('session_history', {}).get('trials')          # ARCH-FIX-03: one journal writer
    raw = next(t for t in journal['trials'] if t.get('kind') == 'comparison')
    assert raw['baseline_session_id'] == sessions[0].session_id
    assert raw['candidate_setup_hash'] == 'b'*64
    assert len(page._session_store.list_trials(sessions[1].session_id)) == 1
    assert raw['changed_internal_keys'] == ['REARWING.RWSetting']


def test_setup_rejects_multiple_changes_and_stale_preview(page):
    from dataclasses import replace
    panel,sessions = setup_evidence_fixture(page);panel.evaluate()
    page._candidate = replace(page._candidate,parameters=tuple(
        replace(p,raw='21') if p.key == 'PressureSetting' else p for p in page._candidate.parameters))
    panel.save()
    assert not panel._save.isEnabled()
    assert panel._status.text() == i18n.tr('race_setup.blocked')
    assert page._session_store.list_trials(sessions[1].session_id) == ()


def test_setup_requires_explicit_association_conditions_and_matches_car(page):
    from dataclasses import replace
    panel,sessions = setup_evidence_fixture(page)
    panel._association.setChecked(False);panel.evaluate()
    assert panel._evidence is None
    panel._association.setChecked(True);panel._conditions.setChecked(False);panel.evaluate()
    assert not panel._evidence.comparison_available
    panel._conditions.setChecked(True)
    page._base = replace(page._base,car='Different Car');panel.evaluate()
    assert panel._evidence is None and not panel._save.isEnabled()


def test_setup_edit_clears_evidence_and_write_failure_is_safe(page,monkeypatch):
    from stintoryx.sessions import HistoryError
    panel,sessions = setup_evidence_fixture(page);panel.evaluate()
    panel._feedback.setText('Edited feedback')
    assert panel._evidence is None and not panel._save.isEnabled()
    before = page._journal.read_bytes()
    def fail(*args):raise HistoryError('PRIVATE_SYNTHETIC')
    monkeypatch.setattr(panel.store,'add_comparison',fail)
    panel.save()
    assert 'PRIVATE' not in panel._status.text()
    assert page._journal.read_bytes() == before


@pytest.mark.parametrize('language', ['es-ES','en-US'])
def test_radio_demo_explicit_silent_translated_and_repeatable(page, language, monkeypatch):
    import socket
    def forbidden(*args,**kwargs): raise AssertionError('External access is forbidden')
    monkeypatch.setattr(socket,'create_connection',forbidden)
    i18n.set_current_language(language)
    panel = page._radio_panel
    assert panel._table.rowCount() == 0
    for _ in range(2):
        panel.run_demo()
        assert panel._table.rowCount() == 4
        assert panel._table.item(0,2).text() == ('Bandera amarilla' if language == 'es-ES' else 'Yellow flag')
        assert panel._table.item(1,2).text() == i18n.tr('race_radio.no_output')
        assert panel._status.text() == i18n.tr('race_radio.summary').format(frames=4,decisions=2,silent=2)
    panel.clear()
    assert panel._table.rowCount() == 0
    assert not page._journal.exists()


@pytest.mark.parametrize('language', ['es-ES','en-US'])
def test_offline_navigation_themes_sizes_and_shutdown(tmp_path,monkeypatch,language):
    from PySide6.QtWidgets import QScrollArea
    from stintoryx.ui import appearance
    from stintoryx.ui.widgets import race_engineer
    from tests.shell_window import apply_theme, build_window
    app = QApplication.instance() or QApplication([])
    old_language=i18n.current_language();old_sheet=app.styleSheet()
    monkeypatch.setattr(appearance,'CONFIG_PATH',tmp_path/'appearance.json')
    monkeypatch.setattr(race_engineer,'JOURNAL_PATH',tmp_path/'journal.json')
    window = build_window(tmp_path,language)
    view=window.race
    panels=(view._session_panel,view._setup_panel,view._radio_panel)
    try:
        assert view._pages.count()==7   # RE-UX-UNIFY-01 six sections + PERFORMANCE-COACH-01 Entrenador
        if language=='en-US':
            assert not [t for p in panels for t in visible_texts(p) if SPANISH.search(t)]
        for theme in ('default','soft_light','cyberpunk'):
            apply_theme(app, theme)
            for size in ((900,600),(1440,940)):
                window.resize(*size)
                for panel in panels:
                    window._group.button(0).click()
                    view._pages.setCurrentWidget(panel);app.processEvents()
                    assert not panel.grab().isNull()
                    scroll=panel.findChild(QScrollArea)
                    if scroll and panel is not view._session_panel:   # its tables set the width in the classic shell
                        assert scroll.widget().width()<=scroll.viewport().width(), (type(panel).__name__,theme,size)
                        assert not scroll.widget().autoFillBackground()
                    window._group.button(window._stack.indexOf(window.pc)).click();app.processEvents()
                    assert window._stack.currentWidget() is window.pc
        assert not view._journal.exists()
    finally:
        window.close();window.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)
        i18n.set_current_language(old_language);app.setStyleSheet(old_sheet)
    assert all(not isValid(p) for p in panels)


@pytest.mark.parametrize('language', ['es-ES','en-US'])
def test_history_translated_and_empty_lifecycle(tmp_path, language):
    app = QApplication.instance() or QApplication([])
    original = i18n.current_language(); i18n.set_current_language(language)
    view = RaceEngineerView(journal_path=tmp_path/'j.json')
    try:
        view.resize(900,600);view.show();app.processEvents()
        view._pages.setCurrentWidget(view._history_scroll);app.processEvents()
        assert view._pages.tabText(6) == i18n.tr('race_nav.history')
        assert not view._session_panel._add_lap.isEnabled()
        assert not view._journal.exists()
    finally:
        view.close();view.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)
        i18n.set_current_language(original)


@pytest.mark.parametrize('language', ['es-ES', 'en-US'])
def test_provenance_fix01_circuit_card_never_attributes_inferred_identity_to_svm(page, tmp_path, language):
    """PROVENANCE-FIX-01: internal .svm circuit -> file; user-confirmed -> user; folder -> unverified; none -> N/A."""
    from pathlib import Path
    from stintoryx.setups.race_engineer import confirm_track
    i18n.set_current_language(language)
    fixture = (Path(__file__).parent / 'fixtures/lmu/baseline.svm').read_bytes()
    folder = tmp_path / 'Sarthe'  # a folder name is never evidence of the circuit
    folder.mkdir()
    plain = folder / 'plain.svm'
    plain.write_bytes(fixture)
    internal = folder / 'internal.svm'
    internal.write_bytes(fixture.replace(b'VehicleClassSetting="Synthetic_GT3 WEC2025"',
                                         b'VehicleClassSetting="Synthetic_GT3 WEC2025"\nTrackName="Synthetic Ring"', 1))
    card, shell = page._track, page._shell
    card.refresh()  # the `page` fixture builds the view before the language is set

    def card_state():
        return card._name.text(), card._values['circuit'].text(), card._values['origin'].text()
    absent = (i18n.tr('race_track.unknown_circuit'), i18n.tr('race_track.not_available'),
              i18n.tr('race_track.origin_none'))

    # 4. No accredited identity: NOT AVAILABLE everywhere in the card.
    assert card_state() == absent
    # 3. Folder-derived name: not attributed to the .svm; the shell keeps it as unverified.
    page.load_setup(plain)
    assert page._base.track_identity == ('Sarthe', 'folder')
    assert card_state() == absent
    assert shell._track_value.text() == 'Sarthe'
    assert shell._track_hint.text() == i18n.tr('race.source.folder') and shell._track_hint.property('partial') == 'true'
    # 2. User-confirmed name: attributed to the user (shell), never to the .svm content (card).
    page._base = confirm_track(page._base, 'User Ring')
    page._refresh()
    assert card_state() == absent
    assert shell._track_value.text() == 'User Ring'
    assert shell._track_hint.text() == i18n.tr('race.source.user') and shell._track_hint.property('partial') == 'false'
    # 1. Circuit written inside the .svm: declared by the file.
    page.load_setup(internal)
    assert page._base.track_identity == ('Synthetic Ring', 'internal')
    assert card_state() == ('Synthetic Ring', i18n.tr('race_track.svm_only'), i18n.tr('race_track.origin_svm_file'))
    assert shell._track_hint.text() == i18n.tr('race.source.internal')
    # Clearing the folder clears the card again.
    page.set_folder(tmp_path)
    assert card_state() == absent


def test_re_track01_recorded_path_is_mounted_and_fed_by_the_telemetry_timeline(page, tmp_path):
    """RE-TRACK-01: the path view sits with the instruments on Analyze and reads the same reader output."""
    import time
    from tests.test_race_duckdb import _add_gps, _build_lmu_multirate_recording
    pytest.importorskip('duckdb')
    app = QApplication.instance()
    track_view, telemetry, shell = page._track_view, page._telemetry, page._shell
    assert track_view in shell._instrument_widgets
    assert track_view._timeline is telemetry._timeline
    page.show()
    page.show_telemetry()
    page.resize(2560, 1440)
    app.processEvents()
    assert shell._instrument_row.isVisible() and track_view.canvas.isVisible()
    path = _add_gps(_build_lmu_multirate_recording(tmp_path / 'gps_SYNTHETIC.duckdb', float_noise=True))
    telemetry.load_file(path)
    end = time.monotonic() + 30
    while telemetry._process is not None and time.monotonic() < end:
        app.processEvents(); time.sleep(.01)
    assert track_view.ready and track_view.track['timed'] and track_view.track['valid_count'] == 121
    page.resize(1440, 940)  # compact: summary plus window access, no hidden functionality
    app.processEvents()
    assert not track_view.canvas.isVisible() and track_view._open.isVisible()
    page._pages.setCurrentWidget(page._history_scroll)
    app.processEvents()
    assert not shell._instrument_row.isVisible()


def test_perf02_b1_hover_cursor_lifecycle_with_path_and_instruments(page, tmp_path):
    """B1 + A: hover follows the mouse, leaving restores the selection; curves stay cached."""
    import time
    from PySide6.QtCore import QEvent as QE, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from tests.test_race_duckdb import _add_gps, _build_lmu_multirate_recording
    pytest.importorskip('duckdb')
    app = QApplication.instance()
    track_view, telemetry, vehicle = page._track_view, page._telemetry, page._vehicle
    page.show()
    page.show_telemetry()
    page.resize(2560, 1440)
    app.processEvents()
    telemetry.load_file(_add_gps(_build_lmu_multirate_recording(tmp_path / 'gps_SYNTHETIC.duckdb', float_noise=True)))
    end = time.monotonic() + 30
    while telemetry._process is not None and time.monotonic() < end:
        app.processEvents(); time.sleep(.01)
    timeline = telemetry._timeline
    model, plot = timeline.model, timeline.plots[0]
    assert track_view.ready and track_view.track['timed']

    def settle(timeout=5.0):
        """Bounded wait on a verifiable condition: plot sizes unchanged over 3 event-loop passes and
        every curve layer built for the current size (the real app QSS can take extra layout passes)."""
        def built(p):
            dpr = p.devicePixelRatioF()
            layer = p._curve[1] if p._curve else None
            return layer is not None and (layer.width(), layer.height()) == (round(p.width() * dpr),
                                                                             round(p.height() * dpr))
        end, last, stable = time.monotonic() + timeout, None, 0
        while time.monotonic() < end and stable < 3:
            app.processEvents()
            sizes = [(p.width(), p.height()) for p in timeline.plots]
            stable = stable + 1 if sizes == last and all(built(p) for p in timeline.plots) else 0
            last = sizes
        assert stable >= 3, 'plot geometry or curve layers never settled'
        return last
    sizes = settle()

    def hover(frac):
        box = plot._box()
        point = QPointF(box.left() + box.width() * frac, plot.height() / 2)
        QApplication.sendEvent(plot, QMouseEvent(QE.MouseMove, point, plot.mapToGlobal(point),
                                                 Qt.NoButton, Qt.NoButton, Qt.NoModifier))
        app.processEvents()

    def leave():
        QApplication.sendEvent(plot, QE(QE.Leave))
        app.processEvents()
    layers = [p._curve[1] for p in timeline.plots]
    assert layers and all(layer is not None for layer in layers)

    def same_layers():  # identity: no curve layer was rebuilt
        return all(p._curve[1] is layer for p, layer in zip(timeline.plots, layers))
    hover(0.4)
    assert model.cursor is not None and track_view.marker() is not None and vehicle.state()['values']
    leave()                                      # no selection: cursor, marker and readings go away
    assert model.cursor is None and track_view.marker() is None and not vehicle.state()['values']
    sample = track_view.track['segments'][0]['points'][60]
    track_view.select_point(*sample)             # explicit selection on the path
    selected = model.cursor
    assert selected is not None and track_view.marker()['index'] == 60
    hover(0.9)
    assert model.cursor != selected and track_view.marker()['index'] != 60
    leave()
    assert model.cursor == selected and track_view.marker()['index'] == 60
    assert same_layers()                         # hover, leave and selection never rebuilt a curve
    hover(0.2)
    page._pages.setCurrentWidget(page._history_scroll)   # tab switch while hovering
    app.processEvents()
    assert model.cursor == selected
    page.show_telemetry()
    assert settle() == sizes                     # same geometry once settled again ...
    assert same_layers()                         # ... so the cached layers are reused, not rebuilt


def test_aud02_hidden_or_minimized_load_completes_and_explicit_cancel_still_works(page, tmp_path):
    """AUD-02: changing page or hiding the window keeps a read alive; stop() and close still cancel it."""
    import time
    from tests.test_race_duckdb import _add_gps, _build_lmu_multirate_recording
    pytest.importorskip('duckdb')
    app = QApplication.instance()
    telemetry, track_view = page._telemetry, page._track_view
    path = _add_gps(_build_lmu_multirate_recording(tmp_path / 'gps_SYNTHETIC.duckdb', float_noise=True))
    page.show()
    page.resize(2560, 1440)
    page.show_telemetry()
    app.processEvents()

    def wait_idle():
        end = time.monotonic() + 30
        while telemetry._process is not None and time.monotonic() < end:
            app.processEvents(); time.sleep(.01)
        assert telemetry._process is None

    def loaded():
        return (telemetry._status.text() != i18n.tr('race.telemetry.cancelled')
                and len(telemetry._timeline.plots) > 0 and track_view.ready)

    for hide, restore in ((lambda: page._pages.setCurrentWidget(page._history_scroll),    # page change
                           lambda: page.show_telemetry()),
                          (page.hide, page.show)):                                       # window hidden
        telemetry.load_file(path)
        hide()
        app.processEvents()
        assert telemetry._process is not None    # still reading while hidden
        wait_idle()
        assert loaded()
        restore()
        app.processEvents()
        assert telemetry._timeline.isVisible() and telemetry._event_detail.isVisible()
        assert len(telemetry._timeline.plots) > 0 and track_view.marker() is None  # no stale cursor

    telemetry.load_file(path)                    # explicit cancellation
    process = telemetry._process
    assert process is not None
    telemetry.stop()
    assert telemetry._process is None and telemetry._status.text() == i18n.tr('race.telemetry.cancelled')
    end = time.monotonic() + 1.0
    while time.monotonic() < end:
        app.processEvents(); time.sleep(.01)
    assert len(telemetry._timeline.plots) == 0 and not track_view.ready   # no late result applied

    telemetry.load_file(path)                    # close cleans up the helper
    assert telemetry._process is not None
    page.close()
    assert telemetry._process is None


SPANISH = re.compile(r"[áéíóúñÁÉÍÓÚÑ¿¡]|\b(Ajustes|Inicio|Apariencia|Enviar|Limpiar|Cancelar|"
                     r"Confirmar|Tema|Densidad|Buscar|Elegir|Restablecer|Exportar|Importar|"
                     r"Herramientas|Sistema|Actividad|Rendimiento|Voz|Abrir)\b")


def visible_texts(root) -> list[str]:
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QAbstractButton, QComboBox, QGroupBox, QLabel, QLineEdit, QListWidget, QWidget
    texts: list[str] = []
    for w in root.findChildren(QWidget):
        if isinstance(w, QLabel):
            texts.append(w.text())
        elif isinstance(w, QAbstractButton):
            texts.append(w.text())
        elif isinstance(w, QGroupBox):
            texts.append(w.title())
        elif isinstance(w, QLineEdit):
            texts.append(w.placeholderText())
        if isinstance(w, QListWidget):
            texts += [w.item(i).text() for i in range(w.count())]
            texts += [w.item(i).toolTip() for i in range(w.count())]
        if isinstance(w, QComboBox):
            texts += [w.itemText(i) for i in range(w.count())]
        texts.append(w.toolTip())
        texts.append(w.accessibleName())
    for action in root.findChildren(QAction):
        texts.append(action.text())
    return [t for t in texts if t and t.strip()]

"""RE-UX-02 B/C: Compare A/B screen. Positive cases use SYNTHETIC FIXTURES only."""
import time

import pytest

from tests.test_race_lap_compare import fixture


def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _wait(app, predicate, seconds=30):
    end = time.monotonic() + seconds
    while not predicate() and time.monotonic() < end:
        app.processEvents()
        time.sleep(.01)
    assert predicate()


def _panel():
    from stintoryx.ui.widgets.race_compare_panel import RaceComparePanel
    _app()
    return RaceComparePanel()


def _close(widget):
    from PySide6.QtCore import QCoreApplication, QEvent
    widget.close()
    widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_empty_state_is_explicit_and_blocked():
    from stintoryx.ui import i18n
    panel = _panel()
    try:
        assert panel._combo['a'].count() == 1 and not panel._run.isEnabled()
        assert panel._banner.property('state') == 'blocked'
        assert panel._banner.text().startswith(i18n.tr('race_catalog.compare_disabled_general').split('{')[0][:12])
        assert not panel._results.isVisibleTo(panel)
    finally:
        _close(panel)


def _uid(session, number):
    """D1: the panel selects by lap_uid; tests name laps by their number."""
    matches = [lap.lap_uid for lap in session.laps if lap.lap_number == number]
    assert len(matches) == 1
    return matches[0]


@pytest.mark.parametrize('language', ['es-ES', 'en-US'])
def test_full_comparison_renders_table_kpis_and_charts(tmp_path, language):
    from stintoryx.ui import i18n
    previous = i18n.current_language()
    i18n.set_current_language(language)
    app = _app()
    session = fixture(tmp_path, 'fuji_SYNTHETIC.duckdb')
    panel = _panel()
    try:
        panel.set_sessions([session])
        assert panel._combo['a'].count() == 3  # placeholder + two verified laps
        assert panel.select('a', _uid(session, 1)) and panel.select('b', _uid(session, 2))
        assert panel._banner.property('state') == 'eligible' and panel._run.isEnabled()
        ready = []
        panel.comparison_ready.connect(ready.append)
        panel._run.click()
        assert panel._reader.running and panel._cancel.isVisibleTo(panel)
        _wait(app, lambda: ready)
        result = ready[0]
        assert panel._results.isVisibleTo(panel) and panel._table.rowCount() == len(result['rows'])
        assert panel._kpi['delta'][0].text() == f"{result['b_minus_a_s']:+.3f} s"
        assert panel._table.item(0, 5).text() == i18n.tr('race_compare.src_lmu_lap_time')
        assert len(panel._speed_chart._series) == 2 and len(panel._delta_chart._series) == 1
        assert not panel._speed_chart.grab().isNull()
        assert panel._status.text() == i18n.tr('race_compare.status_ready')
    finally:
        _close(panel)
        i18n.set_current_language(previous)


def test_selection_change_cancels_read_and_ignores_late_answers(tmp_path):
    from stintoryx.ui import i18n
    app = _app()
    session = fixture(tmp_path, 'fuji_SYNTHETIC.duckdb')
    panel = _panel()
    try:
        panel.set_sessions([session])
        panel.select('a', _uid(session, 1))
        panel.select('b', _uid(session, 2))
        panel.run()
        old_request = panel._request
        panel.select('b', _uid(session, 1))  # same lap now: blocked, read in flight dropped
        assert not panel._reader.running and panel.result is None
        assert panel._banner.text() == i18n.tr('race_compare.same_lap') and not panel._run.isEnabled()
        panel._on_read(old_request, [{'type': 'lap', 'index': 0}, {'type': 'lap', 'index': 1}])
        assert panel.result is None and not panel._results.isVisibleTo(panel)
        # A finished result becomes obsolete as soon as the pair changes.
        panel.select('b', _uid(session, 2))
        panel.run()
        _wait(app, lambda: panel.result is not None)
        panel.select('a', _uid(session, 2))
        assert panel.result is None and panel._status.text() == i18n.tr('race_compare.outdated')
    finally:
        _close(panel)


def test_file_modified_after_cataloguing_is_reported_not_compared(tmp_path):
    from stintoryx.ui import i18n
    app = _app()
    session = fixture(tmp_path, 'fuji_SYNTHETIC.duckdb')
    panel = _panel()
    try:
        panel.set_sessions([session])
        panel.select('a', _uid(session, 1))
        panel.select('b', _uid(session, 2))
        with open(session.file_path, 'ab') as stream:
            stream.write(b'\0')
        panel.run()
        _wait(app, lambda: not panel._reader.running)
        assert panel.result is None and panel._banner.property('state') == 'error'
        assert panel._banner.text() == i18n.tr('race_compare.error_file_changed')
    finally:
        _close(panel)


@pytest.mark.parametrize('language', ['es-ES', 'en-US'])
def test_history_compare_navigation_end_to_end(tmp_path, language):
    from PySide6.QtWidgets import QScrollArea
    from stintoryx.ui import i18n
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    previous = i18n.current_language()
    i18n.set_current_language(language)
    app = _app()
    session = fixture(tmp_path, 'fuji_SYNTHETIC.duckdb')
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    history = view._session_panel
    try:
        view.resize(900, 600)
        view.show()
        view._pages.setCurrentWidget(history)
        history._custom_files = [type(tmp_path)(session.file_path)]
        history._refresh_real_catalog()
        _wait(app, lambda: not history.catalog_loading)
        assert history._kpi['complete'].text() == '2' and history._btn_compare_session.isEnabled()
        history._btn_compare_session.click()
        compare = history.compare_panel
        assert history._views.currentWidget() is compare and history._subnav.button(1).isChecked()
        assert compare.selected('a').lap_number == 1 and compare.selected('b').lap_number == 2
        compare._run.click()
        _wait(app, lambda: compare.result is not None)
        app.processEvents()
        scroll = compare.findChild(QScrollArea)
        assert scroll.widget().width() <= scroll.viewport().width()  # no horizontal overflow at 900x600
        history._subnav.button(0).click()
        assert history._views.currentIndex() == 0
    finally:
        _close(view)
        i18n.set_current_language(previous)

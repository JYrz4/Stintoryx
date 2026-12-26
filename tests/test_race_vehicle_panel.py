"""RE-VIS-03: vehicle instrumentation panel (synthetic timeline contract; real data in dashboard tests)."""
import pytest

from tests.test_race_visual_context import FULL


def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _timeline_payload():
    times = [1000.0 + i * 0.01 for i in range(201)]
    return {
        'status': 'ready', 'reason_code': 'reference_continuous',
        'reference': {'name': 'GPS Time', 'hz': 100, 't0': times[0], 't_end': times[-1], 'continuity': 'continuous'},
        'channels': [
            {'name': 'Ground Speed', 'unit': 'km/h', 'plotted': True, 'status': 'reconstructed', 'hz': 100,
             'phase_uncertainty_s': 0.01, 'times': times, 'values': [100.0 + i for i in range(201)]},
            {'name': 'Throttle Pos', 'unit': '%', 'plotted': True, 'status': 'reconstructed', 'hz': 100,
             'phase_uncertainty_s': 0.01, 'times': times, 'values': [50.0] * 201},
            {'name': 'Engine RPM', 'unit': 'RPM', 'plotted': True, 'status': 'not_alignable', 'reason_code': 'metadata'},
        ],
        'events': [{'name': 'Gear', 'status': 'measured', 'times': [1000.0, 1001.0], 'values': [3, 4]}],
    }


def _panel():
    from stintoryx.ui.widgets.race_timeline import TimelineView
    from stintoryx.ui.widgets.race_vehicle_panel import RaceVehiclePanel
    _app()
    timeline, panel = TimelineView(), RaceVehiclePanel()
    panel.bind_timeline(timeline)
    return timeline, panel


def _close(*widgets):
    from PySide6.QtCore import QCoreApplication, QEvent
    for w in widgets:
        w.close()
        w.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


@pytest.mark.parametrize('language', ['es-ES', 'en-US'])
def test_empty_partial_and_live_states(language):
    from stintoryx.ui import i18n
    previous = i18n.current_language()
    i18n.set_current_language(language)
    timeline, panel = _panel()
    try:
        assert panel._empty.text() == i18n.tr('race_vehicle.empty_no_recording')
        assert not panel._gauges.isVisibleTo(panel) and panel._speed.value is None
        panel.set_metadata(FULL)  # recording without accredited common axis
        assert panel._empty.text() == i18n.tr('race_vehicle.empty_no_timeline')
        assert panel._car.text() == 'Car X' and 'GT3' in panel._identity.text()
        assert timeline.load(_timeline_payload())
        assert panel._empty.text() == i18n.tr('race_vehicle.empty_no_cursor')
        assert panel._gauges.isVisibleTo(panel) and panel._speed.value is None
        timeline.model.set_cursor(1001.005)
        assert panel._speed.value == 200.0  # last real sample (t=1001.00), not interpolated
        assert panel._gear.text() == '4' and panel._throttle.value == 50.0
        assert panel._rpm.value is None  # not alignable: no value shown
        assert i18n.tr('race_vehicle.status_partial') in panel._rpm.toolTip()
        assert i18n.tr('race_vehicle.status_reconstructed') in panel._speed.toolTip()
        assert '1.005' in panel._time.text() and not panel._empty.isVisibleTo(panel)
        groups = i18n.tr('race_vehicle.group_tyres')
        assert groups in panel._channels.text()
        panel.set_compact(True)
        assert not panel._gauges.isVisibleTo(panel) and '200 km/h' in panel._compact_line.text()
        timeline.clear()
        assert panel._speed.value is None and panel._empty.text() == i18n.tr('race_vehicle.empty_no_timeline')
    finally:
        _close(timeline, panel)
        i18n.set_current_language(previous)


def test_language_and_theme_changes_refresh_live():
    from stintoryx.ui import i18n
    from stintoryx.ui.theme import COLORS
    previous, saved = i18n.current_language(), dict(COLORS)
    timeline, panel = _panel()
    try:
        i18n.set_current_language('es-ES')
        panel.refresh()
        es = panel._title.text()
        i18n.set_current_language('en-US')
        panel.refresh()
        assert panel._title.text() != es and panel._title.text() == i18n.tr('race_vehicle.title').upper()
        panel.resize(900, 300)
        timeline.load(_timeline_payload())
        timeline.model.set_cursor(1000.5)
        before = panel._speed.grab().toImage()
        COLORS['accent'] = '#ff00ff'  # gauges read theme colours at paint time
        after = panel._speed.grab().toImage()
        assert before != after
    finally:
        COLORS.clear()
        COLORS.update(saved)
        _close(timeline, panel)
        i18n.set_current_language(previous)

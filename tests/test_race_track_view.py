"""RE-TRACK-01: recorded-path view. Synthetic payloads check behaviour; Sarthe is real LMU data."""

from tests.recordings import SARTHE
import hashlib
import time
from pathlib import Path

import pytest

from tests.test_race_spatial_track import line, spatial
from tests.test_race_vehicle_panel import _timeline_payload

REAL_SARTHE = SARTHE


def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _bound_view():
    from stintoryx.ui.widgets.race_timeline import TimelineView
    from stintoryx.ui.widgets.race_track_view import RaceTrackView
    _app()
    timeline, view = TimelineView(), RaceTrackView()
    view.bind_timeline(timeline)
    view.resize(600, 500)
    view.show()
    return timeline, view


def _close(*widgets):
    from PySide6.QtCore import QCoreApplication, QEvent
    for w in widgets:
        w.close()
        w.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def _click(canvas, point):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QMouseEvent
    for kind in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease):
        event = QMouseEvent(kind, point, canvas.mapToGlobal(point), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        (canvas.mousePressEvent if kind == QEvent.MouseButtonPress else canvas.mouseReleaseEvent)(event)


def _timed_payload():
    payload = _timeline_payload()  # GPS Time 1000.00..1002.00 at 100 Hz (SYNTHETIC)
    payload['spatial'] = spatial(line(21, 10.0), times=[1000.0 + k * 0.1 for k in range(21)])
    return payload


@pytest.mark.parametrize('language', ['es-ES', 'en-US'])
def test_states_without_data_and_without_positions(language):
    from stintoryx.ui import i18n
    previous = i18n.current_language()
    i18n.set_current_language(language)
    timeline, view = _bound_view()
    try:
        assert not view.ready and view._summary.text() == i18n.tr('race_track_view.empty_no_recording')
        assert not view._zoom_in.isEnabled() and not view._open.isVisible()
        payload = _timeline_payload()
        payload['spatial'] = {'status': 'unavailable', 'reason_code': 'absent'}
        timeline.load(payload)
        assert view._summary.text() == i18n.tr('race_track_view.reason_absent')
        assert view.marker() is None and not view.canvas.grab().isNull()
        timeline.clear()
        view.reload()
        assert view._summary.text() == i18n.tr('race_track_view.empty_no_recording')
    finally:
        _close(timeline, view)
        i18n.set_current_language(previous)


def test_untimed_path_has_no_marker_and_clicks_never_move_the_cursor():
    from stintoryx.ui import i18n
    timeline, view = _bound_view()
    try:
        payload = _timeline_payload()
        payload['spatial'] = spatial(line(21, 10.0))  # no reference ticks attached
        timeline.load(payload)
        assert view.ready and not view.track['timed']
        assert i18n.tr('race_track_view.time_reason_reference_unavailable') in view._time.text()
        timeline.model.set_cursor(1001.0)
        assert view.marker() is None
        canvas = view.canvas
        _click(canvas, canvas.to_screen(*view.track['segments'][0]['points'][5]))
        assert view._selected['index'] == 5 and view._selected['time'] is None
        assert timeline.model.cursor == 1001.0  # untouched: no time link to follow
    finally:
        _close(timeline, view)


def test_timed_marker_follows_cursor_and_click_selects_time():
    timeline, view = _bound_view()
    try:
        timeline.load(_timed_payload())
        assert view.ready and view.track['timed']
        timeline.model.set_cursor(1000.55)
        marker = view.marker()
        assert marker['index'] == 5 and marker['sample_time'] == pytest.approx(1000.5)
        assert '1000.500' in view._time.text()
        canvas = view.canvas
        target = view.track['xy_by_index'][12]
        _click(canvas, canvas.to_screen(*target))
        assert timeline.model.cursor == pytest.approx(1001.2)  # shared cursor moved to that real tick
        assert view.marker()['index'] == 12
    finally:
        _close(timeline, view)


def test_zoom_pan_fit_keep_geometry_consistent():
    from PySide6.QtCore import QPointF
    timeline, view = _bound_view()
    try:
        timeline.load(_timed_payload())
        canvas = view.canvas
        anchor = canvas.to_screen(*view.track['xy_by_index'][3])
        canvas.zoom_by(2.0, anchor)
        assert canvas.zoom == pytest.approx(2.0)
        moved = canvas.to_screen(*view.track['xy_by_index'][3])
        assert abs(moved.x() - anchor.x()) < 1e-6 and abs(moved.y() - anchor.y()) < 1e-6
        world = canvas.to_world(QPointF(120, 80))
        assert canvas.to_screen(*world).x() == pytest.approx(120) and canvas.to_screen(*world).y() == pytest.approx(80)
        canvas.pan += QPointF(30, -20)
        assert canvas.to_screen(*view.track['xy_by_index'][3]).x() == pytest.approx(anchor.x() + 30)
        view._fit.click()
        assert canvas.zoom == 1.0 and canvas.pan == QPointF(0, 0)
        canvas.zoom_by(0.1)
        assert canvas.zoom == 1.0  # never smaller than the fitted path
    finally:
        _close(timeline, view)


@pytest.mark.parametrize('theme', ['soft_light', 'cyberpunk'])
def test_themes_compact_and_window(theme):
    from PySide6.QtGui import QColor
    from stintoryx.ui.appearance import palette
    from stintoryx.ui.theme import COLORS
    saved = dict(COLORS)
    COLORS.update(palette(theme, {}))
    timeline, view = _bound_view()
    try:
        timeline.load(_timed_payload())
        image = view.canvas.grab().toImage()
        accent = QColor(COLORS['accent'])
        assert any(image.pixelColor(x, y) == accent for x in range(0, image.width(), 2)
                   for y in range(0, image.height(), 2))  # path drawn in the theme accent
        view.set_compact(True)
        assert not view.canvas.isVisibleTo(view) and view._open.isVisibleTo(view)
        view._open.click()
        assert view._window.isVisible() and len(view._canvases) == 2
        assert not view._canvases[1].grab().isNull()
    finally:
        COLORS.clear()
        COLORS.update(saved)
        _close(timeline, view)


def test_real_recording_in_race_engineer_and_switch_without_stale_path(tmp_path):
    from PySide6.QtCore import QCoreApplication, QEvent
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    from tests.test_race_duckdb import _build_lmu_multirate_recording
    pytest.importorskip('duckdb')
    if not REAL_SARTHE.is_file():
        pytest.skip('Real Sarthe recording not present')
    before = hashlib.sha256(REAL_SARTHE.read_bytes()).hexdigest()
    no_gps = _build_lmu_multirate_recording(tmp_path / 'no_gps_SYNTHETIC.duckdb', float_noise=True)
    app = _app()
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    telemetry, track_view = view._telemetry, view._track_view

    def load(path):
        telemetry.load_file(path)
        end = time.monotonic() + 30
        while telemetry._process is not None and time.monotonic() < end:
            app.processEvents()
            time.sleep(.01)
        assert telemetry._process is None
    try:
        view.resize(2560, 1440)
        view.show()
        view.show_telemetry()
        load(REAL_SARTHE)
        assert track_view.ready and track_view.track['valid_count'] == 964 and track_view.track['timed']
        telemetry._event_nav._list.setCurrentRow(3)  # real braking event moves the shared cursor
        app.processEvents()
        marker = track_view.marker()
        assert marker is not None and marker['age_s'] <= 0.1 + 1e-9
        load(no_gps)
        assert not track_view.ready and track_view.marker() is None
        assert track_view.track['reason_code'] == 'absent'
    finally:
        telemetry.stop()
        view.close()
        view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    assert hashlib.sha256(REAL_SARTHE.read_bytes()).hexdigest() == before


def test_compact_summary_is_one_short_line_with_full_tooltip():
    from stintoryx.ui import i18n
    timeline, view = _bound_view()
    try:
        timeline.load(_timed_payload())
        view.set_compact(True)
        assert view._summary.text() == i18n.tr('race_track_view.summary_compact').format(
            length=f"{view.track['length_m']:.0f}", segments=1)
        assert i18n.tr('race_track_view.provenance') in view._summary.toolTip()
        view.set_compact(False)
        assert view._summary.toolTip() == '' and str(view.track['valid_count']) in view._summary.text()
    finally:
        _close(timeline, view)


def _near(c, ref, tol=90):
    return abs(c.red() - ref.red()) + abs(c.green() - ref.green()) + abs(c.blue() - ref.blue()) < tol


def _has_colour(image, point, colour, radius=2):
    x0, y0 = round(point.x()), round(point.y())
    return any(_near(image.pixelColor(x, y), colour)
               for x in range(x0 - radius, x0 + radius + 1) for y in range(y0 - radius, y0 + radius + 1)
               if 0 <= x < image.width() and 0 <= y < image.height())


def test_perf02_qt_transform_equals_to_screen_and_path_is_drawn_on_it():
    import math
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QColor
    from stintoryx.ui.theme import COLORS
    timeline, view = _bound_view()
    try:
        payload = _timeline_payload()
        pts = [(k * 6.0, 40.0 * math.sin(k / 5.0)) for k in range(60)]  # SYNTHETIC curved path
        payload['spatial'] = spatial(pts)
        timeline.load(payload)
        canvas, accent = view.canvas, QColor(COLORS['accent'])
        world = view.track['segments'][0]['points']
        for zoom, pan in ((1.0, QPointF(0, 0)), (3.0, QPointF(40, -25))):
            canvas.fit()
            canvas.zoom_by(zoom)
            canvas.pan = pan
            t = canvas.transform()
            for x, y in world:
                mapped, expected = t.map(QPointF(x, y)), canvas.to_screen(x, y)
                assert abs(mapped.x() - expected.x()) < 1e-6 and abs(mapped.y() - expected.y()) < 1e-6
            image = canvas.grab().toImage()
            inside = [canvas.to_screen(x, y) for x, y in world[5:-5]]
            inside = [p for p in inside if 15 < p.x() < image.width() - 15 and 15 < p.y() < image.height() - 30]
            assert inside and all(_has_colour(image, p, accent) for p in inside)
    finally:
        _close(timeline, view)


def test_perf02_gaps_stay_open_and_geometry_is_built_once_per_track():
    from PySide6.QtGui import QColor
    from stintoryx.ui.theme import COLORS
    timeline, view = _bound_view()
    try:
        payload = _timeline_payload()
        pts = line(21, 10.0)
        pts[10] = None                              # invalid sample: two segments, gap never bridged
        payload['spatial'] = spatial(pts)
        timeline.load(payload)
        assert len(view.track['segments']) == 2
        polygons = view.polygons()
        image = view.canvas.grab().toImage()
        assert view.polygons() is polygons and [len(p) for p in polygons] == [10, 10]
        first, second = (s['points'] for s in view.track['segments'])  # frame centred on the mean
        gap = view.canvas.to_screen((first[-1][0] + second[0][0]) / 2, (first[-1][1] + second[0][1]) / 2)
        for name in ('accent', 'ok'):
            assert not _has_colour(image, gap, QColor(COLORS[name]), radius=1)
        assert _has_colour(image, view.canvas.to_screen(*first[4]), QColor(COLORS['accent']))
        view.open_window()
        view._canvases[1].grab()
        assert view.polygons() is polygons          # shared by the separate window
        timeline.load(_timed_payload())
        assert view.polygons() is not polygons      # new recording: geometry rebuilt
    finally:
        _close(timeline, view)


def test_perf02_canvas_repaints_only_when_the_marker_changes_sample():
    timeline, view = _bound_view()
    calls = []
    try:
        timeline.load(_timed_payload())
        view.canvas.update = lambda *a: calls.append(1)
        timeline.model.set_cursor(1000.51)
        assert len(calls) == 1 and view.marker()['index'] == 5
        timeline.model.set_cursor(1000.55)          # same real sample: label refreshes, canvas does not
        timeline.model.set_cursor(1000.58)
        assert len(calls) == 1 and '1000.500' in view._time.text()
        timeline.model.set_cursor(1000.61)          # next sample
        assert len(calls) == 2 and view.marker()['index'] == 6
        timeline.model.set_cursor(None)
        assert len(calls) == 3 and view.marker() is None
    finally:
        view.canvas.__dict__.pop('update', None)
        _close(timeline, view)

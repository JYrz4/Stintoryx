"""TRACK-VIS-02: the recorded path coloured by recorded channel samples, the timeline's stretch highlighted and fitted,
and the map's hover driving the timeline's hover cursor. SYNTHETIC payloads (GPS Time 1000.0-1002.0, positions at
10 Hz). Planar coordinates are relative to the recording's mean position (stintoryx.tracks.race_spatial_track)."""
import os

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.tracks import race_track_analysis as ta  # noqa: E402
from stintoryx.tracks.race_spatial_track import build_track  # noqa: E402
from tests.test_race_spatial_track import line, spatial  # noqa: E402
from tests.test_race_track_view import _bound_view, _close, _timed_payload  # noqa: E402

TIMES = [1000.0 + k * 0.1 for k in range(21)]


def _track(points=None, times=TIMES):
    return build_track(spatial(points or line(21, 10.0), times=times))


def _channels():
    from tests.test_race_vehicle_panel import _timeline_payload
    return {c['name']: ta.sc.Channel(c['times'], c['values'], c['hz']) for c in _timeline_payload()['channels']
            if c['status'] == 'reconstructed'}


def _wait():
    from PySide6.QtTest import QTest
    QTest.qWait(250)


def _xy(view, index):
    return view.track['xy_by_index'][index]


# ------------------------------------------------------------------ core: recorded samples only
def test_colours_are_the_channel_sample_at_each_positions_own_time():
    track, ch = _track(), _channels()
    colors, legend = ta.path_colors(track, 'speed', ch)
    assert legend == (100.0, 300.0, 'km/h') and set(colors) == set(range(21))   # 100 + 100 per second
    assert ta.path_colors(track, 'path', ch) == ({}, None)
    assert ta.path_colors(build_track(spatial(line(21, 10.0))), 'speed', ch) == ({}, None)   # no time link: no colour
    late = _track(times=[1003.0 + k * 0.1 for k in range(21)])                  # positions after the channel ends
    assert ta.path_colors(late, 'speed', ch)[0] == {}                           # never a stale sample
    assert ta.readout(track, ch, 5) == {'time': pytest.approx(1000.5), 'Ground Speed': pytest.approx(150.0),
                                        'Brake Pos': None, 'Throttle Pos': 50.0, 'Lap Dist': None}
    assert ta.readout(late, ch, 5)['Ground Speed'] is None


def test_the_stretch_is_exactly_the_samples_inside_the_window():
    pts = line(21, 10.0)
    pts[10] = None                                                              # a gap splits the path
    track = _track(pts)
    assert len(track['segments']) == 2
    assert ta.window_indices(track, 1000.3, 1001.25) == [3, 4, 5, 6, 7, 8, 9, 11, 12]   # never the gap
    assert ta.is_partial(track, 1000.3, 1001.25) and not ta.is_partial(track, 1000.0, 1002.0)
    x3, x4 = track['xy_by_index'][3][0], track['xy_by_index'][4][0]
    assert ta.window_bounds(track, [3, 4]) == pytest.approx((x3, 0.0, x4, 0.0), abs=1e-3)
    assert ta.window_indices(build_track(spatial(line(21, 10.0))), 1000.0, 1002.0) == []


def test_the_nearest_index_equals_a_full_scan_and_respects_allowed():
    points = [(k * 7.0, (k % 3) * 4.0) for k in range(400)]
    track = _track(points, times=[1000.0 + k * 0.1 for k in range(400)])
    grid, xy = ta.NearestIndex(track), track['xy_by_index']
    for i in (0, 57, 214, 399):
        x, y = xy[i][0] + 1.3, xy[i][1] - 0.7
        brute = min(xy, key=lambda j: (xy[j][0] - x) ** 2 + (xy[j][1] - y) ** 2)
        assert grid.nearest(x, y, 10.0) == brute == i
    assert grid.nearest(xy[57][0], xy[57][1], 10.0, allowed={200, 201}) is None   # only the stretch counts
    assert grid.nearest(5000.0, 5000.0, 10.0) is None


# ------------------------------------------------------------------ 2D view
def test_the_view_colours_highlights_and_fits_the_timeline_stretch():
    timeline, view = _bound_view()
    try:
        timeline.load(_timed_payload())
        assert view.ready and view._mode_box.isEnabled()
        view.set_mode('speed')
        assert view.colors() and 'km/h' in view._legend.text()
        base = view.canvas.grab().toImage()
        timeline.focus_interval(1000.5, 1001.0)                                 # a lap / braking event / Lab stretch
        _wait()
        assert view.stretch == frozenset(range(5, 11)) and view.canvas.zoom > 1.0
        assert view.canvas.grab().toImage() != base
        timeline.model.reset()                                                  # the whole recording again
        _wait()
        assert view.stretch is None and view.canvas.zoom == 1.0                 # never a stale stretch framing
        view._follow.setChecked(False)
        timeline.focus_interval(1000.5, 1001.0)
        _wait()
        assert view.stretch and view.canvas.zoom == 1.0                         # highlighted, not fitted
    finally:
        _close(timeline, view)


def test_manual_zoom_suspends_follow_until_fit():
    from PySide6.QtCore import QPointF
    timeline, view = _bound_view()
    try:
        timeline.load(_timed_payload())
        view.canvas.manual = True                                               # what wheel / drag set
        view.canvas.zoom_by(2.0, QPointF(10, 10))
        zoom = view.canvas.zoom
        timeline.focus_interval(1000.5, 1001.0)
        _wait()
        assert view.stretch and view.canvas.zoom == zoom                        # the user's framing is kept
        view.canvas.refit()                                                     # Fit: follow again, to the stretch
        assert not view.canvas.manual and view.canvas.zoom != zoom and view.canvas._fitted_stretch
    finally:
        _close(timeline, view)


def test_hover_and_click_stay_inside_the_highlighted_stretch():
    from tests.test_race_vehicle_panel import _timeline_payload
    timeline, view = _bound_view()
    try:
        payload = _timeline_payload()
        # out and back on the same road: samples 0-9 and 19-10 overlap (parallel passes 1 m apart)
        pts = [(k * 10.0, 0.0) for k in range(10)] + [((19 - k) * 10.0, 1.0) for k in range(10, 20)]
        payload['spatial'] = spatial(pts, times=[1000.0 + k * 0.1 for k in range(20)])
        timeline.load(payload)
        timeline.model.set_cursor(1000.0)
        timeline.focus_interval(1001.0, 1001.9)                                 # the way back only
        _wait()
        canvas = view.canvas
        x, y = _xy(view, 3)                                                     # a point of the way OUT
        canvas._hover_at(canvas.to_screen(x, y))
        assert canvas._hover is not None and canvas._hover >= 10                # the pass in the stretch, not 3
        assert timeline.model.cursor >= 1001.0 - 1e-9
        canvas.clear_hover()
        assert timeline.model.cursor == pytest.approx(1000.0)
        view.select_at(canvas, canvas.to_screen(x, y))
        assert timeline.model.cursor >= 1001.0 - 1e-9                           # the click too
    finally:
        _close(timeline, view)


def test_hover_moves_the_hover_cursor_and_hide_or_reload_ends_it():
    timeline, view = _bound_view()
    try:
        timeline.load(_timed_payload())
        timeline.model.set_cursor(1000.2)
        canvas = view.canvas
        canvas._hover_at(canvas.to_screen(*_xy(view, 7)))
        assert timeline.model.cursor == pytest.approx(1000.7) and 'km/h' in view._readout.text()
        canvas._hover_at(canvas.to_screen(_xy(view, 7)[0], 500.0))              # far from the path
        assert timeline.model.cursor == pytest.approx(1000.2) and view._readout.text() == ''
        canvas._hover_at(canvas.to_screen(*_xy(view, 3)))
        assert timeline.model.cursor == pytest.approx(1000.3)
        canvas.hide()                                                           # a tab switch: no leave event
        assert timeline.model.cursor == pytest.approx(1000.2) and canvas._hover is None
        canvas.show()
        canvas._hover_at(canvas.to_screen(*_xy(view, 3)))
        view.reload()
        assert canvas._hover is None and view._readout.text() == ''
    finally:
        _close(timeline, view)


def test_a_minimap_hover_is_not_ended_by_another_canvas():
    timeline, view = _bound_view()
    try:
        mini = view.add_canvas()
        mini.resize(300, 300)
        timeline.load(_timed_payload())
        timeline.model.set_cursor(1000.2)
        mini._hover_at(mini.to_screen(*_xy(view, 6)))
        assert timeline.model.cursor == pytest.approx(1000.6)
        view.canvas.clear_hover()                                               # the card never had it
        assert timeline.model.cursor == pytest.approx(1000.6)
        mini.clear_hover()
        assert timeline.model.cursor == pytest.approx(1000.2)
    finally:
        _close(timeline, view)


def test_without_a_time_link_there_is_no_colour_no_stretch_and_no_hover():
    from tests.test_race_vehicle_panel import _timeline_payload
    timeline, view = _bound_view()
    try:
        payload = _timeline_payload()
        payload['spatial'] = spatial(line(21, 10.0))
        timeline.load(payload)
        assert view.ready and not view._mode_box.isEnabled() and not view._follow.isEnabled()
        view.set_mode('speed')
        assert view.colors() == {}
        timeline.focus_interval(1000.5, 1001.0)
        view._window_settled()
        assert view.stretch is None
        before = timeline.model.cursor
        view.canvas._hover_at(view.canvas.to_screen(*view.track['segments'][0]['points'][7]))
        assert timeline.model.cursor == before and view._readout.text() == ''
    finally:
        _close(timeline, view)


def test_a_window_inside_a_gps_gap_says_so_and_the_minimap_keeps_its_overview():
    from tests.test_race_vehicle_panel import _timeline_payload
    timeline, view = _bound_view()
    try:
        mini = view.add_canvas()
        mini.resize(200, 200)
        payload = _timeline_payload()
        pts = line(21, 10.0)
        for k in range(8, 14):
            pts[k] = None
        payload['spatial'] = spatial(pts, times=TIMES)
        timeline.load(payload)
        timeline.focus_interval(1000.0, 1000.5)
        _wait()
        assert view.stretch and view.canvas.zoom > 1.0 and mini.zoom == 1.0
        timeline.focus_interval(1000.85, 1001.25)                               # only gap samples
        _wait()
        assert view.stretch is None and view.canvas.zoom == 1.0
        from stintoryx.ui.i18n import tr
        assert tr('race_track_view.stretch_gap') in view._legend.text()
    finally:
        _close(timeline, view)


# ------------------------------------------------------------------ UI-LAG found here: instruments on every cursor move
def test_instrument_ranges_come_from_the_series_once_with_the_same_values():
    from stintoryx.telemetry import race_visual_context as ctx
    from stintoryx.ui.widgets.race_timeline import TimelineSeries
    s = TimelineSeries('Ground Speed', 'km/h', [0.0, 0.1, 0.2], [120.0, 80.5, 301.0], kind='continuous',
                       basis='reconstructed', hz=10)
    assert s.value_range == (80.5, 301.0)
    entry = next(i for i in ctx.instruments(None, [s]) if i['channel'] == 'Ground Speed')
    assert entry['range'] == (80.5, 301.0)
    s.values = []                                   # computed at load: a cursor move never scans the channel again
    entry = next(i for i in ctx.instruments(None, [s]) if i['channel'] == 'Ground Speed')
    assert entry['range'] == (80.5, 301.0)


# ------------------------------------------------------------------ Codex final review (event-level regressions)
def test_a_real_buttonless_mouse_move_hovers_the_path():
    from PySide6.QtTest import QTest
    timeline, view = _bound_view()
    try:
        timeline.load(_timed_payload())
        timeline.model.set_cursor(1000.2)
        canvas = view.canvas
        assert canvas.hasMouseTracking()
        QTest.mouseMove(canvas, canvas.to_screen(*_xy(view, 7)).toPoint())
        assert timeline.model.cursor == pytest.approx(1000.7) and view._readout.text()
    finally:
        _close(timeline, view)


def test_blank_space_gap_and_stale_window_clicks_never_move_the_cursor():
    from tests.test_race_track_view import _click
    from tests.test_race_vehicle_panel import _timeline_payload
    timeline, view = _bound_view()
    try:
        payload = _timeline_payload()
        pts = line(21, 10.0)
        for k in range(8, 14):
            pts[k] = None
        payload['spatial'] = spatial(pts, times=TIMES)
        timeline.load(payload)
        timeline.model.set_cursor(1000.2)
        canvas = view.canvas
        _click(canvas, canvas.to_screen(_xy(view, 5)[0], 300.0))               # blank space, whole recording
        assert timeline.model.cursor == pytest.approx(1000.2)
        _click(canvas, canvas.to_screen(*_xy(view, 5)))
        assert timeline.model.cursor == pytest.approx(1000.5)                   # a real nearby sample still works
        timeline.focus_interval(1000.85, 1001.25)                               # only gap samples
        _wait()
        _click(canvas, canvas.to_screen(*_xy(view, 5)))
        assert timeline.model.cursor == pytest.approx(1000.5)                   # nothing outside the window
        timeline.focus_interval(1000.0, 1000.4)                                 # window A settles
        _wait()
        timeline.focus_interval(1001.5, 1002.0)                                 # window B, debounce still pending
        _click(canvas, canvas.to_screen(*_xy(view, 2)))                         # a sample of A
        assert timeline.model.cursor == pytest.approx(1000.5)
    finally:
        _close(timeline, view)


def test_the_floating_map_has_its_own_controls_and_frames_a_settled_stretch():
    from PySide6.QtWidgets import QComboBox
    timeline, view = _bound_view()
    try:
        timeline.load(_timed_payload())
        view.set_compact(True)                                                  # compact Telemetry: card controls hidden
        assert not view._mode_box.isVisible()
        timeline.focus_interval(1000.5, 1001.0)
        _wait()
        view.open_window()
        _wait()
        box = view._window.findChild(QComboBox)
        assert box is not None and box.isVisible()
        box.setCurrentIndex(box.findData('brake'))
        assert view.mode == 'brake' and view._mode_box.currentData() == 'brake'
        legend = view._sets[1][2]
        assert legend.isVisible() and legend.text() == view._legend.text()
        assert view._window_canvas.zoom > 1.0                                   # framed without another window change
    finally:
        view._window.close()
        _close(timeline, view)


def test_zoom_buttons_suspend_follow_and_panning_reuses_the_cached_runs():
    from PySide6.QtCore import QPointF
    timeline, view = _bound_view()
    try:
        timeline.load(_timed_payload())
        view.set_mode('speed')
        view._zoom_in.click()
        assert view.canvas.manual
        zoom = view.canvas.zoom
        timeline.focus_interval(1000.5, 1001.0)
        _wait()
        assert view.canvas.zoom == zoom
        view.canvas.grab()
        runs = view._runs
        view.canvas.pan += QPointF(15, 5)
        view.canvas.grab()
        assert view._runs is runs                                               # a drag frame never rebuilds the runs
    finally:
        _close(timeline, view)


def test_a_lone_recorded_position_stays_on_the_analysis_map():
    from tests.test_race_vehicle_panel import _timeline_payload
    timeline, view = _bound_view()
    try:
        payload = _timeline_payload()
        pts = line(21, 10.0)
        pts[9] = pts[11] = None                                                 # sample 10 alone between gaps
        payload['spatial'] = spatial(pts, times=TIMES)
        timeline.load(payload)
        assert any(len(s['points']) == 1 for s in view.track['segments'])
        view.set_mode('speed')
        view.canvas.grab()
        assert 10 in [i for i, _ in view._runs[2]]
    finally:
        _close(timeline, view)

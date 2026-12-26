"""RE-VIS-03: instruments in the Race Engineer dashboard with real and synthetic recordings."""

from tests.recordings import SARTHE
import hashlib
import time
from pathlib import Path

import pytest

REAL_SARTHE = SARTHE


def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _wait_reader(app, telemetry):
    end = time.monotonic() + 30
    while telemetry._process is not None and time.monotonic() < end:
        app.processEvents()
        time.sleep(.01)
    assert telemetry._process is None


@pytest.mark.parametrize('language', ['es-ES', 'en-US'])
def test_instruments_follow_real_recording_cursor_and_switch_recordings(tmp_path, language):
    from PySide6.QtCore import QCoreApplication, QEvent
    from stintoryx.ui import i18n
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    from stintoryx.ui.widgets.race_timeline import readout_parts
    from tests.test_race_duckdb import _build_lmu_multirate_recording
    pytest.importorskip('duckdb')
    if not REAL_SARTHE.is_file():
        pytest.skip('Real Sarthe recording not present')
    before = hashlib.sha256(REAL_SARTHE.read_bytes()).hexdigest()
    synthetic = _build_lmu_multirate_recording(tmp_path / 'fuji_SYNTHETIC.duckdb', float_noise=True)
    previous = i18n.current_language()
    i18n.set_current_language(language)
    app = _app()
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    shell, telemetry, vehicle, track = view._shell, view._telemetry, view._vehicle, view._track
    try:
        view.resize(2560, 1440)
        view.show()
        view._pages.setCurrentWidget(view._history_scroll)
        app.processEvents()
        assert not shell._instrument_row.isVisible()  # instruments belong to Analyze only
        view.show_telemetry()
        app.processEvents()
        assert shell._instrument_row.isVisible() and vehicle._gauges.isHidden()
        telemetry.load_file(REAL_SARTHE)
        _wait_reader(app, telemetry)
        # Identity in instruments, circuit card and shell header come from the same metadata.
        assert vehicle._car.text().startswith('Peugeot') and 'Hyper' in vehicle._identity.text()
        assert track._name.text() == shell._recording_value.text() == 'Circuit de la Sarthe'
        assert track._values['spatial'].text() == i18n.tr('race_track.spatial_gps_declared_not_read')
        assert track._note.text() == i18n.tr('race_track.no_outline')
        assert vehicle._empty.text() == i18n.tr('race_vehicle.empty_no_cursor')
        # Selecting a real braking event moves the shared cursor; instruments show the same real
        # samples as the timeline readout.
        telemetry._event_nav._list.setCurrentRow(2)
        app.processEvents()
        cursor = telemetry._timeline.model.cursor
        speed_series = next(s for s in telemetry._timeline.series if s.name == 'Ground Speed')
        assert vehicle._speed.value == speed_series.sample_at_or_before(cursor)[1]
        assert readout_parts(speed_series, cursor) is not None
        assert vehicle._gear.text() not in ('', '—') and vehicle._rpm.value is not None
        # Switching recording replaces everything: synthetic Fuji fixture (no TrackLayout, no GPS lat/long).
        telemetry.load_file(synthetic)
        _wait_reader(app, telemetry)
        assert 'Peugeot' not in vehicle._car.text() and track._name.text() == 'Fuji Speedway'
        assert track._values['layout'].text() == i18n.tr('race_track.layout_unknown')
        assert track._values['spatial'].text() == i18n.tr('race_track.spatial_distance_only')
        assert vehicle._speed.value is None  # cursor reset with the new recording, no stale reading
        # RE-UX-UNIFY-01: Compare A/B is reached inside History (no duplicate shortcut).
        view._pages.setCurrentWidget(view._history_scroll)
        view._session_panel.open_compare()
        assert view._pages.currentWidget() is view._history_scroll
        assert view._session_panel._views.currentWidget() is view._session_panel.compare_panel
        assert not shell._instrument_row.isVisible()
    finally:
        telemetry.stop()
        view.close()
        view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        i18n.set_current_language(previous)
    assert hashlib.sha256(REAL_SARTHE.read_bytes()).hexdigest() == before


@pytest.mark.parametrize('theme', ['cyberpunk', 'soft_light'])
def test_layouts_full_compact_and_no_overlap(tmp_path, theme):
    """Checked under NEXO's real global QSS (as AppearanceController applies it), not bare Qt styles."""
    from PySide6.QtCore import QCoreApplication, QEvent
    from stintoryx.ui.appearance import palette
    from stintoryx.ui.theme import COLORS, build_stylesheet
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    from tests.test_race_vehicle_panel import _timeline_payload
    app = _app()
    saved_qss, saved_colors = app.styleSheet(), dict(COLORS)
    COLORS.update(palette(theme, {}))
    app.setStyleSheet(build_stylesheet(COLORS, 'comfortable', theme))
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    shell, telemetry, vehicle = view._shell, view._telemetry, view._vehicle
    try:
        view.show()
        view.show_telemetry()
        telemetry._timeline.load(_timeline_payload())
        telemetry._timeline.model.set_cursor(1000.5)
        for size, full in (((900, 600), False), ((1280, 720), False), ((1440, 940), False),
                           ((2560, 1440), True)):
            view.resize(*size)
            app.processEvents()
            assert vehicle._gauges.isVisibleTo(vehicle) is full
            assert vehicle._compact_line.isVisibleTo(vehicle) is (not full)
            assert view._track.isVisibleTo(shell) is full
            if full:
                gauges = [vehicle._speed, vehicle._rpm, vehicle._throttle, vehicle._brake, vehicle._steering]
                for g in gauges:  # every gauge gets at least its minimum size: nothing overlaps
                    assert g.height() >= g.minimumHeight() and g.width() >= g.minimumWidth()
                rects = [g.geometry() for g in gauges]
                assert not any(a.intersects(b) for i, a in enumerate(rects) for b in rects[i + 1:])
            buttons = [b for b in shell.nav_buttons() if b.isVisible()]
            geoms = [b.geometry() for b in buttons]
            assert not any(a.intersects(b) for i, a in enumerate(geoms) for b in geoms[i + 1:])
            # No clipping: every button (the checked one has a 2 px bottom border) keeps its content height,
            # and none spills outside the shell.
            assert any(b.isChecked() for b in buttons)
            assert all(b.height() >= b.minimumSizeHint().height() for b in buttons), \
                [(b.text(), b.height(), b.minimumSizeHint().height()) for b in buttons]
            assert all(shell.rect().contains(b.geometry().translated(b.parentWidget().mapTo(shell, b.pos()) - b.pos()))
                       for b in buttons)
    finally:
        view.close()
        view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        COLORS.clear()
        COLORS.update(saved_colors)
        app.setStyleSheet(saved_qss)


def test_re_vis03a_percent_references_shortcut_and_light_contrast(tmp_path):
    """RE-VIS-03A: 0/100 % references distinct from the frame; Compare shortcut reflects its sub-view;
    remapped LAB card colours reach readable contrast in Soft Light."""
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtGui import QColor
    from stintoryx.ui.theme import COLORS
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    from stintoryx.ui.widgets.race_event_nav import _LAB_THEME_MAP
    from stintoryx.ui.widgets.race_telemetry import ChannelPlot
    from stintoryx.ui.widgets.race_timeline import readable_colour, _luminance
    app = _app()
    plot = ChannelPlot({'name': 'Brake', 'unit': '%', 'count': 3, 'maximum': 100.0, 'points': [[0, 0], [1, 50], [2, 100]]})
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    try:
        plot.resize(400, 200)
        image, box = plot.grab().toImage(), plot._chart_box()
        xs = range(box.left() + 10, box.right() - 10)

        def drawn(y):  # some pixel on row y differs from the empty gap row between frame and reference
            gap = box.top() - 3
            return any(image.pixelColor(x, y) != image.pixelColor(x, gap) for x in xs)
        gap_row = {image.pixelColor(x, box.top() - 3).name() for x in xs}
        assert len(gap_row) == 1                      # clean gap: frame and reference do not merge
        assert drawn(box.top() - 6) and drawn(box.bottom() - box.height())  # frame and 100 % reference
        assert drawn(box.bottom() + 6) and drawn(box.bottom())  # frame line and 0 % reference line
        # RE-UX-UNIFY-01: Compare A/B is reached only through History (no duplicate shortcut).
        assert not hasattr(view, '_compare_shortcut')
        assert len(view._shell.nav_buttons()) == 7   # + PERFORMANCE-COACH-01 Entrenador
        view._session_panel.open_compare()
        assert view._session_panel._views.currentWidget() is view._session_panel.compare_panel
        # Contrast helpers (Soft Light white background).
        def ratio(a, b):
            hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
            return (hi + .05) / (lo + .05)
        assert ratio(readable_colour('#fbbf24', '#ffffff'), '#ffffff') >= 3.0
        assert readable_colour('#fbbf24', '#1d2230') == '#fbbf24'  # dark themes unchanged
        mapped = {lit for _key, lits in _LAB_THEME_MAP for lit in lits}
        assert {'#c084fc', '#f43f5e', '#94a3b8'} <= mapped
    finally:
        for w in (plot, view):
            w.close()
            w.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


@pytest.mark.parametrize('theme', ['soft_light', 'cyberpunk'])
def test_re_vis03a_curves_at_0_and_100_percent_draw_over_references(theme):
    """Owner report: a throttle trace at 100 % disappeared behind the dashed reference."""
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtGui import QColor
    from stintoryx.ui.appearance import palette
    from stintoryx.ui.theme import COLORS
    from stintoryx.ui.widgets.race_telemetry import ChannelPlot
    from stintoryx.ui.widgets.race_timeline import (CHANNEL_COLORS, TimelineModel, TimelinePlot, TimelineSeries,
                                          readable_colour)
    _app()
    saved = dict(COLORS)
    COLORS.update(palette(theme, {}))

    def near(c, ref):
        return abs(c.red() - ref.red()) + abs(c.green() - ref.green()) + abs(c.blue() - ref.blue()) < 60

    def hits(image, y, x0, x1, colour):
        return sum(near(image.pixelColor(x, y), colour) for x in range(x0, x1))
    widgets = []
    try:
        accent = QColor(COLORS['accent'])
        for values, rows in (([100, 100, 100], ('top',)), ([0, 0, 0], ('bottom',)), ([0, 50, 100], ())):
            # Independent index plot (ChannelPlot): the curve covers its reference rows.
            plot = ChannelPlot({'name': 'Throttle', 'unit': '%', 'count': 3, 'maximum': 100.0,
                                'points': [[i, v] for i, v in enumerate(values)]})
            plot.resize(400, 200)
            widgets.append(plot)
            image, box = plot.grab().toImage(), plot._chart_box()
            y = {'top': box.bottom() - box.height(), 'bottom': box.bottom()}
            span = (box.left() + 5, box.right() - 5)
            for row in rows:
                assert hits(image, y[row], *span, accent) > 0.8 * (span[1] - span[0])
            # GPS timeline plot (TimelinePlot): the 0/100 % rows are no longer clipped away.
            model = TimelineModel()
            series = TimelineSeries('Throttle Pos', '%', [0.0, 0.5, 1.0], [float(v) for v in values],
                                    kind='continuous', basis='reconstructed', hz=2)
            tp = TimelinePlot(series, model)
            tp.resize(400, 90)
            model.configure(0.0, 1.0)
            widgets.append(tp)
            image, box = tp.grab().toImage(), tp._box()
            colour = QColor(readable_colour(CHANNEL_COLORS['Throttle Pos'], COLORS['bg_input']))
            span = (box.left() + 5, box.right() - 5)
            for row in rows:
                ref = 100.0 if row == 'top' else 0.0
                r = round(tp._y(ref, box))
                assert max(hits(image, yy, *span, colour) for yy in (r - 1, r, r + 1)) > 0.6 * (span[1] - span[0])
        # Intermediate value only: both references remain visible where there is no data.
        plot = ChannelPlot({'name': 'Brake', 'unit': '%', 'count': 3, 'maximum': 100.0,
                            'points': [[0, 50], [1, 50], [2, 50]]})
        plot.resize(400, 200)
        widgets.append(plot)
        image, box = plot.grab().toImage(), plot._chart_box()
        dim, bg = QColor(COLORS['text_dim']), image.pixelColor(box.left() + 50, box.top() + 20)
        for y in (box.bottom() - box.height(), box.bottom()):
            row = [image.pixelColor(x, y) for x in range(box.left() + 5, box.right() - 5)]
            assert any(c != bg for c in row) and not all(near(c, accent) for c in row)
    finally:
        COLORS.clear()
        COLORS.update(saved)
        for w in widgets:
            w.close()
            w.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def _perf02_plot(kind='continuous', n=4001):
    """SYNTHETIC 100 Hz channel (or gear steps) on a TimelineModel."""
    import math
    from stintoryx.ui.widgets.race_timeline import TimelineModel, TimelinePlot, TimelineSeries
    _app()
    model = TimelineModel()
    times = [i * 0.01 for i in range(n)]
    if kind == 'step':
        steps = times[::400]
        series = TimelineSeries('Gear', '', steps, [float(1 + k % 5) for k in range(len(steps))],
                                kind='step', basis='measured')
    else:
        series = TimelineSeries('Ground Speed', 'km/h', times, [120 + 80 * math.sin(i / 60) for i in range(n)],
                                kind='continuous', basis='reconstructed', hz=100)
    plot = TimelinePlot(series, model)
    plot.resize(500, 90)
    model.configure(times[0], times[-1])
    return plot, model


def _close_widgets(*widgets):
    from PySide6.QtCore import QCoreApplication, QEvent
    for w in widgets:
        w.close()
        w.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


@pytest.mark.parametrize('kind, method', [('continuous', '_paint_continuous'), ('step', '_paint_steps')])
def test_perf02_cursor_moves_reuse_cached_curve_and_every_dependency_rebuilds_it(monkeypatch, kind, method):
    from stintoryx.ui.widgets.race_timeline import TimelinePlot
    calls = []
    original = getattr(TimelinePlot, method)
    monkeypatch.setattr(TimelinePlot, method, lambda self, *a: (calls.append(1), original(self, *a))[1])
    plot, model = _perf02_plot(kind)
    try:
        plot.grab()
        assert len(calls) == 1
        for k in range(25):
            model.set_cursor(k * 1.5)
            plot.grab()
        assert len(calls) == 1                      # cursor moves: no sample is walked again
        model.set_view(5.0, 20.0)                   # zoom
        plot.grab()
        model.pan(1.0)                              # pan
        plot.grab()
        assert len(calls) == 3
        plot.resize(640, 90)                        # size
        plot.grab()
        assert len(calls) == 4
        monkeypatch.setattr(plot, 'devicePixelRatioF', lambda: 2.0)  # DPI / screen change
        plot.grab()
        assert len(calls) == 5
        _key, layer = plot._curve                   # a single layer, sized to the widget at that DPI
        assert layer.devicePixelRatio() == 2.0 and (layer.width(), layer.height()) == (1280, 180)
        model.configure(0.0, 50.0)                  # new recording range on the same model
        plot.grab()
        assert len(calls) == 6
    finally:
        _close_widgets(plot)


def test_perf02_theme_change_rebuilds_curve_in_the_new_readable_colour():
    from PySide6.QtGui import QColor
    from stintoryx.ui.appearance import palette
    from stintoryx.ui.theme import COLORS
    from stintoryx.ui.widgets.race_timeline import CHANNEL_COLORS, readable_colour
    saved = dict(COLORS)
    plot, model = _perf02_plot()
    try:
        COLORS.update(palette('cyberpunk', {}))
        plot.grab()
        first = plot._curve
        COLORS.update(palette('soft_light', {}))
        image = plot.grab().toImage()
        assert plot._curve is not first
        colour = QColor(readable_colour(CHANNEL_COLORS['Ground Speed'], COLORS['bg_input']))
        box = plot._box()
        x = round(plot._x(10.0, box))
        column = [image.pixelColor(x, y) for y in range(box.top(), box.bottom())]
        assert any(abs(c.red() - colour.red()) + abs(c.green() - colour.green())
                   + abs(c.blue() - colour.blue()) < 60 for c in column)
    finally:
        COLORS.clear()
        COLORS.update(saved)
        _close_widgets(plot)


def test_perf02_cursor_overlay_is_never_baked_into_the_cache():
    plot, model = _perf02_plot()
    try:
        clean = plot.grab().toImage()
        model.set_cursor(12.0)
        assert plot.grab().toImage() != clean       # cursor line and real-sample marker drawn live
        model.set_cursor(30.0)
        model.set_cursor(None)
        assert plot.grab().toImage() == clean       # nothing left behind by earlier cursors
    finally:
        _close_widgets(plot)


def _hover(plot, x):
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    point = QPointF(x, plot.height() / 2)
    QApplication.sendEvent(plot, QMouseEvent(QEvent.MouseMove, point, plot.mapToGlobal(point),
                                             Qt.NoButton, Qt.NoButton, Qt.NoModifier))


def _leave(plot):
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication
    QApplication.sendEvent(plot, QEvent(QEvent.Leave))


def test_b1_hover_cursor_leaves_with_the_mouse_and_never_sticks(monkeypatch):
    from stintoryx.ui.widgets.race_timeline import TimelinePlot
    builds = []
    original = TimelinePlot._paint_continuous
    monkeypatch.setattr(TimelinePlot, '_paint_continuous', lambda self, *a: (builds.append(1), original(self, *a))[1])
    plot, model = _perf02_plot()
    try:
        plot.show()
        clean = plot.grab().toImage()
        box = plot._box()
        _hover(plot, box.left() + box.width() * 0.3)
        assert model.cursor == pytest.approx(plot.time_at(box.left() + box.width() * 0.3))
        assert plot.grab().toImage() != clean       # hover line drawn
        _leave(plot)
        assert model.cursor is None                  # owner defect: the line no longer stays behind
        assert plot.grab().toImage() == clean
        _hover(plot, box.left() + 40)
        model.zoom(0.5, model.cursor)                # zoom and pan while hovering keep the hover cursor
        plot.grab()
        model.pan(1.0)
        plot.grab()
        assert model.cursor is not None
        plot.hide()                                  # tab switch / reload: Leave is not guaranteed
        assert model.cursor is None
        assert len(builds) == 3                      # first paint, zoom, pan: hover never rebuilt the curve
    finally:
        _close_widgets(plot)


def test_b1_explicit_selection_survives_the_hover():
    plot, model = _perf02_plot()
    try:
        plot.show()
        model.set_cursor(12.5)                       # brake event or click on the path
        box = plot._box()
        _hover(plot, box.left() + box.width() * 0.8)
        assert model.cursor != 12.5                  # hover still previews other instants
        _leave(plot)
        assert model.cursor == 12.5                  # and the selection comes back
        _leave(plot)                                 # a second Leave without hover changes nothing
        assert model.cursor == 12.5
        model.set_cursor(None)                       # clearing the selection removes the cursor
        assert model.cursor is None
        _hover(plot, box.left() + 50)
        model.configure(0.0, 40.0)                   # new recording: no stale hover or selection
        _leave(plot)
        assert model.cursor is None
    finally:
        _close_widgets(plot)


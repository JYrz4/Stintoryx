"""PERF-03: long stints keep the synced timeline, and drawing them stays cheap (SYNTHETIC data)."""
import math
import os
import random
from array import array
from types import SimpleNamespace

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')


def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _reference_db(path, ticks):
    duckdb = pytest.importorskip('duckdb')
    from stintoryx.telemetry import race_duckdb as reader
    with duckdb.connect(str(path)) as c:
        c.execute('CREATE TABLE channelsList(channelName VARCHAR, frequency INTEGER, unit VARCHAR)')
        c.execute(f"INSERT INTO channelsList VALUES ('{reader.TIMELINE_REFERENCE}', 100, 's'), ('Ground Speed', 100, 'km/h')")
        c.execute(f'CREATE TABLE "{reader.TIMELINE_REFERENCE}" AS SELECT 1000 + i / 100.0 AS value FROM range({ticks}) t(i)')
        c.execute('CREATE TABLE "Ground Speed" AS SELECT (i % 300)::DOUBLE AS value FROM range(?) t(i)', [ticks])
    return path


def test_a_38_min_stint_keeps_the_synced_timeline_and_longer_ones_say_why(tmp_path, monkeypatch):
    duckdb = pytest.importorskip('duckdb')
    from stintoryx.telemetry import race_duckdb as reader
    assert reader.MAX_TIMELINE_SAMPLES >= 2 * 3600 * 100        # 2 h at 100 Hz
    path = _reference_db(tmp_path / 'long.duckdb', 226_480)     # real Portimão stint length (> old 120 000 cap)
    with duckdb.connect(str(path), read_only=True) as c:
        tables = {r[0] for r in c.execute('SHOW TABLES').fetchall()}
        out = reader._build_timeline(c, tables)
        assert out['status'] == 'ready' and out['reference']['count'] == 226_480
        speed = next(ch for ch in out['channels'] if ch['name'] == 'Ground Speed')
        assert speed['status'] == 'reconstructed' and speed['count'] == 226_480   # nothing decimated
        # LONG-READ-01: longer than the window budget -> every 2nd MEASURED sample at its MEASURED tick, declared
        monkeypatch.setattr(reader, 'MAX_TIMELINE_SAMPLES', 200_000)
        thin = reader._build_timeline(c, tables)
        speed2 = next(ch for ch in thin['channels'] if ch['name'] == 'Ground Speed')
        assert thin['status'] == 'ready' and thin['reference']['decimated_by'] == 2 and speed2['decimated_by'] == 2
        assert speed2['count'] == 113_240 and speed2['times'][:2] == [speed['times'][0], speed['times'][2]]
        assert speed2['values'][1] == speed['values'][2] and 'decimated_by' not in speed
        monkeypatch.setattr(reader, 'MAX_SAMPLES', 200_000)                 # beyond the 24 h bound: explicit
        assert reader._build_timeline(c, tables)['reason_code'] == 'reference_limit'


def test_long_view_budget_thins_only_the_drawing_and_says_so(tmp_path, monkeypatch):
    """LONG-READ-UI: positions above their cap keep every n-th RECORDED point at an effective rate; a payload over
    the window budget thins the timeline further; the lap analysis is never reduced."""
    duckdb = pytest.importorskip('duckdb')
    from stintoryx.telemetry import race_duckdb as reader
    path = _reference_db(tmp_path / 'long.duckdb', 2_000)
    with duckdb.connect(str(path)) as c:
        c.execute("INSERT INTO channelsList VALUES ('GPS Latitude', 10, 'deg'), ('GPS Longitude', 10, 'deg')")
        c.execute('CREATE TABLE "GPS Latitude" AS SELECT i * 1e-5 AS value FROM range(200) t(i)')
        c.execute('CREATE TABLE "GPS Longitude" AS SELECT 0.0 AS value FROM range(200) t(i)')
    with duckdb.connect(str(path), read_only=True) as c:
        tables = {r[0] for r in c.execute('SHOW TABLES').fetchall()}
        full = reader._build_timeline(c, tables)
        sp = reader._build_spatial(c, tables, full)
        assert 'decimated_by' not in sp and sp['hz'] == 10 and len(sp['latitude']) == 200 == len(sp['times'])
        monkeypatch.setattr(reader, 'MAX_TIMELINE_SAMPLES', 100)
        sp2 = reader._build_spatial(c, tables, full)
        assert sp2['decimated_by'] == 2 and sp2['hz'] == 5 and sp2['latitude'] == sp['latitude'][::2]
        assert sp2['times'] == sp['times'][::2]                          # MEASURED ticks of the kept positions
        thin = reader._build_timeline(c, tables, min_thin=50)
        assert thin['reference']['decimated_by'] == 50
    monkeypatch.setattr(reader, 'MAX_TIMELINE_SAMPLES', 1_000)           # 2 000 ticks: a "long" recording
    monkeypatch.setattr(reader, 'VIEW_BUDGET_BYTES', 30_000)
    real = reader._build_driving_analysis
    monkeypatch.setattr(reader, '_build_driving_analysis', lambda *a, **k: dict(real(*a, **k), pad='x' * 10_000))
    monkeypatch.setattr(reader, 'CHANNELS', ())
    out = reader.read_preview(path)
    assert out['timeline']['reference']['decimated_by'] > 2                # thinned beyond the 2 h rule
    assert out['driving_analysis']['pad'] == 'x' * 10_000                  # never reduced


def test_window_says_when_the_timeline_is_reduced_or_too_large(tmp_path, monkeypatch):
    pytest.importorskip('duckdb')
    _app()
    from stintoryx.telemetry import race_duckdb as reader
    from stintoryx.ui.i18n import tr
    from stintoryx.ui.widgets.race_telemetry import TelemetryPreview
    path = _reference_db(tmp_path / 'long.duckdb', 2_000)
    monkeypatch.setattr(reader, 'MAX_TIMELINE_SAMPLES', 1_000)
    view = TelemetryPreview()
    view._filename = path.name
    view._render(reader.read_preview(path))
    assert view._is_synced and tr('race.telemetry.reduced').format(n=2) in view._notice.text()
    view._render(reader.read_preview(path, include_visual=True) | {'timeline': None})
    assert 'race.telemetry.reduced' not in view._notice.text() and '1 de cada' not in view._notice.text()

    class Big:                                                           # a reader whose output passes 80 MB
        def readAllStandardOutput(self):
            return b'x' * (view.MAX_OUTPUT_BYTES + 1)
        def kill(self): pass
        def waitForFinished(self, _ms): pass
        def deleteLater(self): pass
    view._process = Big()
    view._read_output()
    assert view._process is None and view._status.text() == tr('race.telemetry.too_large')


def test_envelope_keeps_every_column_min_max_and_avoids_the_slow_polyline():
    _app()
    from PySide6.QtCore import QPointF
    from stintoryx.ui.widgets.race_timeline import TimelineModel, TimelinePlot, TimelineSeries
    random.seed(1)
    times = [i * 0.01 for i in range(50_000)]
    values = [random.random() * 300 for _ in times]
    series = TimelineSeries('Ground Speed', 'km/h', times, values, kind='continuous', basis='reconstructed', hz=100)
    model = TimelineModel()
    model.configure(times[0], times[-1])
    model.set_view(37.3, 401.7)
    plot = TimelinePlot(series, model)
    plot.resize(900, 160)
    box = plot._box()
    a, b = series.index_range(model.lo, model.hi)
    drawn = []
    painter = SimpleNamespace(setRenderHint=lambda *_: None, drawLines=lambda lines: drawn.extend(lines),
                              drawPolyline=lambda *_: pytest.fail('zig-zag polyline is the slow path'))
    plot._paint_continuous(painter, box, a, b)
    columns = {}
    for i in range(a, b):                                  # reference: per-sample min/max per pixel column
        c = int(plot._x(times[i], box))
        lo, hi = columns.get(c, (values[i], values[i]))
        columns[c] = (min(lo, values[i]), max(hi, values[i]))
    expected = [QPointF(c, plot._y(v, box)) for c in sorted(columns) for v in columns[c]]
    assert [line.p1() for line in drawn] + [drawn[-1].p2()] == expected


def test_lap_pieces_join_into_the_same_racing_line():
    from stintoryx.tracks import race_track_scene as sc
    random.seed(5)
    n = 3000
    pts = [(math.cos(i / 200) * 500, math.sin(i / 120) * 300) for i in range(n)]
    tan = sc._tangents(pts, sc._cumulative(pts), sc.HEADING_WINDOW_M)
    scene = SimpleNamespace(segments=[{'points': pts[:1800], 'tangents': tan[:1800], 'indices': list(range(1800))},
                                      {'points': pts[1800:], 'tangents': tan[1800:], 'indices': list(range(1800, n))}])
    colors = {i: (random.random(), .5, .5) for i in range(n)}
    group_of = {i: i // 400 for i in range(150, n - 90)}    # laps; some samples outside every lap
    for focus in (0, 3, 7):
        full = sc.racing_line(scene, colors, 0.9, alpha={i: 1.0 if group_of.get(i) == focus else .25 for i in range(n)})
        joined = array('f', sc.lap_pieces(scene, colors, group_of, 0.9, True, only=focus)[focus])
        for group, part in sc.lap_pieces(scene, colors, group_of, 0.9, False).items():
            if group != focus:
                joined += part

        def triangles(buf):   # position, height and colour of every triangle (opacity differs only at joins)
            v = [tuple(round(x, 4) for x in buf[k:k + 10]) for k in range(0, len(buf), 10)]
            return sorted(tuple(sorted(t[:3] + t[6:9] for t in v[k:k + 3])) for k in range(0, len(v), 3))
        assert triangles(full) == triangles(joined)


def test_track_canvas_reuses_its_path_layer_while_the_cursor_moves():
    from tests.test_race_track_view import _bound_view, _close, _timed_payload
    timeline, view = _bound_view()
    try:
        timeline.load(_timed_payload())
        layer = view.canvas._layer()
        timeline.model.set_cursor(1000.55)
        view.canvas.repaint()
        assert view.canvas._layer() is layer                  # only the marker is drawn again
        view.canvas.zoom_by(1.25)
        assert view.canvas._layer() is not layer
    finally:
        _close(timeline, view)

"""RE-TRACK-01: 2D view of the path the car recorded (never the circuit layout).

Data comes from the TimelineView it is bound to (``spatial`` block of the reader contract,
validated by stintoryx.tracks.race_spatial_track). The position marker follows the shared timeline cursor
only when positions carry measured reference ticks; clicking the path moves that cursor to the
clicked sample's tick. Without a time link there is no marker.

TRACK-VIS-02 (stintoryx.tracks.race_track_analysis): the path can be coloured by a MEASURED channel at each position's time; the
timeline's window (a lap, a braking event, a Lab stretch) is highlighted and, with "follow", fitted; hovering the path
moves the timeline's hover cursor so every chart shows that instant. Still the recorded path, never the circuit.
"""
import math

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QTransform
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
                               QVBoxLayout, QWidget)

from stintoryx.tracks import race_track_analysis as ta
from stintoryx.tracks.race_spatial_track import cached_track
from stintoryx.tracks.race_spatial_track import build_track, nearest_sample, position_at
from stintoryx.ui.i18n import tr
from stintoryx.ui.theme import COLORS

SEGMENT_COLOURS = ('accent', 'ok', 'warn', 'err')
ZOOM_STEP = 1.25
MAX_ZOOM = 200.0
HOVER_RADIUS_PX = 12
FOLLOW_DEBOUNCE_MS = 120
FIT_MARGIN = 0.85


def _label(name=None):
    label = QLabel()
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    if name:
        label.setObjectName(name)
    return label


class TrackCanvas(QWidget):
    """Equal-scale planar drawing with zoom, pan and fit. Reads its data from the owner view."""

    def __init__(self, owner, parent=None, *, follows=True):
        super().__init__(parent)
        self.follows = follows          # fits the highlighted stretch (the 3D minimap keeps its overview)
        self.manual = False             # the user zoomed or panned: follow waits until Fit
        self._fitted_stretch = False
        self._hover = None
        self.setMouseTracking(True)
        self.owner = owner
        self.zoom, self.pan = 1.0, QPointF(0, 0)
        self._press, self._dragged = None, False
        self.setMinimumSize(220, 160)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setAccessibleName(tr('race_track_view.title'))

    # -- geometry -------------------------------------------------------------
    def _area(self):
        return QRectF(self.rect()).adjusted(12, 12, -12, -26)

    def _base_scale(self):
        track = self.owner.track
        x0, y0, x1, y1 = track['bounds']
        area = self._area()
        return min(area.width() / max(x1 - x0, 1.0), area.height() / max(y1 - y0, 1.0))

    def to_screen(self, x, y):
        x0, y0, x1, y1 = self.owner.track['bounds']
        area = self._area()
        s = self._base_scale() * self.zoom
        return QPointF(area.center().x() + (x - (x0 + x1) / 2) * s + self.pan.x(),
                       area.center().y() - (y - (y0 + y1) / 2) * s + self.pan.y())  # data y up

    def transform(self):
        """World metres -> screen: the same mapping as to_screen(), applied by Qt in C++."""
        x0, y0, x1, y1 = self.owner.track['bounds']
        area = self._area()
        s = self._base_scale() * self.zoom
        t = QTransform()
        t.translate(area.center().x() + self.pan.x(), area.center().y() + self.pan.y())
        t.scale(s, -s)  # data y up
        t.translate(-(x0 + x1) / 2, -(y0 + y1) / 2)
        return t

    def to_world(self, point):
        x0, y0, x1, y1 = self.owner.track['bounds']
        area = self._area()
        s = self._base_scale() * self.zoom
        return ((point.x() - self.pan.x() - area.center().x()) / s + (x0 + x1) / 2,
                -(point.y() - self.pan.y() - area.center().y()) / s + (y0 + y1) / 2)

    def fit(self):
        self.zoom, self.pan = 1.0, QPointF(0, 0)
        self._fitted_stretch = False
        self.update()

    def refit(self):
        """Fit button / double click: follow again, to the current stretch when there is one."""
        self.manual = False
        bounds = self.owner.stretch_bounds() if self.follows and self.owner.following() else None
        self.fit() if bounds is None else self.fit_bounds(bounds)

    def fit_bounds(self, bounds):
        """Zoom and pan so the world box (x0, y0, x1, y1) fills the drawing area."""
        b = self.owner.track.get('bounds')
        if not bounds or not b:
            return
        area, s0 = self._area(), self._base_scale()
        w, h = max(bounds[2] - bounds[0], 5.0), max(bounds[3] - bounds[1], 5.0)
        self.zoom = min(MAX_ZOOM, max(1.0, FIT_MARGIN * min(area.width() / (w * s0), area.height() / (h * s0))))
        s = s0 * self.zoom
        x0, y0, x1, y1 = b
        self.pan = QPointF(-((bounds[0] + bounds[2]) / 2 - (x0 + x1) / 2) * s,
                           ((bounds[1] + bounds[3]) / 2 - (y0 + y1) / 2) * s)
        self._fitted_stretch = True
        self.update()

    def manual_zoom(self, factor, anchor=None):
        """A user zoom (wheel or button): follow waits until Fit."""
        self.manual = True
        self.zoom_by(factor, anchor)

    def zoom_by(self, factor, anchor=None):
        if not self.owner.ready:
            return
        anchor = anchor or self._area().center()
        new_zoom = min(MAX_ZOOM, max(1.0, self.zoom * factor))
        factor = new_zoom / self.zoom
        # Keep the point under the anchor fixed while zooming.
        self.pan = QPointF(anchor.x() - (anchor.x() - self.pan.x() - self._area().center().x()) * factor
                           - self._area().center().x(),
                           anchor.y() - (anchor.y() - self.pan.y() - self._area().center().y()) * factor
                           - self._area().center().y())
        self.zoom = new_zoom
        if self.zoom == 1.0:
            self.pan = QPointF(0, 0)
        self.update()

    # -- interaction ----------------------------------------------------------
    def wheelEvent(self, event):
        steps = event.angleDelta().y() / 120.0
        if steps:
            self.manual_zoom(ZOOM_STEP ** steps, event.position())
        event.accept()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press, self._dragged = event.position(), False

    def mouseMoveEvent(self, event):
        if self._press is None:
            self._hover_at(event.position())
            return
        delta = event.position() - self._press
        if self._dragged or abs(delta.x()) + abs(delta.y()) > 4:
            if not self._dragged:
                self.manual = True
                self.clear_hover()
            self._dragged = True
            self.pan += delta
            self._press = event.position()
            self.update()

    def mouseReleaseEvent(self, event):
        if self._press is not None and not self._dragged and self.owner.ready:
            self.owner.select_at(self, event.position())
        self._press = None

    def mouseDoubleClickEvent(self, event):
        self.refit()

    def _hover_at(self, pos):
        if not self.owner.ready:
            return
        index = self.pick(pos)
        if index != self._hover:
            self._hover = index
            self.owner.hover(index, self)

    def pick(self, pos):
        """The recorded sample within HOVER_RADIUS_PX of a screen point (inside the stretch when there is one)."""
        x, y = self.to_world(pos)
        return self.owner.nearest_index().nearest(x, y, HOVER_RADIUS_PX / (self._base_scale() * self.zoom),
                                                  self.owner.allowed())

    def clear_hover(self):
        if self._hover is not None:
            self._hover = None
            self.owner.hover(None, self)

    def leaveEvent(self, event):
        self.clear_hover()
        super().leaveEvent(event)

    def hideEvent(self, event):         # a tab switch hides the map without a leave event
        self.clear_hover()
        super().hideEvent(event)

    # -- painting -------------------------------------------------------------
    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.drawPixmap(0, 0, self._layer())
            selected = self.owner.highlight() if self.owner.ready else None
            if selected is not None:
                p.setRenderHint(QPainter.Antialiasing)
                point = self.to_screen(selected['x'], selected['y'])
                accent = QColor(COLORS['accent'])
                p.setPen(QPen(accent, 1, Qt.DashLine))
                p.drawLine(QPointF(point.x(), 0), QPointF(point.x(), self.height()))
                p.drawLine(QPointF(0, point.y()), QPointF(self.width(), point.y()))
                p.setPen(QPen(QColor(COLORS['bg_input']), 2))
                p.setBrush(accent)
                p.drawEllipse(point, 6, 6)
        finally:
            p.end()

    def _layer(self):
        """PERF-03: the recorded path cached as a pixmap; a cursor move only draws the marker over it.

        A 38 min stint is 22 648 positions: redrawing them took ~32 ms per canvas on every cursor move
        (2D card and 3D minimap on each playback frame).
        """
        track = self.owner.track
        key = (self.size().toTuple(), self.devicePixelRatioF(), self.zoom, self.pan.x(), self.pan.y(),
               self.owner.ready, None if self.owner.ready else self.owner.empty_text(),
               tuple(COLORS.get(k) for k in ('bg_input', 'border', 'text', 'text_dim', *SEGMENT_COLOURS)),
               self.owner.mode, self.owner.stretch_key())
        cache = getattr(self, '_cache', None)
        if cache is None or cache[0] is not track or cache[1] != key:
            dpr = key[1]
            layer = QPixmap(max(1, round(self.width() * dpr)), max(1, round(self.height() * dpr)))
            layer.setDevicePixelRatio(dpr)
            layer.fill(Qt.transparent)
            p = QPainter(layer)
            try:
                self._paint_static(p)
            finally:
                p.end()
            self._cache = cache = (track, key, layer)
        return cache[2]

    def _paint_static(self, p):
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(COLORS['bg_input']))
        p.setPen(QPen(QColor(COLORS['border']), 1))
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        if not self.owner.ready:
            p.setPen(QColor(COLORS['text_dim']))
            p.drawText(self._area(), Qt.AlignCenter | Qt.TextWordWrap, self.owner.empty_text())
            return
        p.setClipRect(self.rect())
        segments = self.owner.track['segments']
        transform = self.transform()
        colors, stretch = self.owner.colors(), self.owner.stretch
        if colors or stretch:
            self._paint_analysis(p, segments, transform, colors, stretch)
            segments = ()                                    # drawn above
        for n, (segment, polygon) in enumerate(zip(segments, self.owner.polygons())):
            colour = QColor(COLORS[SEGMENT_COLOURS[n % len(SEGMENT_COLOURS)]])
            pen = QPen(colour, 2.0, Qt.SolidLine if n % 2 == 0 else Qt.DashLine)
            if len(polygon) == 1:
                p.setPen(pen)
                p.drawEllipse(self.to_screen(*segment['points'][0]), 2, 2)
                continue
            pen.setCosmetic(True)  # 2 px on screen whatever the zoom, as before
            p.save()
            p.setTransform(transform, True)
            p.setPen(pen)
            p.drawPolyline(polygon)  # never closed: a recorded path keeps its open ends
            p.restore()
        segments = self.owner.track['segments']
        text = QColor(COLORS['text'])
        start = self.to_screen(*segments[0]['points'][0])
        end = self.to_screen(*segments[-1]['points'][-1])
        p.setPen(QPen(text, 2))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(start, 6, 6)                       # start of the recording: open circle
        p.setBrush(text)
        p.drawRect(QRectF(end.x() - 4, end.y() - 4, 8, 8))  # end of the recording: filled square
        p.setBrush(Qt.NoBrush)
        self._paint_scale(p)

    def _paint_analysis(self, p, segments, transform, colors, stretch):
        """TRACK-VIS-02: runs of one colour per segment (measured channel or the plain accent), the stretch on top.

        Colours are quantised so a stint is a few thousand polylines, drawn once into the cached layer."""
        plain = QColor(COLORS['accent'])
        none = QColor(COLORS['text_dim'])

        def colour_of(i):
            rgb = colors.get(i)
            if rgb is None:
                return none if colors else plain
            return QColor.fromRgbF(*(round(c * 24) / 24 for c in rgb))

        def edge_colour(i, j):
            if colors and (i not in colors or j not in colors):
                return none                                  # no recorded sample at one end: unavailable
            return colour_of(i)

        def runs(segment):
            idx, pts, out, key, run = segment['indices'], segment['points'], [], None, []
            for k in range(1, len(pts)):
                i, j = idx[k - 1], idx[k]
                k_key = (edge_colour(i, j).rgba(), stretch is None or (i in stretch and j in stretch))
                if k_key != key:
                    if len(run) >= 2:
                        out.append((key, run))
                    key, run = k_key, [pts[k - 1]]
                run.append(pts[k])
            if len(run) >= 2:
                out.append((key, run))
            return out

        key = (self.owner.track, id(colors), self.owner.stretch_key(), COLORS.get('accent'), COLORS.get('text_dim'))
        cached = getattr(self.owner, '_runs', None)
        if cached is None or cached[0] != key:
            groups = {}                                  # one path per (colour, inside): few draw calls per frame
            for segment in segments:
                for group, run in runs(segment):
                    path = groups.setdefault(group, QPainterPath())
                    path.moveTo(*run[0])
                    for x, y in run[1:]:
                        path.lineTo(x, y)
            pieces = list(groups.items())
            singles = [(segment['indices'][0], segment['points'][0]) for segment in segments
                       if len(segment['points']) == 1]
            self.owner._runs = cached = (key, pieces, singles)
        pieces, singles = cached[1], cached[2]
        passes = ((True, 2.0, False), (False, 3.5, True)) if stretch else ((False, 2.0, False),)
        p.save()
        p.setTransform(transform, True)
        for dim, width, only_inside in passes:
            for (rgba, inside), run in pieces:
                if only_inside and not inside:
                    continue
                colour = QColor.fromRgba(rgba)
                if dim:
                    colour.setAlphaF(0.28)
                pen = QPen(colour, width)
                pen.setCosmetic(True)
                p.setPen(pen)
                p.drawPath(run)
        p.restore()
        p.setPen(Qt.NoPen)
        for i, point in singles:
            colour = colour_of(i)
            if stretch and i not in stretch:
                colour.setAlphaF(0.28)
            p.setBrush(colour)
            p.drawEllipse(self.to_screen(*point), 2.5, 2.5)
        p.setBrush(Qt.NoBrush)
        if stretch:                                          # selected samples with no selected neighbour
            for segment in segments:
                idx = segment['indices']
                for k, i in enumerate(idx):
                    if i in stretch and not ((k and idx[k - 1] in stretch) or (k + 1 < len(idx) and idx[k + 1] in stretch)):
                        p.setPen(Qt.NoPen)
                        p.setBrush(colour_of(i))
                        p.drawEllipse(self.to_screen(*segment['points'][k]), 3, 3)
            p.setBrush(Qt.NoBrush)

    def _paint_scale(self, p):
        s = self._base_scale() * self.zoom  # px per metre
        target = self.width() / 5 / s
        magnitude = 10 ** math.floor(math.log10(max(target, 1e-6)))
        metres = next(m * magnitude for m in (1, 2, 5, 10) if m * magnitude >= target)
        length = metres * s
        y = self.height() - 10
        p.setPen(QPen(QColor(COLORS['text_dim']), 2))
        p.drawLine(QPointF(12, y), QPointF(12 + length, y))
        p.drawText(QPointF(18 + length, y + 4), f'{metres:g} m')


class RaceTrackView(QFrame):
    """Recorded-path card: provenance, limits, canvas, zoom/fit controls, time link."""

    def __init__(self, parent=None, *, allow_3d=True):
        super().__init__(parent)
        self.setObjectName('StatusCard')
        self.track = build_track(None)
        self._timeline = None
        self._allow_3d = allow_3d
        self._recording = None      # RE-TRACK-3D: path loaded in Analyze, for the 3D ghost laps
        self._window3d = None
        self._selected = None
        self._compact = False
        self._window = None
        self._canvases = []
        self.mode = 'path'                  # TRACK-VIS-02: path | speed | brake | throttle
        self.stretch = None                 # sample indices of the timeline window, when it is a stretch
        self._stretch_key = self._stretch_bounds = None
        self._hover_owner = None
        self._channels = {}
        self._follow_timer = QTimer(self)
        self._follow_timer.setSingleShot(True)
        self._follow_timer.setInterval(FOLLOW_DEBOUNCE_MS)
        self._follow_timer.timeout.connect(self._window_settled)
        self.setStyleSheet(
            f"QLabel#RaceTrackViewNote {{ color:{COLORS['text_dim']}; font-size:11px; }}")
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 10)
        root.setSpacing(4)
        self._title = _label('CardLabel')
        self._summary = _label('CardValue')
        root.addWidget(self._title)
        root.addWidget(self._summary)
        self.canvas = TrackCanvas(self)
        self._canvases.append(self.canvas)
        root.addWidget(self.canvas, 1)
        controls = QHBoxLayout()
        self._zoom_in, self._zoom_out = QPushButton(), QPushButton()
        self._fit, self._open = QPushButton(), QPushButton()
        self._open3d = QPushButton()
        self._open3d.setObjectName('AccentButton')
        self._zoom_in.clicked.connect(lambda: self.canvas.manual_zoom(ZOOM_STEP))
        self._zoom_out.clicked.connect(lambda: self.canvas.manual_zoom(1 / ZOOM_STEP))
        self._fit.clicked.connect(self.canvas.refit)
        self._open.clicked.connect(self.open_window)
        self._open3d.clicked.connect(self.open_3d)
        for button in (self._zoom_out, self._zoom_in, self._fit, self._open, self._open3d):
            controls.addWidget(button)
        self._mode_box, self._follow, self._legend, self._readout = self._analysis_widgets()
        self._sets = [(self._mode_box, self._follow, self._legend, self._readout)]
        controls.addWidget(self._mode_box)
        controls.addWidget(self._follow)
        controls.addStretch(1)
        root.addLayout(controls)
        root.addWidget(self._legend)
        root.addWidget(self._readout)
        self._time = _label('RaceTrackViewNote')
        self._note = _label('RaceTrackViewNote')
        root.addWidget(self._time)
        root.addWidget(self._note)
        self.refresh()

    @property
    def ready(self):
        return self.track.get('status') == 'ready'

    def polygons(self):
        """Per-segment world polygons (metres), built once per track and shared by all canvases."""
        cached = getattr(self, '_polygons', None)
        if cached is None or cached[0] is not self.track:
            cached = (self.track, [QPolygonF([QPointF(x, y) for x, y in s['points']])
                                   for s in self.track['segments']])
            self._polygons = cached
        return cached[1]

    # -- data -----------------------------------------------------------------
    def bind_timeline(self, timeline_view):
        self._timeline = timeline_view
        timeline_view.series_changed.connect(self.reload)
        timeline_view.model.cursor_changed.connect(self._cursor_moved)
        timeline_view.model.view_changed.connect(self._window_moved)
        self.reload()

    def _highlight_key(self):
        hl = self.highlight()
        return None if hl is None else (hl['index'], hl['x'], hl['y'])

    def _cursor_moved(self, *_):
        # PERF-02: the marker only jumps between REAL samples; skip canvas repaints while it stays put.
        before = getattr(self, '_painted_highlight', None)
        self.refresh(repaint=False)
        if self._painted_highlight != before:
            for canvas in self._canvases:
                canvas.update()

    def reload(self, *_):
        spatial = getattr(self._timeline, 'spatial', None)
        self.track = cached_track(spatial)
        self._loaded = spatial is not None
        self._selected = None
        self._channels = ta.channels_of(getattr(self._timeline, 'series', None))
        self.stretch = self._stretch_key = self._stretch_bounds = None
        self._set_readout('')
        if self._hover_owner is not None:
            self.hover(None, self._hover_owner)
        for canvas in self._canvases:
            canvas._hover, canvas.manual = None, False
            canvas.fit()
        self._window_settled()                      # a window already set before this recording was bound

    # -- TRACK-VIS-02 -------------------------------------------------------------
    def colors(self):
        """Per-sample colours of the current mode, computed once per (track, channels, mode)."""
        key = (self.track, id(self._channels), self.mode)
        cached = getattr(self, '_colors', None)
        if cached is None or cached[0] != key:
            colors, legend = ta.path_colors(self.track, self.mode, self._channels) if self.ready else ({}, None)
            self._colors = cached = (key, colors, legend)
        return cached[1]

    def stretch_key(self):
        return self._stretch_key

    def stretch_bounds(self):
        return self._stretch_bounds

    def following(self):
        return self._follow.isChecked()

    def nearest_index(self):
        cached = getattr(self, '_nearest', None)
        if cached is None or cached[0] is not self.track:
            self._nearest = cached = (self.track, ta.NearestIndex(self.track))
        return cached[1]

    def _analysis_widgets(self):
        """Mode selector, follow toggle, legend and readout (the card's set, and the floating map's own set)."""
        box = QComboBox()
        for mode in ta.PATH_MODES:
            box.addItem('', mode)
        box.currentIndexChanged.connect(lambda _i, b=box: self._mode_changed(b))
        follow = QCheckBox()
        follow.setChecked(True)
        follow.toggled.connect(self._follow_toggled)
        return box, follow, _label('RaceTrackViewNote'), _label('RaceTrackViewNote')

    def _follow_toggled(self, on):
        for _box, follow, _legend, _readout in self._sets:
            if follow.isChecked() != on:
                follow.blockSignals(True)
                follow.setChecked(on)
                follow.blockSignals(False)
        if on:
            self._window_settled()

    def _mode_changed(self, box=None):
        self.mode = (box or self._mode_box).currentData() or 'path'
        for other, _follow, _legend, _readout in self._sets:
            if other.currentData() != self.mode:
                other.blockSignals(True)
                other.setCurrentIndex(max(0, other.findData(self.mode)))
                other.blockSignals(False)
        self.refresh()

    def set_mode(self, mode):
        self._mode_box.setCurrentIndex(max(0, self._mode_box.findData(mode)))

    def _window_settled(self):
        """The timeline window moved (lap, braking event, Lab stretch, chart zoom): highlight and fit it."""
        model = getattr(self._timeline, 'model', None)
        lo, hi = (model.lo, model.hi) if model is not None else (None, None)
        partial = ta.is_partial(self.track, lo, hi)
        indices = ta.window_indices(self.track, lo, hi) if partial else []
        self.stretch = frozenset(indices) or None
        self._stretch_key = None if self.stretch is None else (lo, hi, len(indices))
        self._stretch_bounds = ta.window_bounds(self.track, indices) if indices else None
        self._gap = partial and not indices        # a window with no recorded position (a GPS gap)
        if self._follow.isChecked():
            for canvas in self._canvases:
                if not canvas.follows or canvas.manual:
                    continue
                if self._stretch_bounds is not None:
                    canvas.fit_bounds(self._stretch_bounds)
                elif canvas._fitted_stretch:
                    canvas.fit()                    # back to the whole path, never a stale stretch framing
        self.refresh()

    def hover(self, index, canvas=None):
        """Hovering the path: the timeline's hover cursor follows (charts and instruments show that instant).

        Only the canvas that set the transient cursor ends it (card, floating window and 3D minimap share it)."""
        model = getattr(self._timeline, 'model', None)
        values = ta.readout(self.track, self._channels, index) if self._synced() else None
        if values is None:
            if canvas is None or canvas is self._hover_owner:
                self._hover_owner = None
                if model is not None:
                    model.end_hover()
                self._set_readout('')
            return
        self._hover_owner = canvas
        model.hover_cursor(values['time'])

        def num(name, fmt):
            v = values.get(name)
            return '—' if v is None else fmt.format(v)
        self._readout.setText(tr('race_track_view.readout').format(
            speed=num('Ground Speed', '{:.0f}'), brake=num('Brake Pos', '{:.0f}'), throttle=num('Throttle Pos', '{:.0f}'),
            dist=num('Lap Dist', '{:.0f}'), t=f"{values['time']:.2f}"))
        self._set_readout(self._readout.text())

    def _set_readout(self, text):
        for n, (_box, _follow, _legend, readout) in enumerate(self._sets):
            readout.setText(text)
            readout.setVisible(bool(text) and (n > 0 or not self._compact))

    def _cursor(self):
        model = getattr(self._timeline, 'model', None)
        return getattr(model, 'cursor', None)

    def _synced(self):
        return self.ready and self.track['timed'] and bool(getattr(self._timeline, 'series', None))

    def marker(self):
        return position_at(self.track, self._cursor()) if self._synced() else None

    def highlight(self):
        return self.marker() or self._selected

    def allowed(self):
        """Samples a pick may return now: None = any (whole recording or no time link), else the samples of the
        timeline's CURRENT window (empty inside a GPS gap). Computed from the model at once, never the debounced one."""
        model = getattr(self._timeline, 'model', None)
        if model is None or not self.track.get('timed') or not ta.is_partial(self.track, model.lo, model.hi):
            return None
        key = (self.track, model.lo, model.hi)
        cached = getattr(self, '_allowed', None)
        if cached is None or cached[0] != key:
            self._allowed = cached = (key, frozenset(ta.window_indices(self.track, model.lo, model.hi)))
        return cached[1]

    def _window_moved(self):
        """The window changed: a hover outside it ends now; fitting and the layer wait for the debounce."""
        allowed = self.allowed()
        for canvas in list(self._canvases):
            if canvas._hover is not None and allowed is not None and canvas._hover not in allowed:
                canvas.clear_hover()
        self._follow_timer.start()

    def select_at(self, canvas, pos):
        """Click: only a recorded sample within reach of the click (of the current window, if any) is selected."""
        index = canvas.pick(pos)
        if index is None:
            return                                   # blank map space or outside the window: nothing moves
        times = self.track.get('times') if self._synced() else None
        if times is not None and index < len(times):
            self._selected = None
            self._timeline.model.set_cursor(times[index])
        else:
            x, y = self.nearest_index().xy[index]
            self._selected = {'index': index, 'x': x, 'y': y, 'time': None}   # no time: nothing else moves
        self.refresh()

    def select_point(self, x, y):
        sample = nearest_sample(self.track, x, y)
        if sample is None:
            return
        if self._synced() and sample['time'] is not None:
            self._selected = None
            self._timeline.model.set_cursor(sample['time'])  # shared cursor: plots and instruments follow
        else:
            self._selected = sample  # shown, but with no time: nothing else moves
        self.refresh()

    # -- presentation ---------------------------------------------------------
    def empty_text(self):
        if not getattr(self, '_loaded', False):
            return tr('race_track_view.empty_no_recording')
        reason = self.track.get('reason_code') or 'no_data'
        key = f'race_track_view.reason_{reason}'
        text = tr(key)
        return text if text != key else tr('race_track_view.reason_no_data')

    def set_compact(self, compact):
        self._compact = compact
        self.refresh()

    def open_window(self):
        if self._window is None:
            window = QWidget(self, Qt.Window)
            window.setWindowTitle(tr('race_track_view.window_title'))
            window.setObjectName('StintoryxTrackWindow')
            window.setStyleSheet(f"QWidget#StintoryxTrackWindow {{ background:{COLORS['bg_panel']}; }}")
            layout = QVBoxLayout(window)
            canvas = TrackCanvas(self, window)
            layout.addWidget(canvas, 1)
            widgets = self._analysis_widgets()
            row = QHBoxLayout()
            row.addWidget(widgets[0])
            row.addWidget(widgets[1])
            row.addStretch(1)
            layout.addLayout(row)
            layout.addWidget(widgets[2])
            layout.addWidget(widgets[3])
            widgets[0].setCurrentIndex(max(0, widgets[0].findData(self.mode)))
            widgets[1].setChecked(self.following())
            self._sets.append(widgets)
            window.resize(900, 700)
            self._canvases.append(canvas)
            self._window = window
            self._window_canvas = canvas
            self.refresh()
        self._window.show()
        self._window.raise_()
        # P2: a stretch settled before the window existed is framed once the canvas has its size
        canvas = self._window_canvas
        QTimer.singleShot(0, lambda: (self.following() and not canvas.manual and self._stretch_bounds is not None
                                      and canvas.fit_bounds(self._stretch_bounds)))

    # -- RE-TRACK-3D ------------------------------------------------------------
    def add_canvas(self, parent=None):
        """Extra 2D canvas sharing this track, highlight and cursor (e.g. the 3D minimap)."""
        canvas = TrackCanvas(self, parent, follows=False)
        self._canvases.append(canvas)
        canvas.fit()
        return canvas

    def set_recording(self, path):
        self._recording = str(path) if path else None
        if self._window3d is not None:
            self._window3d.set_recording(self._recording)

    def set_catalog(self, sessions):
        """V2.1: History catalog, forwarded to the 3D viewer as candidate reference recordings."""
        self._catalog = list(sessions or [])
        if self._window3d is not None:
            self._window3d.set_catalog(self._catalog)

    def close_windows(self):
        for window in (self._window3d, self._window):
            if window is not None:
                window.close()

    def open_3d(self):
        """3D viewer in its own window, on the same timeline and recording (created on demand)."""
        if self._window3d is None:
            from stintoryx.ui.widgets.race_track_3d_panel import RaceTrack3DPanel
            # V1.1: NO QWidget parent. A QOpenGLWidget created anywhere under Stintoryx's main window
            # (even in a child with Qt.Window) makes Qt recreate the main window's native surface:
            # it hid and reappeared. This view owns the window instead and destroys it with itself.
            panel = RaceTrack3DPanel()
            panel.setAttribute(Qt.WA_QuitOnClose, False)    # closing Stintoryx is never held by it
            self.destroyed.connect(panel.deleteLater)
            panel.setWindowTitle(tr('race_track_3d.window_title'))
            panel.setStyleSheet(f"QWidget#RaceTrack3DPanel {{ background:{COLORS['bg_panel']}; }}")
            panel.resize(1280, 800)
            if self._timeline is not None:
                panel.bind_timeline(self._timeline)
            panel.set_recording(self._recording)
            panel.set_catalog(getattr(self, '_catalog', []))
            self._window3d = panel
        self._window3d.show()
        self._window3d.raise_()
        return self._window3d

    def refresh(self, *_, repaint=True):
        t = self.track
        self._title.setText(tr('race_track_view.title').upper())
        self._zoom_in.setText(tr('race_track_view.zoom_in'))
        self._zoom_out.setText(tr('race_track_view.zoom_out'))
        self._fit.setText(tr('race_track_view.fit'))
        self._open.setText(tr('race_track_view.open_window'))
        if self.ready:
            full = tr('race_track_view.summary').format(
                length=f"{t['length_m']:.0f}", segments=len(t['segments']),
                valid=t['valid_count'], invalid=t['invalid_count'], jumps=t['jump_count'])
            short = tr('race_track_view.summary_compact').format(
                length=f"{t['length_m']:.0f}", segments=len(t['segments']))
            # Short windows: one line, full counts and provenance in the tooltip.
            self._summary.setText(short if self._compact else full)
            tip = chr(10).join((full, tr('race_track_view.provenance')))
            self._summary.setToolTip(tip if self._compact else '')
            self._note.setText(tr('race_track_view.provenance'))
        else:
            self._summary.setText(self.empty_text())
            self._note.setText('')
        marker = self.marker()
        if not self.ready:
            self._time.setText('')
        elif not t['timed']:
            key = f"race_track_view.time_reason_{t['time_reason']}"
            reason = tr(key) if tr(key) != key else tr('race_track_view.time_reason_no_times')
            self._time.setText(tr('race_track_view.no_time_link').format(reason=reason))
        elif marker is None:
            self._time.setText(tr('race_track_view.time_link_idle').format(
                phase=f"{(t['phase_uncertainty_s'] or 0) * 1000:.0f}"))
        else:
            self._time.setText(tr('race_track_view.time_link').format(
                t=f"{marker['sample_time']:.3f}", age=f"{marker['age_s'] * 1000:.0f}",
                phase=f"{(t['phase_uncertainty_s'] or 0) * 1000:.0f}"))
        for button in (self._zoom_in, self._zoom_out, self._fit):
            button.setEnabled(self.ready)
        timed = self.ready and t['timed']
        for box, follow, _legend, _readout in self._sets:
            for i, mode in enumerate(ta.PATH_MODES):
                box.setItemText(i, tr(f'race_track_view.mode_{mode}'))
            box.setToolTip(tr('race_track_view.mode_tip'))
            follow.setText(tr('race_track_view.follow'))
            follow.setToolTip(tr('race_track_view.follow_tip'))
            box.setEnabled(timed)
            follow.setEnabled(timed)
        legend = self._colors[2] if self.mode != 'path' and self.colors() else None
        if legend:
            self._legend.setText(tr('race_track_view.legend').format(
                what=tr(f'race_track_view.mode_{self.mode}'), lo=f'{legend[0]:.0f}', hi=f'{legend[1]:.0f}',
                unit=legend[2]))
        elif self.mode != 'path' and timed:
            self._legend.setText(tr('race_track_view.legend_none'))
        else:
            self._legend.setText('')
        if self.stretch:
            self._legend.setText((self._legend.text() + ' ' + tr('race_track_view.stretch').format(
                n=len(self.stretch))).strip())
        elif getattr(self, '_gap', False):
            self._legend.setText((self._legend.text() + ' ' + tr('race_track_view.stretch_gap')).strip())
        self.canvas.setVisible(not self._compact)
        for widget in (self._zoom_in, self._zoom_out, self._fit, self._note):
            widget.setVisible(not self._compact)
        self._open.setVisible(self.ready)
        # Compact label: the 2D card keeps its geometry; the full text is the tooltip/accessible name.
        self._open3d.setText('3D')
        self._open3d.setToolTip(tr('race_track_3d.open'))
        self._open3d.setAccessibleName(tr('race_track_3d.open'))
        self._open3d.setVisible(self.ready and self._allow_3d)
        self._time.setVisible(bool(self._time.text()) and not self._compact)
        for widget in (self._mode_box, self._follow):
            widget.setVisible(self.ready and not self._compact)
        self._legend.setVisible(bool(self._legend.text()) and not self._compact)
        self._readout.setVisible(bool(self._readout.text()) and not self._compact)
        for box, follow, legend, readout in self._sets[1:]:          # the floating map: always its own controls
            legend.setText(self._legend.text())
            readout.setText(self._readout.text())
            box.setVisible(self.ready)
            follow.setVisible(self.ready)
            legend.setVisible(bool(legend.text()))
            readout.setVisible(bool(readout.text()))
        self.setAccessibleDescription(self._summary.text())
        self._painted_highlight = self._highlight_key()
        if repaint:
            for canvas in self._canvases:
                canvas.update()

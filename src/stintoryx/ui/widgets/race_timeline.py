"""DATA-02D: synchronized offline telemetry viewer on a common GPS Time axis.

Consumes only the ``timeline`` contract produced by ``stintoryx.telemetry.race_duckdb``:
  * reference clock  -> measured GPS Time (continuity checked by the reader);
  * continuous series -> 'reconstructed' (measured reference tick per sample,
                         phase inside one own period NOT proven);
  * event series     -> 'measured' (own timestamp on the same clock).
Rules enforced here:
  * the cursor readout uses the last REAL sample at or before the cursor and
    shows its age; values are never interpolated or extrapolated;
  * lines between samples are a visual guide only; when zoomed in, the real
    sample positions are drawn as markers;
  * channels marked 'not_alignable' are never placed on the common axis.
"""
from bisect import bisect_left, bisect_right

from PySide6.QtCore import QLineF, QObject, QPointF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QPushButton, QScrollBar, QSizePolicy, QToolTip,
    QVBoxLayout, QWidget,
)

from stintoryx.ui.i18n import tr

MIN_SPAN_S = 0.2
_AGE_VISIBLE_S = 0.0005
_ZOOM_STEP = 0.8
_DECIMALS = {'km/h': 1, '%': 1, 'RPM': 0, 'm': 1, '': 0}

CHANNEL_COLORS = {
    'Ground Speed': '#38bdf8',   # Cyan
    'Throttle Pos': '#34d399',   # Emerald green
    'Brake Pos': '#f43f5e',      # Rose / Red
    'Engine RPM': '#c084fc',     # Purple
    'Steering Pos': '#fbbf24',   # Amber
    'Gear': '#818cf8',           # Indigo
    'Lap Dist': '#94a3b8',       # Slate
}


def _luminance(colour):
    c = QColor(colour)
    v = [x / 255 for x in (c.red(), c.green(), c.blue())]
    v = [x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4 for x in v]
    return .2126 * v[0] + .7152 * v[1] + .0722 * v[2]


def readable_colour(colour, background, minimum=3.0):
    """Channel colour darkened (light themes) until it reaches a graphics contrast of 3:1."""
    c, bg = QColor(colour), _luminance(background)
    for _ in range(12):
        lum = _luminance(c)
        hi, lo = max(lum, bg), min(lum, bg)
        if (hi + .05) / (lo + .05) >= minimum or bg < .5:
            break
        c = c.darker(115)
    return c.name()


def channel_label(name):
    """Literal keys so the i18n catalog test can verify every label."""
    labels = {
        'Ground Speed': tr('race.telemetry.speed'),
        'Throttle Pos': tr('race.telemetry.throttle'),
        'Brake Pos': tr('race.telemetry.brake'),
        'Engine RPM': tr('race.timeline.ch_rpm'),
        'Steering Pos': tr('race.timeline.ch_steering'),
        'Lap Dist': tr('race.timeline.ch_distance'),
        'Gear': tr('race.timeline.ch_gear'),
    }
    return labels.get(name, name)


def _fmt(value, unit):
    if unit == '' and float(value).is_integer():
        return str(int(value))
    return f'{value:.{_DECIMALS.get(unit, 2)}f}'


class TimelineSeries:
    """Real samples with their time basis. No resampling, no interpolation."""

    def __init__(self, name, unit, times, values, *, kind, basis, hz=None,
                 phase_s=None, plotted=True):
        if len(times) != len(values) or not times:
            raise ValueError('series_shape')
        if any(b < a for a, b in zip(times, times[1:])):
            raise ValueError('series_time_order')
        self.name = name
        self.unit = unit
        self.times = list(times)
        self.values = list(values)
        self.kind = kind            # 'continuous' | 'step'
        self.basis = basis          # 'reconstructed' | 'measured'
        self.hz = hz
        self.phase_s = phase_s
        self.plotted = plotted
        lo, hi = min(self.values), max(self.values)
        self.value_range = (lo, hi)    # TRACK-VIS-02/UI-LAG-01: real min/max, once (not on every cursor move)
        if name in ('Throttle Pos', 'Brake Pos'):
            lo, hi = 0.0, 100.0
        elif unit == '%':
            bound = max(abs(lo), abs(hi), 1.0)
            lo, hi = -bound * 1.05, bound * 1.05
        elif kind == 'step':
            lo, hi = min(0.0, lo) - 0.5, hi + 0.5
        else:
            lo = min(0.0, lo)
            hi = hi * 1.05 if hi > 0 else 1.0
        self.y_lo, self.y_hi = lo, (hi if hi > lo else lo + 1.0)

    def sample_at_or_before(self, t):
        """(time, value) of the last real sample with time <= t, else None.

        Continuous series are not extended past one own period after their last
        sample (no extrapolation). Step series hold the last recorded state.
        """
        i = bisect_right(self.times, t + 1e-9) - 1
        if i < 0:
            return None
        if self.kind == 'continuous' and self.hz and t - self.times[i] > 1.0 / self.hz + 1e-9:
            return None
        return self.times[i], self.values[i]

    def index_range(self, lo, hi):
        a = max(0, bisect_left(self.times, lo) - 1)
        b = min(len(self.times), bisect_right(self.times, hi) + 1)
        return a, b


class TimelineModel(QObject):
    view_changed = Signal()
    cursor_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.t0 = self.t1 = self.lo = self.hi = 0.0
        self.cursor = None
        self._selected = None   # explicit selection (brake event, path click); survives the hover
        self._hovering = False

    def configure(self, t0, t1):
        self.t0, self.t1 = float(t0), float(t1)
        self.lo, self.hi = self.t0, self.t1
        self.cursor = self._selected = None
        self._hovering = False
        self.view_changed.emit()
        self.cursor_changed.emit()

    @property
    def total(self):
        return max(0.0, self.t1 - self.t0)

    def set_view(self, lo, hi):
        total = self.total
        if total <= 0:
            return
        span = min(max(hi - lo, min(MIN_SPAN_S, total)), total)
        lo = min(max(lo, self.t0), self.t1 - span)
        new = (lo, lo + span)
        if new != (self.lo, self.hi):
            self.lo, self.hi = new
            self.view_changed.emit()

    def zoom(self, factor, center=None):
        c = (self.lo + self.hi) / 2 if center is None else center
        frac = 0.5 if self.hi <= self.lo else (c - self.lo) / (self.hi - self.lo)
        span = (self.hi - self.lo) * factor
        self.set_view(c - frac * span, c - frac * span + span)

    def pan(self, dt):
        self.set_view(self.lo + dt, self.hi + dt)

    def reset(self):
        self.set_view(self.t0, self.t1)

    def _clamp(self, t):
        return None if t is None else min(max(float(t), self.t0), self.t1)

    def _move(self, t):
        if t != self.cursor:
            self.cursor = t
            self.cursor_changed.emit()

    def set_cursor(self, t):
        """Explicit selection: the cursor stays here after the mouse leaves a plot."""
        self._selected = self._clamp(t)
        self._hovering = False
        self._move(self._selected)

    def hover_cursor(self, t):
        """Transient cursor under the mouse; end_hover() returns to the selection (or none)."""
        self._hovering = True
        self._move(self._clamp(t))

    def end_hover(self):
        if self._hovering:
            self._hovering = False
            self._move(self._selected)


def readout_parts(series, t):
    """Label, formatted value and age of the real sample shown for instant t."""
    hit = series.sample_at_or_before(t)
    if hit is None:
        return None
    ts, value = hit
    return ts, value, t - ts


class TimelinePlot(QWidget):
    def __init__(self, series, model, parent=None):
        super().__init__(parent)
        self.series = series
        self.model = model
        self._drag_x = None
        self._curve = None  # (key, QPixmap): one cached curve layer per plot, replaced on change
        self.setMouseTracking(True)
        self.setMinimumHeight(76 if series.kind == 'continuous' else 60)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setAccessibleName(channel_label(series.name))
        model.view_changed.connect(self.update)
        model.cursor_changed.connect(self.update)

    def sizeHint(self):
        hint = super().sizeHint()
        hint.setHeight(self.minimumHeight())
        return hint

    # -- geometry -------------------------------------------------------
    def _box(self):
        left = self.fontMetrics().horizontalAdvance('88888.8') + 10
        return self.rect().adjusted(left, 4, -10, -4)

    def _x(self, t, box):
        span = self.model.hi - self.model.lo
        return box.left() + (t - self.model.lo) / span * box.width() if span > 0 else box.left()

    def _y(self, v, box):
        s = self.series
        return box.bottom() - (v - s.y_lo) / (s.y_hi - s.y_lo) * box.height()

    def time_at(self, x):
        box = self._box()
        if box.width() <= 0:
            return None
        frac = min(max((x - box.left()) / box.width(), 0.0), 1.0)
        return self.model.lo + frac * (self.model.hi - self.model.lo)

    # -- painting -------------------------------------------------------
    def paintEvent(self, event):
        from stintoryx.ui.theme import COLORS
        s, m = self.series, self.model
        box = self._box()
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            # Theme surface: a fixed dark canvas hid theme-coloured titles/cursor in light themes.
            frame = box.adjusted(0, -3, 0, 3)  # frame outside the data range: 0/100 % stay visible
            p.fillRect(frame, QColor(COLORS.get('bg_input', '#0b0e14')))
            p.setPen(QPen(QColor(COLORS.get('border', '#161d2b')), 1, Qt.DotLine))
            p.drawLine(box.left(), int(box.center().y()), box.right(), int(box.center().y()))
            p.setPen(QPen(QColor(COLORS.get('border', '#1f2738')), 1))
            p.drawRect(frame)
            if s.unit == '%':
                p.setPen(QPen(QColor(COLORS.get('text_dim', '#7d8590')), 1, Qt.DashLine))
                for ref in (0.0, 100.0):
                    if s.y_lo <= ref <= s.y_hi:
                        y = int(round(self._y(ref, box)))
                        p.drawLine(box.left(), y, box.right(), y)
            p.setPen(QColor(COLORS.get('text_dim', '#7d8590')))
            p.drawText(4, box.top() + p.fontMetrics().ascent(), _fmt(s.y_hi, s.unit))
            p.drawText(4, box.bottom(), _fmt(s.y_lo, s.unit))
            if box.width() <= 2 or m.hi <= m.lo:
                return
            ch_color = readable_colour(CHANNEL_COLORS.get(s.name, COLORS.get('accent', '#38bdf8')),
                                       COLORS.get('bg_input', '#0b0e14'))
            # PERF-02: the curve (thousands of samples) is cached; a cursor move only draws the overlay.
            p.drawPixmap(0, 0, self._curve_layer(box, frame, ch_color))
            p.save()
            p.setClipRect(frame)
            self._paint_cursor(p, box, COLORS)
            p.restore()
            # Channel title with colored indicator badge
            badge_y = box.top() + 6
            p.fillRect(box.left() + 6, badge_y, 4, p.fontMetrics().height() - 4, QColor(ch_color))
            p.setPen(QColor(COLORS.get('text', '#e6edf3')))
            title = f'{channel_label(s.name)} [{s.unit}]' if s.unit else channel_label(s.name)
            p.drawText(box.left() + 14, box.top() + p.fontMetrics().ascent() + 2, title)
        finally:
            p.end()

    def _curve_key(self, box, frame, colour):
        """Everything the curve drawing depends on; any change rebuilds the layer."""
        m = self.model
        return (id(self.series), box.getRect(), frame.getRect(), self.devicePixelRatioF(),
                m.lo, m.hi, m.t1, colour)

    def _curve_layer(self, box, frame, colour):
        key = self._curve_key(box, frame, colour)
        if self._curve is None or self._curve[0] != key:
            dpr = key[3]
            layer = QPixmap(max(1, round(self.width() * dpr)), max(1, round(self.height() * dpr)))
            layer.setDevicePixelRatio(dpr)
            layer.fill(Qt.transparent)
            p = QPainter(layer)
            try:
                p.setRenderHint(QPainter.Antialiasing)
                p.setClipRect(frame)  # include the 0/100 % rows: real curves draw over the references
                p.setPen(QPen(QColor(colour), 1.6))
                a, b = self.series.index_range(self.model.lo, self.model.hi)
                if self.series.kind == 'step':
                    self._paint_steps(p, box, a, b)
                else:
                    self._paint_continuous(p, box, a, b)
            finally:
                p.end()
            self._curve = (key, layer)
        return self._curve[1]

    def _paint_continuous(self, p, box, a, b):
        s = self.series
        n = b - a
        width = max(1, int(box.width()))
        if n > 2 * width:
            # Min/max envelope per pixel column: every drawn point is a real sample (peaks kept).
            # PERF-03: one bisect + C-level min/max per column instead of a Python step per sample
            # (226 480 samples per channel in a 38 min stint).
            m = self.model
            span = (m.hi - m.lo) or 1.0
            left = box.left()
            poly = QPolygonF()
            start = a
            for c in range(int(self._x(s.times[a], box)), int(self._x(s.times[b - 1], box)) + 1):
                edge = m.lo + (c + 1 - left) * span / box.width()      # first time of the next column
                end = min(b, max(start, bisect_left(s.times, edge, start, b)))
                if end > start:
                    chunk = s.values[start:end]
                    poly.append(QPointF(c, self._y(min(chunk), box)))
                    poly.append(QPointF(c, self._y(max(chunk), box)))
                    start = end
            # Same segments as the polyline, drawn as separate lines: Qt stroked this zig-zag polyline
            # with joins at ~160 ms per channel (full 38 min stint); separate lines take < 1 ms.
            # One column per pixel, so antialiasing adds nothing visible.
            p.setRenderHint(QPainter.Antialiasing, False)
            p.drawLines([QLineF(poly[i], poly[i + 1]) for i in range(len(poly) - 1)])
            return
        pts = [QPointF(self._x(s.times[i], box), self._y(s.values[i], box)) for i in range(a, b)]
        if len(pts) >= 2:
            p.drawPolyline(QPolygonF(pts))
        if n and width / n >= 6:
            for pt in pts:
                p.drawEllipse(pt, 2.2, 2.2)

    def _paint_steps(self, p, box, a, b):
        s = self.series
        for i in range(a, b):
            x0 = self._x(s.times[i], box)
            x1 = self._x(s.times[i + 1], box) if i + 1 < len(s.times) else self._x(self.model.t1, box)
            y = self._y(s.values[i], box)
            p.drawLine(QPointF(x0, y), QPointF(x1, y))
            if i + 1 < len(s.times):
                p.drawLine(QPointF(x1, y), QPointF(x1, self._y(s.values[i + 1], box)))
            p.drawEllipse(QPointF(x0, y), 2.2, 2.2)  # measured event instant

    def _paint_cursor(self, p, box, colors):
        t = self.model.cursor
        if t is None or not self.model.lo <= t <= self.model.hi:
            return
        x = self._x(t, box)
        p.setPen(QPen(QColor(colors['text']), 1, Qt.DashLine))
        p.drawLine(QPointF(x, box.top()), QPointF(x, box.bottom()))
        hit = self.series.sample_at_or_before(t)
        if hit is not None:
            # Marker on the REAL sample used by the readout (shows its age).
            p.setPen(QPen(QColor(colors['warn']), 2))
            p.setBrush(QColor(colors['warn']))
            p.drawEllipse(QPointF(self._x(hit[0], box), self._y(hit[1], box)), 3.5, 3.5)
            p.setBrush(Qt.NoBrush)

    # -- interaction ----------------------------------------------------
    def tooltip_text(self, t):
        s = self.series
        parts = readout_parts(s, t)
        rel = t - self.model.t0
        if parts is None:
            return tr('race.timeline.tip_no_sample').format(
                name=channel_label(s.name), t=f'{rel:.3f}')
        ts, value, age = parts
        if s.basis == 'measured':
            basis = tr('race.timeline.basis_measured')
        else:
            basis = tr('race.timeline.basis_reconstructed').format(
                period=f'{(s.phase_s or 0.0) * 1000:.0f}')
        return tr('race.timeline.tip').format(
            name=channel_label(s.name), value=_fmt(value, s.unit), unit=s.unit,
            t=f'{rel:.3f}', sample_t=f'{ts - self.model.t0:.3f}', gps=f'{ts:.3f}',
            age=f'{age:.3f}', basis=basis)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag_x = event.position().x()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_x = None
        super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event):
        x = event.position().x()
        box = self._box()
        if self._drag_x is not None and event.buttons() & Qt.LeftButton and box.width() > 0:
            dt = -(x - self._drag_x) / box.width() * (self.model.hi - self.model.lo)
            self._drag_x = x
            self.model.pan(dt)
        t = self.time_at(x)
        if t is None:
            return
        self.model.hover_cursor(t)
        QToolTip.showText(event.globalPosition().toPoint(), self.tooltip_text(t), self)

    def wheelEvent(self, event):
        delta = event.angleDelta().y() or event.angleDelta().x()
        if not delta:
            event.ignore()
            return
        mods = event.modifiers()
        if mods & Qt.ControlModifier:
            center = self.time_at(event.position().x())
            self.model.zoom(_ZOOM_STEP if delta > 0 else 1 / _ZOOM_STEP, center)
            event.accept()
        elif mods & Qt.ShiftModifier:
            self.model.pan(-(delta / 120.0) * 0.1 * (self.model.hi - self.model.lo))
            event.accept()
        else:
            event.ignore()  # plain wheel keeps scrolling the Race Engineer page

    def leaveEvent(self, event):
        # B1: the hover cursor leaves with the mouse; an explicit selection (if any) comes back.
        QToolTip.hideText()
        self.model.end_hover()
        super().leaveEvent(event)

    def hideEvent(self, event):
        # Leave is not guaranteed when a tab switch or reload hides the plot under the mouse.
        QToolTip.hideText()
        self.model.end_hover()
        super().hideEvent(event)


class TimelineView(QWidget):
    """Session-level synchronized viewer. ``load`` returns True if usable."""
    # RE-VIS-03: notifies presentation panels (vehicle instruments) that series were rebuilt.
    series_changed = Signal()


    def __init__(self, parent=None):
        super().__init__(parent)
        self.model = TimelineModel(self)
        self.series = []
        self.plots = []
        self.unavailable = []
        self._syncing_bar = False
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(4)
        self._sync_label = QLabel('')
        self._sync_label.setWordWrap(True)
        self._sync_label.setTextFormat(Qt.PlainText)
        self._sync_label.hide()
        root.addWidget(self._sync_label)

        controls = QHBoxLayout()
        controls.setContentsMargins(0, 2, 0, 2)
        controls.setSpacing(6)
        self._zoom_in = QPushButton(tr('race.timeline.zoom_in'))
        self._zoom_out = QPushButton(tr('race.timeline.zoom_out'))
        self._reset = QPushButton(tr('race.timeline.reset'))
        for w in (self._zoom_in, self._zoom_out, self._reset):
            w.setObjectName("RaceTimelineBtn")
            controls.addWidget(w)
        self._zoom_in.clicked.connect(lambda: self.model.zoom(_ZOOM_STEP, self.model.cursor))
        self._zoom_out.clicked.connect(lambda: self.model.zoom(1 / _ZOOM_STEP, self.model.cursor))
        self._reset.clicked.connect(self.model.reset)

        self._range_label = QLabel('')
        self._range_label.setObjectName("RaceRangeLabel")
        controls.addWidget(self._range_label, 1)
        root.addLayout(controls)

        self._readout = QLabel(tr('race.timeline.readout_idle'))
        self._readout.setObjectName("RaceTimelineReadout")
        self._readout.setWordWrap(True)
        self._readout.setTextFormat(Qt.PlainText)
        root.addWidget(self._readout)

        self._plot_box = QVBoxLayout()
        self._plot_box.setSpacing(2)
        root.addLayout(self._plot_box)

        self._bar = QScrollBar(Qt.Horizontal)
        self._bar.setObjectName("RaceTimelineScrollBar")
        self._bar.valueChanged.connect(self._bar_moved)
        root.addWidget(self._bar)

        self._hint = QLabel(tr('race.timeline.hint'))
        self._hint.setObjectName('RaceTimelineHint')
        self._hint.setWordWrap(True)
        self._hint.hide()
        root.addWidget(self._hint)

        self._limits = QLabel('')
        self._limits.setWordWrap(True)
        self._limits.setTextFormat(Qt.PlainText)
        self._limits.hide()
        root.addWidget(self._limits)

        self.model.view_changed.connect(self._view_changed)
        self.model.cursor_changed.connect(self._update_readout)
        self._apply_theme()
        self.clear()

    def _apply_theme(self):
        from stintoryx.ui.theme import COLORS
        border = COLORS.get("border", "#1f2738")
        accent = COLORS.get("accent", "#38bdf8")
        text = COLORS.get("text", "#e6edf3")
        text_dim = COLORS.get("text_dim", "#7d8590")
        field, hover, active = COLORS['bg_input'], COLORS['bg_hover'], COLORS['bg_active']

        self.setStyleSheet(f"""
            QPushButton#RaceTimelineBtn {{
                background-color: {hover};
                border: 1px solid {border};
                color: {text};
                border-radius: 4px;
                padding: 4px 10px;
                font-weight: 600;
                font-size: 11px;
                min-height: 24px;
            }}
            QPushButton#RaceTimelineBtn:hover {{
                background-color: {active};
                border-color: {accent};
                color: {text};
            }}
            QPushButton#RaceTimelineBtn:disabled {{
                color: {text_dim};
                border-color: {border};
                background-color: {field};
            }}
            QLabel#RaceRangeLabel {{
                font-family: 'Consolas', 'JetBrains Mono', 'Segoe UI Mono', monospace;
                font-size: 11px;
                color: {text_dim};
                padding-left: 6px;
            }}
            QLabel#RaceTimelineReadout {{
                font-family: 'Consolas', 'JetBrains Mono', 'Segoe UI Mono', monospace;
                font-size: 11px;
                font-weight: 600;
                color: {accent};
                background-color: {field};
                border: 1px solid {border};
                border-radius: 4px;
                padding: 5px 8px;
            }}
            QScrollBar#RaceTimelineScrollBar:horizontal {{
                height: 10px;
                background: {field};
                border: 1px solid {border};
                border-radius: 4px;
                margin: 2px 0;
            }}
            QScrollBar#RaceTimelineScrollBar::handle:horizontal {{
                background: {border};
                border-radius: 3px;
                min-width: 24px;
            }}
            QScrollBar#RaceTimelineScrollBar::handle:horizontal:hover {{
                background: {accent};
            }}
            QScrollBar#RaceTimelineScrollBar::add-line:horizontal,
            QScrollBar#RaceTimelineScrollBar::sub-line:horizontal {{
                width: 0px;
            }}
        """)

    # -- lifecycle --------------------------------------------------------
    def clear(self):
        while self._plot_box.count():
            w = self._plot_box.takeAt(0).widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self.series, self.plots, self.unavailable = [], [], []
        self.spatial = None  # RE-TRACK-01: recorded positions carried with the timeline contract
        self._sync_label.setText('')
        self._limits.setText('')
        self._readout.setText(tr('race.timeline.readout_idle'))
        self._range_label.setText('')
        self._set_controls_enabled(False)
        self.series_changed.emit()

    def _set_controls_enabled(self, enabled):
        for w in (self._zoom_in, self._zoom_out, self._reset, self._bar):
            w.setEnabled(enabled)

    def load(self, timeline):
        """Build the viewer from the reader contract. Returns availability."""
        ok = self._load(timeline)
        # RE-TRACK-01: positions travel with this contract (they need no common axis to be shown).
        self.spatial = timeline.get('spatial') if isinstance(timeline, dict) else None
        self.series_changed.emit()
        return ok

    def _load(self, timeline):
        self.clear()
        if not isinstance(timeline, dict):
            self._sync_label.setText(tr('race.timeline.sync_unavailable').format(reason='no_timeline'))
            return False
        ref = timeline.get('reference')
        reason = timeline.get('reason_code') or 'unknown'
        if not isinstance(ref, dict):
            self._sync_label.setText(tr('race.timeline.sync_unavailable').format(reason=reason))
            return False
        if ref.get('continuity') != 'continuous':
            self._sync_label.setText(tr('race.timeline.sync_discontinuous').format(
                steps=ref.get('irregular_steps', '?')))
            self._describe_unavailable(timeline)
            return False
        try:
            t0, t1 = float(ref['t0']), float(ref['t_end'])
        except (KeyError, TypeError, ValueError):
            self._sync_label.setText(tr('race.timeline.sync_unavailable').format(reason='reference_invalid'))
            return False
        for ch in timeline.get('channels') or ():
            if ch.get('status') != 'reconstructed':
                self.unavailable.append((ch.get('name', '?'), ch.get('reason_code') or 'unknown'))
                continue
            try:
                self.series.append(TimelineSeries(
                    ch['name'], ch['unit'], ch['times'], ch['values'], kind='continuous',
                    basis='reconstructed', hz=ch.get('hz'), phase_s=ch.get('phase_uncertainty_s'),
                    plotted=bool(ch.get('plotted', True))))
            except (KeyError, TypeError, ValueError):
                self.unavailable.append((ch.get('name', '?'), 'invalid_payload'))
        for ev in timeline.get('events') or ():
            if ev.get('status') != 'measured':
                self.unavailable.append((ev.get('name', '?'), ev.get('reason_code') or 'unknown'))
                continue
            try:
                self.series.append(TimelineSeries(
                    ev['name'], '', ev['times'], ev['values'], kind='step', basis='measured'))
            except (KeyError, TypeError, ValueError):
                self.unavailable.append((ev.get('name', '?'), 'invalid_payload'))
        if timeline.get('status') != 'ready' or not any(
                s.basis == 'reconstructed' and s.plotted for s in self.series):
            self.series = []
            self._sync_label.setText(tr('race.timeline.sync_unavailable').format(reason=reason))
            self._describe_unavailable(timeline)
            return False
        reconstructed = ', '.join(
            tr('race.timeline.channel_reconstructed').format(
                name=channel_label(s.name),
                hz=s.hz,
                period=f'{(s.phase_s or 0) * 1000:.0f}',
            )
            for s in self.series if s.basis == 'reconstructed')
        measured = ', '.join(channel_label(s.name) for s in self.series if s.basis == 'measured')
        self._sync_label.setText(tr('race.timeline.sync_ready').format(
            hz=ref.get('hz'), duration=f'{t1 - t0:.2f}', reconstructed=reconstructed,
            measured=measured or tr('common.not_available')))
        self._describe_unavailable(timeline)
        for s in self.series:
            if s.plotted:
                plot = TimelinePlot(s, self.model)
                self.plots.append(plot)
                self._plot_box.addWidget(plot)
        self._set_controls_enabled(True)
        self.model.configure(t0, t1)
        self.series_changed.emit()
        return True

    def _describe_unavailable(self, timeline):
        if self.unavailable:
            items = ', '.join(f'{channel_label(n)} ({r})' for n, r in self.unavailable)
            self._limits.setText(tr('race.timeline.not_alignable').format(items=items))
        else:
            self._limits.setText(tr('race.timeline.draw_note'))

    def focus_interval(self, lo, hi):
        if self.plots:
            self.model.set_view(lo, hi)

    # -- reactions -------------------------------------------------------
    def _view_changed(self):
        m = self.model
        span = m.hi - m.lo
        range_txt = tr('race.timeline.range').format(
            lo=f'{m.lo - m.t0:.2f}', hi=f'{m.hi - m.t0:.2f}', span=f'{span:.2f}',
            total=f'{m.total:.2f}')
        self._range_label.setText(range_txt)
        self._range_label.setToolTip(f"{range_txt}\n{self._hint.text()}")
        self._syncing_bar = True
        try:
            ms_total = int(round(m.total * 1000))
            ms_span = int(round(span * 1000))
            self._bar.setRange(0, max(0, ms_total - ms_span))
            self._bar.setPageStep(max(1, ms_span))
            self._bar.setSingleStep(max(1, ms_span // 10))
            self._bar.setValue(int(round((m.lo - m.t0) * 1000)))
        finally:
            self._syncing_bar = False

    def _bar_moved(self, value):
        if self._syncing_bar:
            return
        m = self.model
        span = m.hi - m.lo
        lo = m.t0 + value / 1000.0
        m.set_view(lo, lo + span)

    def readout_text(self, t):
        rel = t - self.model.t0
        parts = [tr('race.timeline.readout_time').format(t=f'{rel:.3f}')]
        for s in self.series:
            hit = readout_parts(s, t)
            name = channel_label(s.name)
            if hit is None:
                parts.append(tr('race.timeline.readout_missing').format(name=name))
                continue
            _ts, value, age = hit
            item = tr('race.timeline.readout_item').format(
                name=name, value=_fmt(value, s.unit), unit=s.unit).rstrip()
            if age >= _AGE_VISIBLE_S:
                item += ' ' + tr('race.timeline.readout_age').format(age=f'{age:.3f}')
            parts.append(item)
        return '  ·  '.join(parts)

    def _update_readout(self):
        t = self.model.cursor
        if t is None or not self.series:
            self._readout.setText(tr('race.timeline.readout_idle'))
            return
        self._readout.setText(self.readout_text(t))

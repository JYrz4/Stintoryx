"""Qt drawings for the existing TimelineModel and recorded path."""
from functools import lru_cache
from math import ceil, floor, log10

from stintoryx.core.paths import APP_DIR
from stintoryx.tracks.race_track_calibration import Centerline

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QSizePolicy, QWidget

from stintoryx.tracks.race_spatial_track import position_at
from .skin import COLORS, blend, readable
from .texts import ui

CHANNEL_INK = {"Brake Pos": "#edaf91", "Throttle Pos": "#8ed5c8", "Engine RPM": "#c4b4e3",
               "Steering Pos": "#e1cd9f", "Gear": "#9db9e8"}


def tint(color, alpha):
    shade = QColor(color)
    shade.setAlpha(alpha)
    return shade


def empty(painter, rect, message):
    painter.setPen(QColor(COLORS["text_dim"]))
    painter.setFont(QFont("Segoe UI", 10))
    painter.drawText(rect.adjusted(15, 10, -15, -10), Qt.AlignCenter | Qt.TextWordWrap, ui(message))


def envelope(values, first, end, columns):
    """Keep bucket extremes in their order of occurrence."""
    stride = max(1, ceil((end - first) / max(1, columns)))
    if stride == 1:
        return range(first, end)
    result = []
    for start in range(first, end, stride):
        indices = range(start, min(end, start + stride))
        lo = min(indices, key=values.__getitem__)
        hi = max(indices, key=values.__getitem__)
        result.extend(sorted({lo, hi}))
    return result


def grid_domain(lo, hi):
    raw = max(.001, (hi - lo) / 4)
    unit = 10 ** floor(log10(raw))
    step = next(size * unit for size in (1, 2, 2.5, 5, 10) if size * unit >= raw)
    low, high = floor(lo / step) * step, ceil(hi / step) * step
    high = max(high, low + step)
    return low, high, [low + step * i for i in range(round((high - low) / step) + 1)]


class CachedCanvas(QWidget):
    def __init__(self):
        super().__init__()
        self.cache_key = None
        self.layer = None
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def paint_layer(self, painter, key, draw):
        scale = min(2, self.devicePixelRatioF())
        key = (self.width(), self.height(), scale, tuple(COLORS.items()), key)
        if key != self.cache_key:
            layer = QPixmap(max(1, round(self.width() * scale)), max(1, round(self.height() * scale)))
            layer.setDevicePixelRatio(scale)
            layer.fill(Qt.transparent if getattr(self, "portrait", False) else QColor(COLORS["bg_input"]))
            p = QPainter(layer)
            p.setRenderHint(QPainter.Antialiasing)
            try:
                draw(p)
            finally:
                p.end()
            self.layer, self.cache_key = layer, key
        painter.drawPixmap(0, 0, self.layer)


class SignalPlot(CachedCanvas):
    def __init__(self, model, mini=False):
        super().__init__()
        self.model, self.mini = model, mini
        self.series = self.area = self.domain = None
        self.time_axis = True
        self.setMinimumHeight(100 if mini else 172)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName(ui("Gráfico de telemetría por tiempo"))
        model.view_changed.connect(self.update)
        model.cursor_changed.connect(self.update)

    def bind(self, series):
        if series is not self.series:
            self.series = series
            self.cache_key = None
            self.update()

    def set_time_axis(self, visible):
        if visible != self.time_axis:
            self.time_axis = visible
            self.cache_key = None
            self.update()

    def color(self):
        color = CHANNEL_INK.get(self.series.name, COLORS["accent"])
        return readable(color, COLORS["bg_input"], COLORS["text"])

    def x(self, time):
        m = self.model
        return self.area.left() + (time - m.lo) / (m.hi - m.lo) * self.area.width()

    def y(self, value):
        low, high = self.domain
        return self.area.bottom() - (value - low) / (high - low) * self.area.height()

    def paintEvent(self, _event):
        m = self.model
        painter = QPainter(self)
        try:
            self.paint_layer(painter, (m.lo, m.hi), self._base)
            if self.area is None or m.cursor is None or not m.lo <= m.cursor <= m.hi:
                return
            painter.setRenderHint(QPainter.Antialiasing)
            x = self.x(m.cursor)
            painter.setPen(QPen(tint(COLORS["text"], 166), 1, Qt.DashLine))
            painter.drawLine(QPointF(x, self.area.top()), QPointF(x, self.area.bottom()))
            sample = self.series.sample_at_or_before(m.cursor)
            if sample is not None:
                painter.setPen(QPen(QColor(COLORS["bg_input"]), 1.2))
                painter.setBrush(QColor(self.color()))
                painter.drawEllipse(QPointF(x, self.y(sample[1])), 4.4, 4.4)
        finally:
            painter.end()

    def _base(self, p):
        self.area = None
        s, m = self.series, self.model
        if s is None or m.hi <= m.lo or self.width() < 120 or self.height() < 52:
            empty(p, QRectF(self.rect()), "No hay muestras sincronizadas para esta señal.")
            return
        start, end = s.index_range(m.lo, m.hi)
        first, last = max(0, start - 1), min(len(s.values), end + 1)
        if last <= first:
            empty(p, QRectF(self.rect()), "Sin muestras en este tramo.")
            return
        self.area = a = QRectF(self.rect()).adjusted(52, 12, -25, -25 if self.time_axis else -8)
        values = s.values[first:last]
        lo, hi = (0, 100) if s.unit == "%" and s.y_lo >= 0 else (min(values), max(values))
        lo, hi, ticks = grid_domain(lo, hi if hi > lo else lo + 1)
        self.domain = (lo, hi)
        p.setFont(QFont("Consolas", 9))
        for value in ((lo, hi) if self.mini else ticks):
            y = self.y(value)
            p.setPen(QPen(QColor(blend(COLORS["bg_input"], COLORS["border"], .64)), 1))
            p.drawLine(QPointF(a.left(), y), QPointF(a.right(), y))
            p.setPen(QColor(COLORS["text_dim"]))
            p.drawText(QRectF(0, y - 8, 45, 16), Qt.AlignVCenter | Qt.AlignRight, f"{value:.2f}".rstrip("0").rstrip("."))
        columns = 6 if a.width() >= 485 else 3
        for tick in range(columns + 1):
            at = m.lo + (m.hi - m.lo) * tick / columns
            x = self.x(at)
            p.setPen(QColor(blend(COLORS["bg_input"], COLORS["border"], .50)))
            p.drawLine(QPointF(x, a.top()), QPointF(x, a.bottom()))
            p.setPen(QColor(COLORS["text_dim"]))
            if self.time_axis:
                p.drawText(QRectF(x - 24, a.bottom() + 4, 48, 17), Qt.AlignCenter, f"{at - m.t0:.1f}")
        p.save()
        p.setClipRect(a)
        path = QPainterPath()
        previous = None
        for index in envelope(s.values, first, last, int(a.width() * 1.6)):
            point = QPointF(self.x(s.times[index]), self.y(s.values[index]))
            if previous is None:
                path.moveTo(point)
            else:
                if s.kind == "step":
                    path.lineTo(point.x(), previous.y())
                path.lineTo(point)
            previous = point
        if previous is not None:
            if s.kind == "step" and previous.x() < a.right():
                previous = QPointF(a.right(), previous.y())
                path.lineTo(previous)
            filled = QPainterPath(path)
            filled.lineTo(previous.x(), a.bottom())
            filled.lineTo(path.elementAt(0).x, a.bottom())
            filled.closeSubpath()
            wash = QLinearGradient(a.topLeft(), a.bottomLeft())
            wash.setColorAt(0, tint(self.color(), 49))
            wash.setColorAt(1, tint(self.color(), 3))
            p.fillPath(filled, wash)
            p.setPen(QPen(QColor(self.color()), 1.7 if self.mini else 2.3))
            p.drawPath(path)
        p.restore()

    def at(self, x):
        m, a = self.model, self.area
        return m.lo + min(1, max(0, (x - a.left()) / a.width())) * (m.hi - m.lo)

    def mouseMoveEvent(self, event):
        if self.area is not None and self.area.contains(event.position()):
            self.model.hover_cursor(self.at(event.position().x()))
        else:
            self.model.end_hover()

    def mousePressEvent(self, event):
        if self.area is not None and event.button() == Qt.LeftButton:
            self.model.set_cursor(self.at(event.position().x()))

    def leaveEvent(self, _event):
        self.model.end_hover()

    def wheelEvent(self, event):
        if self.area is None or not self.area.contains(event.position()):
            event.ignore()
            return
        self.model.zoom(.8 if event.angleDelta().y() > 0 else 1.25, self.at(event.position().x()))
        event.accept()

    def keyPressEvent(self, event):
        if self.area is not None and event.key() in (Qt.Key_Left, Qt.Key_Right):
            m = self.model
            at = m.cursor if m.cursor is not None else m.lo
            step = (m.hi - m.lo) / 100 * (-1 if event.key() == Qt.Key_Left else 1)
            m.set_cursor(min(m.hi, max(m.lo, at + step)))
        else:
            super().keyPressEvent(event)


def mesh(p, width, height):
    p.setPen(QPen(QColor(blend(COLORS["bg_input"], COLORS["border"], .61)), 1))
    for x in range(15, width, 23):
        for y in range(14, height, 23):
            p.drawPoint(x, y)


@lru_cache(maxsize=1)
def sarthe_reference():
    try:
        line = Centerline.load(APP_DIR / "data" / "tracks" / "sarthe_v1_1")
    except (OSError, ValueError, KeyError):
        return None
    sampled = tuple((x, y) for x, y, _ in line.points[::6])
    xs, ys = zip(*sampled)
    return {"status": "ready", "bounds": (min(xs), min(ys), max(xs), max(ys)),
            "segments": ({"points": sampled},), "start": line.start_finish}


class TrackPortrait(CachedCanvas):
    def __init__(self, model, portrait=False):
        super().__init__()
        self.portrait = portrait
        self.reference = None
        self.model, self.track, self.geometry = model, None, None
        self.setMinimumHeight(145)
        self.setAccessibleName(ui("Recorrido registrado"))
        model.cursor_changed.connect(self.update)

    def bind(self, track, *, reference=None):
        if self.track is not track or self.reference is not reference:
            self.track, self.reference = track, reference
            self.cache_key = None
            self.update()

    def _point(self, x, y):
        rotated, scale, mx, my = self.geometry
        xx, yy = (y - my, x - mx) if rotated else (x - mx, -(y - my))
        return QPointF(self.width() / 2 + xx * scale, self.height() / 2 + yy * scale)

    def _base(self, p):
        w, h = self.width(), self.height()
        mesh(p, w, h)
        self.geometry = None
        live = self.track if self.track and self.track["status"] == "ready" else None
        track = live or self.reference
        if not track:
            empty(p, QRectF(self.rect()), "Trayectoria no disponible.")
            return
        xmin, ymin, xmax, ymax = track["bounds"]
        size_x, size_y = max(xmax - xmin, 1), max(ymax - ymin, 1)
        rotated = (w > h * 1.05) != (size_x > size_y)
        xx, yy = (size_y, size_x) if rotated else (size_x, size_y)
        scale = min(max(w - 60, 12) / xx, max(h - 56, 12) / yy)
        self.geometry = (rotated, scale, (xmin + xmax) / 2, (ymin + ymax) / 2)
        path = QPainterPath()
        for chunk in track["segments"]:
            for index, point in enumerate(chunk["points"]):
                at = self._point(*point)
                path.lineTo(at) if index else path.moveTo(at)
        accent = COLORS["accent"]
        for color, width in ((tint(accent, 28), 14), (QColor(COLORS["accent_dim"]), 6.4),
                             (QColor(COLORS["bg_input"]), 4.1), (QColor(accent), 2.0)):
            p.setPen(QPen(color, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPath(path)
        if track.get("start"):
            pt = self._point(*track["start"])
            p.setBrush(QColor(COLORS["text"]))
            p.setPen(QPen(QColor(COLORS["bg_input"]), 2))
            p.drawEllipse(pt, 4.7, 4.7)
        metres = next((n for n in (2000, 1000, 500, 250) if n * scale < 95), 100)
        p.setPen(QColor(COLORS["text_dim"]))
        p.setFont(QFont("Consolas", 9))
        p.drawLine(QPointF(14, h - 15), QPointF(14 + metres * scale, h - 15))
        p.drawText(QPointF(21 + metres * scale, h - 11), f"{metres} m")

    def paintEvent(self, _event):
        p = QPainter(self)
        try:
            self.paint_layer(p, None, self._base)
            position = position_at(self.track, self.model.cursor)
            if position and self.geometry:
                point = self._point(position["x"], position["y"])
                p.setRenderHint(QPainter.Antialiasing)
                p.setPen(Qt.NoPen)
                p.setBrush(tint(COLORS["accent"], 76))
                p.drawEllipse(point, 11, 11)
                p.setBrush(QColor(COLORS["text"]))
                p.drawEllipse(point, 5, 5)
        finally:
            p.end()


class CarSchematic(QWidget):
    """Generic upper view. The highlight identifies the selected SVM section."""
    def __init__(self):
        super().__init__()
        self.zone = ""
        self.available = False
        self.setMinimumSize(180, 190)
        self.setAccessibleName(ui("Esquema genérico del coche"))

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(COLORS["bg_input"]))
        mesh(p, self.width(), self.height())
        if not self.available:
            empty(p, QRectF(self.rect()), "Carga un reglaje base SVM.")
            return
        scale = min(self.width() / 238, self.height() / 348)
        p.translate(self.width() / 2, self.height() / 2)
        p.scale(scale, scale)
        p.setPen(QPen(QColor(COLORS["border"]), 1, Qt.DashLine))
        p.drawLine(QPointF(0, -164), QPointF(0, 164))
        for x in (-65, 65):
            for y in (-95, 96):
                p.setPen(QPen(QColor(COLORS["text_dim"]), 1.4))
                p.setBrush(QColor(COLORS["bg_hover"]))
                p.drawRoundedRect(QRectF(x - 12, y - 24, 24, 48), 5, 5)
                for offset in (-5, 0, 5):
                    p.drawLine(QPointF(x + offset, y - 18), QPointF(x + offset, y + 18))
        body = QPainterPath(QPointF(0, -149))
        body.cubicTo(63, -149, 75, -129, 67, -94)
        body.cubicTo(61, -60, 48, -42, 55, 36)
        body.cubicTo(67, 69, 80, 100, 70, 129)
        body.quadTo(60, 151, 0, 151)
        body.quadTo(-60, 151, -70, 129)
        body.cubicTo(-80, 100, -67, 69, -55, 36)
        body.cubicTo(-48, -42, -61, -60, -67, -94)
        body.cubicTo(-75, -129, -63, -149, 0, -149)
        wash = QLinearGradient(-65, -140, 61, 135)
        wash.setColorAt(0, QColor(COLORS["bg_hover"]))
        wash.setColorAt(.54, QColor(blend(COLORS["border"], COLORS["text_dim"], .38)))
        wash.setColorAt(1, QColor(COLORS["bg_panel"]))
        p.setPen(QPen(QColor(COLORS["text_dim"]), 1.7))
        p.setBrush(wash)
        p.drawPath(body)
        glass = QPainterPath(QPointF(-30, -48))
        glass.quadTo(0, -64, 30, -48)
        glass.lineTo(36, 40)
        glass.quadTo(0, 60, -36, 40)
        glass.closeSubpath()
        p.setBrush(QColor(COLORS["bg_input"]))
        p.drawPath(glass)
        p.setPen(QPen(QColor(COLORS["text_dim"]), 1.2))
        for direction in (-1, 1):
            p.drawLine(QPointF(direction * 51, -118), QPointF(direction * 29, -60))
            p.drawLine(QPointF(direction * 53, 92), QPointF(direction * 31, 67))
        p.setBrush(QColor(COLORS["bg_hover"]))
        p.drawRoundedRect(QRectF(-74, 130, 148, 15), 4, 4)
        if self.zone:
            loc = {"FRONTLEFT": (-67, -94), "FRONTRIGHT": (67, -94), "REARLEFT": (-67, 96), "REARRIGHT": (67, 96),
                   "FRONTWING": (0, -124), "REARWING": (0, 137), "SUSPENSION": (60, 72),
                   "ENGINE": (0, 86), "DRIVELINE": (0, 52), "GENERAL": (-24, 62)}
            x, y = loc.get(self.zone, (0, 0))
            p.setPen(Qt.NoPen)
            p.setBrush(tint(COLORS["accent"], 75))
            p.drawEllipse(QPointF(x, y), 14, 14)
            p.setBrush(QColor(COLORS["accent"]))
            p.drawEllipse(QPointF(x, y), 5, 5)

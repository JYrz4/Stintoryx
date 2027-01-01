"""Every channel of one or two laps over the same metres of track.

White is the reference lap and blue the compared one, in every lane. Amber and green only mean time lost and gained.
"""
from bisect import bisect_right

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from stintoryx.ui.widgets.race_timeline import TimelineModel, channel_label

from .laps import CHANNELS, DELTA
from .plots import CachedCanvas, envelope, grid_domain, tint
from .relief import KeyFocus, Stretch, focus_ring, number
from .skin import COLORS, face
from .texts import ui

LEAST_M = 40.                      # closest zoom: below it the samples are too far apart to say anything
WEIGHT = {DELTA: 1.25, "Ground Speed": 2.3, "Gear": .75}
DECIMALS = {DELTA: 2}              # the laps are timed every tenth: thousandths would be invented
FILLED = {"Brake Pos": "brake", "Throttle Pos": "throttle"}
RIBBON, AXIS, LANE = 27, 25, 52    # heights: zones above, kilometres below and the least a lane can take


class LapView(TimelineModel):
    """The part of the lap on screen, in metres, with the zone being studied."""
    zone_changed = Signal()
    zone = None

    def set_view(self, lo, hi):
        lack = min(LEAST_M, self.total) - (hi - lo)
        if lack > 0:
            lo, hi = lo - lack / 2, hi + lack / 2
        super().set_view(lo, hi)

    def study(self, zone, move=True):
        if zone != self.zone:
            self.zone = zone
            self.zone_changed.emit()
        if zone and move:
            around = max(80., .3 * (zone.end_m - zone.start_m))
            self.set_view(zone.start_m - around, zone.end_m + around)

    def whole(self):
        self.study(None)
        self.reset()


def zones_of(reference, pair):
    """What is worth studying: measured time, or the braking zones when there is only one lap."""
    if pair:
        return pair.zones.stretches
    return tuple(Stretch(a, b, 0., a) for a, b, _ in reference.braking) if reference else ()


def lane_name(name):
    return ui("Diferencia") if name == DELTA else channel_label(name)


def reading(name, value, sign=False):
    if value is None:
        return "—"
    if name == "Gear" and not sign and value <= 0:
        return "N" if value == 0 else "R"
    return number(value, DECIMALS.get(name, 0), sign or name == DELTA)


class Lanes(KeyFocus, CachedCanvas):
    portrait = True
    resized = Signal(dict)

    def __init__(self, view, names=(DELTA, *CHANNELS)):
        super().__init__()
        self.view, self.names, self.weights = view, tuple(names), dict(WEIGHT)
        self.reference = self.pair = None
        self.marks = []
        self.missing, self.rows, self.domains = {}, [], {}
        self.scene, self.hold = 0, None                   # hold: what the pressed button is doing
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName(ui("Trazas por distancia"))
        view.view_changed.connect(self.update)
        view.cursor_changed.connect(self._moved)
        view.zone_changed.connect(self.redraw)

    # Content ----------------------------------------------------------------------------------
    def bind(self, reference, pair, missing):
        """`missing`: channel to the reason it cannot be drawn."""
        self.reference, self.pair, self.missing = reference, pair, missing
        self._fit()

    def show_only(self, names):
        self.names = tuple(names)
        self._fit()

    def visible_names(self):
        return [n for n in self.names if n != DELTA or self.pair]

    def _fit(self):
        self.setMinimumHeight(RIBBON + AXIS + LANE * max(1, len(self.visible_names())))
        self.redraw()

    def redraw(self):
        self.scene += 1
        self.update()

    def _moved(self):
        m = self.view.cursor
        if m is not None and self.hasFocus():
            self.setAccessibleDescription(", ".join(
                f"{lane_name(n)} {' / '.join(reading(n, v) for v in self.values(n, m) if v is not None)}" for n in self.visible_names()))
        self.update()

    def channel(self, name, compared=False):
        if name == DELTA:
            return self.pair.line if self.pair and compared else None
        if compared:
            return self.pair.channels.get(name) if self.pair else None
        return self.reference.channels.get(name) if self.reference else None

    def values(self, name, metres):
        if name == DELTA:
            return None, self.pair.delta(metres)
        return tuple(c.value(metres) if c else None for c in (self.channel(name), self.channel(name, True)))

    def zones(self):
        return zones_of(self.reference, self.pair)

    # Geometry ---------------------------------------------------------------------------------
    def layout_rows(self):
        gutter = 188 if self.width() >= 900 else 166 if self.width() >= 640 else 112
        names = self.visible_names()
        room = self.height() - RIBBON - AXIS - LANE * len(names)
        total = sum(self.weights.get(n, 1.) for n in names) or 1.
        self.rows, y = [], float(RIBBON)
        for name in names:
            height = LANE + max(0, room) * self.weights.get(name, 1.) / total
            self.rows.append((name, QRectF(gutter, y, self.width() - gutter - 12, height)))
            y += height
        self.plot = QRectF(gutter, RIBBON, self.width() - gutter - 12, y - RIBBON)

    def x(self, metres):
        v = self.view
        return self.plot.left() + (metres - v.lo) / (v.hi - v.lo) * self.plot.width()

    def metres(self, x):
        v = self.view
        return v.lo + min(1., max(0., (x - self.plot.left()) / self.plot.width())) * (v.hi - v.lo)

    def domain(self, name):
        v, seen = self.view, []
        for channel in (self.channel(name), self.channel(name, True)):
            if channel:
                a, b = channel.window(v.lo, v.hi)
                seen += [min(channel.values[a:b], default=0), max(channel.values[a:b], default=0)]
        if name in FILLED:
            return 0., 100., [0., 50., 100.]
        if name == "Gear":
            return min(seen) - .4, max(seen) + .4, [float(n) for n in range(int(min(seen)), int(max(seen)) + 1)]
        if name == "Steering Pos":
            reach = max(5., max(map(abs, seen)))
            low, high, _ = grid_domain(-reach, reach)
            return low, high, [low, 0., high]
        low, high = min(seen), max(seen)
        if name == DELTA:
            low, high = min(0., low), max(0., high)
            high = max(high, low + .05)
        return grid_domain(low, high if high > low else low + 1)

    # Drawing ----------------------------------------------------------------------------------
    def _draw(self, p):
        self.layout_rows()
        v = self.view
        if not self.reference or v.hi <= v.lo:
            return
        ink, faint = QColor(COLORS["text_dim"]), QColor(COLORS["border"])
        self._shade(p)
        ticks = grid_domain(v.lo / 1000, v.hi / 1000)[2]
        self.marks = []                                   # written by paintEvent, around the cursor's own label
        fine = len(ticks) > 1 and ticks[1] - ticks[0] < .1
        for km in ticks:
            x = self.x(km * 1000)
            if self.plot.left() - 1 <= x <= self.plot.right() + 1:
                p.setPen(QPen(tint(COLORS["border"], 150), 1))
                p.drawLine(QPointF(x, self.plot.top()), QPointF(x, self.plot.bottom()))
                box = QRectF(min(x - 34, self.width() - 70), self.plot.bottom() + 5, 68, 18)
                self.marks.append((box, Qt.AlignCenter if box.left() == x - 34 else Qt.AlignRight, f"km {number(km, 2 if fine else 1)}"))
        for name, box in self.rows:
            p.setPen(QPen(faint, 1))
            p.drawLine(QPointF(0, box.top()), QPointF(self.width(), box.top()))
            self._names(p, name, box)
            if name in self.missing and not self.channel(name):
                p.setPen(ink)
                p.setFont(face(14))
                p.drawText(box.adjusted(14, 0, -8, 0), Qt.AlignVCenter | Qt.AlignLeft | Qt.TextWordWrap, self.missing[name])
            else:
                self._lane(p, name, box)

    def _names(self, p, name, box):
        p.setFont(face(14, 600))
        p.setPen(QColor(COLORS["text"]))
        room = QRectF(2, box.top() + 7, box.left() - 14, 18)
        title = lane_name(name)
        p.drawText(room, Qt.AlignLeft | Qt.AlignVCenter, title)
        channel = self.channel(name) or self.channel(name, True)
        used = p.fontMetrics().horizontalAdvance(title) + 8
        p.setFont(face(13, 400, 92))
        p.setPen(QColor(COLORS["text_dim"]))
        if channel and channel.unit and used + p.fontMetrics().horizontalAdvance(channel.unit) <= room.width():
            p.drawText(room.adjusted(used, 0, 0, 0), Qt.AlignLeft | Qt.AlignVCenter, channel.unit)
        if box.height() >= 72:
            words = ui("Calculado") if name == DELTA else ui("Medido") if channel else ui("Sin dato")
            if channel and channel.hz:
                words += f", {channel.hz} Hz"
            p.drawText(room.translated(0, 42), Qt.AlignLeft | Qt.AlignVCenter, words)

    def _lane(self, p, name, box):
        low, high, ticks = self.domains[name] = self.domain(name)
        area = box.adjusted(0, 7, 0, -7)

        def y(value):
            return area.bottom() - (value - low) / (high - low) * area.height()
        spare = 15. if name == "Gear" else 24.
        last = None
        p.setFont(face(12, 400, 88))
        for value in ticks:
            at = y(value)
            zero = value == 0 and name in (DELTA, "Steering Pos")
            p.setPen(QPen(tint(COLORS["control" if zero else "border"], 190), 1))
            p.drawLine(QPointF(box.left(), at), QPointF(box.right(), at))
            if last is None or last - at >= spare:
                last = at
                p.setPen(QColor(COLORS["text_dim"]))
                text = reading(name, value) if name != DELTA else number(value, 2 if high - low < 1 else 1, True) if value else "0"
                row = min(max(at - 7, box.top() + 1), box.bottom() - 15)
                if box.left() >= 150:                     # beside the lane; over it when the names leave no room
                    p.drawText(QRectF(box.left() - 48, row, 42, 14), Qt.AlignRight | Qt.AlignVCenter, text)
                else:
                    p.drawText(QRectF(box.left() + 5, row, 60, 14), Qt.AlignLeft | Qt.AlignVCenter, text)
        p.save()
        p.setClipRect(box)
        if name == DELTA:
            self._delta(p, y)
        else:
            ref, other = self.channel(name), self.channel(name, True)
            if ref and name in FILLED:
                path, first, end = self._path(ref, y)
                path.lineTo(end, y(0))
                path.lineTo(first, y(0))
                wash = QLinearGradient(area.topLeft(), area.bottomLeft())
                wash.setColorAt(0, tint(COLORS[FILLED[name]], 120))
                wash.setColorAt(1, tint(COLORS[FILLED[name]], 40))
                p.fillPath(path, wash)
            for channel, color, width in ((ref, "text", 1.7), (other, "versus", 1.7)):
                if channel:
                    p.setPen(QPen(QColor(COLORS[color]), width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                    p.setBrush(Qt.NoBrush)
                    p.drawPath(self._path(channel, y)[0])
        p.restore()
        if self.pair and name != DELTA and not self.channel(name, True):
            p.setPen(QColor(COLORS["text_dim"]))
            p.setFont(face(13))
            p.drawText(box.adjusted(0, 6, -6, 0), Qt.AlignTop | Qt.AlignRight, ui("La vuelta comparada no trae este canal"))

    def _path(self, channel, y):
        first, last = channel.window(self.view.lo, self.view.hi)
        path, before, start = QPainterPath(), None, 0.
        for i in envelope(channel.values, first, last, int(self.plot.width() * 1.6)):
            at = QPointF(self.x(channel.at[i]), y(channel.values[i]))
            if before is None:
                path.moveTo(at)
                start = at.x()
            else:
                if channel.step:
                    path.lineTo(at.x(), before.y())
                path.lineTo(at)
            before = at
        if channel.step and before is not None and before.x() < self.x(self.reference.length):
            before = QPointF(self.x(self.reference.length), before.y())
            path.lineTo(before)
        return path, start, before.x() if before is not None else start

    def _delta(self, p, y):
        """The line takes the colour of what is happening there: time being lost, gained or neither."""
        line, zones = self.pair.line, self.pair.zones
        a, b = line.window(self.view.lo, self.view.hi)
        path, _, _ = self._path(line, y)
        fill = QPainterPath(path)
        fill.lineTo(self.x(line.at[b - 1]), y(0))
        fill.lineTo(self.x(line.at[a]), y(0))
        p.fillPath(fill, tint(COLORS["text"], 20))
        p.setBrush(Qt.NoBrush)
        count = len(zones.seconds)
        start, sign = a, None
        for i in range(a, b):
            here = zones.signs[min(count - 1, int((line.at[i] + .5) / zones.length_m * count))] if i < b - 1 else None
            if sign is None and i == a:
                sign = here
            if here != sign or i == b - 1:
                part = QPainterPath(QPointF(self.x(line.at[start]), y(line.values[start])))
                for k in range(start + 1, i + 1):
                    part.lineTo(self.x(line.at[k]), y(line.values[k]))
                p.setPen(QPen(QColor(COLORS[{1: "loss", -1: "gain"}.get(sign, "text_dim")]), 2.3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.drawPath(part)
                start, sign = i, here

    def _shade(self, p):
        """The zones, in the band above and, for the one being studied, down through every lane."""
        chosen = self.view.zone
        if chosen:
            a, b = (min(self.plot.right(), max(self.plot.left(), self.x(m))) for m in (chosen.start_m, chosen.end_m))
            p.fillRect(QRectF(a, self.plot.top(), b - a, self.plot.height()), tint(COLORS["text"], 17))
            p.setPen(QPen(tint(COLORS["text"], 120), 1))
            for x in (a, b):
                p.drawLine(QPointF(x, self.plot.top() - 5), QPointF(x, self.plot.bottom()))
        taken = -1.
        for zone in sorted(self.zones(), key=lambda z: z.start_m):
            a, b = max(self.plot.left(), self.x(zone.start_m)), min(self.plot.right(), self.x(zone.end_m))
            if b <= a:
                continue
            color = "brake" if not self.pair else "loss" if zone.seconds > 0 else "gain"
            p.setPen(Qt.NoPen)
            p.setBrush(tint(COLORS[color], 255 if zone == chosen or not chosen else 120))
            p.drawRoundedRect(QRectF(a, RIBBON - 8, max(3., b - a), 4), 2, 2)
            if not self.pair:
                continue
            p.setFont(face(13, 600, 88))
            text = number(zone.seconds, 2, True)
            width = p.fontMetrics().horizontalAdvance(text)
            left = min(max((a + b - width) / 2, self.plot.left()), self.plot.right() - width)
            if left > taken + 6:
                p.setPen(QColor(COLORS["loss_text" if zone.seconds > 0 else "gain"]))
                p.drawText(QRectF(left, 0, width + 2, RIBBON - 9), Qt.AlignLeft | Qt.AlignVCenter, text)
                taken = left + width

    def paintEvent(self, _event):
        p = QPainter(self)
        try:
            v = self.view
            self.paint_layer(p, (self.scene, v.lo, v.hi), self._draw)
            if not self.reference or not self.rows or v.hi <= v.lo:
                return
            p.setRenderHint(QPainter.Antialiasing)
            focus_ring(p, self)
            if self.hold and self.hold[0] == "zone" and self.hold[2] is not None:
                a, b = sorted((self.x(self.hold[1]), self.x(self.hold[2])))
                p.fillRect(QRectF(a, self.plot.top(), b - a, self.plot.height()), tint(COLORS["info"], 46))
            m = v.cursor
            pill = None
            if m is not None and v.lo <= m <= v.hi:
                pill = QRectF(min(max(self.x(m) - 40, self.plot.left()), self.width() - 82), self.plot.bottom() + 4, 80, 19)
            p.setFont(face(13, 400, 92))
            p.setPen(QColor(COLORS["text_dim"]))
            for box, place, text in self.marks:
                if pill is None or not pill.intersects(box):
                    p.drawText(box, place, text)
            if m is None:
                return
            inside = v.lo <= m <= v.hi
            if inside:
                x = self.x(m)
                p.setPen(QPen(tint(COLORS["text"], 190), 1))
                p.drawLine(QPointF(x, self.plot.top()), QPointF(x, self.plot.bottom()))
                p.setFont(face(13, 600))
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(COLORS["text"]))
                p.drawRoundedRect(pill, 5, 5)
                p.setPen(QColor(COLORS["bg_input"]))
                p.drawText(pill, Qt.AlignCenter, f"km {number(m / 1000, 2)}")
            for name, box in self.rows:
                self._values(p, name, box, m, inside)
        finally:
            p.end()

    def _values(self, p, name, box, metres, inside):
        ref, other = self.values(name, metres)
        left, top = 2., box.top() + 25
        p.setFont(face(17, 600, 84))
        shown = ((other, "text"),) if name == DELTA else ((ref, "text"), (other, "versus"))
        for value, color in shown:
            if value is None:
                continue
            text = reading(name, value)
            p.setPen(QColor(COLORS[color]))
            p.drawText(QPointF(left, top + 16), text)
            left += p.fontMetrics().horizontalAdvance(text) + 12
        if None not in (ref, other) and name != "Gear" and box.left() >= 150:
            p.setFont(face(13, 500, 88))
            p.setPen(QColor(COLORS["text_dim"]))
            p.drawText(QPointF(left, top + 16), reading(name, other - ref, True))
        if not inside or name not in self.domains:
            return
        low, high, _ = self.domains[name]
        area = box.adjusted(0, 7, 0, -7)
        for value, color in shown:
            if value is not None and low <= value <= high:
                p.setPen(QPen(QColor(COLORS["bg_input"]), 1.4))
                p.setBrush(QColor(COLORS[color]))
                p.drawEllipse(QPointF(self.x(metres), area.bottom() - (value - low) / (high - low) * area.height()), 4.2, 4.2)

    # Interaction ------------------------------------------------------------------------------
    def border(self, at):
        """Index of the lane whose lower edge is under the pointer; the last one has nothing below to trade with."""
        return next((i for i, (_, box) in enumerate(self.rows[:-1]) if abs(at.y() - box.bottom()) < 4), None)

    def zone_at(self, x):
        m = self.metres(x)
        return next((z for z in self.zones() if z.start_m <= m <= z.end_m), None)

    def stretch(self, lo, hi):
        """A zone of the reader's own, with the time measured in it."""
        lo, hi = max(0., lo), min(self.reference.length, hi)
        return Stretch(lo, hi, self.pair.delta(hi) - self.pair.delta(lo) if self.pair else 0., (lo + hi) / 2)

    def mousePressEvent(self, event):
        at = event.position()
        if not self.reference or not self.rows:
            return
        if event.button() == Qt.MiddleButton:
            self.hold = ["pan", at.x()]
        elif event.button() == Qt.LeftButton:
            edge = self.border(at)
            if edge is not None:
                self.hold = ["size", edge, at.y()]
            elif at.y() < RIBBON:
                zone = self.zone_at(at.x())
                if zone:
                    self.view.study(zone)
            elif at.x() >= self.plot.left():
                self.hold = ["zone", self.metres(at.x()), None, at.x()]

    def mouseMoveEvent(self, event):
        at, hold = event.position(), self.hold
        if not self.reference or not self.rows:
            return
        if hold and hold[0] == "pan":
            self.view.pan((hold[1] - at.x()) / self.plot.width() * (self.view.hi - self.view.lo))
            hold[1] = at.x()
        elif hold and hold[0] == "size":
            self._trade(hold[1], at.y() - hold[2])
            hold[2] = at.y()
        elif hold:
            if abs(at.x() - hold[3]) > 5 or hold[2] is not None:
                hold[2] = self.metres(at.x())
            self.view.hover_cursor(self.metres(at.x()))
        elif at.x() >= self.plot.left():
            self.view.hover_cursor(self.metres(at.x()))
        else:
            self.view.end_hover()
        if not hold:
            self.setCursor(Qt.SizeVerCursor if self.border(at) is not None
                           else Qt.PointingHandCursor if at.y() < RIBBON and self.zone_at(at.x())
                           else Qt.CrossCursor if at.x() >= self.plot.left() else Qt.ArrowCursor)

    def _trade(self, edge, dy):
        """Height moves between two neighbours; the others stay."""
        names = [name for name, _ in self.rows]
        room = sum(box.height() for _, box in self.rows) - LANE * len(self.rows)
        if room <= 0:
            return
        total = sum(self.weights.get(n, 1.) for n in names)
        a, b = names[edge], names[edge + 1]
        share = min(self.weights.get(b, 1.), max(-self.weights.get(a, 1.), dy / room * total))
        self.weights[a], self.weights[b] = self.weights.get(a, 1.) + share, self.weights.get(b, 1.) - share
        self.redraw()

    def mouseReleaseEvent(self, _event):
        hold, self.hold = self.hold, None
        if not hold:
            return
        if hold[0] == "size":
            self.resized.emit(self.weights)
        elif hold[0] == "zone":
            if hold[2] is None:
                self.view.set_cursor(hold[1])
            elif abs(hold[2] - hold[1]) > 1:
                self.view.study(self.stretch(*sorted(hold[1:3])))
        self.update()

    def mouseDoubleClickEvent(self, _event):
        self.view.whole()

    def leaveEvent(self, _event):
        self.view.end_hover()

    def wheelEvent(self, event):
        at, turn = event.position(), event.angleDelta()
        if not self.reference or not self.rows or at.x() < self.plot.left() or not (turn.x() or turn.y()):
            return event.ignore()
        if event.modifiers() & Qt.ShiftModifier or turn.x():
            self.view.pan((self.view.hi - self.view.lo) * (-.12 if (turn.y() or turn.x()) > 0 else .12))
        else:
            self.view.zoom(.8 if turn.y() > 0 else 1.25, self.metres(at.x()))
        event.accept()

    def keyPressEvent(self, event):
        v, key = self.view, event.key()
        if not self.reference:
            return super().keyPressEvent(event)
        if key in (Qt.Key_Left, Qt.Key_Right):
            at = v.cursor if v.cursor is not None else v.lo
            v.set_cursor(min(v.hi, max(v.lo, at + (v.hi - v.lo) / 200 * (-1 if key == Qt.Key_Left else 1))))
        elif key in (Qt.Key_Plus, Qt.Key_Minus):
            v.zoom(.8 if key == Qt.Key_Plus else 1.25, v.cursor)
        elif key in (Qt.Key_PageUp, Qt.Key_PageDown) and self.zones():
            v.study(neighbour(self.zones(), v.zone, 1 if key == Qt.Key_PageDown else -1))
        elif key in (Qt.Key_Home, Qt.Key_Escape):
            v.whole()
        else:
            super().keyPressEvent(event)


def neighbour(zones, current, step):
    """The next or previous zone along the lap."""
    order = sorted(zones, key=lambda z: z.start_m)
    if current in order:
        return order[(order.index(current) + step) % len(order)]
    starts = [z.start_m for z in order]
    k = bisect_right(starts, current.start_m) if current else 0
    return order[(k if step > 0 else k - 1) % len(order)]


class Strip(CachedCanvas):
    """The whole lap in one line, with the part on screen: drag it, pull its edges or click elsewhere to move it."""
    portrait = True

    def __init__(self, view):
        super().__init__()
        self.view, self.reference, self.pair, self.scene, self.hold = view, None, None, 0, None
        self.setFixedHeight(46)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMouseTracking(True)
        self.setAccessibleName(ui("Vuelta entera y parte visible"))
        view.view_changed.connect(self.update)
        view.cursor_changed.connect(self.update)

    def bind(self, reference, pair):
        self.reference, self.pair = reference, pair
        self.scene += 1
        self.update()

    def x(self, metres):
        return 6 + metres / self.view.total * (self.width() - 12)

    def metres(self, x):
        return min(1., max(0., (x - 6) / (self.width() - 12))) * self.view.total

    def _draw(self, p):
        if not self.reference or self.view.total <= 0:
            return
        speed = self.reference.channels["Ground Speed"]
        low, high = min(speed.values), max(speed.values)
        path = QPainterPath(QPointF(self.x(0), 36))
        for i in envelope(speed.values, 0, len(speed.values), self.width()):
            path.lineTo(self.x(speed.at[i]), 35 - (speed.values[i] - low) / max(1e-6, high - low) * 29)
        path.lineTo(self.x(speed.at[-1]), 36)
        path.closeSubpath()
        p.fillPath(path, tint(COLORS["text"], 62))
        zones = self.pair.zones.stretches if self.pair else ()
        p.setPen(Qt.NoPen)
        p.setBrush(tint(COLORS["border"], 200))
        p.drawRoundedRect(QRectF(6, 39, self.width() - 12, 4), 2, 2)
        for zone in zones:
            p.setBrush(QColor(COLORS["loss" if zone.seconds > 0 else "gain"]))
            p.drawRoundedRect(QRectF(self.x(zone.start_m), 39, max(3., self.x(zone.end_m) - self.x(zone.start_m)), 4), 2, 2)

    def paintEvent(self, _event):
        p = QPainter(self)
        self.paint_layer(p, (self.scene, self.view.total), self._draw)
        v = self.view
        if self.reference and v.total > 0:
            p.setRenderHint(QPainter.Antialiasing)
            a, b = self.x(v.lo), self.x(v.hi)
            for left, right in ((6., a), (b, self.width() - 6.)):
                if right > left:
                    p.fillRect(QRectF(left, 2, right - left, 35), tint(COLORS["bg_input"], 150))
            p.setPen(QPen(QColor(COLORS["text"]), 1.4))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(a, 2, max(4., b - a), 35), 5, 5)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(COLORS["text"]))
            for x in (a, b):
                p.drawRoundedRect(QRectF(x - 2, 12, 4, 15), 2, 2)
            if v.cursor is not None:
                p.setPen(QPen(QColor(COLORS["text"]), 1))
                p.drawLine(QPointF(self.x(v.cursor), 3), QPointF(self.x(v.cursor), 43))
        p.end()

    def part(self, x):
        a, b = self.x(self.view.lo), self.x(self.view.hi)
        return "lo" if abs(x - a) < 7 else "hi" if abs(x - b) < 7 else "all" if a < x < b else None

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton or not self.reference:
            return
        x, v = event.position().x(), self.view
        part = self.part(x)
        if part is None:
            half = (v.hi - v.lo) / 2
            v.set_view(self.metres(x) - half, self.metres(x) + half)
            part = "all"
        self.hold = [part, x]

    def mouseMoveEvent(self, event):
        x, v = event.position().x(), self.view
        if not self.hold:
            part = self.part(x) if self.reference else None
            self.setCursor(Qt.SizeHorCursor if part in ("lo", "hi") else Qt.OpenHandCursor if part else Qt.ArrowCursor)
        elif self.hold[0] == "all":
            v.pan((x - self.hold[1]) / (self.width() - 12) * v.total)
            self.hold[1] = x
        elif self.hold[0] == "lo":
            v.set_view(min(self.metres(x), v.hi - LEAST_M), v.hi)
        else:
            v.set_view(v.lo, max(self.metres(x), v.lo + LEAST_M))

    def mouseReleaseEvent(self, _event):
        self.hold = None

    def mouseDoubleClickEvent(self, _event):
        self.view.whole()


class Rows(KeyFocus, QWidget):
    """A short list drawn by its owner: hover, choice and keyboard are the same for zones and laps."""
    picked = Signal(int)
    STEP = 38

    def __init__(self, name):
        super().__init__()
        self.rows, self.chosen, self.hover = (), None, None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setAccessibleName(ui(name))

    def fill(self, rows, chosen=None):
        self.rows, self.chosen = tuple(rows), chosen
        self.setFixedHeight(max(1, len(self.rows)) * self.STEP)
        self.setAccessibleDescription(". ".join(self.words(row) for row in self.rows))
        self.update()

    def words(self, row):
        return str(row)

    def row_at(self, y):
        i = int(y // self.STEP)
        return i if 0 <= i < len(self.rows) else None

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        for i, row in enumerate(self.rows):
            box = QRectF(0, i * self.STEP, self.width(), self.STEP)
            if i in (self.chosen, self.hover):
                p.setPen(Qt.NoPen)
                p.setBrush(tint(COLORS["text"], 32 if i == self.chosen else 14))
                p.drawRoundedRect(box.adjusted(0, 1, 0, -1), 8, 8)
            self.draw(p, row, box.adjusted(9, 0, -9, 0))
        focus_ring(p, self)
        p.end()

    def mouseMoveEvent(self, event):
        self.hover = self.row_at(event.position().y())
        self.setCursor(Qt.PointingHandCursor if self.hover is not None else Qt.ArrowCursor)
        self.update()

    def leaveEvent(self, _event):
        self.hover = None
        self.update()

    def mousePressEvent(self, event):
        i = self.row_at(event.position().y())
        if event.button() == Qt.LeftButton and i is not None:
            self.picked.emit(i)

    def keyPressEvent(self, event):
        step = {Qt.Key_Up: -1, Qt.Key_Down: 1}.get(event.key())
        if step and self.rows:
            self.picked.emit(min(len(self.rows) - 1, max(0, (self.chosen if self.chosen is not None else -1 if step > 0 else 1) + step)))
        else:
            super().keyPressEvent(event)


class ZoneRows(Rows):
    """Where the time goes, largest first; the last line makes it add up to the whole lap."""

    def words(self, row):
        zone, value = row
        return f"{self.place(zone)}: {value}"

    @staticmethod
    def place(zone):
        return f"km {number(zone.start_m / 1000, 2)} – {number(zone.end_m / 1000, 2)}" if zone else ui("Resto de la vuelta")

    def draw(self, p, row, box):
        zone, value = row
        lost = zone is not None and zone.seconds > 0
        ink = QColor(COLORS["text_dim" if zone is None or not zone.seconds else "loss_text" if lost else "gain"])
        p.setFont(face(14, 500))
        p.setPen(QColor(COLORS["text"]))
        name = self.place(zone)
        line = box.adjusted(0, 3, 0, -9)
        p.drawText(line, Qt.AlignLeft | Qt.AlignVCenter, name)
        p.setPen(ink)
        p.setFont(face(17, 600, 84))
        p.drawText(line, Qt.AlignRight | Qt.AlignVCenter, value)
        full = max((abs(z.seconds) for z, _ in self.rows if z), default=0)
        if zone is not None and full:
            p.setPen(Qt.NoPen)
            p.setBrush(tint(COLORS["border"], 200))
            bar = QRectF(box.left(), box.bottom() - 7, box.width(), 3)
            p.drawRoundedRect(bar, 1.5, 1.5)
            bar.setWidth(max(4., bar.width() * abs(zone.seconds) / full))
            p.setBrush(ink)
            p.drawRoundedRect(bar, 1.5, 1.5)


class LapRows(Rows):
    """Every lap that can be laid on this track, with what it leaves over the quickest."""
    STEP = 30

    def words(self, row):
        name, time, gap, role = row
        return " ".join(v for v in (name, time, gap, {"ref": ui("Referencia"), "cmp": ui("Comparada")}.get(role, "")) if v)

    def draw(self, p, row, box):
        name, time, gap, role = row
        if role:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(COLORS["text" if role == "ref" else "versus"]))
            p.drawEllipse(QPointF(box.left() + 4, box.center().y()), 4, 4)
        p.setPen(QColor(COLORS["text"]))
        p.setFont(face(14, 600 if role else 400))
        p.drawText(box.adjusted(17, 0, 0, 0), Qt.AlignLeft | Qt.AlignVCenter,
                   p.fontMetrics().elidedText(name, Qt.ElideRight, int(box.width() - 165)))
        p.drawText(box.adjusted(0, 0, -64, 0), Qt.AlignRight | Qt.AlignVCenter, time)
        p.setPen(QColor(COLORS["text_dim"]))
        p.setFont(face(14, 400, 90))
        p.drawText(box, Qt.AlignRight | Qt.AlignVCenter, gap)


class Readout(QWidget):
    """What each lap does in the zone being studied."""
    STEP = 27

    def __init__(self):
        super().__init__()
        self.rows = ()
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def fill(self, figures):
        self.rows = figures
        self.setFixedHeight(self.STEP * max(1, len(figures)) + 2)
        self.setAccessibleName(". ".join(f"{ui(f.name)}: " + ", ".join(self.texts(f)) for f in figures))
        self.update()

    @staticmethod
    def texts(f):
        cells = ["—" if v is None else number(v, f.decimals) for v in (f.reference, f.other)]
        return *cells, "" if f.gap is None else f"{number(f.gap, f.gap_decimals, True)} {f.gap_unit}"

    def paintEvent(self, _event):
        p = QPainter(self)
        paired = any(f.other is not None for f in self.rows)
        w = self.width()
        for i, f in enumerate(self.rows):
            box = QRectF(0, i * self.STEP, w, self.STEP)
            if i:
                p.setPen(QPen(tint(COLORS["border"], 170), 1))
                p.drawLine(box.topLeft(), box.topRight())
            p.setPen(QColor(COLORS["text_dim"]))
            p.setFont(face(13, 400, 94))
            room = int(w - (208 if paired else 90))
            p.drawText(box, Qt.AlignLeft | Qt.AlignVCenter, p.fontMetrics().elidedText(ui(f.name), Qt.ElideRight, room))
            ref, other, gap = self.texts(f)
            p.setFont(face(15, 600, 86))
            p.setPen(QColor(COLORS["text"]))
            if not paired:
                p.drawText(box, Qt.AlignRight | Qt.AlignVCenter, f"{ref} {f.unit}")
                continue
            p.drawText(box.adjusted(0, 0, -148, 0), Qt.AlignRight | Qt.AlignVCenter, ref)
            p.setPen(QColor(COLORS["versus"]))
            p.drawText(box.adjusted(0, 0, -84, 0), Qt.AlignRight | Qt.AlignVCenter, other)
            time = f.unit == "s" and f.gap is not None and abs(f.gap) >= .0005
            p.setPen(QColor(COLORS["text_dim" if not time else "loss_text" if f.gap > 0 else "gain"]))
            p.setFont(face(13, 600 if time else 500, 84))
            p.drawText(box, Qt.AlignRight | Qt.AlignVCenter, gap)
        p.end()

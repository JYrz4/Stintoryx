"""The recorded lap from above, tied to the lanes: the same point, the same zone and the same part on screen.

The road is as wide as it is drawn, not as the track is: a recording has the car's position, never the limits.
"""
from bisect import bisect_left
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainterPath, QPen

from .lanes import reading, zones_of
from .plots import tint
from .relief import CircuitMap, Post, number
from .skin import COLORS, blend, face
from .texts import ui

# Slow to fast. Away from blue, amber, green and red, which already mean something here; darker is faster on a light theme.
RAMP = {True: ("#5d45ad", "#c9559f", "#ffdccb"), False: ("#e7a9c6", "#a8408c", "#33185a")}
COLOURS = (("none", "Sin color"), ("speed", "Velocidad"), ("delta", "Diferencia"))
LAYERS = (("Brake Pos", "Frenada"), ("Throttle Pos", "Acelerador"), ("slow", "Velocidad mínima, km/h"))


def ramp(share):
    low, middle, high = RAMP[int(COLORS["bg"][1:3], 16) < 128]
    return blend(low, middle, share * 2) if share < .5 else blend(middle, high, share * 2 - 1)


class TrackMap(CircuitMap):
    def __init__(self, view):
        super().__init__()
        self.view, self.reference, self.pair = view, None, None
        self.colour, self.layers, self.small = "delta", {"slow"}, True
        self.why = ""
        self.at, self.near, self.shift, self.hold, self.target = [], 1., QPointF(), None, None
        view.cursor_changed.connect(self._follow)
        view.view_changed.connect(self.update)
        view.zone_changed.connect(self.update)

    def show_laps(self, posts, reference, pair, why=""):
        """`posts` lie on the reference's distance; `why` says what is missing when there are none."""
        self.reference, self.pair, self.why = reference, pair, why
        self.posts = ()                                   # a new pair always redraws, even over the same path
        self.bind(tuple(posts), pair.zones if pair else None)
        self.at = [post.distance for post in posts]
        self.whole()

    def paint_with(self, colour=None, layers=None):
        self.colour, self.layers = colour or self.colour, self.layers if layers is None else set(layers)
        self.redraw()

    def redraw(self):
        self.scene += 1
        self.update()

    # Geometry ---------------------------------------------------------------------------------
    def project(self):
        points = super().project()
        if self.near == 1:
            return points
        centre = QPointF(self.width() / 2, self.height() / 2)
        self.scale *= self.near
        return [centre + (at - centre) * self.near + self.shift for at in points]

    def whole(self):
        self.near, self.shift, self.target = 1., QPointF(), None
        self.redraw()

    def zoom(self, factor, at=None):
        centre = QPointF(self.width() / 2, self.height() / 2)
        at = at or centre
        near = min(24., max(1., self.near * factor))
        # The point under the pointer stays where it is.
        self.shift = (at - centre) * (1 - near / self.near) + self.shift * (near / self.near) if near > 1 else QPointF()
        self.near, self.target = near, None
        self.redraw()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.target:
            self.approach(self.target)
        elif event.oldSize().width() > 0:
            self.shift *= self.width() / event.oldSize().width()

    def span(self, zone):
        """Indices of the recorded points inside a zone."""
        return bisect_left(self.at, zone.start_m), max(bisect_left(self.at, zone.start_m) + 2, bisect_left(self.at, zone.end_m) + 1)

    def approach(self, zone):
        """Fill the map with one zone, and keep it filled when the map changes size."""
        if not self.posts:
            return
        self.near, self.shift, self.target = 1., QPointF(), zone
        points = self.project()
        a, b = self.span(zone)
        xs, ys = [q.x() for q in points[a:b]], [q.y() for q in points[a:b]]
        if not xs:
            return
        wide, high = max(max(xs) - min(xs), 6), max(max(ys) - min(ys), 6)
        self.near = min(24., max(1., min(self.width() * .55 / wide, self.height() * .55 / high)))
        centre = QPointF(self.width() / 2, self.height() / 2)
        self.shift = (centre - QPointF((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)) * self.near
        self.redraw()

    # Drawing ----------------------------------------------------------------------------------
    def _draw(self, p):
        if not self.posts and self.why:
            p.setPen(QColor(COLORS["text_dim"]))
            p.setFont(face(14))
            p.drawText(QRectF(self.rect()).adjusted(20, 10, -20, -10), Qt.AlignCenter | Qt.TextWordWrap, self.why)
        super()._draw(p)

    def _ruler(self, p):
        super()._ruler(p)
        if not self.small and self.colour == "speed":
            self._scale(p)

    def _speeds(self):
        values = self.reference.channels["Ground Speed"].values
        return min(values), max(values)

    def _colour(self, p):
        if self.colour == "delta":
            super()._colour(p)
        pts, posts = self.points, self.posts
        if self.colour == "speed":
            low, high = self._speeds()
            speed = self.reference.channels["Ground Speed"]
            for i in range(1, len(pts)):
                if posts[i].joined:
                    p.setPen(QPen(QColor(ramp(((speed.value(posts[i].distance) or low) - low) / max(1e-6, high - low))), 6.4, Qt.SolidLine, Qt.RoundCap))
                    p.drawLine(pts[i - 1], pts[i])
        for name, side, ink in (("Brake Pos", 1, "brake"), ("Throttle Pos", -1, "throttle")):
            channel = self.reference.channels.get(name) if name in self.layers and not self.small else None
            if channel is None:
                continue
            far = 10. * side      # one pedal on each side of the road
            values = [channel.value(post.distance) or 0. for post in posts]
            for i in range(1, len(pts)):
                share = min(1., values[i] / 100)
                if share < .03 or not posts[i].joined:
                    continue
                a, b = pts[i - 1], pts[i]
                length = math.hypot(b.x() - a.x(), b.y() - a.y()) or 1.
                off = QPointF(-(b.y() - a.y()) / length, (b.x() - a.x()) / length) * far
                p.setPen(QPen(tint(COLORS[ink], round(60 + 195 * share)), 1.5 + 2.5 * share, Qt.SolidLine, Qt.FlatCap))
                p.drawLine(a + off, b + off)

    def notes(self):
        found = super().notes() if self.colour == "delta" else []
        if self.small:
            return found[:2]
        if self.comparison and self.colour == "delta":
            found += [(s.peak_m, s.label, number(s.seconds, 2, True) + " s", "loss_text" if s.seconds > 0 else "gain")
                      for s in self.comparison.stretches[4:8]]
        if "slow" in self.layers and self.reference:
            found += [(metres, "", number(speed), "text") for metres, speed in sorted(self.reference.slowest, key=lambda v: v[1])]
        return found

    def taken(self):
        if self.small:
            return super().taken()
        found = super().taken() + [QRectF(self.width() - 430, self.height() - 26, 430, 26)]      # the cursor's reading
        return found + [QRectF(0, 0, 190, 40)] if self.colour == "speed" else found

    def _scale(self, p):
        """What the speed colours mean."""
        low, high = self._speeds()
        box = QRectF(10, 24, 150, 7)
        wash = QLinearGradient(box.topLeft(), box.topRight())
        for share in (0, .25, .5, .75, 1):
            wash.setColorAt(share, QColor(ramp(share)))
        p.setPen(Qt.NoPen)
        p.setBrush(wash)
        p.drawRoundedRect(box, 3.5, 3.5)
        p.setPen(QColor(COLORS["text_dim"]))
        p.setFont(face(13))
        line = box.adjusted(0, -21, 0, -10)
        p.drawText(line, Qt.AlignLeft | Qt.AlignVCenter, number(low))
        p.drawText(line, Qt.AlignRight | Qt.AlignVCenter, f"{number(high)} km/h")

    def _path(self, a, b):
        path = QPainterPath()
        for at, post in zip(self.points[a:b], self.posts[a:b]):
            path.lineTo(at) if post.joined and path.elementCount() else path.moveTo(at)
        return path

    def _overlay(self, p):
        if not self.points or self.reference is None:
            return
        v, zone = self.view, self.view.zone
        p.setBrush(Qt.NoBrush)
        if v.lo > v.t0 + 1 or v.hi < v.t1 - 1:            # the part of the lap the lanes show
            p.setPen(QPen(tint(COLORS["text"], 46), 21, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPath(self._path(bisect_left(self.at, v.lo), bisect_left(self.at, v.hi) + 1))
        if zone:
            a, b = self.span(zone)
            for at, other in ((a, a + 1), (b - 1, b - 2)):    # its two ends, across the road
                if not 0 <= at < len(self.points) or not 0 <= other < len(self.points):
                    continue
                here, there = self.points[at], self.points[other]
                length = math.hypot(there.x() - here.x(), there.y() - here.y()) or 1.
                side = QPointF(-(there.y() - here.y()) / length, (there.x() - here.x()) / length) * 15
                p.setPen(QPen(QColor(COLORS["text"]), 2))
                p.drawLine(here - side, here + side)
        if v.cursor is None or self.cursor is None:
            return
        if self.pair:
            other = self.nearest(self.pair.together(v.cursor))
            p.setPen(QPen(QColor(COLORS["bg_input"]), 2))
            p.setBrush(QColor(COLORS["versus"]))
            p.drawEllipse(self.points[other], 5, 5)
        if self.small:                                    # the lanes beside it already give the figures
            p.setPen(QPen(QColor(COLORS["bg_input"]), 2))
            p.setBrush(QColor(COLORS["text"]))
            p.drawEllipse(self.points[self.cursor], 6, 6)
        else:
            super()._overlay(p)

    def reading(self):
        m = self.view.cursor if self.view.cursor is not None else self.posts[self.cursor].distance
        parts = [f"km {number(m / 1000, 2)}"]
        for name, unit in (("Ground Speed", "km/h"), ("Brake Pos", "%"), ("Throttle Pos", "%")):
            if name != "Ground Speed" and name not in self.layers:
                continue
            values = [lap[name].value(m) for lap in (self.reference.channels, self.pair.channels if self.pair else {}) if name in lap]
            words = {"Brake Pos": ui("freno") + " ", "Throttle Pos": ui("gas") + " "}.get(name, "")
            parts.append(words + " / ".join(reading(name, v) for v in values) + f" {unit}")
        if self.pair:
            parts.append(f"{number(self.pair.delta(m), 2, True)} s")
        return "   ".join(parts)

    # Interaction ------------------------------------------------------------------------------
    def nearest(self, metres):
        i = bisect_left(self.at, metres)
        return min((k for k in (i - 1, i) if 0 <= k < len(self.at)), key=lambda k: abs(self.at[k] - metres))

    def _follow(self):
        self.set_cursor(self.nearest(self.view.cursor) if self.at and self.view.cursor is not None else None)
        self.update()

    def set_cursor(self, index):
        if index is None or self.reference is not None:
            super().set_cursor(index)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.points:
            self.hold = [event.position(), False]

    def mouseMoveEvent(self, event):
        at = event.position()
        if self.hold and (self.hold[1] or (at - self.hold[0]).manhattanLength() > 5):
            if self.near > 1:
                self.shift += at - self.hold[0]
                self.target = None
                self.hold[0] = at
                self.redraw()
            self.hold[1] = True
            return
        found = self.under(at)
        if found is None:
            self.view.end_hover()
        else:
            self.view.hover_cursor(self.at[found])

    def mouseReleaseEvent(self, event):
        hold, self.hold = self.hold, None
        found = self.under(event.position()) if hold and not hold[1] else None
        if found is None:
            return
        metres = self.at[found]
        zone = next((z for z in zones_of(self.reference, self.pair) if z.start_m <= metres <= z.end_m), None)
        self.view.set_cursor(metres)
        if zone:
            self.view.study(zone)

    def mouseDoubleClickEvent(self, _event):
        self.whole()
        self.view.whole()

    def leaveEvent(self, _event):
        self.view.end_hover()

    def wheelEvent(self, event):
        if self.small or not self.points or not event.angleDelta().y():
            return event.ignore()
        self.zoom(1.25 if event.angleDelta().y() > 0 else .8, event.position())
        event.accept()

    def keyPressEvent(self, event):
        key, v = event.key(), self.view
        if not self.points:
            return super().keyPressEvent(event)
        if key in (Qt.Key_Left, Qt.Key_Right, Qt.Key_PageUp, Qt.Key_PageDown):
            step = {Qt.Key_Left: -1, Qt.Key_Right: 1, Qt.Key_PageUp: -20, Qt.Key_PageDown: 20}[key]
            v.set_cursor(self.at[((self.cursor or 0) + step) % len(self.at)])
        elif key in (Qt.Key_Plus, Qt.Key_Minus):
            self.zoom(1.25 if key == Qt.Key_Plus else .8, self.points[self.cursor] if self.cursor is not None else None)
        elif key in (Qt.Key_Home, Qt.Key_Escape):
            self.mouseDoubleClickEvent(None)
        else:
            super().keyPressEvent(event)


def on_axis(posts, scale):
    """The open recording's path on the reference's distance, when the open lap is the compared one."""
    return posts if scale == 1 else tuple(Post(q.x, q.y, q.z, q.value, q.distance * scale, q.joined) for q in posts)

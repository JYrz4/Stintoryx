"""One recorded lap from above, and what the other laps lose against it.

The map stays neutral unless two verified laps were compared: only then its colour shows measured time, stretch by
stretch.
"""
from bisect import bisect_right
from dataclasses import dataclass
from functools import lru_cache
import math

from PySide6.QtCore import QEvent, QPointF, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from stintoryx.core.paths import APP_DIR
from stintoryx.driving.race_lap_compare import DELTA_POINTS
from stintoryx.telemetry.race_telemetry import compare_laps
from stintoryx.tracks.race_track_calibration import Centerline
from stintoryx.ui.i18n import current_language

from .plots import CachedCanvas
from .skin import COLORS, blend, face
from .texts import ui

MAX_POSTS = 420                    # points drawn: detail beyond this is under two pixels wide
STRETCH_MIN_S = .05                # differences below this are not worth a label
QUIET_S = .004                     # below this a share of the lap keeps the neutral colour


def number(value, decimals=0, sign=False):
    """Figures with the reader's decimal mark and a true minus."""
    text = f"{value:{'+' if sign else ''}.{decimals}f}".replace("-", "−")
    if not text.strip("+−0."):                           # what rounds to nothing has no direction
        text = text.lstrip("+−")
    return text if current_language() == "en-US" else text.replace(".", ",")


class KeyFocus:
    """Shows where the keyboard is, and only when it is the keyboard that got there: a click leaves no ring behind."""
    by_key = False

    def event(self, event):
        kind, before = event.type(), self.by_key
        if kind == QEvent.FocusIn and event.reason() not in (Qt.ActiveWindowFocusReason, Qt.PopupFocusReason):
            self.by_key = event.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason)
        elif kind == QEvent.MouseButtonPress:
            self.by_key = False
        elif kind == QEvent.KeyPress and event.key() not in (Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt, Qt.Key_Meta):
            self.by_key = True
        if self.by_key != before:
            self.update()
        return super().event(event)


def focus_ring(painter, widget):
    if not (widget.hasFocus() and widget.by_key):
        return
    painter.setPen(QPen(QColor(COLORS["info"]), 1.5))
    painter.setBrush(Qt.NoBrush)
    painter.drawRoundedRect(QRectF(widget.rect()).adjusted(1, 1, -1, -1), 6, 6)


def lap_time(seconds):
    minutes, remainder = divmod(round(seconds * 1000), 60_000)
    mark = "." if current_language() == "en-US" else ","
    return f"{minutes}:{remainder // 1000:02}{mark}{remainder % 1000:03}"


@dataclass(frozen=True)
class Post:
    x: float
    y: float
    z: float            # ground, metres (0 when the recording has no elevation)
    value: float        # km/h, or metres of altitude for the reference terrain
    distance: float     # metres from the start of the lap
    joined: bool        # False after a gap in the recorded path


@dataclass(frozen=True)
class Stretch:
    start_m: float
    end_m: float
    seconds: float      # candidate minus reference: positive is time lost
    peak_m: float       # where most of it happens

    @property
    def label(self):
        return f"km {number(self.peak_m / 1000, 1)}"


@dataclass(frozen=True)
class Comparison:
    seconds: tuple      # time gained or lost in each equal share of the lap
    length_m: float
    stretches: tuple    # largest first
    signs: tuple        # per share: 1 lost, -1 gained, 0 too little to call

    @property
    def worst(self):
        return next((s for s in self.stretches if s.seconds > 0), None)


def compare(reference, candidate):
    """Time by stretch with the product's own comparison, or None when it does not accept the pair."""
    try:
        delta = [point.delta_time_s for point in compare_laps(reference, candidate, points=DELTA_POINTS).delta_points]
    except ValueError:
        return None
    seconds = tuple(b - a for a, b in zip(delta, delta[1:]))
    length = reference.samples[-1].distance_m - reference.samples[0].distance_m
    least = max(QUIET_S, .12 * max(abs(s) for s in seconds))
    signs = tuple(0 if abs(s) < least else 1 if s > 0 else -1 for s in seconds)
    share, found, start = length / len(seconds), [], 0
    for i in range(1, len(seconds) + 1):                 # neighbours that move the same way are one stretch
        if i == len(seconds) or signs[i] != signs[start]:
            total = sum(seconds[start:i])
            if signs[start] and abs(total) >= STRETCH_MIN_S:
                peak = max(range(start, i), key=lambda k: abs(seconds[k]))
                found.append(Stretch(start * share, i * share, total, (peak + .5) * share))
            start = i
    return Comparison(seconds, length, tuple(sorted(found, key=lambda s: -abs(s.seconds))), signs)


def lap_posts(track, entry, most=MAX_POSTS):
    """Recorded positions of one lap with the speed the reader aligned to them; () when either is missing."""
    span = entry.get("gps_span")
    if not track or track.get("status") != "ready" or not track.get("timed") or not span:
        return ()
    samples = entry["trace"].samples
    clock = [s.time_s - samples[0].time_s for s in samples]
    times, found, previous = track["times"], [], None
    for segment in track["segments"]:
        for index, (x, y) in zip(segment["indices"], segment["points"]):
            if index >= len(times) or not span[0] <= times[index] <= span[1]:
                continue
            k = bisect_right(clock, times[index] - span[0] + 1e-6) - 1
            if k < 0:
                continue
            found.append(Post(x, y, 0., samples[k].speed_mps * 3.6, samples[k].distance_m - samples[0].distance_m,
                              previous == index - 1))
            previous = index
    return thin(found, most)


def thin(posts, most=MAX_POSTS):
    stride = max(1, math.ceil(len(posts) / most))
    if stride == 1:
        return tuple(posts)
    kept = []
    for start in range(0, len(posts), stride):
        group = posts[start:start + stride]
        first = group[0]
        # A gap anywhere inside the group stays visible as a gap.
        joined = first.joined and all(post.joined for post in posts[max(0, start - stride + 1):start])
        kept.append(Post(first.x, first.y, first.z, first.value, first.distance, joined))
    return tuple(kept)


@lru_cache(maxsize=1)
def sarthe_terrain():
    """The application's own Circuit de la Sarthe: ground altitude, no driving data."""
    try:
        points = Centerline.load(APP_DIR / "data" / "tracks" / "sarthe_v1_1").points
    except (OSError, ValueError, KeyError):
        return ()
    low = min(z for _, _, z in points)
    return thin([Post(x, y, 0., z - low, float(i), i > 0) for i, (x, y, z) in enumerate(points)])


def paint_road(p, road):
    """Two bright kerb lines with dark tarmac between them, on a soft shadow: it stands out on any pane."""
    dark = int(COLORS["bg"][1:3], 16) < 128
    shadow = QColor(0, 0, 0, 34 if dark else 12)
    p.setBrush(Qt.NoBrush)
    for ink, width in ((shadow, 30), (shadow, 23), (shadow, 17), (QColor(COLORS["text"]), 9.6),
                       (QColor("#2c333b" if dark else COLORS["bg_input"]), 6.6)):
        p.setPen(QPen(ink, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(road)


class CircuitMap(KeyFocus, CachedCanvas):
    """The recorded lap from above. Drawn once per size and theme; the cursor goes over the stored picture."""
    portrait = True                                       # transparent layer: the pane shows through

    def __init__(self):
        super().__init__()
        self.posts, self.comparison, self.unit = (), None, "km/h"
        self.points, self.cursor = [], None
        self.scene = 0
        self.settle = QTimer(self)
        self.settle.setSingleShot(True)
        self.settle.setInterval(120)
        self.settle.timeout.connect(self._settled)
        self.setMinimumSize(180, 170)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName(ui("Mapa del circuito"))

    def bind(self, posts, comparison=None, unit="km/h"):
        if posts == self.posts and comparison == self.comparison and unit == self.unit:
            return
        self.posts, self.comparison, self.unit = posts, comparison, unit
        self.cursor = None
        self.scene += 1
        self.setCursor(Qt.CrossCursor if posts else Qt.ArrowCursor)
        self.setFocusPolicy(Qt.StrongFocus if posts else Qt.NoFocus)
        self.update()

    # Geometry ---------------------------------------------------------------------------------
    def project(self):
        """Every point on screen, always the same way up: a circuit has to look like itself at any window size."""
        xs, ys = [p.x for p in self.posts], [-p.y for p in self.posts]
        labels = 40 if self.comparison and self.comparison.stretches else 0
        box = QRectF(self.rect()).adjusted(22 + labels, 18 + labels * .7, -22 - labels, -34)
        self.scale = scale = min(box.width() / max(max(xs) - min(xs), 1), box.height() / max(max(ys) - min(ys), 1))
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        return [QPointF(box.center().x() + (x - cx) * scale, box.center().y() + (y - cy) * scale) for x, y in zip(xs, ys)]

    def share(self, distance):
        c = self.comparison
        return min(len(c.seconds) - 1, max(0, int(distance / c.length_m * len(c.seconds))))

    # Drawing ----------------------------------------------------------------------------------
    def _draw(self, p):
        self.points = []
        if len(self.posts) < 2 or self.width() < 120 or self.height() < 100:
            return
        self.points = pts = self.project()
        road = QPainterPath()
        for at, post in zip(pts, self.posts):
            road.lineTo(at) if post.joined else road.moveTo(at)
        if self.posts[0].distance < 60 and math.dist((pts[0].x(), pts[0].y()), (pts[-1].x(), pts[-1].y())) < 60 * self.scale:
            road.lineTo(pts[0])                           # the lap closes on its own line
        paint_road(p, road)
        self._colour(p)
        self._start(p)
        self._ruler(p)
        self._labels(p)

    def _colour(self, p):
        """The time measured in each share of the lap, over the neutral road."""
        pts = self.points
        if self.comparison:
            full = max(.04, *(abs(s) for s in self.comparison.seconds))
            for i in range(1, len(pts)):
                k = self.share(self.posts[i].distance)
                sign = self.comparison.signs[k]
                if sign and self.posts[i].joined:
                    ink = blend(COLORS["bg_input"], COLORS["loss" if sign > 0 else "gain"],
                                min(1, .6 + abs(self.comparison.seconds[k]) / full))
                    p.setPen(QPen(QColor(ink), 6.4, Qt.SolidLine, Qt.RoundCap))
                    p.drawLine(pts[i - 1], pts[i])

    def _start(self, p):
        """The line, square to the direction of travel."""
        a, b = self.points[0], self.points[min(3, len(self.points) - 1)]
        length = math.dist((a.x(), a.y()), (b.x(), b.y())) or 1.
        side = QPointF(-(b.y() - a.y()) / length, (b.x() - a.x()) / length) * 11
        p.setPen(QPen(QColor(COLORS["text"]), 3.2, Qt.SolidLine, Qt.FlatCap))
        p.drawLine(a - side, a + side)

    def _ruler(self, p):
        metres = next((n for n in (2000, 1000, 500, 250, 100) if n * self.scale < 90), 50)
        y, end = self.height() - 9.5, 8.5 + metres * self.scale
        p.setPen(QPen(QColor(COLORS["control"]), 1))
        p.drawPolyline(QPolygonF([QPointF(8.5, y - 4), QPointF(8.5, y), QPointF(end, y), QPointF(end, y - 4)]))
        p.setPen(QColor(COLORS["text_dim"]))
        p.setFont(face(13))
        p.drawText(QPointF(end + 8, y + 2), f"{metres // 1000} km" if metres >= 1000 else f"{metres} m")

    def notes(self):
        """What is worth a label beside the track, most important first: metres, two lines and the ink of the second."""
        return [(s.peak_m, s.label, number(s.seconds, 2, True) + " s", "loss_text" if s.seconds > 0 else "gain")
                for s in self.comparison.stretches[:4]] if self.comparison else []

    def taken(self):
        return [QRectF(0, self.height() - 26, 150, 26)]                  # the ruler

    def _labels(self, p):
        """Beside the track, and skipped rather than overlapped."""
        room = QRectF(self.rect())
        road = [q for q in self.points if room.contains(q)]
        if not road:
            return
        middle = QPointF(sum(q.x() for q in road) / len(road), sum(q.y() for q in road) / len(road))
        taken = self.taken()
        for metres, top, bottom, ink in self.notes():
            at = self.points[min(range(len(self.posts)), key=lambda k: abs(self.posts[k].distance - metres))]
            if not room.contains(at):
                continue
            away = at - middle
            away /= math.hypot(away.x(), away.y()) or 1.
            for turn in (0, .6, -.6, 1.2, -1.2, 1.9, -1.9):
                c, s = math.cos(turn), math.sin(turn)
                way = QPointF(away.x() * c - away.y() * s, away.x() * s + away.y() * c)
                centre = at + QPointF(way.x() * 64, way.y() * 46)
                box = QRectF(centre.x() - 35, centre.y() - 18, 70, 36)
                near = box.adjusted(-6, -5, 6, 5)
                if room.contains(box) and not any(near.intersects(o) for o in taken) and not any(near.contains(q) for q in road):
                    break
            else:
                continue
            taken.append(box)
            p.setPen(QPen(QColor(COLORS["text_dim"]), 1))
            p.drawLine(at, at + QPointF(way.x() * 20, way.y() * 16))
            p.setPen(QPen(QColor(COLORS["bg_input"]), 2))
            p.setBrush(QColor(COLORS["text"]))
            p.drawEllipse(at, 4.6, 4.6)
            p.setPen(QColor(COLORS["text"]))
            p.setFont(face(13, 500))
            p.drawText(box, Qt.AlignTop | Qt.AlignHCenter, top)
            p.setPen(QColor(COLORS[ink]))
            p.setFont(face(17, 600, 86))
            p.drawText(box, Qt.AlignBottom | Qt.AlignHCenter, bottom)

    def paintEvent(self, _event):
        p = QPainter(self)
        try:
            if self.settle.isActive() and self.layer is not None and self.cache_key[3] == tuple(COLORS.items()):
                # While resizing: the stored picture, scaled. Never one in the colours of another theme.
                p.setRenderHint(QPainter.SmoothPixmapTransform)
                p.drawPixmap(self.rect(), self.layer)
                return
            self.paint_layer(p, self.scene, self._draw)
            p.setRenderHint(QPainter.Antialiasing)
            focus_ring(p, self)
            self._overlay(p)
        finally:
            p.end()

    def _overlay(self, p):
        """What moves: drawn over the stored picture."""
        if self.cursor is None or not self.points:
            return
        p.setPen(QPen(QColor(COLORS["bg_input"]), 2))
        p.setBrush(QColor(COLORS["text"]))
        p.drawEllipse(self.points[self.cursor], 6, 6)
        p.setPen(QColor(COLORS["text"]))
        p.setFont(face(14, 600))
        p.drawText(QRectF(0, self.height() - 22, self.width() - 6, 20), Qt.AlignRight | Qt.AlignVCenter, self.reading())

    def reading(self):
        post = self.posts[self.cursor]
        text = f"km {number(post.distance / 1000, 2)}   {number(post.value)} {self.unit}"
        if self.comparison:
            text += f"   {number(self.comparison.seconds[self.share(post.distance)], 3, True)} s"
        return text

    # Interaction ------------------------------------------------------------------------------
    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.layer is not None and self.isVisible():
            self.settle.start()

    def _settled(self):
        self.update()

    def set_cursor(self, index):
        if index != self.cursor:
            self.cursor = index
            self.setAccessibleDescription(self.reading() if index is not None else "")
            self.update()

    def under(self, at):
        """Index of the recorded point under the pointer."""
        if not self.points:
            return None

        def away(k):
            return math.hypot(self.points[k].x() - at.x(), self.points[k].y() - at.y())
        nearest = min(range(len(self.points)), key=away)
        return nearest if away(nearest) < 30 else None

    def mouseMoveEvent(self, event):
        self.set_cursor(self.under(event.position()))

    def leaveEvent(self, _event):
        self.set_cursor(None)

    def keyPressEvent(self, event):
        steps = {Qt.Key_Left: -1, Qt.Key_Right: 1, Qt.Key_PageUp: -20, Qt.Key_PageDown: 20}
        if self.points and event.key() in steps:
            self.set_cursor(((self.cursor or 0) + steps[event.key()]) % len(self.points))
        elif self.points and event.key() == Qt.Key_Escape and self.cursor is not None:
            self.set_cursor(None)
        else:
            super().keyPressEvent(event)


class Losses(QWidget):
    """Where one lap loses its time: the largest stretches and, so that it adds up, the rest of the lap."""

    def __init__(self):
        super().__init__()
        self.rows = ()
        self.setMinimumSize(150, 150)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def bind(self, comparison):
        rows = [(s.label, s.seconds) for s in comparison.stretches[:4]] if comparison else []
        if rows:
            rows.append((ui("Resto de la vuelta"), sum(comparison.seconds) - sum(seconds for _, seconds in rows)))
        self.rows = tuple(rows)
        self.setAccessibleName(", ".join(f"{name}: {number(seconds, 2, True)} s" for name, seconds in rows))
        self.update()

    def paintEvent(self, _event):
        if not self.rows:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        step = min(54., self.height() / len(self.rows))
        full = max(abs(seconds) for _, seconds in self.rows) or 1.
        top = min(14., (self.height() - step * len(self.rows)) / 2)
        for i, (name, seconds) in enumerate(self.rows):
            line = QRectF(0, top + i * step, self.width(), step - 18)
            p.setFont(face(14, 500))
            p.setPen(QColor(COLORS["text"]))
            p.drawText(line, Qt.AlignLeft | Qt.AlignBottom, name)
            ink = QColor(COLORS["text_dim" if i == len(self.rows) - 1 else "loss_text" if seconds > 0 else "gain"])
            p.setPen(ink)
            p.setFont(face(19, 600, 84))
            p.drawText(line, Qt.AlignRight | Qt.AlignBottom, number(seconds, 2, True))
            rail = QRectF(0, line.bottom() + 5, self.width(), 6)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(COLORS["border"]))
            p.drawRoundedRect(rail, 3, 3)
            rail.setWidth(max(6., rail.width() * abs(seconds) / full))
            wash = QLinearGradient(rail.topLeft(), rail.topRight())
            wash.setColorAt(0, QColor(blend(ink.name(), COLORS["bg"], .45)))
            wash.setColorAt(1, ink)
            p.setBrush(wash)
            p.drawRoundedRect(rail, 3, 3)
        p.end()


class Pace(KeyFocus, QWidget):
    """Time every timed lap leaves over the best one."""
    picked = Signal(int)

    def __init__(self):
        super().__init__()
        self.laps, self.best, self.chosen, self.hover, self.live = (), None, None, None, True
        self.setMinimumSize(200, 140)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setAccessibleName(ui("Tiempo perdido por vuelta"))

    def bind(self, laps, best, chosen, live=True):
        """`live`: the recording is open, so a lap can be picked and compared with the best one."""
        self.laps, self.best, self.chosen, self.live, self.hover = laps, best, chosen if live else None, live, None
        drops = [seconds - laps[best][1] for _, seconds in laps] if laps else []
        lost = sorted(d for d in drops if d > 0)
        # An out-lap minutes slower must not flatten the rest: longer bars are cut and marked as cut.
        self.cap = min(lost[-1], max(1., 3 * lost[len(lost) // 2])) if lost else 1.
        self.drops = drops
        self.setFocusPolicy(Qt.StrongFocus if live and len(laps) > 1 else Qt.NoFocus)
        self.setAccessibleDescription(", ".join(f"{ui('Vuelta {number}', number=lap)}: +{number(d, 3)} s"
                                                for (lap, _), d in zip(laps, drops)))
        self.update()

    def slot(self):
        return min(300., (self.width() - 2) / max(1, len(self.laps)))

    def paintEvent(self, _event):
        if not self.laps:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        step, base = self.slot(), self.height() - 25.
        room = base - 28
        shown = self.hover if self.hover is not None else self.chosen
        p.setPen(QPen(QColor(COLORS["border"]), 1))
        p.drawLine(QPointF(0, base + .5), QPointF(self.width(), base + .5))
        for i, drop in enumerate(self.drops):
            width = min(72., max(3., step * .56))
            x = i * step + (step - width) / 2
            height = 3. if i == self.best else max(4., min(drop, self.cap) / self.cap * room)
            bar = QRectF(x, base - height, width, height)
            top = "text" if i == self.best else "versus" if i == self.chosen else "text_dim" if i == self.hover else "terrain"
            wash = QLinearGradient(bar.topLeft(), bar.bottomLeft())
            wash.setColorAt(0, QColor(COLORS[top]))
            wash.setColorAt(1, QColor(COLORS[top] if i == self.best else blend(COLORS[top], COLORS["bg"], .45)))
            p.setPen(Qt.NoPen)
            p.setBrush(wash)
            p.drawRoundedRect(bar, min(5., width / 3), min(5., width / 3))
            if drop > self.cap:
                p.fillRect(QRectF(x - 1, bar.top() + 9, width + 2, 3), QColor(COLORS["bg_panel"]))
            if step >= 24 or i in (self.best, shown) or (i % 5 == 4 and abs(i - (shown or 0)) > 1):
                p.setFont(face(13, 600 if i in (self.best, shown) else 400))
                p.setPen(QColor(COLORS["text" if i in (self.best, shown) else "text_dim"]))
                p.drawText(QRectF(x - 20, base + 5, width + 40, 18), Qt.AlignCenter, str(self.laps[i][0]))
            if step >= 50 or (i == shown and i != self.best):
                p.setFont(face(17 if step >= 60 else 13, 600, 84))
                p.setPen(QColor(COLORS["text" if i in (self.best, shown) else "text_dim"]))
                words = ui("mejor") if i == self.best else "+" + number(drop, 2)
                p.drawText(QRectF(x - 30, bar.top() - 25, width + 60, 22), Qt.AlignCenter, words)
        focus_ring(p, self)
        p.end()

    def lap_at(self, x):
        index = int(x / self.slot())
        return index if self.laps and 0 <= index < len(self.laps) else None

    def choose(self, index):
        if self.live and index is not None and index not in (self.best, self.chosen):
            self.picked.emit(index)

    def mouseMoveEvent(self, event):
        hover = self.lap_at(event.position().x())
        self.setCursor(Qt.PointingHandCursor if self.live and hover not in (None, self.best) else Qt.ArrowCursor)
        if hover != self.hover:
            self.hover = hover
            self.setToolTip("" if hover is None else ui("Vuelta {number}", number=self.laps[hover][0])
                            + "   " + lap_time(self.laps[hover][1]))
            self.update()

    def leaveEvent(self, _event):
        self.hover = None
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.choose(self.lap_at(event.position().x()))

    def keyPressEvent(self, event):
        step = {Qt.Key_Left: -1, Qt.Key_Right: 1}.get(event.key())
        if step is None or self.chosen is None:
            return super().keyPressEvent(event)
        index = self.chosen + step
        if index == self.best:
            index += step
        if 0 <= index < len(self.laps):
            self.choose(index)

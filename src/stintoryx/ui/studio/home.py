"""Home: how the driver is doing on one car and circuit, where the time goes and what is left to do.

Every figure comes from verified laps: the open recording, the session catalogue, the coach or the engineer's tests.
"""
from datetime import datetime
from math import ceil

from PySide6.QtCore import QPointF, QRectF, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QBoxLayout, QHBoxLayout, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from stintoryx.driving import performance_coach as coach
from stintoryx.ui.i18n import current_language
from stintoryx.ui.widgets.performance_coach_texts import text as coach_text

from .pages import mark, picker
from .parts import Horizon, NextStep, action, icon, label
from .relief import CircuitMap, KeyFocus, Losses, Pace, compare, focus_ring, lap_posts, lap_time, number, sarthe_terrain
from .skin import COLORS, face
from .surface import Pane
from .texts import ui

MONTHS = {"es": "ene feb mar abr may jun jul ago sep oct nov dic", "en": "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec"}
SHOWN = 12                       # sessions in the evolution chart


def day(stamp):
    """The recording's own date, or nothing: LMU writes 2026-12-01T10_00_00Z."""
    try:
        moment = datetime.strptime(str(stamp)[:10], "%Y-%m-%d")
    except ValueError:
        return ""
    return f"{moment.day} {MONTHS[current_language()[:2]].split()[moment.month - 1]}"


def known(name):
    """A name of the catalogue, or nothing where it only says the recording has none."""
    return "" if str(name or "") in ("NO DISPONIBLE", "NOT AVAILABLE") else str(name or "")


def place(where):
    """Circuit and layout of a context or a session, as LMU names them."""
    circuit, layout = known(where["circuit"]), known(where["layout"])
    if not (circuit and layout):
        return circuit or layout or ui("Circuito sin nombre")
    return circuit if layout.casefold() in circuit.casefold() else layout if circuit.casefold() in layout.casefold() \
        else f"{circuit}, {layout}"


def kind(row):
    """Practice, qualifying or race; any other name as LMU wrote it, and nothing when the recording has none."""
    name = known(row["type"])
    if name in ("Practice", "Qualify", "Race"):
        return coach_text(f"type.{name}")
    return name


class Evolution(KeyFocus, QWidget):
    """Median and best lap of each session. Lower on the chart is faster."""
    picked = Signal(int)

    def __init__(self):
        super().__init__()
        self.rows, self.goal, self.hover, self.at = (), None, None, None
        self.setMinimumSize(220, 160)
        self.setMaximumHeight(460)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName(ui("Evolución por sesión"))

    def bind(self, rows, goal=None):
        self.rows, self.goal, self.hover, self.at = rows, goal, None, None
        self.setAccessibleDescription(". ".join(self.words(row) for row in rows))
        self.update()

    @staticmethod
    def words(row):
        return ui("{date}: mediana {median}, mejor {best}, {count} vueltas", date=day(row["date"]) or kind(row),
                  median=lap_time(row["median"]), best=lap_time(row["best"]), count=row["n"])

    def slots(self):
        left, right = 66., self.width() - 22.
        step = (right - left) / max(1, len(self.rows) - 1)
        return [left + 14 + i * (step - 14 / max(1, len(self.rows) - 1)) for i in range(len(self.rows))] \
            if len(self.rows) > 1 else [(left + right) / 2]

    def paintEvent(self, _event):
        if not self.rows:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        values = [row[k] for row in self.rows for k in ("best", "median")] + ([self.goal] if self.goal else [])
        low, high = min(values), max(values)
        room = max(high - low, .5)
        low, high = low - room * .12, low + room * 1.16
        top, base = 24., self.height() - 28.

        def y(seconds):
            return base - (seconds - low) / (high - low) * (base - top)
        p.setFont(face(13, 400, 92))
        for share in (.08, .5, .92):
            seconds = low + (high - low) * share
            p.setPen(QPen(QColor(COLORS["border"]), 1))
            p.drawLine(QPointF(66, y(seconds)), QPointF(self.width() - 2, y(seconds)))
            p.setPen(QColor(COLORS["text_dim"]))
            p.drawText(QRectF(0, y(seconds) - 10, 58, 20), Qt.AlignRight | Qt.AlignVCenter, lap_time(seconds)[:-2])
        if self.goal:
            p.setPen(QPen(QColor(COLORS["gain"]), 1.5, Qt.DashLine))
            p.drawLine(QPointF(66, y(self.goal)), QPointF(self.width() - 2, y(self.goal)))
        xs = self.slots()
        p.setPen(QPen(QColor(COLORS["text_dim"]), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPolyline(QPolygonF([QPointF(x, y(row["median"])) for x, row in zip(xs, self.rows)]))
        shown = self.hover if self.hover is not None else self.at
        every = max(1, ceil(54 / max(1., (xs[-1] - xs[0]) / max(1, len(xs) - 1)))) if len(xs) > 1 else 1
        for i, (x, row) in enumerate(zip(xs, self.rows)):
            last = i == len(xs) - 1
            strong = last or i == shown
            p.setPen(QPen(QColor(COLORS["control"]), 3 if strong else 2, Qt.SolidLine, Qt.FlatCap))
            p.drawLine(QPointF(x, y(row["median"])), QPointF(x, y(row["best"])))
            p.setPen(QPen(QColor(COLORS["text" if strong else "text_dim"]), 2))
            p.drawLine(QPointF(x - 5, y(row["best"])), QPointF(x + 5, y(row["best"])))
            p.setPen(QPen(QColor(COLORS["bg_panel"]), 2))
            p.setBrush(QColor(COLORS["text" if strong else "text_dim"]))
            p.drawEllipse(QPointF(x, y(row["median"])), 6 if strong else 4.6, 6 if strong else 4.6)
            if strong or ((len(xs) - 1 - i) % every == 0 and (shown is None or abs(i - shown) >= every)):
                p.setPen(QColor(COLORS["text" if strong else "text_dim"]))
                p.setFont(face(13, 600 if strong else 400))
                at = min(max(x - 40, 0), self.width() - 80)
                p.drawText(QRectF(at, base + 8, 80, 18), Qt.AlignCenter if at == x - 40 else Qt.AlignRight, day(row["date"]))
        at = len(xs) - 1 if shown is None else shown
        p.setPen(QColor(COLORS["text"]))
        p.setFont(face(17, 600, 84))
        words, above = lap_time(self.rows[at]["median"])[:-1], y(self.rows[at]["median"]) - 32
        p.drawText(QRectF(min(xs[at] - 45, self.width() - 92), max(0, above), 90, 22), Qt.AlignRight if xs[at] > self.width() - 60
                   else Qt.AlignCenter, words)
        focus_ring(p, self)
        p.end()

    def near(self, x):
        xs = self.slots()
        index = min(range(len(xs)), key=lambda i: abs(xs[i] - x)) if self.rows else None
        return index if index is not None and abs(xs[index] - x) < 34 else None

    def mouseMoveEvent(self, event):
        hover = self.near(event.position().x())
        if hover != self.hover:
            self.hover = hover
            self.setCursor(Qt.ArrowCursor if hover is None else Qt.PointingHandCursor)
            self.setToolTip("" if hover is None else self.words(self.rows[hover]))
            self.update()

    def leaveEvent(self, _event):
        self.hover = None
        self.update()

    def mousePressEvent(self, event):
        index = self.near(event.position().x())
        if event.button() == Qt.LeftButton and index is not None:
            self.picked.emit(index)

    def keyPressEvent(self, event):
        step = {Qt.Key_Left: -1, Qt.Key_Right: 1}.get(event.key())
        if step and self.rows:
            now = len(self.rows) - 1 if self.at is None else self.at
            self.at = min(len(self.rows) - 1, max(0, now + step))
            self.update()
        elif event.key() in (Qt.Key_Return, Qt.Key_Enter) and self.at is not None:
            self.picked.emit(self.at)
        else:
            super().keyPressEvent(event)


class Row(QPushButton):
    """One session, test or goal that opens where it belongs."""

    def __init__(self, title, note, figure, callback, glyph=None):
        super().__init__()
        self.setObjectName("Row")
        self.words = []
        self.setAccessibleName(". ".join(part for part in (title, note, figure) if part))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        line = QHBoxLayout(self)
        line.setContentsMargins(8, 6, 8, 6)
        line.setSpacing(12)
        if glyph:
            sign = label()
            sign.setPixmap(icon(glyph).pixmap(20, 20))
            line.addWidget(sign)
        words = QVBoxLayout()
        words.setSpacing(0)
        for string, role in ((title, "RowTitle"), (note, "Small")):
            if not string:
                continue
            part = label(string, role)
            part.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            part.setToolTip(string)
            words.addWidget(part)
            self.words.append((part, string))
        line.addLayout(words, 1)
        if figure:
            line.addWidget(label(figure, "Figure"))
        for part in self.findChildren(QWidget):
            part.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.clicked.connect(callback)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.layout().activate()
        for part, string in self.words:
            part.ensurePolished()
            part.setText(part.fontMetrics().elidedText(string, Qt.ElideRight, part.width()))

    def sizeHint(self):
        return self.layout().sizeHint()

    minimumSizeHint = sizeHint


class Shelf(Pane):
    """A titled list of rows."""

    def __init__(self, title):
        super().__init__(pad=16, gap=2)
        self.lay.addWidget(label(title, "CardTitle"))
        self.lay.addSpacing(6)
        self.rows = []

    def fill(self, rows):
        for old in self.rows:
            self.lay.removeWidget(old)
            old.hide()
            old.deleteLater()
        self.rows = [Row(*row) for row in rows]
        for row in self.rows:
            self.lay.addWidget(row)
        self.setVisible(bool(rows))


class Figure(QWidget):
    def __init__(self, title, role="Reading"):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.title, self.value, self.note = label(title, "Caption"), label("—", role), label("", "Small")
        self.value.setIndent(0)
        for part in (self.title, self.value, self.note):
            lay.addWidget(part)


class Overview(QWidget):
    def __init__(self, bridge, navigate, choose_file, investigate):
        super().__init__()
        self.bridge, self.navigate, self.investigate = bridge, navigate, investigate
        self.data = self.season = self.fit = self.chosen = None
        self.key, self.drawn, self.step = "", None, lambda: None
        self.analyze = action("Ver en Telemetría", lambda: self.step(), "Primary")
        self.open_file = action("Abrir grabación…", choose_file)
        self.now = NextStep(self.analyze, self.open_file)

        self.setMinimumWidth(600)                          # narrower than its content asks, so it can recompose
        self.layout_box = QBoxLayout(QBoxLayout.LeftToRight, self)
        self.layout_box.setContentsMargins(0, 0, 0, 0)
        main, self.side = QWidget(), QWidget()
        self.main_box = QBoxLayout(QBoxLayout.TopToBottom, main)
        self.side_box = QVBoxLayout(self.side)
        for box in (self.main_box, self.side_box):
            box.setContentsMargins(0, 0, 0, 0)
        self.layout_box.addWidget(main, 1)
        self.layout_box.addWidget(self.side)

        # The driver on this car and circuit
        self.focus = Pane(pad=24, gap=8)
        head = QHBoxLayout()
        head.setSpacing(16)
        words = QVBoxLayout()
        words.setSpacing(3)
        self.headline = label("", "Headline", True)
        self.reason = label("", "Caption", True)
        words.addWidget(self.headline)
        words.addWidget(self.reason)
        head.addLayout(words, 1)
        self.where = picker("Circuito y coche")
        self.where.setMinimumContentsLength(24)
        self.where.activated.connect(self.pick_context)
        head.addWidget(self.where, 0, Qt.AlignTop)
        self.focus.lay.addLayout(head)
        self.figures = QWidget()
        self.hero_row = QHBoxLayout(self.figures)
        self.hero_row.setContentsMargins(0, 6, 0, 4)
        self.first = Figure("Mejor vuelta", "BestLap")
        self.best = self.first.value
        self.median, self.spread, self.record = (Figure(name) for name in ("Mediana", "Regularidad", "Tu mejor aquí"))
        for part in (self.first, self.median, self.spread, self.record):
            self.hero_row.addWidget(part, 0, Qt.AlignBottom)
        self.hero_row.addStretch()
        self.focus.lay.addWidget(self.figures)
        self.charts = QBoxLayout(QBoxLayout.LeftToRight)
        self.evolution, self.pace = Evolution(), Pace()
        self.evolution.picked.connect(lambda i: self.open_session(self.evolution.rows[i]))
        self.pace.picked.connect(self.choose)
        self.columns = []
        for title, note, chart in (("Evolución", "Mediana y mejor vuelta. Más abajo, más rápido.", self.evolution),
                                   ("Vueltas de la sesión", "Segundos que cada vuelta deja sobre la mejor.", self.pace)):
            holder = QWidget()
            column = QVBoxLayout(holder)
            column.setContentsMargins(0, 6, 0, 0)
            column.setSpacing(2)
            column.addWidget(label(title, "CardTitle"))
            column.addWidget(label(note, "Small", True))
            column.addWidget(chart, 1)
            self.charts.addWidget(holder, 1)
            self.columns.append(holder)
        self.focus.lay.addLayout(self.charts, 1)
        self.main_box.addWidget(self.focus, 5)

        # One lap against the best one, from above
        self.lap = Pane(pad=24, gap=4)
        self.lap_title = label("Dónde se va el tiempo", "CardTitle", True)
        self.lap.lay.addWidget(self.lap_title)
        self.message = QWidget()
        notes = QVBoxLayout(self.message)
        notes.setContentsMargins(0, 0, 0, 0)
        notes.setSpacing(6)
        self.horizon = Horizon()
        self.state_title, self.state_note = label("", "StateTitle", True), label("", "Caption", True)
        self.state_note.setMaximumWidth(620)
        notes.addStretch()
        for part in (self.horizon, self.state_title, self.state_note):
            notes.addWidget(part)
        notes.addStretch()
        self.scene = QBoxLayout(QBoxLayout.TopToBottom)
        self.scene.setSpacing(24)
        self.scene.addWidget(self.message)
        self.lap.lay.addLayout(self.scene, 1)
        self.view = QWidget()
        view = self.view_box = QBoxLayout(QBoxLayout.LeftToRight, self.view)
        view.setContentsMargins(0, 0, 0, 0)
        view.setSpacing(24)
        self.track = CircuitMap()
        view.addWidget(self.track, 3)
        self.loss = QWidget()
        loss = QVBoxLayout(self.loss)
        loss.setContentsMargins(0, 0, 0, 0)
        loss.setSpacing(2)
        self.delta_caption, self.delta = label("", "Caption", True), label("", "Reading")
        self.delta.setIndent(0)
        self.losses = Losses()
        loss.addWidget(self.delta_caption)
        loss.addWidget(self.delta)
        loss.addWidget(self.losses, 1)
        view.addWidget(self.loss, 2)
        self.scene.addWidget(self.view, 1)
        self.legend = label("", "Small", True)
        self.lap.lay.addWidget(self.legend)
        self.main_box.addWidget(self.lap, 4)

        self.pending, self.recent = Shelf("Pendiente"), Shelf("Últimas sesiones")
        for part in (self.now, self.pending, self.recent):
            self.side_box.addWidget(part)
        self.side_box.addStretch(1)

    # Size --------------------------------------------------------------------------------------
    def density(self, compact):
        gap = 10 if compact else 16
        for box in (self.layout_box, self.main_box, self.side_box):
            box.setSpacing(gap)
        for part in (self.focus, self.lap):
            pad = 16 if compact else 24
            part.lay.setContentsMargins(pad, pad - 4, pad, pad - 4)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        fit = next(name for name, limit in (("s", 880), ("m", 1500), ("l", 2200), ("w", 10 ** 6)) if self.width() < limit)
        if fit != self.fit:
            self.fit = fit
            small, side = fit == "s", {"s": 0, "m": 300, "l": 400, "w": 440}[fit]
            self.layout_box.setDirection(QBoxLayout.TopToBottom if small else QBoxLayout.LeftToRight)
            self.main_box.setDirection(QBoxLayout.LeftToRight if fit == "w" else QBoxLayout.TopToBottom)
            self.side.setMinimumWidth(side)
            self.side.setMaximumWidth(side or 16777215)
            (self.layout_box if small else self.side_box).insertWidget(0, self.now)       # always in sight on opening
            self.now.spread(small)
            self.charts.setDirection(QBoxLayout.TopToBottom if fit == "w" else QBoxLayout.LeftToRight)
            self.hero_row.setSpacing(24 if small else 40)
            # On an ultrawide window the map and its list are one tall column; the evolution takes the width.
            self.view_box.setDirection(QBoxLayout.TopToBottom if fit == "w" else QBoxLayout.LeftToRight)
            self.charts.setSpacing(20 if small else 36)
            for part in (self.best, self.headline, self.state_title):
                mark(part, "fit", fit)
            if self.data:
                self.refresh(self.data)

    # Actions -----------------------------------------------------------------------------------
    def choose(self, index):
        self.chosen = self.data.laps[index][0]
        self.refresh(self.data)

    def pick_context(self, _index):
        self.key = self.where.currentData() or ""
        self.refresh(self.data)

    def open_session(self, row):
        self.key = ""                                     # Home follows the recording that is opened
        self.bridge.open_session(row)

    # Content -----------------------------------------------------------------------------------
    def refresh(self, data):
        if self.data and data.path != self.data.path:
            self.key, self.chosen = "", None
        self.data = data
        season = self.season = self.bridge.season(self.key, data.path)
        live = bool(data.laps) and (not self.key or season.key == season.opened)
        last = season.rows[-1] if season.rows else None
        laps = data.laps if live else tuple((lap["n"], lap["t"]) for lap in last["laps"]) if last else ()
        best = min(range(len(laps)), key=lambda i: laps[i][1]) if laps else None
        others = sorted((i for i in range(len(laps)) if i != best), key=lambda i: laps[i][1])
        chosen = next((i for i in others if laps[i][0] == self.chosen), others[0] if others else None) if live else None
        self.show_season(season, laps, best, chosen, live)
        found, posts = self.show_lap(data, season, laps, best, chosen, live)
        self.show_lists(season)
        self.say_now(data, season, found, laps, best, chosen, posts, live)

    def show_season(self, season, laps, best, chosen, live):
        data = self.data
        self.focus.setVisible(bool(laps))
        if not laps:
            return
        with QSignalBlocker(self.where):
            self.where.clear()
            for context in season.contexts:
                self.where.addItem(", ".join(v for v in (place(context), known(context["car"])) if v), context["key"])
            if not season.key:
                self.where.insertItem(0, ", ".join(v for v in (data.circuit, data.car) if v) or ui("Grabación abierta"), "")
            self.where.setCurrentIndex(max(0, self.where.findData(season.key)))
            self.where.setToolTip(self.where.currentText())
        self.headline.setText(self.verdict(season)[0])
        self.reason.setText(self.verdict(season)[1])
        row = season.rows[-1] if season.rows else None
        figures = coach.stats([seconds for _, seconds in laps]) if live else row
        self.first.title.setText(ui("Mejor vuelta: la {number}", number=laps[best][0]))
        self.best.setText(lap_time(laps[best][1]))
        self.first.note.setText(ui("grabación abierta") if live else ui("sesión del {date}", date=day(row["date"])) if day(row["date"])
                                else ui("última sesión"))
        self.median.setVisible(len(laps) > 1)
        self.median.value.setText(lap_time(figures["median"]))
        self.median.note.setText(ui("{count} vueltas", count=len(laps)))
        self.spread.setVisible(figures["spread"] is not None)
        self.spread.value.setText("±" + number(figures["spread"] or 0, 2) + " s")
        self.spread.note.setText(ui("desviación mediana"))
        record = min(season.rows, key=lambda r: r["best"]) if season.rows else None
        self.record.setVisible(len(season.rows) > 1 and self.width() >= 1100)
        if record:
            self.record.value.setText(lap_time(record["best"]))
            self.record.note.setText(day(record["date"]))
        goal = next((g["target"] for g in season.goals if g["metric"] == "lap_median"
                     and coach.ident_key(g["identity"]) == season.key), None)
        self.columns[0].setVisible(len(season.rows) > 1)
        self.evolution.bind(season.rows[-SHOWN:], goal)
        self.columns[1].setVisible(len(laps) > 1)
        self.pace.bind(laps, best, chosen, live)

    @staticmethod
    def verdict(season):
        """The coach's own verdict on the session medians, in words that never go further than it does."""
        if not season.rows:
            return ui("Grabación abierta"), ui("No está en tu catálogo de sesiones, así que todavía no puede compararse con las anteriores.")
        found = season.verdict
        if found["status"] == "insufficient":
            return ui("Aún no hay evolución que medir"), ui(
                "Hacen falta tres sesiones con {laps} vueltas válidas en este circuito y coche.", laps=coach.MIN_LAPS)
        since, gap = day(found["base"]) or ui("la sesión de referencia"), number(abs(found["delta"]), 2)
        if found["status"] == "supported":
            return (ui("{gap} s más rápido por vuelta", gap=gap),
                    ui("Mejora confirmada en tus dos últimas sesiones frente al {date}, con la misma meteorología y reglaje.", date=since))
        if found["status"] == "worse":
            return (ui("{gap} s más lento por vuelta", gap=gap),
                    ui("Se repite en tus dos últimas sesiones frente al {date}, con la misma meteorología y reglaje.", date=since))
        if found["why"] == "within_noise":
            return ui("Tu ritmo se mantiene"), ui("La diferencia con el {date} no supera tu variación normal o no se repite.", date=since)
        words = "{gap} s más rápido, sin confirmar" if found["delta"] < 0 else "{gap} s más lento, sin confirmar"
        return ui(words, gap=gap), ui("Frente al {date} no es una comparación limpia: {why}.", date=since,
                                      why=coach_text(f"verdict.why.{found['why']}"))

    def show_lap(self, data, season, laps, best, chosen, live):
        reference = self.bridge.lap_entry(laps[best][0]) if live else None
        geometry = self.bridge.path_geometry() if reference else None
        posts = lap_posts(geometry, reference) if reference else ()
        found = None
        if chosen is not None and self.bridge.laps_share_origin():
            other = self.bridge.lap_entry(laps[chosen][0])
            found = compare(reference["trace"], other["trace"]) if reference and other else None
        state = title = note = ""
        if data.phase == "loading":
            state, title, note = "loading", "Leyendo la grabación", "Las vueltas y el circuito aparecerán al terminar."
        elif data.phase == "error":
            state, title, note = "error", "No se pudo leer la grabación", data.message
        elif not live and season.rows:
            pass                                          # the next step already offers to open that session
        elif data.phase == "empty":
            title = "Todavía no hay ninguna grabación"
            note = "Abre un archivo .duckdb de Le Mans Ultimate. Se lee en tu equipo y no se modifica."
        elif not data.laps:
            state, title, note = "partial", "No hay vueltas completas", "La grabación no contiene ninguna vuelta con tiempo verificado."
        elif not posts:
            state, title, note = "no_signal", "Sin recorrido de la vuelta", "La grabación no incluye posición y velocidad sincronizadas para dibujar el circuito."
        terrain = sarthe_terrain() if data.phase == "empty" and not season.rows else ()
        self.message.setVisible(bool(title))
        self.horizon.setVisible(bool(state))
        if state:
            self.horizon.set_state(state)
        self.state_title.setText(ui(title))
        self.state_note.setText(ui(note))
        self.lap.setVisible(bool(title or posts))
        self.lap_title.setVisible(bool(posts))
        self.view.setVisible(bool(posts or terrain))
        self.legend.setVisible(bool(posts or terrain))
        charts = len(season.rows) > 1 or len(laps) > 1    # without them the panel takes only its own height
        self.main_box.setStretch(0, 8 if self.fit == "w" else 5 if charts else 0)
        self.main_box.setStretch(1, 4 if posts or terrain else 0 if self.focus.isVisibleTo(self) else 1)
        beside = bool(terrain) and self.fit != "s"        # the first start: words first, the reference circuit at their side
        self.scene.setDirection(QBoxLayout.LeftToRight if beside else QBoxLayout.TopToBottom)
        self.scene.setStretch(0, 1 if beside else 0)
        self.track.bind(posts or terrain, found if posts else None, "km/h" if posts else "m")
        self.loss.setVisible(chosen is not None and bool(posts))
        if posts and chosen is not None:
            self.delta_caption.setText(ui("Vuelta {number} frente a la mejor", number=laps[chosen][0]))
            gap = number(laps[chosen][1] - laps[best][1], 3)
            self.delta.setText(f"+{gap} s")
            mark(self.delta, "even", not gap.strip("0,."))
        self.losses.bind(found)
        self.lap_title.setText(ui("Dónde se va el tiempo") if found else ui("Recorrido de la vuelta {number}", number=laps[best][0])
                               if posts else "")
        self.legend.setText(
            ui("Referencia, no es una grabación tuya: Circuit de la Sarthe.") if terrain else
            ui("Color: tiempo que la vuelta {number} pierde (tono cálido) o gana (verde) en cada tramo.", number=laps[chosen][0]) if found else
            ui("Trazado grabado en tu mejor vuelta."))
        return found, posts

    def show_lists(self, season):
        """Rebuilt only when their content changes, so a click never lands on a row being replaced."""
        stamp = (self.fit == "w", tuple(row["sha"] for row in season.recent), tuple(test["created"] for test in season.tests),
                 tuple((goal["id"], (goal.get("evaluation") or {}).get("status")) for goal in season.goals), current_language(),
                 COLORS["text_dim"])
        if stamp == self.drawn:
            return
        self.drawn = stamp
        todo = [(ui("Ensayo sin resultado"), ", ".join(str(v) for v in (test["setup"]["name"], test["context"][2]) if v), day(test["created"]),
                 lambda _=False, test=test: self.bridge.resume_test(test), "test") for test in season.tests[:3]]
        for goal in season.goals[-3:]:
            words = coach_text(f"metric.{goal['metric']}", sector=goal.get("sector"), zone=goal.get("zone"))
            state = coach_text(f"st.{(goal.get('evaluation') or {}).get('status') or 'open'}")
            todo.append((ui("Objetivo: {what}", what=words), state[:1].upper() + state[1:].lower(), "",
                         lambda _=False, goal=goal: self.bridge.show_goal(goal), "target"))
        self.pending.fill(todo)
        self.recent.fill([(place(row["identity"]), ", ".join(v for v in (day(row["date"]), kind(row), known(row["identity"]["car"])) if v),
                           lap_time(row["best"]), lambda _=False, row=row: self.open_session(row)) for row in season.recent[:12 if self.fit == "w" else 8]])

    def say_now(self, data, season, found, laps, best, chosen, posts, live):
        """One instruction, taken only from what the readers, the coach and the engineer already hold."""
        worst = found.worst if found else None
        step, button, reason = None, "", ""
        if data.phase == "error":
            text, reason = "Abre otra grabación", "La última no se pudo leer."
        elif data.phase == "loading":
            text = "Leyendo la grabación"
        elif data.test_pending:
            text, step, button = "Registra el resultado del ensayo pendiente", lambda: self.navigate("engineer"), "Ir al ensayo"
            reason = "Está planificado sobre el reglaje base cargado."
        elif worst:
            text = ui("Revisa del km {start} al {end}", start=number(worst.start_m / 1000, 1), end=number(worst.end_m / 1000, 1))
            reason = ui("La vuelta {lap} pierde ahí {seconds} s frente a la {best}, su mayor diferencia.",
                        lap=laps[chosen][0], seconds=number(worst.seconds, 2), best=laps[best][0])
            step, button = lambda: self.investigate(laps[best][0], laps[chosen][0], worst), "Ver en Telemetría"
        elif not live and season.rows:
            row = season.rows[-1]
            text, step, button = "Repasa tu última sesión aquí", lambda: self.open_session(row), "Abrir la sesión"
            reason = ui("{count} vueltas válidas. Al abrirla verás en qué tramos se va el tiempo.", count=row["n"])
        elif data.phase == "empty" and season.state == "loading":
            text, reason = "Leyendo tus grabaciones", "Las sesiones aparecerán aquí al terminar."
        elif data.phase == "empty" and season.lmu:
            text, step, button = "Lee tus grabaciones", self.bridge.find_recordings, "Leer grabaciones"
            reason = "Le Mans Ultimate está localizado en este equipo. Tus sesiones y tu evolución saldrán de ahí."
        elif data.phase == "empty":
            text, reason = "Abre una grabación para empezar", "Inicio mostrará tu mejor vuelta y dónde pierden tiempo las demás."
        elif len(laps) < 2:
            text = "Abre una grabación con dos vueltas completas"
            reason = "Hacen falta dos vueltas con tiempo verificado para saber dónde se pierde."
        elif not found:
            text, step, button = "Compara las vueltas en Telemetría", lambda: self.navigate("telemetry"), "Ver en Telemetría"
            reason = "Los tiempos son válidos, pero esta grabación no permite repartir la diferencia por tramos."
        else:
            text, reason = "Nada pendiente", "Ningún tramo pierde más de cinco centésimas."
        self.now.say(ui(text), ui(reason))
        self.step = step or (lambda: None)
        self.analyze.setVisible(bool(step))
        self.analyze.setText(ui(button))
        self.open_file.setEnabled(data.phase != "loading")
        role = "Quiet" if step or data.phase == "loading" else "Primary"
        if self.open_file.objectName() != role:
            self.open_file.setObjectName(role)
            self.open_file.style().unpolish(self.open_file)
            self.open_file.style().polish(self.open_file)

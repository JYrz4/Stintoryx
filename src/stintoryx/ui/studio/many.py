"""Several recordings at once: every lap of one circuit and car in a single table, and two of them to Telemetry.

It only reads what the catalogue already has. No recording is opened until two laps are sent to compare.
"""
import statistics
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QBoxLayout, QComboBox, QHBoxLayout, QHeaderView, QStackedWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from stintoryx.driving import performance_coach as coach
from stintoryx.driving.race_lap_compare import complete_lap_choices, eligibility

from .home import day, kind, known, place
from .pages import picker, table
from .parts import Horizon, action, label
from .relief import lap_time, number
from .skin import COLORS
from .surface import Pane
from .texts import ui

TICKED = 8                                                # the latest ones; the rest are one click away
REASONS = {"circuit_mismatch": "No se pueden alinear: son de circuitos distintos.",
           "layout_mismatch": "No se pueden alinear: son de trazados distintos.",
           "car_mismatch": "No se pueden alinear: son de coches distintos."}
CHANGES = {("type", "differs"): "distinto tipo de sesión", ("type", "unknown"): "tipo de sesión sin registrar",
           ("weather", "differs"): "distinto clima", ("weather", "unknown"): "clima sin registrar",
           ("setup", "differs"): "distinto reglaje", ("setup", "unknown"): "reglaje sin registrar",
           ("setup", "changed"): "reglaje cambiado durante la sesión"}


class Cell(QTableWidgetItem):
    """Shows words and sorts by a value; what has no value goes last."""

    def __init__(self, words, order=None, tip=""):
        super().__init__(words)
        self.order = float("inf") if order is None else order
        self.setToolTip(tip or words)

    def __lt__(self, other):
        return self.order < other.order


def spent(laps, field, state):
    """Median of what LMU recorded per lap, or nothing."""
    seen = [getattr(lap, field) for lap in laps if getattr(lap, state) == "ok" and getattr(lap, field) is not None]
    return statistics.median(seen) if seen else None


def spot(color):
    pixmap = QPixmap(24, 24)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    p.drawEllipse(2, 2, 8, 8)
    p.end()
    return pixmap


class Many(QWidget):
    compare = Signal(object, object)                      # reference and compared, as the catalogue's own choices

    def __init__(self, bridge):
        super().__init__()
        self.bridge = bridge
        self.key, self.chosen_key, self.seen, self.data = "", None, None, None
        self.rows, self.shown, self.ticked, self.pair = [], {}, set(), []
        self.sorted = False                               # newest recording and quickest lap first, until the reader sorts
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        outer.addWidget(self.stack)
        self.stack.addWidget(self._work())
        self.stack.addWidget(self._blank())

    # Construction -----------------------------------------------------------------------------
    def _work(self):
        body = QWidget()
        root = QVBoxLayout(body)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.where, self.types, self.which = picker("Circuito y coche"), picker("Tipo de sesión"), picker("Vueltas que se muestran")
        self.where.setMinimumContentsLength(24)
        for words, value in (("Todas las sesiones", ""), ("Práctica", "Practice"), ("Clasificación", "Qualify"), ("Carrera", "Race")):
            self.types.addItem(ui(words), value)
        for words, value in (("Vueltas representativas", "fair"), ("Todas las vueltas completas", "all"), ("La mejor de cada grabación", "best")):
            self.which.addItem(ui(words), value)
        self.which.setToolTip(ui("Representativa: hasta un 7 % más lenta que la mejor de su grabación. Son las que cuentan para la mediana y la regularidad."))
        self.where.activated.connect(lambda _i: self.choose(self.where.currentData()))
        self.types.activated.connect(lambda _i: self.fill())
        for box in (self.types, self.which):
            box.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.which.activated.connect(lambda _i: self.fill_laps())
        row.addWidget(self.where, 1)
        row.addWidget(self.types)
        row.addWidget(self.which)
        root.addLayout(row)

        self.sessions = self._table(("Grabación", "Vueltas", "Mejor", "Mediana", "Regularidad", "Consumo", "Clima", "Reglaje"),
                                    "Grabaciones de este circuito y coche", 6)
        self.sessions.itemChanged.connect(self._tick)
        for column, words in ((4, "Desviación mediana de las vueltas. Cuanto menor, más regular."),
                              (5, "Mediana por vuelta de lo que LMU registró."),
                              (7, "La misma letra es el mismo reglaje registrado por LMU, sin contar combustible ni paradas.")):
            self.sessions.horizontalHeaderItem(column).setToolTip(ui(words))
        self.laps = self._table(("Vuelta", "Tiempo", "A la mejor", "Grabación", "Consumo"), "Vueltas de las grabaciones marcadas", 3)
        self.laps.setSelectionMode(QAbstractItemView.MultiSelection)
        self.laps.itemSelectionChanged.connect(self._pick)
        head = QHBoxLayout()
        head.addWidget(label("Grabaciones", "CardTitle"), 1)
        head.addWidget(action("Marcar todas", lambda: self.tick_all(True)))
        head.addWidget(action("Ninguna", lambda: self.tick_all(False)))
        self.alike = label("", "Small", True)
        self.lap_note = label("", "Small", True)
        self.panes = Pane(pad=14, gap=8), Pane(pad=14, gap=8), Pane(pad=14, gap=8)
        left, right, foot = self.panes
        left.lay.addLayout(head)
        left.lay.addWidget(self.sessions, 100)             # as tall as its rows, and what they say right under them
        left.lay.addWidget(self.alike)
        left.lay.addStretch()
        right.lay.addWidget(label("Vueltas", "CardTitle"))
        right.lay.addWidget(self.lap_note)
        right.lay.addWidget(self.laps, 1)
        self.sides = QBoxLayout(QBoxLayout.LeftToRight)
        self.sides.setSpacing(12)
        self.sides.addWidget(left, 16)
        self.sides.addWidget(right, 9)
        root.addLayout(self.sides, 1)

        row = QHBoxLayout()
        row.setSpacing(8)
        words = QVBoxLayout()
        words.setSpacing(4)
        self.names = []
        for name in ("Referencia", "Comparada"):
            line = QHBoxLayout()
            line.setSpacing(6)
            dot, text = label(), label("", "RowTitle")
            self.names.append((name, dot, text))
            line.addWidget(dot)
            line.addWidget(text, 1)
            words.addLayout(line)
        self.verdict = label("", "Small", True)
        words.addWidget(self.verdict)
        row.addLayout(words, 1)
        self.clear = action("Quitar selección", self.laps.clearSelection)
        self.go = action("Comparar en Telemetría", self.send, "Primary")
        row.addWidget(self.clear, 0, Qt.AlignVCenter)
        row.addWidget(self.go, 0, Qt.AlignVCenter)
        foot.lay.addLayout(row)
        root.addWidget(foot)
        return body

    @staticmethod
    def _table(columns, name, loose):
        found = table(columns, True)
        found.setAccessibleName(ui(name))
        found.setSortingEnabled(True)
        found.setMinimumHeight(190)
        header = found.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Fixed)
        header.setSectionResizeMode(loose, QHeaderView.Stretch)   # the one that gives way, with its whole text in the tip
        header.setMinimumSectionSize(40)
        found.horizontalHeaderItem(loose).setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.sortIndicatorChanged.connect(lambda *_: fit(found))
        return found

    def _blank(self):
        pane = Pane(pad=34, gap=10)
        horizon = Horizon()
        horizon.setMaximumWidth(620)
        note = label("Lee tus grabaciones de Le Mans Ultimate y aquí verás juntas las vueltas de varias sesiones del mismo circuito y coche.",
                     "Caption", True)
        note.setMaximumWidth(620)
        pane.lay.addStretch()
        for part in (horizon, label("Aún no hay vueltas que reunir", "StateTitle", True), note):
            pane.lay.addWidget(part)
        pane.lay.addSpacing(8)
        pane.lay.addWidget(action("Leer grabaciones", self.bridge.find_recordings, "Primary"), 0, Qt.AlignLeft)
        pane.lay.addStretch()
        return pane

    def resizeEvent(self, event):
        super().resizeEvent(event)
        beside = self.width() >= 1300
        self.sides.setDirection(QBoxLayout.LeftToRight if beside else QBoxLayout.TopToBottom)
        self.sides.setStretch(0, 16 if beside else 0)
        # Where both barely fit, which recording a lap comes from matters more than its fuel, also given per recording.
        self.laps.setColumnHidden(4, beside and self.width() < 1500)

    # Content ----------------------------------------------------------------------------------
    def refresh(self, data):
        """Only when the catalogue or the open recording changed: the page is asked several times a second."""
        stamp = data.history[:4], data.path
        if stamp == self.seen:
            return
        moved = self.seen is None or self.seen[1] != data.path
        self.seen, self.data = stamp, data
        season = self.bridge.season("", data.path)
        self.contexts = season.contexts
        known_keys = [c["key"] for c in self.contexts]
        if moved and season.opened:
            self.key = season.opened
        elif self.key not in known_keys:
            self.key = next((c["key"] for c in self.contexts if c["sessions"] > 1), known_keys[0] if known_keys else "")
        self.stack.setCurrentIndex(0 if self.contexts else 1)
        with QSignalBlocker(self.where):
            self.where.clear()
            for context in self.contexts:
                self.where.addItem(", ".join(v for v in (place(context), known(context["car"])) if v)
                                   + f" ({context['laps']})", context["key"])
        self.infos = {}
        for info in self.bridge.sessions():
            self.infos.setdefault(info.file_sha256, info)
        self.choose(self.key, keep=True)

    def choose(self, key, keep=False):
        """One circuit and car: the unit within which times and laps can be put side by side."""
        same = keep and self.rows and key == self.chosen_key
        self.key = self.chosen_key = key
        self.where.setCurrentIndex(max(0, self.where.findData(key)))
        self.where.setToolTip(self.where.currentText())
        self.rows = [dict(row) for row in self.bridge.season(key).rows if row["sha"] in self.infos] if key else []
        setups = list(dict.fromkeys(row["setup"] for row in self.rows if row["setup"]))
        for row in self.rows:
            row["letter"] = letter(setups.index(row["setup"])) if row["setup"] else ""
            row["choices"] = [c for c in complete_lap_choices([self.infos[row["sha"]]]) if c.lap.recorded_lap_time_s]
            row["fair"] = {lap["uid"] for lap in row["laps"]}
        if not same:
            self.ticked = {row["sha"] for row in self.rows[-TICKED:]} | {  # and the open one, however old
                row["sha"] for row in self.rows if self.data.path and Path(row["path"]) == Path(self.data.path)}
            self.pair = []
        self.fill()

    def listed(self):
        wanted = self.types.currentData()
        return [row for row in self.rows if not wanted or row["type"] == wanted]

    def used(self):
        return [row for row in self.listed() if row["sha"] in self.ticked]

    @staticmethod
    def name(row):
        return ", ".join(v for v in (day(row["date"]), str(row["date"])[11:16].replace("_", ":"), kind(row)) if v) or row["file"]

    def fill(self):
        rows = self.listed()
        with QSignalBlocker(self.sessions):
            self.sessions.setSortingEnabled(False)
            self.sessions.setRowCount(len(rows))
            for i, row in enumerate(rows):
                laps = [c.lap for c in row["choices"] if c.lap_uid in row["fair"]]
                fuel, energy = spent(laps, "fuel_used_l", "fuel_status"), spent(laps, "energy_used_pct", "energy_status")
                first = Cell(self.name(row), -rows.index(row), row["file"])
                first.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
                first.setCheckState(Qt.Checked if row["sha"] in self.ticked else Qt.Unchecked)
                first.setData(Qt.UserRole, row["sha"])
                cells = (first, Cell(str(row["n"]), row["n"]), Cell(lap_time(row["best"]), row["best"]),
                         Cell(lap_time(row["median"]), row["median"]),
                         Cell("—" if row["spread"] is None else f"± {number(row['spread'], 3)} s", row["spread"]),
                         Cell(use(fuel, energy), fuel if fuel is not None else energy),
                         Cell(known(row["weather"]) or "—", None), Cell(row["letter"] + ("*" if row["setup_changed"] else "") or "—",
                              None, ui("Reglaje cambiado durante la sesión") if row["setup_changed"] else ""))
                for cell, text in ((cells[6], row["weather"]), (cells[7], row["letter"])):
                    cell.order = text or "~"
                for column, cell in enumerate(cells):
                    if 0 < column < 6:
                        cell.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    self.sessions.setItem(i, column, cell)
            self.sessions.setSortingEnabled(True)
        fit(self.sessions)
        whole = max(120, self.sessions.horizontalHeader().sizeHint().height() + 6
                    + sum(self.sessions.rowHeight(i) for i in range(len(rows))))
        self.sessions.setMaximumHeight(whole)
        self.sessions.setMinimumHeight(min(whole, 330))
        self.fill_laps()

    def _tick(self, item):
        if item.column() == 0:
            (self.ticked.add if item.checkState() == Qt.Checked else self.ticked.discard)(item.data(Qt.UserRole))
            self.fill_laps()

    def tick_all(self, on):
        shas = {row["sha"] for row in self.listed()}
        self.ticked = self.ticked | shas if on else self.ticked - shas
        self.fill()

    def fill_laps(self):
        used, which = self.used(), self.which.currentData()
        rows = []
        for row in used:
            laps = [c for c in row["choices"] if which == "all" or c.lap_uid in row["fair"]]
            if which == "best" and laps:
                laps = [min(laps, key=lambda c: c.lap.recorded_lap_time_s)]
            rows += [(row, choice) for choice in laps]
        self.shown = {choice.lap_uid: (row, choice) for row, choice in rows}
        self.pair = [uid for uid in self.pair if uid in self.shown]
        best = min((choice.lap.recorded_lap_time_s for _, choice in rows), default=None)
        with QSignalBlocker(self.laps):
            self.laps.setSortingEnabled(False)
            self.laps.setRowCount(len(rows))
            for i, (row, choice) in enumerate(rows):
                lap, seconds = choice.lap, choice.lap.recorded_lap_time_s
                fuel = lap.fuel_used_l if lap.fuel_status == "ok" else None
                energy = lap.energy_used_pct if lap.energy_status == "ok" else None
                cells = (Cell(str(lap.lap_number), lap.lap_number), Cell(lap_time(seconds), seconds),
                         Cell(ui("la mejor") if seconds == best else number(seconds - best, 3, True), seconds),
                         Cell(self.name(row), -self.rows.index(row), row["file"]),
                         Cell(use(fuel, energy), fuel if fuel is not None else energy))
                cells[0].setData(Qt.UserRole, choice.lap_uid)
                for column, cell in enumerate(cells):
                    if column in (1, 2, 4):
                        cell.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    self.laps.setItem(i, column, cell)
            self.laps.setSortingEnabled(True)
            if not self.sorted:
                self.sorted = True
                self.laps.sortByColumn(1, Qt.AscendingOrder)
                self.sessions.sortByColumn(0, Qt.AscendingOrder)
        fit(self.laps)
        self.lap_note.setText(ui("Marca alguna grabación para ver sus vueltas.") if not used else
                              ui("{laps} vueltas de {files} grabaciones. Pulsa dos para compararlas.", laps=len(rows), files=len(used)))
        self.alike.setText(self.conditions(used))
        self.mark_pair()

    def conditions(self, rows):
        """Two different things: whether laps can be laid on each other, and whether the sessions are a fair test."""
        if len(rows) < 2:
            return ui("Marca al menos dos grabaciones para verlas juntas.")
        found = coach.differences(rows)
        return ui("Mismo circuito, trazado y coche: sus vueltas se pueden alinear.") + " " + (
            ui("No son una prueba controlada: {list}. Los tiempos no dicen qué parte se debe al reglaje.",
               list=", ".join(ui(CHANGES[item]) for item in found.items())) if found else
            ui("Coinciden tipo de sesión, clima y reglaje registrados. El combustible, los neumáticos y el tráfico pueden variar."))

    # The two laps -----------------------------------------------------------------------------
    def _pick(self):
        """The first lap is the reference and the second the compared one; a third takes the place of the second."""
        picked = {self.laps.item(index.row(), 0).data(Qt.UserRole) for index in self.laps.selectionModel().selectedRows()}
        kept = [uid for uid in self.pair if uid in picked]
        fresh = [uid for uid in self.shown if uid in picked and uid not in kept]
        self.pair = (kept[:1] + fresh[-1:] if kept and fresh else kept or fresh)[:2]
        self.mark_pair()

    def mark_pair(self):
        """Selection, dots and the words below follow `pair`."""
        inks = [COLORS["text"], COLORS["versus"]]
        with QSignalBlocker(self.laps):
            model = self.laps.selectionModel()
            for i in range(self.laps.rowCount()):
                item = self.laps.item(i, 0)
                uid = item.data(Qt.UserRole)
                on = uid in self.pair
                item.setIcon(QIcon(spot(inks[self.pair.index(uid)])) if on else QIcon())
                if on != model.isRowSelected(i):
                    model.select(self.laps.model().index(i, 0), (model.SelectionFlag.Select if on else model.SelectionFlag.Deselect)
                                 | model.SelectionFlag.Rows)
        self.laps.viewport().update()
        chosen = [self.shown[uid] for uid in self.pair]
        for i, (name, dot, text) in enumerate(self.names):
            dot.setPixmap(spot(inks[i]))
            row, choice = chosen[i] if i < len(chosen) else (None, None)
            text.setText(f"{ui(name)}: " + (ui("elige una vuelta en la tabla") if choice is None else
                         f"{ui('vuelta {number}', number=choice.lap_number)}, {self.name(row)}   {lap_time(choice.lap.recorded_lap_time_s)}"))
        why, words = self.judge(chosen)
        self.verdict.setText(words)
        self.verdict.setVisible(bool(words))
        self.go.setEnabled(len(chosen) == 2 and not why)
        self.clear.setEnabled(bool(chosen))

    def judge(self, chosen):
        """(impediment, words) for the two laps chosen."""
        if len(chosen) < 2:
            return True, ""
        (a, first), (b, second) = chosen
        verdict = eligibility(first, second)
        if not verdict.eligible:
            return True, ui(REASONS.get(verdict.reason_code, "No se pueden alinear: falta circuito, coche o tiempo verificados."))
        if not all(Path(choice.session.file_path).is_file() for choice in (first, second)):
            return True, ui("Una de las dos grabaciones ya no está en el disco: se ven sus tiempos, pero no sus trazas.")
        gap = ui("Diferencia: {gap} s.", gap=number(second.lap.recorded_lap_time_s - first.lap.recorded_lap_time_s, 3, True))
        found = coach.differences((a, b)) if a is not b else {}
        return False, gap + (" " + ui("Entre las dos sesiones: {list}.", list=", ".join(ui(CHANGES[item]) for item in found.items()))
                             if found else "")

    def send(self):
        if self.go.isEnabled():
            self.compare.emit(*(self.shown[uid][1] for uid in self.pair))


def fit(view):
    """Columns as wide as their words. Qt keeps room for the sorting arrow in every heading; only one has it."""
    header = view.horizontalHeader()
    for column in range(view.columnCount()):
        if header.sectionResizeMode(column) != QHeaderView.Stretch:
            words = header.fontMetrics().horizontalAdvance(view.horizontalHeaderItem(column).text())
            view.setColumnWidth(column, max(view.sizeHintForColumn(column) + (12 if column == 0 else 4),
                                            words + 24 + 18 * (column == header.sortIndicatorSection())))


def letter(index):
    return chr(65 + index) if index < 26 else letter(index // 26 - 1) + chr(65 + index % 26)


def use(fuel, energy):
    return " / ".join(v for v in (f"{number(fuel, 2)} l" if fuel is not None else "", f"{number(energy, 1)} %" if energy is not None else "") if v) or "—"

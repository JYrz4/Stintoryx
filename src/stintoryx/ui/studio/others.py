"""Choose a lap of another recording to lay on the open one.

The catalogue's own contract says which laps qualify; the file is read again, in another process and read only.
"""
from collections import Counter
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QFileDialog, QHBoxLayout, QTreeWidget, QTreeWidgetItem, QVBoxLayout

from stintoryx.driving.race_lap_compare import CompareError, LapChoice, complete_lap_choices, eligibility, read_trace
from stintoryx.sessions.race_catalog import RealSessionInfo
from stintoryx.ui.i18n import current_language, tr
from stintoryx.ui.widgets.race_catalog_worker import CatalogReader
from stintoryx.ui.widgets.race_timeline import TimelineSeries

from .home import day, kind
from .laps import Lap
from .parts import action, label
from .relief import lap_time
from .texts import ui

WHY = {"circuit_mismatch": "de otro circuito", "layout_mismatch": "de otro trazado", "car_mismatch": "de otro coche",
       "identity_or_time_unverified": "sin circuito, coche o tiempo verificados"}


def seconds_of(lap):
    return lap.recorded_lap_time_s or lap.duration_s


def series_of(entries):
    """The channels of one lap as the timeline builds them; one that does not hold together is left out."""
    found = []
    for entry in entries or ():
        step = entry.get("status") == "measured"
        try:
            found.append(TimelineSeries(entry["name"], "" if step else entry["unit"], entry["times"], entry["values"],
                                        kind="step" if step else "continuous", basis="measured" if step else "reconstructed",
                                        hz=entry.get("hz"), phase_s=entry.get("phase_uncertainty_s")))
        except (KeyError, TypeError, ValueError):
            continue
    return found


def request_for(choice):
    """Only that lap of that file, read only and in another process."""
    return {"mode": "laps", "language": current_language(), "channels": True, "requests": [
        {"path": choice.session.file_path, "lap_uid": choice.local_uid, "sha256": choice.session.file_sha256}]}


def lap_from(choice, items, like):
    """The lap the reader brought, to be laid on the trace `like`. Raises CompareError."""
    payload = next((i for i in items if i.get("type") == "lap"), None)
    trace, _ = read_trace(choice, payload, like.car_id, like.circuit_id)
    if not (payload.get("boundaries_verified") and payload.get("distance_origin_verified")):
        raise CompareError("origin")
    info = choice.lap
    return Lap(choice.lap_number, trace, (info.gps_start_s, info.gps_end_s), series_of(payload.get("channels")), seconds_of(info),
               day(choice.session.session_date) or choice.session.file_name, choice.lap_uid)


def why_not(code):
    key = f"race_compare.error_{code}"
    words = tr(key)
    return (ui("Esa grabación no acredita dónde empieza la distancia de la vuelta, así que no puede alinearse.")
            if code == "origin" else words if words != key else tr("race_compare.error_read_failed"))


def sort_out(sessions, path, mine):
    """Laps that can be laid on `mine`, by session and newest first, and how many recordings cannot and why."""
    found, refused = [], Counter()
    for session in sorted(sessions, key=lambda s: s.session_date or "", reverse=True):
        if Path(session.file_path) == Path(path):
            continue
        if not Path(session.file_path).is_file():
            refused["que ya no están en el disco"] += 1
            continue
        laps = complete_lap_choices([session])
        if not laps:
            refused["sin vueltas completas"] += 1
            continue
        verdicts = [(choice, eligibility(mine, choice)) for choice in laps]
        good = [choice for choice, verdict in verdicts if verdict.eligible]
        if good:
            found.append((session, good))
        else:
            refused[WHY.get(verdicts[0][1].reason_code, "sin vueltas completas")] += 1
    return found, refused


class OtherLaps(QDialog):
    def __init__(self, bridge, path, local, parent=None):
        """`local`: the lap of the open recording the chosen one will be laid against."""
        super().__init__(parent)
        self.bridge, self.path, self.local = bridge, path, local
        self.sessions, self.mine, self.lap, self.pending = bridge.sessions(), None, None, None
        self.setWindowTitle(ui("Comparar con otra grabación"))
        self.resize(640, 560)
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(10)
        self.note = label("", "Caption", True)
        root.addWidget(self.note)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setColumnCount(2)
        self.tree.setAccessibleName(ui("Vueltas de otras grabaciones"))
        self.tree.currentItemChanged.connect(lambda *_: self._ready())
        self.tree.itemActivated.connect(lambda *_: self.load())
        root.addWidget(self.tree, 1)
        self.left_out = label("", "Small", True)
        root.addWidget(self.left_out)
        row = QHBoxLayout()
        self.file = action("Añadir un archivo…", self.add_file, glyph="file")
        self.accept_button = action("Comparar", self.load, "Primary")
        row.addWidget(self.file)
        row.addStretch()
        row.addWidget(action("Cancelar", self.reject))
        row.addWidget(self.accept_button)
        root.addLayout(row)
        self.reader = CatalogReader(self)
        self.reader.finished.connect(self._read)
        self.reader.failed.connect(lambda _id, reason: self._fail(reason))
        self.show_sessions()
        if self.mine is None:                             # the open recording is not in the catalogue: look at it first
            self._scan([path])

    # Catalogue --------------------------------------------------------------------------------
    def _mine(self):
        session = next((s for s in self.sessions if Path(s.file_path) == Path(self.path)), None)
        start = self.local.span[0] if self.local.span else None
        lap = next((lap for lap in session.laps if lap.lap_number == self.local.number and lap.lap_uid
                    and start is not None and lap.gps_start_s is not None and abs(lap.gps_start_s - start) < .01), None) if session else None
        return LapChoice(session, lap.lap_uid) if lap else None

    def show_sessions(self):
        self.mine = self._mine()
        self.tree.clear()
        found, refused = sort_out(self.sessions, self.path, self.mine) if self.mine else ((), {})
        for session, laps in found:
            words = ", ".join(v for v in (day(session.session_date), kind({"type": session.session_type}), session.file_name) if v)
            top = QTreeWidgetItem((words, ""))
            top.setFlags(Qt.ItemIsEnabled)
            top.setToolTip(0, session.file_name)
            self.tree.addTopLevelItem(top)
            best = min(laps, key=lambda choice: seconds_of(choice.lap))
            for choice in laps:
                item = QTreeWidgetItem((ui("Vuelta {number}", number=choice.lap_number) + (", " + ui("la mejor") if choice is best else ""),
                                        lap_time(seconds_of(choice.lap))))
                item.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
                item.setData(0, Qt.UserRole, choice)
                top.addChild(item)
            top.setExpanded(len(found) < 6)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, self.tree.header().ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, self.tree.header().ResizeMode.ResizeToContents)
        if found:
            self.note.setText(ui("Vueltas completas del mismo circuito y coche. Elige una."))
        elif self.mine:
            self.note.setText(ui("No hay otra grabación de este circuito y coche en tu catálogo. Añade un archivo o lee tus grabaciones en Historial."))
        self.left_out.setText(ui("No se pueden comparar: {list}.", list=", ".join(f"{n} {ui(why)}" for why, n in refused.items())) if refused else "")
        self.left_out.setVisible(bool(refused))
        self._ready()

    def _ready(self):
        item = self.tree.currentItem()
        free = not self.reader.running
        self.accept_button.setEnabled(free and item is not None and item.data(0, Qt.UserRole) is not None)
        self.file.setEnabled(free)
        self.tree.setEnabled(free)

    def add_file(self):
        name, _ = QFileDialog.getOpenFileName(self, ui("Añadir un archivo…"), str(Path(self.path).parent), "LMU (*.duckdb)")
        if name:
            self._scan([name] if self.mine else [self.path, name])

    def _scan(self, files):
        self.pending = None
        self.reader.start({"mode": "scan", "files": [str(f) for f in files], "directory": None, "language": current_language()}, len(files))
        self.note.setText(ui("Leyendo la grabación"))
        self._ready()

    # Reading ----------------------------------------------------------------------------------
    def load(self):
        item = self.tree.currentItem()
        choice = item.data(0, Qt.UserRole) if item else None
        if choice is None or self.reader.running:
            return
        self.pending = choice
        self.reader.start(request_for(choice))
        self.note.setText(ui("Leyendo la vuelta elegida"))
        self._ready()

    def _read(self, _id, items):
        if self.pending is None:
            fresh = [RealSessionInfo.from_dict(item["session"]) for item in items if item.get("type") == "session"]
            paths = {Path(s.file_path) for s in fresh}
            self.sessions = [s for s in self.sessions if Path(s.file_path) not in paths] + fresh
            self.show_sessions()
            if self.mine is None:
                self.note.setText(ui("La grabación abierta no tiene esta vuelta verificada, así que no puede compararse con otras."))
            return
        try:
            self.lap = lap_from(self.pending, items, self.local.trace)
        except CompareError as error:
            return self._fail(error.code)
        self.accept()

    def _fail(self, code):
        self.note.setText(why_not(code))
        self.pending = None
        self._ready()

    def done(self, result):
        self.reader.cancel(silent=True)
        super().done(result)

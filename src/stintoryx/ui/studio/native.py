"""Connect Studio presentation to the product's existing race engineer views."""
from dataclasses import dataclass
import json
from pathlib import Path
import re

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QTableView

from stintoryx.driving import performance_coach as coach
from stintoryx.sessions.race_catalog import RealSessionInfo
from stintoryx.tracks.race_spatial_track import cached_track
from stintoryx.ui.i18n import tr
from stintoryx.ui.widgets.race_setup_garage import entries

from .texts import ui

CATEGORIES = {
    "basic": "Básica", "driveline": "Transmisión", "tyres": "Ruedas y frenos",
    "suspension": "Suspensión", "dampers": "Amortiguadores", "chassis": "Chasis y aero",
}


@dataclass(frozen=True)
class SessionView:
    circuit: str = ""
    car: str = ""
    session_type: str = ""
    phase: str = "empty"
    source: str = ""
    message: str = ""
    laps: tuple = ()
    channels: int = 0
    base: object = None
    candidate: object = None
    test_pending: bool = False
    path: str = ""
    history: tuple = ()     # changes when the catalogue, the goals or the open tests do


@dataclass(frozen=True)
class Season:
    """What the session catalogue, the coach and the engineer already keep, for one car and circuit."""
    contexts: tuple = ()    # every car and circuit with verified laps, newest first
    key: str = ""
    opened: str = ""        # the open recording's own, when the catalogue has it
    rows: tuple = ()        # its sessions with verified laps, oldest first, with their figures
    recent: tuple = ()      # newest sessions of any car and circuit
    verdict: dict = None
    goals: tuple = ()       # this driver's open goals, any car and circuit
    tests: tuple = ()       # planned engineer tests without a result
    driver: str = ""
    lmu: bool = False       # Le Mans Ultimate folder known
    state: str = ""         # state of the catalogue reader: idle, loading, loaded, failed, cancelled


class NativeBridge(QObject):
    route_changed = Signal(str)
    telemetry_tab_changed = Signal(int)
    garage_tab_changed = Signal(int)
    data_changed = Signal()
    competition_requested = Signal()
    station_requested = Signal(str)      # a step of the engineer's cycle: the station has them all

    def __init__(self, race, parent=None):
        super().__init__(parent)
        self._race = race
        race._cycle._conversation_toggle.setChecked(False)
        race._cycle.set_studio()
        race._v3.set_studio()
        race._strategy.set_studio()
        race._coach_page.set_studio()
        race.history_panel.set_studio()
        race.layout().setContentsMargins(0, 0, 0, 0)
        telemetry = self._telemetry = race._telemetry
        self.timeline = telemetry._timeline
        self.model = self.timeline.model
        self._history = race.history_panel
        self._garage = race._garage
        self._pages = race._pages
        self.track = race._track_view
        self.vehicle = race._vehicle
        self.track_status = race._track
        self.competition = race._competition
        self.native_pages = {
            "garage": race._setup_scroll, "engineer": race._engineer_scroll,
            "telemetry": race._telemetry_page, "coach": race._coach_scroll,
            "strategy": race._strategy, "radio": race._radio_panel, "history": race._history_scroll,
        }
        if set(self.native_pages.values()) != {self._pages.widget(i) for i in range(self._pages.count())}:
            raise RuntimeError("Cambió el mapa de secciones de Stintoryx.")
        self._route = {widget: key for key, widget in self.native_pages.items()}
        self._telemetry_tabs = race._telemetry_page.stack
        self._garage_tabs = race._setup_views.stack
        self._selecting = False
        self._seen = self._index = self._season = None
        self._pages.currentChanged.connect(self._route_changed)
        race.engineer_opened.connect(self._engineer_opened)
        self._telemetry_tabs.currentChanged.connect(self.telemetry_tab_changed.emit)
        self._garage_tabs.currentChanged.connect(self.garage_tab_changed.emit)
        self._history.catalog_changed.connect(lambda *_: self.data_changed.emit())
        telemetry.identity_changed.connect(lambda *_: self.data_changed.emit())
        self.timeline.series_changed.connect(self.data_changed.emit)
        self.competition._btn_detail.toggled.connect(self._competition_toggled)
        self.competition.phase_requested.connect(lambda *_: self._route_changed(self._pages.currentIndex()))

    def _competition_toggled(self, checked):
        if checked:
            self.competition_requested.emit()

    def competition_visible(self, visible):
        if not visible:
            self.competition._btn_detail.setChecked(False)

    def _route_changed(self, _index):
        if not self._selecting:
            self.route_changed.emit(self._route[self._pages.currentWidget()])

    def _engineer_opened(self, page, step):
        if self._selecting:
            return
        if page == "session":
            self.station_requested.emit(step)
        else:
            self.route_changed.emit("engineer")

    def detach_chrome(self):
        old = self._race._shell
        for widget in (old.layout().itemAt(0).widget(), old._notice, *old.nav_buttons()):
            widget.setFixedHeight(0)
            widget.hide()
        old.set_instruments(None, ())
        old.setStyleSheet("")                             # its own tabs: the window's sheet already draws them
        self.dress()
        # The hidden native tab bar takes its minimum width from every legacy
        # page, including pages with wide tables. Let each page's own scroll
        # area handle its content instead of widening the entire Studio view.
        self._pages.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        for section in (self._race._telemetry_page, self._race._setup_views):
            for widget in section.buttons():
                widget.hide()
        self.vehicle.set_compact(False)
        self.track.set_compact(False)
        controls = self.track.layout()
        modes = QHBoxLayout()
        modes.addWidget(self.track._mode_box)
        modes.addWidget(self.track._follow)
        modes.addStretch()
        controls.addLayout(modes)
        cards = (old._recording_card, old._base_card, old._candidate_card, old._track_card)
        return cards, old._notice.text()

    def dress(self):
        """Give the older panels the window's own controls: no grid, no row numbers, no text under 13 px."""
        for grid in self._race.findChildren(QTableView):
            grid.setShowGrid(False)
            grid.verticalHeader().hide()
            grid.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for choice in self._race.findChildren(QComboBox):
            choice.setPlaceholderText(ui("Sin datos todavía"))
        for button in self._race.findChildren(QPushButton):
            if "font-size" in button.styleSheet():
                button.setStyleSheet("")
        for text in self._race.findChildren(QLabel):
            sheet = re.sub(r"font-size: ?(9|10|11|12)px", "font-size:13px", text.styleSheet())
            if sheet != text.styleSheet():
                text.setStyleSheet(sheet)

    def show_native(self, key, tab=None):
        self._selecting = True
        try:
            self._pages.setCurrentWidget(self.native_pages[key])
            if tab is not None:
                (self._telemetry_tabs if key == "telemetry" else self._garage_tabs).setCurrentIndex(tab)
        finally:
            self._selecting = False

    def active_subtab(self, key):
        return (self._telemetry_tabs if key == "telemetry" else self._garage_tabs).currentIndex()

    def open_comparison(self):
        self.show_native("history")
        self._history.open_compare()

    def open_engineer(self, page):
        """One of the engineer's detailed pages: session, diagnosis, memory, diary or race."""
        self._selecting = True
        try:
            self._race._open_engineer_page(page)
        finally:
            self._selecting = False
        self.route_changed.emit("engineer")

    def engineer(self):
        """The engineer's own panels: conversation, session, reasoning and the driver's memory."""
        return self._race._cycle, self._race._session, self._race._v3

    def open_evidence(self, target):
        self._race._open_engineer_evidence(target)

    def open_link(self, target):
        return self._race.open_link(target)

    def open_advanced(self):
        self.open_engineer("session")
        self._race._session.show_advanced()
        self._race._engineer_scroll.verticalScrollBar().setValue(0)

    def open_3d(self):
        return self.track.open_3d()

    def choose_recording(self):
        self._telemetry._choose()

    def choose_setup(self, candidate=False):
        self._race._choose_file(candidate)
        self.data_changed.emit()

    def choose_setup_folder(self):
        self._race._choose_folder()
        self.data_changed.emit()

    def show_garage_detail(self, category, parameter=None):
        self.show_native("garage", 0)
        self._garage.show_category(category)
        if parameter is not None:
            self._garage.select(parameter)

    def garage_rows(self):
        base = self._race._base
        return entries(base, self._race._candidate)[0] if base else {key: [] for key in CATEGORIES}

    def lap_options(self):
        combo = self._telemetry._lap_combo
        entries = self._telemetry._lap_entries
        selected = combo.currentIndex()
        if 0 <= selected < len(entries) and entries[selected]["kind"] == "comparison":
            selected = -1
        return tuple(combo.itemText(index) for index in range(combo.count())), selected

    def select_lap(self, index):
        entries = self._telemetry._lap_entries
        if not 0 <= index < len(entries):
            return False
        self._telemetry._lap_combo.setCurrentIndex(index)
        return entries[index]["kind"] == "comparison"

    def path_geometry(self):
        return cached_track(self.timeline.spatial)

    def lap_entry(self, number):
        """The verified complete lap with that number, as the reader left it."""
        return next((entry for entry in self._telemetry._lap_entries if entry["kind"] == "trace"
                     and entry["lap_number"] == number and entry["trace"].complete_lap_verified), None)

    def lap_entries(self):
        """Every lap and partial segment of the open recording, and the table of all its complete laps at the end."""
        return self._telemetry._lap_entries

    def sessions(self):
        """Every session of the catalogue, as the comparison contract takes them."""
        found = []
        for entry in self._catalogue(self._history_stamp()[:4])["files"].values():
            try:
                found.append(RealSessionInfo.from_dict(entry["session"]))
            except (KeyError, TypeError, ValueError, AttributeError):
                continue                         # an entry written by another version
        return found

    def laps_share_origin(self):
        """Lap boundaries and distance origin verified: without both, no time by distance."""
        return all(self._telemetry._pair_verified)

    def snapshot(self):
        t, r = self._telemetry, self._race
        metadata = r._shell._ctx_meta
        current = bool(r._telemetry_path)
        busy = any(getattr(t, name) is not None for name in ("_process", "_job", "_steps"))
        failure = {tr("race.telemetry." + key) for key in ("read_failed", "missing_dependency", "too_large")}
        actual = t._status.text()
        if busy:
            phase = "loading"
        elif actual in failure:
            phase = "error"
        elif self.timeline.series:
            phase = "partial" if self.timeline.unavailable else "ready"
        elif metadata:
            phase = "partial"
        else:
            phase = "empty"
        laps = t.recorded_laps if phase in ("ready", "partial") else ()
        source = "Grabación local" if current else "Perfil local"
        circuit = metadata.get("circuit_id") if metadata.get("circuit_origin") == "VERIFIED" else ""
        car = metadata.get("car_name") if metadata.get("car_origin") == "VERIFIED" else ""
        session = metadata.get("session_type") if metadata.get("session_origin") == "VERIFIED" else ""
        return SessionView(circuit or "", car or "", session or "", phase, source, actual, laps,
                           len(self.timeline.series), r._base, r._candidate,
                           r._session._pending_on_base(), str(r._telemetry_path or ""), self._history_stamp())

    def _history_stamp(self):
        """Cheap enough for the window's poll: file dates and counts, never the content."""
        def stamp(path):
            try:
                found = path.stat()
            except OSError:
                return None
            return found.st_mtime_ns, found.st_size
        page, session = self._race._coach_page, self._race._session
        listed = self._history._real_sessions
        return (stamp(page.index_path), stamp(page.training_path), id(listed), len(listed),
                self._history._catalog_status.property("state"), session._driver.text().strip(), session._is_demo(),
                tuple(test["created"] for test in getattr(session, "_open_tests", ())))

    def _catalogue(self, stamp):
        """The index kept on disk plus what this session has listed, in the coach's own shape."""
        if stamp != self._seen:
            self._seen = stamp
            try:
                files = json.loads(self._race._coach_page.index_path.read_text(encoding="utf-8")).get("files")
            except (OSError, ValueError, AttributeError):
                files = None
            files = dict(files) if isinstance(files, dict) else {}
            files.update((item.file_path, {"session": item.to_dict()}) for item in self._history._real_sessions)
            self._index = {"files": files}
        return self._index

    def season(self, key="", path=""):
        """`key`: the car and circuit asked for; without it, those of the open recording or the latest session."""
        stamp = self._history_stamp()
        asked = (stamp, key, path)
        if self._season and self._season[0] == asked:
            return self._season[1]
        index = self._catalogue(stamp[:4])
        contexts = tuple(c for c in coach.contexts(index) if c["laps"])
        known = {c["key"] for c in contexts}
        entry = next((e.get("session") for p, e in index["files"].items() if path and Path(p) == Path(path)), None)
        opened = coach.ident_key(coach.identity_of(entry)) if entry and entry.get("car_name") else ""
        opened = opened if opened in known else ""
        if key not in known:                     # a recording the catalogue does not have is never put in another's history
            key = opened if path else contexts[0]["key"] if contexts else ""

        def figures(rows):
            return [dict(row, **coach.stats([lap["t"] for lap in row["laps"]])) for row in rows]
        rows = coach.sessions(index, key) if key else []
        recent = [row for c in contexts[:12] for row in coach.sessions(index, c["key"])[-12:]]    # contexts come newest first
        recent.sort(key=lambda row: row["date"], reverse=True)
        session = self._race._session
        demo, driver = session._is_demo(), session._driver.text().strip()
        goals = coach.goals_for(coach.load(self._race._coach_page.training_path)[0], driver) if driver and not demo else ()
        folders = self._history.lmu_folders
        install = folders.install() if folders is not None else None
        found = Season(contexts, key, opened, tuple(figures(rows)), tuple(figures(recent[:12])), coach.history_verdict(rows),
                      tuple(g for g in goals if not g.get("closed")), () if demo else tuple(getattr(session, "_open_tests", ())),
                      driver, bool(install and install.root), stamp[4] or "idle")
        self._season = (asked, found)
        return found

    def open_session(self, row):
        """One session of the catalogue in Telemetry, or its entry in History when the file is no longer there."""
        if row["path"] and Path(row["path"]).is_file():
            self._race._open_telemetry_for_session(row["path"], expected_sha=row["sha"])
        else:
            self._race._open_history_recording(row["sha"])

    def find_recordings(self):
        """Read the recordings folder of Le Mans Ultimate; without one, History offers to choose it."""
        self.show_native("history")
        self._history.open_lmu_recordings()

    def resume_test(self, record):
        self._race._resume_test(record)
        self.station_requested.emit("test")

    def show_goal(self, goal):
        page = self._race._coach_page
        self._race._open_engineer_page("coach")
        page.show_section("drills")
        page._show_goals(goal["id"])

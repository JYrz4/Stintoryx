"""Connect Studio presentation to the product's existing race engineer views."""
from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy

from stintoryx.tracks.race_spatial_track import cached_track
from stintoryx.ui.i18n import tr
from stintoryx.ui.widgets.race_setup_garage import entries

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


class NativeBridge(QObject):
    route_changed = Signal(str)
    telemetry_tab_changed = Signal(int)
    garage_tab_changed = Signal(int)
    data_changed = Signal()
    competition_requested = Signal()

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
        self._pages.currentChanged.connect(self._route_changed)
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

    def detach_chrome(self):
        old = self._race._shell
        for widget in (old.layout().itemAt(0).widget(), old._notice, *old.nav_buttons()):
            widget.setFixedHeight(0)
            widget.hide()
        old.set_instruments(None, ())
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

    def open_advanced(self):
        self._race._open_engineer_page("session")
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
                           len(self.timeline.series), r._base, r._candidate)

"""Manual offline strategy panel; calculations belong to the local core.

STRATEGY-UX-01: a guided flow in numbered steps with two modes. The mode only
changes what is shown, never the calculation: in Basic mode advanced settings
that differ from their defaults keep applying and are listed above the result.
"""
from __future__ import annotations

import math
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QScrollArea, QSplitter, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget, QHeaderView, QLayout, QInputDialog, QListWidget,
    QListWidgetItem, QMessageBox, QFileDialog,
)

from stintoryx.sessions.race_catalog import RealSessionInfo
from stintoryx.strategy.race_strategy_telemetry import MIN_LAPS, manual_delta, pace_from_session
from stintoryx.strategy.race_strategy_plans import DEFAULT_PATH, MAX_NAME, PlanStore, PlanStoreError, differing_inputs
from stintoryx.strategy.race_strategy_optimizer import MAX_OPT_STINTS
from stintoryx.strategy.race_strategy_simulation import CHECK_FAIL, CHECK_NA, CHECK_OK
from .race_strategy_presenter import (
    FormInputError, SimulationView, StrategyView, build_simulation, build_view, compare_views,
    format_quantity, format_race_time, format_time_delta,
)
from .race_catalog_worker import CatalogReader
from .race_strategy_texts import TEXTS, text as strategy_text
from stintoryx.ui.i18n import current_language, tr
from stintoryx.ui.theme import COLORS

# Fields hidden in Basic mode, with the value that means "not used".
ADVANCED_DEFAULTS = {
    "formation_laps": "0", "tyre_stint_limit_laps": "",
    "nrg_pct_per_lap": "", "nrg_stint_budget_pct": "", "nrg_reserve_pct": "0",
    "fuel_better_pct": "0", "fuel_worse_pct": "0", "nrg_better_pct": "0", "nrg_worse_pct": "0",
}
CARD_KEYS = ("laps", "fuel_total", "stops", "autonomy", "start_fuel")
OPT_VISIBLE = 10   # alternatives listed; the search itself is bounded in the optimizer


def _duration(seconds: float) -> str:
    if not math.isfinite(seconds):       # laps x an extreme lap time overflows: there is no duration to show
        return "—"
    total = int(round(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


class RaceStrategyPanel(QWidget):
    MAX_VISIBLE_STINTS = 200  # Evita bloquear Qt con tablas de 10.000 filas.
    lmu_folders = None   # FILES-01: stintoryx.core.lmu_paths.LmuFolders set by the host view

    def __init__(self, parent: QWidget | None = None, *, plans_path: Path | str | None = None) -> None:
        super().__init__(parent)
        # STRATEGY-UX-02: plans are written only on an explicit user action.
        self._store = PlanStore(plans_path or DEFAULT_PATH)
        self._library_error: str | None = None
        self._loaded_plan: tuple[str, str] | None = None   # (id, name), prefills Save
        self._plan_versions: dict[str, tuple] = {}         # id -> (name, inputs) as last read
        self._compared: dict[str, tuple] | None = None      # the A/B pair the table shows
        self._compared_with_sim = False                     # A/B rows used the step-7 parameters
        self._sim_fields: dict[str, QLineEdit] = {}         # STRATEGY-UX-03: temporary, never saved
        self._simulation: SimulationView | None = None
        self.setObjectName("StintoryxRaceStrategyPanel")
        self.setStyleSheet(
            f"QLineEdit[invalid=\"true\"] {{ border: 1px solid {COLORS['err']}; }}"
            f"QLabel#RaceStrategyHint, QLabel#RaceStrategyCardNote {{ color: {COLORS['text_dim']}; font-size: 11px; }}"
            f"QLabel#RaceStrategyAdvancedNotice {{ color: {COLORS['warn']}; }}")
        self._result: StrategyView | None = None
        self._fields: dict[str, QLineEdit] = {}
        self._labels: dict[str, QLabel] = {}
        self._groups: dict[str, QGroupBox] = {}
        self._create_ui()
        self._render_telemetry()
        self._defaults = self._raw_inputs()   # what a missing key in a stored plan means
        self._baseline = self._defaults       # last opened/saved inputs: detects unsaved edits
        self._update_form_visibility()
        self._clear_results()
        self._refresh_library()

    # -- text helpers -----------------------------------------------------------
    @staticmethod
    def _t(key: str) -> str:  # shared catalog keys (race_strategy.*)
        return tr(f"race_strategy.{key}")

    @staticmethod
    def _s(key: str, **values: object) -> str:  # strategy-owned texts (race_strategy_texts)
        return strategy_text(key, **values)

    # -- building ---------------------------------------------------------------
    def _field(self, layout: QFormLayout, name: str, initial: str = "", *,
               placeholder: str = "", label: str | None = None, sim: bool = False) -> QLineEdit:
        entry = QLineEdit(initial)
        entry.setObjectName("RaceStrategy_" + name)
        entry.setMaxLength(64)
        caption = label if label is not None else self._t(name)
        entry.setAccessibleName(caption)
        entry.setPlaceholderText(placeholder)
        # Simulation inputs only outdate the simulation, never the plan (and are not saved).
        entry.textChanged.connect(self._on_sim_edit if sim else self._invalidate)
        entry.textChanged.connect(lambda *_, e=entry: self._mark_invalid(e, False))
        (self._sim_fields if sim else self._fields)[name] = entry
        caption_label = QLabel(caption)
        caption_label.setWordWrap(True)
        self._labels[name] = caption_label
        layout.addRow(caption_label, entry)
        return entry

    def _combo(self, layout: QFormLayout, name: str, caption: str, items, *, sim: bool = False) -> QComboBox:
        combo = QComboBox()
        combo.setObjectName("RaceStrategy_" + name)
        combo.setAccessibleName(caption)
        for value, label in items:
            combo.addItem(label, value)
        combo.currentIndexChanged.connect(self._on_sim_edit if sim else self._invalidate)
        caption_label = QLabel(caption)
        caption_label.setWordWrap(True)
        self._labels[name] = caption_label
        layout.addRow(caption_label, combo)
        return combo

    def _group(self, parent: QVBoxLayout, key: str, title: str, hint: str | None = None) -> QFormLayout:
        box = QGroupBox(title)
        box.setObjectName("RaceStrategyGroup_" + key)
        form = QFormLayout(box)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        # Full-width labels avoid clipping multiline text at Windows DPI scaling.
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        form.setSpacing(10)
        if hint:
            note = QLabel(hint)
            note.setObjectName("RaceStrategyHint")
            note.setWordWrap(True)
            form.addRow(note)
        self._groups[key] = box
        parent.addWidget(box)
        return form

    def _sources(self):
        return [(value, self._s("source_" + value)) for value in ("manual", "measured", "estimated")]

    @staticmethod
    def _scroll_page() -> tuple[QScrollArea, QVBoxLayout]:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        content.setObjectName("StintoryxScrollContent")
        scroll.viewport().setObjectName("StintoryxScrollViewport")
        scroll.setWidget(content)
        # setWidget enables filling with the system background; keep the theme.
        content.setAutoFillBackground(False)
        area = QVBoxLayout(content)
        area.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        area.setContentsMargins(16, 16, 16, 16)
        area.setSpacing(14)
        return scroll, area

    def _create_ui(self) -> None:
        from .race_dashboard_shell import sub_pages
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        # RE-UX-UNIFY-01: pre-race plan and pit stops on two pages of one panel (same widgets, same engine).
        scroll, area = self._scroll_page()
        result_scroll, results = self._scroll_page()
        self._pre_split = QSplitter(Qt.Orientation.Horizontal)
        self._pre_split.addWidget(scroll)
        self._pre_split.addWidget(result_scroll)
        self._pre_split.setChildrenCollapsible(False)
        self._pre_split.setSizes([1, 1])
        pre_page = QWidget()
        pre_layout = QVBoxLayout(pre_page)
        pre_layout.setContentsMargins(0, 0, 0, 0)
        pre_layout.addWidget(self._pre_split, 1)
        pits_scroll, pits = self._scroll_page()
        plans_scroll, plans = self._scroll_page()
        # STRATEGY-V3: a third page, alternatives from verified race history (its own widget; this form is untouched)
        from .strategy_v3_panel import StrategyV3Panel
        from .strategy_v3_texts import text as v3_text
        v3_scroll, v3_area = self._scroll_page()
        self.v3 = StrategyV3Panel()
        v3_area.addWidget(self.v3)
        v3_page = QWidget()                        # its own container: the existing pages keep their structure
        v3_box = QVBoxLayout(v3_page)
        v3_box.setContentsMargins(0, 0, 0, 0)
        v3_box.addWidget(v3_scroll)
        self._sections = sub_pages(((self._s("page_prerace"), pre_page), (self._s("page_pits"), pits_scroll),
                                    (v3_text("page"), v3_page), (self._s("page_plans"), plans_scroll)))
        root.addWidget(self._sections)

        title = QLabel(self._t("title"))
        title.setObjectName("SectionHeading")
        area.addWidget(title)
        explanation = QLabel(self._t("description"))
        explanation.setWordWrap(True)
        explanation.setObjectName("SectionDescription")
        area.addWidget(explanation)

        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel(self._s("mode_label")))
        self._ui_mode = QComboBox()
        self._ui_mode.setObjectName("RaceStrategy_ui_mode")
        self._ui_mode.setAccessibleName(self._s("mode_label"))
        self._ui_mode.addItem(self._s("mode_basic"), "basic")
        self._ui_mode.addItem(self._s("mode_advanced"), "advanced")
        self._ui_mode.currentIndexChanged.connect(self._update_form_visibility)
        mode_row.addWidget(self._ui_mode)
        mode_row.addStretch(1)
        area.addLayout(mode_row)
        self._mode_hint = QLabel()
        self._mode_hint.setObjectName("RaceStrategyHint")
        self._mode_hint.setWordWrap(True)
        area.addWidget(self._mode_hint)
        self._build_library(plans)

        race = self._group(area, "race", self._s("step_race"), self._s("hint_race"))
        self._field(race, "circuit", label=self._s("circuit"))
        # RACE-CONTEXT-03: the Base setup's circuit is offered, never written on its own; another circuit is said
        self._base = None
        self._base_note = QLabel()
        self._base_note.setWordWrap(True)
        self._base_note.setObjectName("RaceStrategyHint")
        self._btn_base_track = QPushButton()
        self._btn_base_track.clicked.connect(self._use_base_track)
        base_row = QHBoxLayout()
        base_row.addWidget(self._base_note, 1)
        base_row.addWidget(self._btn_base_track)
        race.addRow(base_row)
        self._fields["circuit"].textChanged.connect(self._show_base_track)
        self._show_base_track()
        self._race_mode = QComboBox()
        self._race_mode.setObjectName("RaceStrategy_race_mode")
        self._race_mode.addItem(self._t("laps"), "laps")
        self._race_mode.addItem(self._t("duration"), "duration")
        self._race_mode.currentIndexChanged.connect(self._update_form_visibility)
        self._race_mode.currentIndexChanged.connect(self._invalidate)
        race.addRow(self._t("race_mode"), self._race_mode)
        self._field(race, "race_laps")
        self._field(race, "duration_minutes")
        self._field(race, "average_lap_seconds")
        self._lap_source = self._combo(race, "lap_source", self._s("lap_source"), self._sources())
        for name in ("average_lap_seconds", "circuit"):   # keep the telemetry comparisons current
            self._fields[name].textChanged.connect(self._render_telemetry)

        fuel = self._group(area, "fuel", self._s("step_fuel"), self._s("hint_fuel"))
        self._field(fuel, "fuel_l_per_lap")
        self._fields["fuel_l_per_lap"].textChanged.connect(self._render_telemetry)
        self._fuel_source = self._combo(fuel, "fuel_source", self._s("fuel_source"), self._sources())
        self._field(fuel, "fuel_stint_budget_l")
        self._field(fuel, "fuel_reserve_l", "0")
        self._build_telemetry(area)

        margins = self._group(area, "margins", self._s("step_margins"), self._s("hint_margins"))
        self._field(margins, "safety_laps", "0")
        self._field(margins, "formation_laps", "0")

        tyres = self._group(area, "tyres", self._s("step_tyres"), self._s("hint_tyres"))
        self._field(tyres, "tyre_stint_limit_laps", "", placeholder="—")

        nrg_form = self._group(area, "nrg", self._s("step_nrg"), self._s("hint_nrg"))
        self._nrg_status = QComboBox()
        self._nrg_status.setObjectName("RaceStrategy_nrg_status")
        for value, key in (
            ("unknown", "nrg_unknown"),
            ("not_applicable", "nrg_not_applicable"),
            ("confirmed", "nrg_confirmed"),
        ):
            self._nrg_status.addItem(self._t(key), value)
        nrg_form.addRow(self._t("nrg_status"), self._nrg_status)
        self._nrg_status.currentIndexChanged.connect(self._update_form_visibility)
        self._nrg_status.currentIndexChanged.connect(self._invalidate)
        self._field(nrg_form, "nrg_pct_per_lap")
        self._field(nrg_form, "nrg_stint_budget_pct")
        self._field(nrg_form, "nrg_reserve_pct", "0")

        var_form = self._group(area, "scenarios", self._s("step_scenarios"), self._s("hint_scenarios"))
        self._field(var_form, "fuel_better_pct", "0")
        self._field(var_form, "fuel_worse_pct", "0")
        self._field(var_form, "nrg_better_pct", "0")
        self._field(var_form, "nrg_worse_pct", "0")

        sim = self._group(area, "simulation", self._s("step_simulation"), self._s("hint_simulation"))
        for name, initial in (("pit_lane_loss_s", ""), ("refuel_l_per_s", ""), ("tyre_change_s", "")):
            self._field(sim, name, initial, label=self._s(name), sim=True)
        self._service_mode = self._combo(sim, "service_mode", self._s("service_mode"), [
            ("simultaneous", self._s("service_simultaneous")), ("sequential", self._s("service_sequential"))],
            sim=True)
        self._pit_source = self._combo(sim, "pit_source", self._s("pit_source"), self._sim_sources(), sim=True)
        for name, initial in (("tyre_deg_s_per_lap", "0"), ("fuel_effect_s_per_l", "0")):
            self._field(sim, name, initial, label=self._s(name), sim=True)
        self._deg_source = self._combo(sim, "deg_source", self._s("deg_source"), self._sim_sources(), sim=True)
        self._field(sim, "max_stint_minutes", "", label=self._s("max_stint_minutes"), placeholder="—", sim=True)
        self._simulate_button = QPushButton(self._s("simulate_button"))
        self._simulate_button.setObjectName("RaceStrategySimulate")
        self._simulate_button.clicked.connect(self.simulate)
        sim.addRow(self._simulate_button)
        self._sim_status = QLabel()
        self._sim_status.setObjectName("RaceStrategySimStatus")
        self._sim_status.setWordWrap(True)
        sim.addRow(self._sim_status)

        actions = QHBoxLayout()
        self._calculate_button = QPushButton(self._t("calculate"))
        self._calculate_button.setObjectName("RaceStrategyCalculate")
        self._calculate_button.clicked.connect(self.calculate)
        self._clear_button = QPushButton(self._t("clear"))
        self._clear_button.setObjectName("RaceStrategyClear")
        self._clear_button.clicked.connect(self._clear_results)
        actions.addWidget(self._calculate_button)
        actions.addWidget(self._clear_button)
        actions.addStretch(1)
        pre_layout.insertLayout(0, actions)

        results_title = QLabel(self._s("results_heading"))
        results_title.setObjectName("SectionHeading")
        results.addWidget(results_title)
        self._status = QLabel()
        self._status.setObjectName("RaceStrategyStatus")
        self._status.setWordWrap(True)
        self._status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        results.addWidget(self._status)
        self._advanced_notice = QLabel()
        self._advanced_notice.setObjectName("RaceStrategyAdvancedNotice")
        self._advanced_notice.setWordWrap(True)
        results.addWidget(self._advanced_notice)
        self._summary = QLabel()
        self._summary.setWordWrap(True)
        self._summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        results.addWidget(self._summary)

        self._studio_stints = None
        self._result_layout = results
        self._cards_box = QWidget()
        self._cards_grid = QGridLayout(self._cards_box)
        self._cards_grid.setContentsMargins(0, 0, 0, 0)
        self._cards_grid.setSpacing(10)
        self._cards: dict[str, tuple[QLabel, QLabel, QLabel]] = {}
        for key in CARD_KEYS:
            card = QFrame(self._cards_box)  # parented: an unparented frame would be collected
            card.setObjectName("StatusCard")
            layout = QVBoxLayout(card)
            layout.setContentsMargins(12, 8, 12, 8)
            layout.setSpacing(2)
            parts = []
            for name in ("CardLabel", "CardValue", "RaceStrategyCardNote"):
                label = QLabel()
                label.setObjectName(name)
                label.setWordWrap(True)
                label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                layout.addWidget(label)
                parts.append(label)
            parts[0].setText(self._s("card_" + key).upper())
            self._cards[key] = tuple(parts)
        self._cards_columns = 0
        self._reflow_cards()
        results.addWidget(self._cards_box)
        self._pre_split.splitterMoved.connect(lambda *_: self._reflow_cards())
        show_pits = QPushButton(self._s("show_pits"))
        show_pits.clicked.connect(lambda: self._sections.stack.setCurrentIndex(1))
        results.addWidget(show_pits)

        self._windows_heading = QLabel(self._s("windows_heading"))
        pits.addWidget(self._windows_heading)
        self._windows_table = self._table(("window_stop", "window_earliest", "window_latest"), pits, local=True)
        self._windows_table.setMinimumHeight(110)
        self._windows_note = QLabel()
        self._windows_note.setWordWrap(True)
        pits.addWidget(self._windows_note)

        section = QHBoxLayout()
        section.addWidget(QLabel(self._t("stints_heading")))
        self._options = QComboBox()
        self._options.addItem(self._t("long_first"), "long_first")
        self._options.addItem(self._t("balanced"), "balanced")
        self._options.currentIndexChanged.connect(self._render_stints)
        section.addWidget(self._options)
        section.addStretch(1)
        pits.addLayout(section)
        self._stint_table = self._table((
            "stint", "start", "end", "laps_count", "required_fuel", "required_nrg", "pit_after",
        ), pits, extra=("fuel_added", "tyres_col", "stint_time"))
        self._stint_notice = QLabel()
        self._stint_notice.setWordWrap(True)
        pits.addWidget(self._stint_notice)
        self._tyre_plan = QLabel()
        self._tyre_plan.setWordWrap(True)
        pits.addWidget(self._tyre_plan)

        self._scenario_heading = QLabel(self._t("scenario_heading"))
        pits.addWidget(self._scenario_heading)
        self._scenario_table = self._table(("scenario", "fuel_rate", "stint_max", "pit_stops"), pits)

        self._cautions_heading = QLabel(self._s("cautions_heading"))
        results.addWidget(self._cautions_heading)
        self._cautions = QLabel()
        self._cautions.setWordWrap(True)
        self._cautions.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        results.addWidget(self._cautions)
        results.addWidget(QLabel(self._t("warnings")))
        self._warnings = QLabel()
        self._warnings.setWordWrap(True)
        self._warnings.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        results.addWidget(self._warnings)
        self._build_simulation_results(pits)
        pits.addStretch(1)
        self._build_compare(plans)
        plans.addStretch(1)
        results.addStretch(1)
        area.addStretch(1)

    def set_studio(self):
        from stintoryx.ui.studio.instruments import Stints

        self._studio_stints = Stints(self, self._t)
        self._result_layout.insertWidget(self._result_layout.indexOf(self._cards_box) + 1,
                                         self._studio_stints)

    def _update_studio_stints(self):
        if self._studio_stints is not None:
            self._studio_stints.bind(self._result, self._simulation, str(self._options.currentData()))

    def set_base(self, base) -> None:
        """RACE-CONTEXT-03: the Base setup of Setup (or None) for the plan's circuit and Strategy's evidence (V3)."""
        self._base = base
        self._show_base_track()
        self.v3.set_base(base)

    def _base_track(self) -> str:
        return (self._base.track_identity[0] if self._base is not None and self._base.track_identity else "") or ""

    def _show_base_track(self, *_: object) -> None:
        from stintoryx.core.race_identity import same_circuit
        track, typed = self._base_track(), self._fields["circuit"].text().strip()
        same = bool(track) and (typed.casefold() == track.casefold() or same_circuit(track, typed) is True)
        if not track or same:
            self._base_note.hide()
            self._btn_base_track.hide()
            return
        if typed:
            note = self._s("base_track_other", name=self._base.name, track=track)
        else:
            note = self._s("base_track_empty", name=self._base.name, track=track)
        self._base_note.setText(note)
        self._base_note.setVisible(True)
        self._btn_base_track.setText(self._s("base_track_use", track=track))
        self._btn_base_track.setVisible(True)

    def _use_base_track(self) -> None:
        if self._base_track():
            self._fields["circuit"].setText(self._base_track())

    def _sim_sources(self):
        return [(value, self._s("source_" + value)) for value in ("hypothesis", "estimated", "measured")]

    def _label(self, layout: QVBoxLayout, *, heading: bool = False) -> QLabel:
        label = QLabel()
        label.setWordWrap(True)
        if heading:
            label.setObjectName("SectionHeading")
        else:
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(label)
        return label

    def _build_simulation_results(self, area: QVBoxLayout) -> None:
        self._sim_box = QWidget()
        self._sim_box.setObjectName("RaceStrategySimResults")
        layout = QVBoxLayout(self._sim_box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self._label(layout, heading=True).setText(self._s("sim_heading"))
        self._sim_provenance = self._label(layout)
        self._sim_provenance.setObjectName("RaceStrategyHint")
        self._sim_summary = self._label(layout)
        self._sim_table = self._table(("sim_stint", "sim_laps", "sim_tyre_age", "sim_fuel_load", "sim_stint_time",
                                       "sim_refuel_l", "sim_refuel_s", "sim_tyre_s", "sim_stop_s"),
                                      layout, local=True)
        self._sim_checks = self._label(layout)
        self._sim_cautions = self._label(layout)
        self._label(layout, heading=True).setText(self._s("opt_heading"))
        self._opt_table = self._table(("opt_rank", "opt_stops", "opt_distribution", "opt_tyres", "opt_total",
                                       "opt_delta", "opt_drive", "opt_pit", "opt_sets", "opt_stints"),
                                      layout, local=True)
        self._opt_note = self._label(layout)
        self._label(layout, heading=True).setText(self._s("sens_heading"))
        hint = self._label(layout)
        hint.setObjectName("RaceStrategyHint")
        hint.setText(self._s("sens_hint"))
        self._sens_table = self._table(("sens_param", "sens_change", "sens_best", "sens_delta", "sens_same"),
                                       layout, local=True)
        area.addWidget(self._sim_box)

    def _build_library(self, area: QVBoxLayout) -> None:
        box = QGroupBox(self._s("library_heading"))
        box.setObjectName("RaceStrategyLibrary")
        layout = QVBoxLayout(box)
        hint = QLabel(self._s("library_hint", file=self._store.path.name))
        hint.setObjectName("RaceStrategyHint")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self._plan_search = QLineEdit()
        self._plan_search.setObjectName("RaceStrategy_plan_search")
        self._plan_search.setMaxLength(MAX_NAME)
        self._plan_search.setPlaceholderText(self._s("search_placeholder"))
        self._plan_search.setAccessibleName(self._s("search_placeholder"))
        self._plan_search.textChanged.connect(lambda *_: self._refresh_library())
        layout.addWidget(self._plan_search)
        self._plan_list = QListWidget()
        self._plan_list.setObjectName("RaceStrategyPlanList")
        self._plan_list.setAccessibleName(self._s("library_heading"))
        self._plan_list.setMinimumHeight(110)
        self._plan_list.itemDoubleClicked.connect(self._open_selected)
        self._plan_list.currentItemChanged.connect(self._update_library_buttons)
        layout.addWidget(self._plan_list)
        buttons = QGridLayout()   # 3 per row: five in one row overflow 900 px with the real theme
        self._library_buttons: dict[str, QPushButton] = {}
        for index, (key, slot) in enumerate((
                ("save_plan", self._save_plan), ("open_plan", self._open_selected),
                ("duplicate_plan", self._duplicate_selected),
                ("rename_plan", self._rename_selected), ("delete_plan", self._delete_selected))):
            button = QPushButton(self._s(key))
            button.setObjectName("RaceStrategy_" + key)
            button.clicked.connect(slot)
            buttons.addWidget(button, index // 3, index % 3)
            self._library_buttons[key] = button
        buttons.setColumnStretch(3, 1)
        layout.addLayout(buttons)
        self._recover_button = QPushButton(self._s("recover_button"))
        self._recover_button.setObjectName("RaceStrategy_recover")
        self._recover_button.clicked.connect(self._recover_library)
        layout.addWidget(self._recover_button, 0, Qt.AlignmentFlag.AlignLeft)
        self._library_status = QLabel()
        self._library_status.setObjectName("RaceStrategyLibraryStatus")
        self._library_status.setWordWrap(True)
        self._library_status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self._library_status)
        area.addWidget(box)

    def _build_compare(self, area: QVBoxLayout) -> None:
        box = QGroupBox(self._s("compare_heading"))
        box.setObjectName("RaceStrategyCompare")
        layout = QVBoxLayout(box)
        hint = QLabel(self._s("compare_hint"))
        hint.setObjectName("RaceStrategyHint")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        row = QGridLayout()
        self._compare_a, self._compare_b = QComboBox(), QComboBox()
        for line, (side, combo) in enumerate((("A", self._compare_a), ("B", self._compare_b))):
            combo.setObjectName("RaceStrategy_compare_" + side.lower())
            combo.setAccessibleName(side)
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(12)
            combo.currentIndexChanged.connect(self._drop_stale_compare)
            row.addWidget(QLabel(side), line, 0)
            row.addWidget(combo, line, 1)
        row.setColumnStretch(1, 1)
        self._compare_button = QPushButton(self._s("compare_button"))
        self._compare_button.setObjectName("RaceStrategy_compare")
        self._compare_button.clicked.connect(self._compare_plans)
        row.addWidget(self._compare_button, 2, 1, Qt.AlignmentFlag.AlignLeft)
        layout.addLayout(row)
        self._compare_table = self._table(("compare_col_item", "compare_col_a", "compare_col_b",
                                           "compare_col_delta"), layout, local=True)
        self._compare_note = QLabel()
        self._compare_note.setWordWrap(True)
        self._compare_note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self._compare_note)
        area.addWidget(box)

    def _table(self, keys: tuple[str, ...], area: QVBoxLayout, *, local: bool = False,
               extra: tuple[str, ...] = ()) -> QTableWidget:
        headers = [self._s(k) if local else self._t(k) for k in keys] + [self._s(k) for k in extra]
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.setObjectName("RaceStrategyTable_" + keys[0])
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setStretchLastSection(True)
        table.setMinimumHeight(145)
        area.addWidget(table)
        return table

    # -- layout -----------------------------------------------------------------
    def _reflow_cards(self) -> None:
        width = self._cards_box.width()
        columns = 5 if width >= 1400 else 3 if width >= 760 else 2
        if columns == self._cards_columns:
            return
        self._cards_columns = columns
        for index, key in enumerate(CARD_KEYS):
            self._cards_grid.addWidget(self._cards[key][0].parentWidget(), index // columns, index % columns)
        for column in range(5):
            self._cards_grid.setColumnStretch(column, 1 if column < columns else 0)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._reflow_cards()

    @property
    def advanced(self) -> bool:
        return self._ui_mode.currentData() == "advanced"

    def _update_form_visibility(self, *_: object) -> None:
        is_duration = self._race_mode.currentData() == "duration"
        for key in ("duration_minutes",):
            self._labels[key].setVisible(is_duration)
            self._fields[key].setVisible(is_duration)
        self._labels["race_laps"].setVisible(not is_duration)
        self._fields["race_laps"].setVisible(not is_duration)
        # Required to estimate laps from a duration; optional (indicative times) otherwise.
        self._labels["average_lap_seconds"].setText(
            self._t("average_lap_seconds") if is_duration else self._s("average_lap_optional"))
        is_confirmed = self._nrg_status.currentData() == "confirmed"
        for key in ("nrg_pct_per_lap", "nrg_stint_budget_pct", "nrg_reserve_pct",
                    "nrg_better_pct", "nrg_worse_pct"):
            self._labels[key].setEnabled(is_confirmed)
            self._fields[key].setEnabled(is_confirmed)
        advanced = self.advanced
        self._mode_hint.setText(self._s("mode_hint_advanced" if advanced else "mode_hint_basic"))
        for key in ("tyres", "nrg", "scenarios", "simulation"):
            self._groups[key].setVisible(advanced)
        self._sim_box.setVisible(advanced and self._simulation is not None)
        self._labels["formation_laps"].setVisible(advanced)
        self._fields["formation_laps"].setVisible(advanced)
        for widget in (self._scenario_heading, self._scenario_table):
            widget.setVisible(advanced)
        self._stint_table.setColumnHidden(5, not advanced)  # NRG column
        self._refresh_advanced_notice()

    # -- state ------------------------------------------------------------------
    def _active_advanced(self) -> list[str]:
        """Advanced settings that change the result while their controls are hidden."""
        active = [self._labels[name].text() for name, default in ADVANCED_DEFAULTS.items()
                  if self._fields[name].isEnabled() and self._fields[name].text().strip() != default]
        if self._nrg_status.currentData() != "unknown":
            active.insert(0, self._t("nrg_status") + ": " + self._nrg_status.currentText())
        return active

    def _refresh_advanced_notice(self) -> None:
        items = [] if self.advanced else self._active_advanced()
        self._advanced_notice.setText(self._s("advanced_active", items="; ".join(items)) if items else "")
        self._advanced_notice.setVisible(bool(items))

    @staticmethod
    def _mark_invalid(entry: QLineEdit, invalid: bool) -> None:
        if bool(entry.property("invalid")) != invalid:
            entry.setProperty("invalid", invalid)
            entry.style().unpolish(entry)
            entry.style().polish(entry)

    def _invalidate(self, *_: object) -> None:
        outdated = self._result is not None or self._status.text() == self._t("results_outdated")
        self._clear_results()
        if outdated:
            self._status.setText(self._t("results_outdated"))
        self._refresh_advanced_notice()

    def _clear_results(self, *_: object) -> None:
        self._result = None
        self._status.setText(self._t("not_calculated"))
        self._summary.setText("")
        self._warnings.setText("")
        self._cautions.setText("")
        self._cautions_heading.setVisible(False)
        self._scenario_table.setRowCount(0)
        self._stint_table.setRowCount(0)
        self._windows_table.setRowCount(0)
        self._windows_note.setText("")
        self._stint_notice.setText("")
        self._tyre_plan.setText("")
        for _, value, note in self._cards.values():
            value.setText("—")
            note.setText("")
        self._clear_simulation()

    # -- simulation and optimisation (STRATEGY-UX-03/04) -----------------------
    def _clear_simulation(self) -> None:
        self._simulation = None
        self._update_studio_stints()
        for table in (self._sim_table, self._opt_table, self._sens_table):
            table.setRowCount(0)
        for label in (self._sim_provenance, self._sim_summary, self._sim_checks, self._sim_cautions,
                      self._opt_note, self._sim_status):
            label.setText("")
        self._sim_box.setVisible(False)

    def _on_sim_edit(self, *_: object) -> None:
        outdated = self._simulation is not None
        self._clear_simulation()
        if outdated:
            self._sim_status.setText(self._s("sim_outdated"))
        if self._compared_with_sim:   # A/B times used the old parameters
            self._compared = None
            self._compare_table.setRowCount(0)
            self._compare_note.setText("")

    def _sim_raw(self) -> dict[str, str]:
        raw = self._raw_inputs()
        raw.update({name: field.text() for name, field in self._sim_fields.items()})
        raw.update(service_mode=str(self._service_mode.currentData()),
                   pit_source=str(self._pit_source.currentData()),
                   deg_source=str(self._deg_source.currentData()))
        return raw

    def simulate(self, *_: object) -> None:
        self.calculate()           # always from the current inputs and engine
        if self._result is None:
            self._sim_status.setText(self._s("sim_needs_plan"))
            return
        for entry in self._sim_fields.values():
            self._mark_invalid(entry, False)
        try:
            simulation = build_simulation(self._sim_raw(), self._result)
        except FormInputError as exc:
            self._simulation = None              # an earlier simulation never stays as the current one
            self._sim_box.setVisible(False)
            entry = self._sim_fields.get(exc.field or "") or self._fields.get(exc.field or "")
            message = self._t(exc.code)
            if entry is not None:
                self._mark_invalid(entry, True)
                entry.setFocus()
                message = self._s("field_error", message=message, field=self._labels[exc.field].text())
            self._sim_status.setText(message)
            return
        self._simulation = simulation
        self._sim_status.setText(self._s("sim_done"))
        source = {k: self._s("source_" + k) for k in ("manual", "measured", "estimated", "hypothesis")}
        self._sim_provenance.setText(self._s("sim_provenance", lap=source[simulation.lap_source],
                                             pit=source[simulation.pit_source], deg=source[simulation.deg_source]))
        self._render_optimization()
        self._render_sensitivity()
        self._render_sim_plan()
        self._sim_box.setVisible(self.advanced)
        if self.advanced:
            self._sections.stack.setCurrentIndex(1)   # the simulated stops are on the Pit stops page

    def _policy_text(self, every: int | None) -> str:
        if every is None:
            return self._s("tyre_never")
        return self._s("tyre_every_1") if every == 1 else self._s("tyre_every_n", n=every)

    def _candidate_label(self, candidate) -> str:
        return self._s("opt_label", stops=len(candidate.result.stops), dist=self._t(candidate.distribution),
                       tyres=self._policy_text(candidate.tyre_every))

    def _render_sim_plan(self, *_: object) -> None:
        self._update_studio_stints()
        sim = self._simulation
        if sim is None:
            return
        selected = str(self._options.currentData())
        result = dict(sim.plans)[selected]
        visible = result.stints[:self.MAX_VISIBLE_STINTS]
        self._sim_table.setRowCount(len(visible))
        for row, stint in enumerate(visible):
            stop = result.stops[row] if row < len(result.stops) else None
            self._fill(self._sim_table, row, (
                str(stint.stint), str(stint.timed_laps) if stint.timed_laps == stint.laps
                else f"{stint.timed_laps} (+{stint.laps - stint.timed_laps})",
                f"{stint.tyre_age_start} → {stint.tyre_age_end}", format_quantity(stint.fuel_load_l),
                format_race_time(stint.drive_s),
                "—" if stop is None else format_quantity(stop.refuel_l),
                "—" if stop is None else f"{stop.refuel_s:.1f}",
                "—" if stop is None else (f"{stop.tyre_s:.1f}" if stop.tyres_changed else "—"),
                "—" if stop is None else f"{stop.total_s:.1f}",
            ))
        self._sim_summary.setText(self._s(
            "sim_summary", plan=self._t(selected), total=format_race_time(result.total_s),
            drive=format_race_time(result.drive_s), pit=format_race_time(result.pit_s), stops=len(result.stops),
            fuel=format_quantity(result.fuel_l, "L"), sets=result.tyre_sets))
        marks = {CHECK_OK: "✓", CHECK_FAIL: "✗", CHECK_NA: "–"}
        lines = []
        for code, status in result.checks:
            if code == "duration" and status not in (CHECK_OK, CHECK_NA):
                lines.append("⚠ " + self._s("check_duration_warn", excess=format_race_time(result.duration_excess_s),
                                            laps=self._lost_laps(result)))
            else:
                lines.append(f"{marks[status]} " + self._s("check_" + code)
                             + ("" if status != CHECK_NA else " " + self._s("check_na")))
        self._sim_checks.setText("\n".join(lines))
        self._sim_cautions.setText("\n".join("• " + self._s(code) for code in result.warnings))
        self._render_tradeoff(result)

    def _lost_laps(self, result) -> int:
        lap = self._sim_lap_s()
        laps = result.duration_excess_s / lap if lap else 0
        return math.ceil(laps) if math.isfinite(laps) else 0

    def _sim_lap_s(self) -> float:
        try:
            return float(self._fields["average_lap_seconds"].text().strip().replace(",", "."))
        except ValueError:
            return 0.0

    def _render_tradeoff(self, plan_result) -> None:
        sim = self._simulation
        found = sim.optimization
        lines = []
        if found.skipped_reason:
            lines.append(self._s("opt_skipped", n=MAX_OPT_STINTS))
        else:
            lines.append(self._s("opt_evaluated", evaluated=found.evaluated, viable=len(found.ranked)))
            if found.discarded:
                lines.append(self._s("opt_discarded", items=", ".join(
                    f"{self._s('reason_' + code)} ({count})" for code, count in found.discarded)))
            best = found.best
            if best is None:
                lines.append(self._s("opt_none"))
            elif (best.stint_laps == tuple(s.laps for s in plan_result.stints)
                  and best.tyre_changes == tuple(s.stop for s in plan_result.stops if s.tyres_changed)):
                lines.append(self._s("opt_same"))
            else:
                lines.append(self._s(
                    "opt_tradeoff", label=self._candidate_label(best),
                    delta=format_time_delta(best.result.total_s - plan_result.total_s),
                    pit=format_time_delta(best.result.pit_s - plan_result.pit_s),
                    drive=format_time_delta(best.result.drive_s - plan_result.drive_s)))
        self._opt_note.setText("\n".join(lines))

    def _render_optimization(self) -> None:
        found = self._simulation.optimization
        shown = found.ranked[:OPT_VISIBLE]
        self._opt_table.setRowCount(len(shown))
        best_total = found.best.result.total_s if found.best else 0.0
        for row, c in enumerate(shown):
            self._fill(self._opt_table, row, (
                str(row + 1), str(len(c.result.stops)), self._t(c.distribution), self._policy_text(c.tyre_every),
                format_race_time(c.result.total_s),
                "—" if row == 0 else format_time_delta(c.result.total_s - best_total),
                format_race_time(c.result.drive_s), format_race_time(c.result.pit_s),
                str(c.result.tyre_sets),
                " / ".join(map(str, c.stint_laps[:12])) + (" …" if len(c.stint_laps) > 12 else ""),
            ))

    def _render_sensitivity(self) -> None:
        rows = self._simulation.sensitivity
        self._sens_table.setRowCount(len(rows))
        for index, r in enumerate(rows):
            self._fill(self._sens_table, index, (
                self._s("sens_" + r.parameter), f"{r.change_pct:+g} %",
                self._s("sens_infeasible") if r.best is None else self._candidate_label(r.best),
                "—" if r.delta_s is None else format_time_delta(r.delta_s),
                self._t("no" if r.same_choice else "yes"),
            ))

    def _choices(self) -> dict[str, QComboBox]:
        return {"race_mode": self._race_mode, "nrg_status": self._nrg_status,
                "fuel_source": self._fuel_source, "lap_source": self._lap_source}

    def _raw_inputs(self) -> dict[str, str]:
        raw = {name: field.text() for name, field in self._fields.items()}
        raw.update({name: str(combo.currentData()) for name, combo in self._choices().items()})
        return raw

    def _apply_inputs(self, inputs) -> None:
        values = {**self._defaults, **inputs}
        for name, field in self._fields.items():
            field.setText(values[name])
        for name, combo in self._choices().items():
            combo.setCurrentIndex(max(combo.findData(values[name]), 0))
        self._tele_previous = {}   # another plan: "restore" must not bring back old values
        self._render_telemetry()

    # -- telemetry import (STRATEGY-TELEMETRY-01) --------------------------------
    def _build_telemetry(self, area: QVBoxLayout) -> None:
        # A plain vertical layout: QFormLayout sized the long wrapped text for a wider row and
        # clipped its last lines in a compact window.
        box = QGroupBox(self._s("tele_title"))
        box.setObjectName("RaceStrategyGroup_telemetry")
        form = QVBoxLayout(box)
        form.setSpacing(10)
        hint = QLabel(self._s("tele_hint"))
        hint.setObjectName("RaceStrategyHint")
        hint.setWordWrap(True)
        form.addWidget(hint)
        self._groups["telemetry"] = box
        area.addWidget(box)
        self._tele_reader = None      # read-only catalog reader process, created on first use
        self._tele_request = 0
        self._tele_session = None
        self._tele_pace = None
        self._tele_previous: dict[str, tuple[str, str]] = {}   # field -> (text, source) before applying
        self._tele_note = ""
        self._tele_choose = QPushButton(self._s("tele_choose"))
        self._tele_choose.setObjectName("RaceStrategy_tele_choose")
        self._tele_choose.clicked.connect(self._choose_telemetry)
        form.addWidget(self._tele_choose)
        self._tele_info = QLabel()
        self._tele_info.setObjectName("RaceStrategyTelemetryInfo")
        self._tele_info.setWordWrap(True)
        self._tele_info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        form.addWidget(self._tele_info)
        row = QHBoxLayout()
        self._tele_apply = QPushButton(self._s("tele_apply_pace"))
        self._tele_apply.setObjectName("RaceStrategy_tele_apply")
        self._tele_apply.clicked.connect(self._apply_telemetry_pace)
        self._tele_restore = QPushButton(self._s("tele_restore"))
        self._tele_restore.setObjectName("RaceStrategy_tele_restore")
        self._tele_restore.clicked.connect(self._restore_manual_values)
        self._tele_apply_fuel = QPushButton(self._s("tele_apply_fuel"))
        self._tele_apply_fuel.setObjectName("RaceStrategy_tele_apply_fuel")
        self._tele_apply_fuel.clicked.connect(self._apply_telemetry_fuel)
        row.addWidget(self._tele_apply)
        row.addWidget(self._tele_apply_fuel)
        row.addStretch(1)
        form.addLayout(row)
        restore_row = QHBoxLayout()   # own row: three buttons overflow a 900 px window in Spanish
        restore_row.addWidget(self._tele_restore)
        restore_row.addStretch(1)
        form.addLayout(restore_row)
        self._tele_status = QLabel()
        self._tele_status.setObjectName("RaceStrategyHint")
        self._tele_status.setWordWrap(True)
        form.addWidget(self._tele_status)

    def _ask_telemetry_file(self) -> str:
        from stintoryx.core.lmu_paths import dialog_dir, remember
        path, _ = QFileDialog.getOpenFileName(self, self._s("tele_dialog"), dialog_dir(self.lmu_folders, "telemetry"),
                                              "DuckDB Telemetry (*.duckdb);;All Files (*.*)")
        remember(self.lmu_folders, "telemetry", path)
        return path

    def _choose_telemetry(self, *_: object) -> None:
        path = self._ask_telemetry_file()
        if path:
            self.load_telemetry(path)

    def load_telemetry(self, path: str | Path) -> None:
        """Read one recording with the existing D1 catalog reader (separate read-only process)."""
        if self._tele_reader is None:
            self._tele_reader = CatalogReader(self)
            self._tele_reader.finished.connect(self._on_telemetry)
            self._tele_reader.failed.connect(self._on_telemetry_failed)
        self._tele_session = None
        self._tele_note = self._s("tele_reading")
        self._tele_request = self._tele_reader.start({
            "mode": "scan", "files": [str(path)], "directory": None, "default_dir": False,
            "language": current_language()})
        self._render_telemetry()

    def _on_telemetry(self, request_id: int, items) -> None:
        if request_id != self._tele_request:
            return
        sessions = [item["session"] for item in items if item.get("type") == "session"]
        try:
            self._tele_session = RealSessionInfo.from_dict(sessions[0]) if len(sessions) == 1 else None
        except (KeyError, TypeError, ValueError):
            self._tele_session = None
        self._tele_note = "" if self._tele_session is not None else self._s("tele_no_session")
        self._render_telemetry()

    def set_live_session(self, session) -> None:
        """LIVE-SOURCE-01: measured pace of the running live session (completed, counted laps); applying it to
        the plan stays the user's choice, exactly as with a recorded session."""
        self._tele_request += 1            # a catalog read still running must not overwrite it
        self._tele_session = session
        self._tele_note = ""
        self._render_telemetry()

    def _on_telemetry_failed(self, request_id: int, reason: str) -> None:
        if request_id == self._tele_request:
            self._tele_session = None
            self._tele_note = self._s("tele_failed", reason=reason)
            self._render_telemetry()

    def _reason_text(self, reasons) -> str:
        known = TEXTS["es-ES"]
        return ", ".join(f"{self._s('tele_r_' + code) if 'tele_r_' + code in known else code} ({n})"
                         for code, n in reasons) or self._s("tele_r_not_available")

    def _render_telemetry(self, *_: object) -> None:
        if not hasattr(self, "_tele_info") or "fuel_l_per_lap" not in self._fields:
            return
        session = self._tele_session
        pace = None if session is None else pace_from_session(session, self._fields["circuit"].text())
        self._tele_pace = pace
        lines = []
        if pace is not None:
            lines.append(self._s("tele_identity", circuit=pace.circuit, layout=pace.layout, car=pace.car,
                                 cls=pace.car_class, session=pace.session_type, date=pace.session_date,
                                 file=pace.file_name, sha=pace.file_sha256[:12]))
            if pace.status == "session_rejected":
                lines.append(self._s("tele_rejected", reason=pace.reason))
            else:
                lines.append(self._s("tele_laps", used=len(pace.lap_times)))
                if pace.excluded:
                    lines.append(self._s("tele_excluded", items=", ".join(
                        self._s("tele_ex_" + reason, n=n) for reason, n in pace.excluded)))
                if pace.lap_times:
                    shown = ", ".join(f"#{n} {t:.3f} s" for n, t in pace.lap_times[:12])
                    more = f" (+{len(pace.lap_times) - 12})" if len(pace.lap_times) > 12 else ""
                    lines.append(self._s("tele_measured", laps=shown + more, best=f"{pace.best_s:.3f} s",
                                         worst=f"{pace.worst_s:.3f} s"))
                if pace.status == "ready":
                    lines.append(self._s("tele_calculated", n=len(pace.lap_times), median=f"{pace.median_s:.3f}"))
                    lines.append(self._compare_line("average_lap_seconds", pace.median_s, "tele_manual",
                                                    "tele_manual_absent"))
                else:
                    lines.append(self._s("tele_insufficient", min=MIN_LAPS, n=len(pace.lap_times)))
                for warning in pace.warnings:
                    lines.append(self._s("tele_warn_" + warning, session=pace.session_type,
                                         plan=self._fields["circuit"].text().strip()))
            fuel, energy = pace.fuel, pace.energy
            if fuel.status == "ready":
                lines.append(self._s("tele_fuel_calc", n=len(fuel.per_lap), median=f"{fuel.median:.3f}",
                                     laps=", ".join(f"#{n} {v:.3f} L" for n, v in fuel.per_lap[:12])))
                lines.append(self._compare_line("fuel_l_per_lap", fuel.median, "tele_fuel_manual",
                                                "tele_fuel_manual_absent"))
                if fuel.reasons:
                    lines.append(self._s("tele_left_out", reasons=self._reason_text(fuel.reasons)))
            else:
                lines.append(self._s("tele_fuel_na", reasons=self._reason_text(fuel.reasons)))
            lines.append(self._s("tele_energy_calc", n=len(energy.per_lap), median=f"{energy.median:.3f}")
                         if energy.status == "ready" else
                         self._s("tele_energy_na", reasons=self._reason_text(energy.reasons)))
        self._tele_info.setText("\n".join(lines))
        self._tele_info.setVisible(bool(lines))
        self._tele_apply.setEnabled(pace is not None and pace.status == "ready")
        self._tele_apply_fuel.setEnabled(pace is not None and pace.fuel.status == "ready")
        self._tele_restore.setEnabled(bool(self._tele_previous))
        self._tele_status.setText(self._tele_note)
        self._tele_status.setVisible(bool(self._tele_note))

    def _compare_line(self, field: str, value: float, key: str, absent_key: str) -> str:
        manual = self._fields[field].text().strip()
        delta = manual_delta(value, manual)
        return (self._s(absent_key) if delta is None
                else self._s(key, manual=manual, delta=f"{round(delta, 3) + 0.0:+.3f}"))

    def _apply_from_telemetry(self, field_name: str, combo: QComboBox, value: float, confirm_key: str,
                              n: int) -> None:
        """Write one calculated value into its manual field after confirmation (marked Estimated)."""
        field = self._fields[field_name]
        source = str(combo.currentData())
        new = f"{value:.3f}"
        if not self._confirm(self._s(confirm_key, old=field.text().strip() or "—", source=self._s("source_" + source),
                                     new=new, n=n, file=self._tele_pace.file_name)):
            return
        self._tele_previous.setdefault(field_name, (field.text(), source))   # keep the first manual value
        self._tele_note = self._s("tele_applied")
        field.setText(new)
        combo.setCurrentIndex(combo.findData("estimated"))
        self._render_telemetry()

    def _apply_telemetry_pace(self, *_: object) -> None:
        pace = self._tele_pace
        if pace is not None and pace.status == "ready":
            self._apply_from_telemetry("average_lap_seconds", self._lap_source, pace.median_s,
                                       "tele_confirm_pace", len(pace.lap_times))

    def _apply_telemetry_fuel(self, *_: object) -> None:
        pace = self._tele_pace
        if pace is not None and pace.fuel.status == "ready":
            self._apply_from_telemetry("fuel_l_per_lap", self._fuel_source, pace.fuel.median,
                                       "tele_confirm_fuel", len(pace.fuel.per_lap))

    def _restore_manual_values(self, *_: object) -> None:
        if not self._tele_previous:
            return
        previous, self._tele_previous = self._tele_previous, {}
        self._tele_note = self._s("tele_restored")
        combos = {"average_lap_seconds": self._lap_source, "fuel_l_per_lap": self._fuel_source}
        for name, (text, source) in previous.items():
            self._fields[name].setText(text)
            combos[name].setCurrentIndex(max(combos[name].findData(source), 0))
        self._render_telemetry()

    # -- plan library (STRATEGY-UX-02) ------------------------------------------
    def _ask_name(self, initial: str) -> str | None:
        text, ok = QInputDialog.getText(self, self._s("name_title"), self._s("name_label"),
                                        QLineEdit.EchoMode.Normal, initial)
        return text if ok else None

    def _confirm(self, message: str) -> bool:
        answer = QMessageBox.question(self, self._s("confirm_title"), message,
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    def _error_text(self, code: str) -> str:
        return self._s("err_" + code)

    def _refresh_library(self, message: str | None = None, select: str | None = None) -> None:
        select = select or self._selected_id()
        query = self._plan_search.text()
        try:
            every = self._store.list_plans()
            shown = self._store.list_plans(query) if query.strip() else every
            self._library_error = None
        except PlanStoreError as exc:
            every, shown, self._library_error = [], [], exc.code
        self._plan_list.blockSignals(True)
        self._plan_list.clear()
        for plan in shown:
            date = datetime.fromisoformat(plan.updated_at).astimezone().strftime("%Y-%m-%d %H:%M")
            label = (self._s("plan_item", name=plan.name, circuit=plan.circuit, date=date) if plan.circuit
                     else self._s("plan_item_no_circuit", name=plan.name, date=date))
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, plan.id)
            item.setToolTip(label)
            self._plan_list.addItem(item)
            if plan.id == select:
                self._plan_list.setCurrentItem(item)
        self._plan_list.blockSignals(False)
        self._plan_versions = {p.id: (p.name, dict(p.inputs)) for p in every}
        for combo, index in ((self._compare_a, 0), (self._compare_b, 1)):
            keep = combo.currentData()
            combo.blockSignals(True)   # a rebuild keeping the same pair must not clear the table
            combo.clear()
            for plan in every:
                combo.addItem(plan.name, plan.id)
            found = combo.findData(keep)
            combo.setCurrentIndex(found if found >= 0 else min(index, combo.count() - 1))
            combo.blockSignals(False)
        self._drop_stale_compare()
        if self._library_error:
            default = self._error_text(self._library_error)
        elif not every:
            default = self._s("library_empty")
        elif not shown:
            default = self._s("library_no_match")
        else:
            default = self._s("library_count", count=len(every))
        # A file problem stays visible below any action message.
        self._library_status.setText("\n".join(dict.fromkeys(
            t for t in (message, default if self._library_error or not message else None) if t)))
        self._recover_button.setVisible(self._library_error in ("corrupt", "unknown_file", "too_large"))
        self._compare_button.setEnabled(len(every) >= 2)
        self._update_library_buttons()

    def _update_library_buttons(self, *_: object) -> None:
        writable = self._library_error is None
        selected = self._plan_list.currentItem() is not None
        self._library_buttons["save_plan"].setEnabled(writable)
        self._library_buttons["open_plan"].setEnabled(selected)
        for key in ("duplicate_plan", "rename_plan", "delete_plan"):
            self._library_buttons[key].setEnabled(writable and selected)

    def _selected_id(self) -> str | None:
        item = self._plan_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def _selected_plan(self):
        plan_id = self._selected_id()
        if plan_id is None:
            self._library_status.setText(self._s("select_plan"))
            return None
        try:
            return self._store.get(plan_id)
        except PlanStoreError as exc:
            self._refresh_library(self._error_text(exc.code))
            return None

    def _save_plan(self, *_: object) -> None:
        self.calculate()   # only plans the current engine can calculate are stored
        if self._result is None:
            self._library_status.setText(self._s("save_needs_valid"))
            return
        initial = self._loaded_plan[1] if self._loaded_plan else self._fields["circuit"].text().strip()
        name = self._ask_name(initial)
        if name is None:
            return
        try:
            existing = self._store.find_by_name(name) if name.strip() else None
            if existing is not None and not self._confirm(self._s("confirm_replace", name=existing.name)):
                return
            plan = self._store.save(name, self._raw_inputs(),
                                    replace_id=existing.id if existing is not None else None)
        except PlanStoreError as exc:
            self._refresh_library(self._error_text(exc.code))
            return
        self._loaded_plan = (plan.id, plan.name)
        self._baseline = self._raw_inputs()
        self._refresh_library(self._s("replaced" if existing is not None else "saved", name=plan.name),
                              select=plan.id)

    def _open_selected(self, *_: object) -> None:
        plan = self._selected_plan()
        if plan is None:
            return
        if self._raw_inputs() != self._baseline and not self._confirm(self._s("confirm_discard", name=plan.name)):
            return
        self._apply_inputs(plan.inputs)
        self._baseline = self._raw_inputs()
        self._loaded_plan = (plan.id, plan.name)
        self.calculate()   # never show stored results: recalculate with the current engine
        self._library_status.setText(self._s("opened" if self._result is not None else "opened_invalid",
                                             name=plan.name))

    def _duplicate_selected(self, *_: object) -> None:
        plan = self._selected_plan()
        if plan is None:
            return
        name = self._ask_name(self._s("copy_name", name=plan.name)[:MAX_NAME])
        if name is None:
            return
        try:
            copy = self._store.duplicate(plan.id, name)
        except PlanStoreError as exc:
            self._refresh_library(self._error_text(exc.code))
            return
        self._refresh_library(self._s("duplicated", name=copy.name), select=copy.id)

    def _rename_selected(self, *_: object) -> None:
        plan = self._selected_plan()
        if plan is None:
            return
        name = self._ask_name(plan.name)
        if name is None:
            return
        try:
            renamed = self._store.rename(plan.id, name)
        except PlanStoreError as exc:
            self._refresh_library(self._error_text(exc.code))
            return
        if self._loaded_plan and self._loaded_plan[0] == plan.id:
            self._loaded_plan = (plan.id, renamed.name)
        self._refresh_library(self._s("renamed", name=renamed.name), select=plan.id)

    def _delete_selected(self, *_: object) -> None:
        plan = self._selected_plan()
        if plan is None or not self._confirm(self._s("confirm_delete", name=plan.name)):
            return
        try:
            self._store.delete(plan.id)
        except PlanStoreError as exc:
            self._refresh_library(self._error_text(exc.code))
            return
        if self._loaded_plan and self._loaded_plan[0] == plan.id:
            self._loaded_plan = None
        self._refresh_library(self._s("deleted", name=plan.name))

    def _recover_library(self, *_: object) -> None:
        if not self._confirm(self._s("confirm_recover")):
            return
        try:
            target = self._store.quarantine()
        except PlanStoreError as exc:
            self._refresh_library(self._error_text(exc.code))
            return
        self._refresh_library(self._s("recovered", file=target.name))

    # -- A/B comparison ----------------------------------------------------------
    def _input_text(self, key: str, inputs) -> str:
        value = inputs.get(key, self._defaults[key]).strip()
        combo = self._choices().get(key)
        if combo is not None and combo.findData(value) >= 0:
            return combo.itemText(combo.findData(value))
        return value or self._s("value_empty")

    def _input_label(self, key: str) -> str:
        if key in self._labels:
            return self._labels[key].text()
        return self._t("race_mode") if key == "race_mode" else self._t("nrg_status")

    def _drop_stale_compare(self, *_: object) -> None:
        """Clear the A/B table once its pair is no longer selected or either plan changed."""
        if self._compared is None:
            return
        ids = (self._compare_a.currentData(), self._compare_b.currentData())
        if tuple(self._compared) != ids or any(
                self._plan_versions.get(plan_id) != version for plan_id, version in self._compared.items()):
            self._compared = None
            self._compare_table.setRowCount(0)
            self._compare_note.setText("")

    def _compare_plans(self, *_: object) -> None:
        self._compared = None
        self._compare_table.setRowCount(0)
        ids = (self._compare_a.currentData(), self._compare_b.currentData())
        if None in ids:
            self._compare_note.setText(self._s("compare_need_two"))
            return
        if ids[0] == ids[1]:
            self._compare_note.setText(self._s("compare_same"))
            return
        try:
            plans = [self._store.get(plan_id) for plan_id in ids]
        except PlanStoreError as exc:
            self._compare_note.setText(self._error_text(exc.code))
            return
        views = []
        for plan in plans:
            try:  # recalculated now; nothing stored is trusted as a result
                views.append(build_view({**self._defaults, **plan.inputs}))
            except FormInputError:
                self._compare_note.setText(self._s("compare_failed", name=plan.name))
                return
        # UX-04: same temporary step-7 parameters for both, each plan with its own pace.
        sims = []
        sim_extra = {k: v for k, v in self._sim_raw().items() if k not in self._defaults}
        for plan, view in zip(plans, views):
            try:
                sims.append(build_simulation({**self._defaults, **plan.inputs, **sim_extra}, view,
                                             with_sensitivity=False))
            except FormInputError:
                sims = []
                break
        self._compared_with_sim = bool(sims)
        rows = compare_views(*views, *(sims or (None, None)))
        self._compare_table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            self._fill(self._compare_table, index, (self._s(row.key), row.a, row.b, row.delta))
            if row.delta:
                for column in range(4):
                    cell = self._compare_table.item(index, column)
                    font = cell.font()
                    font.setBold(True)
                    cell.setFont(font)
        a, b = (plan.inputs for plan in plans)
        items = [self._s("compare_input_item", field=self._input_label(key),
                         a=self._input_text(key, a), b=self._input_text(key, b))
                 for key in differing_inputs({**self._defaults, **a}, {**self._defaults, **b})]
        self._compare_note.setText("\n".join((
            self._s("compare_status", a=self._t(views[0].status_key), b=self._t(views[1].status_key)),
            self._s("compare_inputs", items="; ".join(items)) if items else self._s("compare_inputs_none"),
            self._s("compare_sim_used" if sims else "compare_sim_missing"),
        )))
        self._compared = {plan.id: (plan.name, dict(plan.inputs)) for plan in plans}

    # -- calculation ------------------------------------------------------------
    def calculate(self) -> None:
        self._clear_results()
        for entry in self._fields.values():
            self._mark_invalid(entry, False)
        try:
            result = build_view(self._raw_inputs())
        except FormInputError as exc:
            message = self._t(exc.code)
            entry = self._fields.get(exc.field or "")
            if entry is not None:
                self._mark_invalid(entry, True)
                entry.setFocus()
                message = self._s("field_error", message=message, field=self._labels[exc.field].text())
            self._status.setText(message)
            return
        # Sin log; los inputs solo se persisten con la acción explícita «Guardar plan».
        self._result = result
        self._status.setText(self._t(result.status_key))
        self._refresh_advanced_notice()
        self._render_summary(result)
        self._scenario_table.setRowCount(len(result.scenarios))
        for row, scenario in enumerate(result.scenarios):
            self._fill(self._scenario_table, row, (
                self._t(scenario.name), format_quantity(scenario.fuel_l_per_lap),
                str(scenario.max_stint_laps) if scenario.max_stint_laps is not None else self._t("infeasible"),
                str(scenario.pit_stops) if scenario.pit_stops is not None else self._t("infeasible"),
            ))
        self._warnings.setText("\n".join("• " + self._t(key) for key in result.warnings))
        self._render_windows(result)
        self._render_stints()

    def _render_summary(self, result: StrategyView) -> None:
        source_text = {key: self._s("source_" + key) for key in ("manual", "measured", "estimated")}
        lap_text = source_text[result.lap_source] if result.average_lap_s is not None else self._s("lap_absent")
        headline = [self._s("plan_for", circuit=result.circuit)] if result.circuit else []
        headline.append(self._s("provenance", fuel=source_text[result.fuel_source], lap=lap_text))
        self._summary.setText("\n".join(headline))
        reserve = self._raw_float("fuel_reserve_l")
        extra = result.total_budgeted_laps - self._race_laps_from(result)
        laps_note = self._s("card_laps_estimated") if result.estimated_from_duration else ""
        if extra > 0:
            laps_note = " · ".join(p for p in (laps_note, self._s("card_laps_note", extra=extra)) if p)
        self._set_card("laps", str(result.total_budgeted_laps), laps_note)
        self._set_card("fuel_total", format_quantity(result.total_fuel_needed_l, "L"),
                       self._s("card_fuel_total_note", burn=format_quantity(result.min_fuel_l, "L"),
                               reserve=format_quantity(reserve, "L")))
        stops = result.options[0][1][-1].number - 1 if result.options and result.options[0][1] else 0
        self._set_card("stops", str(stops), self._s("card_stops_note"))
        limiting = ", ".join(self._t(key) for key in result.limiting_keys)
        autonomy_note = [self._s("card_limited", what=limiting)]
        if result.average_lap_s is not None:
            autonomy_note.insert(0, self._s("card_autonomy_time",
                                            time=_duration(result.max_stint_laps * result.average_lap_s)))
        autonomy_note += [self._s("range_line", what=self._t(name), laps=laps)
                          for name, laps in result.resource_ranges]
        self._set_card("autonomy", self._s("card_autonomy_value", laps=result.max_stint_laps),
                       "\n".join(autonomy_note))

    def _race_laps_from(self, result: StrategyView) -> int:
        """Race laps without the equivalent margin laps (formation + extra)."""
        extra = sum(int(self._fields[k].text()) for k in ("formation_laps", "safety_laps")
                    if self._fields[k].text().strip().isdigit())
        return result.total_budgeted_laps - extra

    def _raw_float(self, name: str) -> float:
        try:
            return float(self._fields[name].text().strip().replace(",", ".") or 0)
        except ValueError:
            return 0.0

    def _set_card(self, key: str, value: str, note: str) -> None:
        _, value_label, note_label = self._cards[key]
        value_label.setText(value)
        note_label.setText(note)

    def _render_windows(self, result: StrategyView) -> None:
        self._windows_table.setRowCount(len(result.pit_windows))
        for row, (stop, earliest, latest) in enumerate(result.pit_windows):
            self._fill(self._windows_table, row, (str(stop), str(earliest), str(latest)))
        self._windows_note.setText(self._s("windows_rule", laps=result.max_stint_laps)
                                   if result.pit_windows else self._s("windows_none"))

    @staticmethod
    def _fill(table: QTableWidget, row: int, entries: tuple[str, ...]) -> None:
        for column, entry in enumerate(entries):
            cell = QTableWidgetItem(entry)
            cell.setToolTip(entry)
            table.setItem(row, column, cell)

    def _render_stints(self, *_: object) -> None:
        self._stint_table.setRowCount(0)
        self._stint_notice.setText("")
        self._tyre_plan.setText("")
        self._cautions.setText("")
        if self._result is None:
            return
        result = self._result
        selected = str(self._options.currentData())
        steps = dict(result.fuel_steps).get(selected, ())
        changes = dict(result.tyre_changes).get(selected, ())
        for name, stints in result.options:
            if name != selected:
                continue
            visible = stints[:self.MAX_VISIBLE_STINTS]
            self._stint_table.setRowCount(len(visible))
            if len(stints) > len(visible):
                self._stint_notice.setText(self._t("display_limited").format(
                    shown=len(visible), total=len(stints)))
            limit_given = bool(self._fields["tyre_stint_limit_laps"].text().strip())
            for row, stint in enumerate(visible):
                added = steps[row][2] if row < len(steps) else None
                if stint.number == 1:
                    tyres = self._s("tyres_new")
                elif not limit_given:
                    tyres = "—"
                else:
                    tyres = self._s("tyres_change" if stint.number - 1 in changes else "tyres_keep")
                duration = ("—" if result.average_lap_s is None
                            else _duration(stint.laps * result.average_lap_s))
                self._fill(self._stint_table, row, (
                    str(stint.number), str(stint.start), str(stint.end), str(stint.laps),
                    format_quantity(stint.fuel_l),
                    "—" if stint.nrg_pct is None else format_quantity(stint.nrg_pct),
                    self._t("yes" if stint.pit_after else "no"),
                    "—" if added is None else format_quantity(added),
                    tyres, duration,
                ))
            if stints:
                self._set_card("start_fuel", format_quantity(stints[0].fuel_l, "L"),
                               self._s("card_start_fuel_note", laps=stints[0].laps))
            break
        if self._fields["tyre_stint_limit_laps"].text().strip():
            self._tyre_plan.setText(self._s("tyre_plan", sets=len(changes) + 1,
                                            stops=", ".join(map(str, changes)))
                                    if changes else self._s("tyre_plan_single"))
        else:
            self._tyre_plan.setText(self._s("tyre_plan_none"))
        self._render_sim_plan()   # the simulation follows the distribution shown
        cautions = list(dict(result.guide_warnings).get(selected, ()))
        if result.fuel_source != "measured":
            cautions.insert(0, "source_estimated_caution" if result.fuel_source == "estimated"
                            else "source_manual_caution")
        self._cautions.setText("\n".join("• " + self._s(key) for key in cautions))
        self._cautions_heading.setVisible(bool(cautions))

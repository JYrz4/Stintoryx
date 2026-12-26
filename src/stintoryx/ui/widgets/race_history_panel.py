"""Manual offline session journal and real LMU session catalog.

DATA-02I:
- Incorporates real LMU DuckDB recordings via file dialogs, folder selection, or _real_samples.
- Strict read-only access without whole-disk searching.
- Extracts native LMU metadata without conjecturing or soliciting manual inputs.
- Handles missing, corrupt, and incompatible DuckDB files with explicit status chips.
- Inspects saved .svm setup files via stintoryx.setups.race_engineer.read_setup, evaluates metadata conflicts,
  and strictly tags relations as manual user associations (never verified track setup).
- Reorganizes layout: Real LMU recordings first, laps second, SVM link third, comparison fourth,
  and manual journal in a secondary collapsible section.
"""
from datetime import datetime, timezone
import os
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
    QScrollArea, QLayout, QLabel, QLineEdit, QPushButton, QComboBox,
    QSpinBox, QDoubleSpinBox, QCheckBox, QTextBrowser, QTableWidget, QTableWidgetItem, QHeaderView,
    QFileDialog, QMessageBox, QGridLayout, QFrame, QBoxLayout, QStackedWidget, QButtonGroup, QSplitter)

from stintoryx.sessions.race_catalog import (
    RealSessionInfo,
    SvmAssociation,
    collect_catalog_paths,
    inspect_svm_file,
    tier_label,
)
from stintoryx.sessions import HistoryError, Identity, Session, LapRecord, Note, new_id
from stintoryx.sessions.reports import summarize_session
from stintoryx.driving.lap_variability import analyze_lap_variability
from stintoryx.ui.i18n import tr, current_language
from stintoryx.ui.widgets.race_catalog_worker import CatalogReader
from stintoryx.ui.widgets.race_compare_panel import RaceComparePanel
from stintoryx.ui.widgets.race_event_nav import retheme_lab_styles


def text_label(text=""):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    return label


def read_only_table(keys):
    table = QTableWidget(0, len(keys))
    table.setHorizontalHeaderLabels([tr(key) for key in keys])
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
    table.horizontalHeader().setStretchLastSection(True)
    table.setMinimumHeight(120)
    return table


class RaceHistoryPanel(QWidget):
    analyze_requested = Signal(str)
    catalog_changed = Signal(object)  # list[RealSessionInfo] after each confirmed load

    new_sessions_detected = Signal(object)  # D2: list[RealSessionInfo] that appeared in watched folders
    lmu_install_changed = Signal()  # FILES-01: the user located LMU by hand
    lmu_folders = None              # FILES-01: stintoryx.core.lmu_paths.LmuFolders (set_lmu_folders)

    def __init__(self, store, parent=None, samples_dir: Optional[Path] = None,
                 index_path: Optional[Path] = None, settings=None, memory_path: Optional[Path] = None):
        super().__init__(parent)
        self.store = store
        # RACE-ENGINEER-03: automatic setup association + driver memory (None: feature off).
        self._memory_path = Path(memory_path) if memory_path else None
        self._setup_cache: Dict[str, tuple] = {}
        self._setup_paths: Dict[str, Path] = {}
        self._memory_groups = None
        self._memory_version = None
        self._samples_dir = samples_dir
        # D2: catalog = explicit selection (files/folder chosen now) + authorized watched folders.
        self._scan_sessions: List[RealSessionInfo] = []
        self._watched_sessions: List[RealSessionInfo] = []
        self._new_session_paths: List[str] = []
        self._index_path = index_path
        self._watcher = None
        self._custom_folder: Optional[Path] = None
        self._custom_files: List[Path] = []
        self._svm_path: Optional[Path] = None
        self._associated_svm: Optional[SvmAssociation] = None

        self._session_id = None
        self._real_sessions: List[RealSessionInfo] = []
        self._selected_real_session: Optional[RealSessionInfo] = None
        # RE-UX-02 A: DuckDB is read in a separate read-only process, never in the Qt thread.
        self._reader = CatalogReader(self)
        self._reader.progress.connect(self._on_catalog_progress)
        self._reader.finished.connect(self._on_catalog_loaded)
        self._reader.failed.connect(self._on_catalog_failed)
        self._reader.cancelled.connect(self._on_catalog_cancelled)
        self._catalog_request = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)
        # RE-UX-02 C: Catalogue and Compare A/B share one catalog; the shell's RaceNavButton style.
        subnav = QHBoxLayout()
        subnav.setContentsMargins(0, 0, 0, 0)
        self._subnav = QButtonGroup(self)
        from stintoryx.ui.widgets.race_stint_texts import text as stint_text
        from stintoryx.ui.widgets.race_live_texts import text as live_text
        from stintoryx.ui.widgets.race_analysis_texts import text as analysis_text
        labels = (tr("race_catalog.nav_catalog"), tr("race_catalog.nav_compare"), stint_text("nav_results"),
                  live_text("racelog.nav"), analysis_text("nav"))
        for index, label in enumerate(labels):   # STINT-01: + LMU session results
            button = QPushButton(label)
            button.setObjectName("RaceNavButton")
            button.setCheckable(True)
            button.setAccessibleName(label)
            self._subnav.addButton(button, index)
            subnav.addWidget(button)
        subnav.addStretch(1)
        root.addLayout(subnav)
        self._views = QStackedWidget()
        self._subnav.idClicked.connect(self._views.setCurrentIndex)
        self._views.currentChanged.connect(lambda i: self._subnav.button(i).setChecked(True))
        root.addWidget(self._views, 1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        content.setObjectName("StintoryxScrollContent")
        scroll.viewport().setObjectName("StintoryxScrollViewport")
        scroll.setWidget(content)
        content.setAutoFillBackground(False)
        self._views.addWidget(scroll)
        self.compare_panel = RaceComparePanel()
        self._views.addWidget(self.compare_panel)
        from stintoryx.ui.widgets.race_results_panel import RaceResultsPanel
        self.results_panel = RaceResultsPanel()      # STINT-01: read when first shown
        self._views.addWidget(self.results_panel)
        from stintoryx.ui.widgets.race_log_panel import RaceLogPanel
        self.log_panel = RaceLogPanel()              # RACE-LOG-01: read when first shown
        self._views.addWidget(self.log_panel)
        from stintoryx.ui.widgets.race_analysis_panel import RaceAnalysisPanel
        self.analysis_panel = RaceAnalysisPanel()    # RACE-LOG-02: read when first shown
        self.analysis_panel.recordings = self._recordings_for_analysis
        self.analysis_panel.catalog_sessions = lambda: list(getattr(self, '_real_sessions', None) or ())   # RACE-DATA-01
        self._views.addWidget(self.analysis_panel)
        self._subnav.button(0).setChecked(True)
        self.catalog_changed.connect(self.compare_panel.set_sessions)
        self.catalog_changed.connect(self.analysis_panel.relink)          # RACE-DATA-01

        self._area = QVBoxLayout(content)
        self._area.setSizeConstraint(QLayout.SetMinimumSize)
        self._area.setSpacing(12)
        self._area.setContentsMargins(16, 16, 16, 16)

        # =========================================================================
        # SECCIÓN 1: CATÁLOGO DE SESIONES REALES LMU
        # =========================================================================
        # RE-UX-UNIFY-02: compact catalog header. Same widgets and actions, fewer rows:
        # title + LMU status / source toolbar / filter + actions / status + counts / table / watched folders.
        sec1_header = QHBoxLayout()
        real_title = QLabel(tr("race_catalog.heading"))
        real_title.setObjectName("SectionHeading")
        real_title.setStyleSheet("font-size: 14px; font-weight: bold; color: #38bdf8;")
        real_title.setToolTip(tr("race_catalog.sessions_subtitle"))
        real_title.setWordWrap(True)
        sec1_header.addWidget(real_title)

        real_badge = QLabel(f"[{tr('race_catalog.badge_readonly')}]")
        real_badge.setStyleSheet(
            "font-size: 11px; font-weight: bold; color: #0284c7; background: #0c4a6e; "
            "padding: 2px 8px; border-radius: 4px; border: 1px solid #0369a1;"
        )
        real_badge.setToolTip(tr("race_catalog.sessions_subtitle"))
        sec1_header.addWidget(real_badge)
        # FILES-01: one-click access to the detected LMU recordings, with a manual fallback.
        self._lmu_status = text_label("")
        self._lmu_status.setObjectName("RaceLmuStatus")
        self._lmu_status.setStyleSheet("font-size: 11px; color: #94a3b8;")
        sec1_header.addStretch(1)
        self._area.addLayout(sec1_header)
        self._area.addWidget(self._lmu_status)

        btn_style = (
            "QPushButton { background: #1e293b; color: #e2e8f0; font-size: 11px; "
            "border: 1px solid #334155; border-radius: 4px; padding: 4px 10px; min-height: 26px; }"
            "QPushButton:hover { background: #334155; }"
        )
        toolbar = QGridLayout()   # reflowed with the width (see _reflow_flows)
        toolbar.setSpacing(6)
        self._btn_lmu_recordings = QPushButton(tr("race_catalog.lmu_open_recordings"))
        self._btn_lmu_recordings.clicked.connect(self.open_lmu_recordings)
        self._btn_add_files = QPushButton(tr("race_catalog.btn_add_files"))
        self._btn_add_files.clicked.connect(self._choose_files)
        self._btn_choose_folder = QPushButton(tr("race_catalog.btn_choose_folder"))
        self._btn_choose_folder.clicked.connect(self._choose_folder)
        self._btn_refresh_real = QPushButton(tr("race_history.refresh"))
        self._btn_refresh_real.clicked.connect(self._refresh_real_catalog)
        self._btn_clear_catalog = QPushButton(tr("race_catalog.btn_clear_catalog"))
        self._btn_clear_catalog.clicked.connect(self._clear_catalog)
        self._btn_lmu_locate = QPushButton(tr("race_catalog.lmu_locate"))
        self._btn_lmu_locate.clicked.connect(self._locate_lmu)
        self._watch_toggle = QPushButton(tr("race_catalog.watch_heading"))
        self._watch_toggle.setCheckable(True)
        self._watch_toggle.setAccessibleName(tr("race_catalog.watch_heading"))
        tools = [self._btn_lmu_recordings, self._btn_add_files, self._btn_choose_folder,
                 self._btn_refresh_real, self._btn_clear_catalog, self._btn_lmu_locate, self._watch_toggle]
        for button in tools:
            button.setStyleSheet(btn_style)
        self._flows = [(toolbar, tools, [0])]
        self._area.addLayout(toolbar)
        self._update_lmu_status()

        filter_row = QHBoxLayout()
        filter_row.setSpacing(6)
        # RE-UX-UNIFY-01: one text filter over the catalog (car, circuit, date, type, status).
        self._catalog_filter = QLineEdit()
        self._catalog_filter.setPlaceholderText(tr("race_nav.filter"))
        self._catalog_filter.setAccessibleName(tr("race_nav.filter"))
        self._catalog_filter.setClearButtonEnabled(True)
        self._catalog_filter.textChanged.connect(self._apply_filter)
        # RACE-CONTEXT-03: the Base setup's car on its circuit first; the whole catalogue is one deliberate choice away
        self._base_scope = QComboBox()
        self._base_scope.addItem(tr("race_nav.scope_base"), 'base')
        self._base_scope.addItem(tr("race_nav.scope_all"), 'all')
        self._base_scope.setAccessibleName(tr("race_nav.scope_base"))
        self._base_scope.currentIndexChanged.connect(self._apply_filter)
        self._base_scope.hide()
        self._base_ctx = None                       # (Base name, {sha}) from the Coach's survey, or None
        filter_row.addWidget(self._base_scope)
        filter_row.addWidget(self._catalog_filter, 1)
        self._btn_analyze_session = QPushButton(tr("race_catalog.btn_analyze_session"))
        # House primary action: theme QSS picks a readable text colour for each accent.
        self._btn_analyze_session.setObjectName('AccentButton')
        self._btn_analyze_session.setToolTip(tr("race_catalog.btn_analyze_tip"))
        self._btn_analyze_session.setEnabled(False)
        self._btn_analyze_session.clicked.connect(self._on_analyze_session)
        filter_row.addWidget(self._btn_analyze_session)
        self._btn_compare_session = QPushButton(tr("race_catalog.btn_compare_session"))
        self._btn_compare_session.setEnabled(False)
        self._btn_compare_session.clicked.connect(self.open_compare)
        filter_row.addWidget(self._btn_compare_session)
        self._area.addLayout(filter_row)
        self._base_note = text_label("")
        self._base_note.hide()
        self._area.addWidget(self._base_note)

        # Load state (progress, error, cancellation, retry) and the counts, on one line.
        status_row = QHBoxLayout()
        self._catalog_status = text_label(tr("race_catalog.load_idle"))
        self._catalog_status.setObjectName("RaceCatalogStatus")
        status_row.addWidget(self._catalog_status, 1)
        self._btn_cancel_scan = QPushButton(tr("race_catalog.load_cancel"))
        self._btn_cancel_scan.clicked.connect(self._reader.cancel)
        self._btn_cancel_scan.hide()
        status_row.addWidget(self._btn_cancel_scan)
        self._btn_retry_scan = QPushButton(tr("race_catalog.load_retry"))
        self._btn_retry_scan.clicked.connect(self._refresh_real_catalog)
        self._btn_retry_scan.hide()
        status_row.addWidget(self._btn_retry_scan)
        self._area.addLayout(status_row)
        # Catalogue indicators: counts of what the reader accredited, nothing estimated.
        self._kpi = {}
        kpis, chips = QGridLayout(), []
        kpis.setSpacing(6)
        for key in ("files", "ready", "complete", "partial"):
            chip = QWidget()
            pair = QHBoxLayout(chip)
            pair.setContentsMargins(0, 0, 12, 0)
            label = QLabel(tr(f"race_catalog.kpi_{key}").upper())
            label.setObjectName("CardLabel")
            value = QLabel("0")
            value.setObjectName("CardValue")
            pair.addWidget(label)
            pair.addWidget(value)
            pair.addStretch(1)
            chips.append(chip)
            self._kpi[key] = value
        self._flows.append((kpis, chips, [0]))
        self._area.addLayout(kpis)
        self._reflow_flows()

        # D2: new recordings in watched folders are announced here, always visible.
        new_row = QHBoxLayout()
        self._new_sessions_label = text_label("")
        self._new_sessions_label.setObjectName("RaceCatalogNewSessions")
        new_row.addWidget(self._new_sessions_label, 1)
        self._btn_show_new = QPushButton(tr("race_catalog.watch_show"))
        self._btn_show_new.clicked.connect(self._show_new_sessions)
        new_row.addWidget(self._btn_show_new)
        self._btn_dismiss_new = QPushButton(tr("race_catalog.watch_dismiss"))
        self._btn_dismiss_new.clicked.connect(self._dismiss_new_sessions)
        new_row.addWidget(self._btn_dismiss_new)
        self._area.addLayout(new_row)
        self._set_new_sessions([])

        # D2: folders the user authorized for automatic, incremental indexing (no recursion);
        # folded behind the toolbar toggle, placed under the table.
        self._watch_box = QFrame()
        self._watch_box.setObjectName("RaceCatalogWatch")
        watch = QVBoxLayout(self._watch_box)
        watch.setContentsMargins(0, 0, 0, 0)
        watch.setSpacing(6)
        watch_hint = text_label(tr("race_catalog.watch_hint"))
        watch_hint.setStyleSheet("font-size: 11px; color: #94a3b8;")
        watch.addWidget(watch_hint)
        watch_row = QHBoxLayout()
        self._watch_folders = QComboBox()
        self._watch_folders.setObjectName("RaceCatalogWatchFolders")
        self._watch_folders.setAccessibleName(tr("race_catalog.watch_heading"))
        self._watch_folders.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._watch_folders.setMinimumContentsLength(12)
        watch_row.addWidget(self._watch_folders, 1)
        self._btn_watch_add = QPushButton(tr("race_catalog.watch_add"))
        self._btn_watch_add.clicked.connect(self._authorize_folder)
        watch_row.addWidget(self._btn_watch_add)
        self._btn_watch_remove = QPushButton(tr("race_catalog.watch_remove"))
        self._btn_watch_remove.clicked.connect(self._remove_watched_folder)
        watch_row.addWidget(self._btn_watch_remove)
        watch.addLayout(watch_row)
        self._watch_status = text_label("")
        self._watch_status.setObjectName("RaceCatalogWatchStatus")
        watch.addWidget(self._watch_status)
        self._watch_box.setVisible(index_path is not None and settings is not None)
        self._watch_toggle.setVisible(index_path is not None and settings is not None)
        self._watch_body = (watch_hint, self._watch_folders, self._btn_watch_add, self._btn_watch_remove)
        self._watch_toggle.toggled.connect(lambda on: [w.setVisible(on) for w in self._watch_body])
        for widget in self._watch_body:
            widget.setVisible(False)

        # Tabla de grabaciones DuckDB detectadas
        self._real_sessions_table = read_only_table((
            "race_catalog.col_session_date",
            "race_catalog.col_circuit",
            "race_catalog.col_layout",
            "race_catalog.col_car",
            "race_catalog.col_class",
            "race_catalog.col_session_type",
            "race_catalog.col_gps_duration",
            "race_catalog.col_complete_laps",
            "race_catalog.col_partial_laps",
            "race_catalog.col_status",
        ))
        self._real_sessions_table.setMinimumHeight(220)   # RE-UX-UNIFY-02: the catalog gets the height
        self._real_sessions_table.setMaximumHeight(520)
        self._real_sessions_table.itemSelectionChanged.connect(self._on_real_session_selected)
        self._real_sessions_table.itemDoubleClicked.connect(lambda item: self._on_analyze_session())
        self._area.addWidget(self._real_sessions_table)
        self._area.addWidget(self._watch_box)

        # =========================================================================
        # SECCIÓN 2: DETALLE DE VUELTAS Y TELEMETRÍA DE LA SESIÓN SELECCIONADA
        # =========================================================================
        self._detail = QBoxLayout(QBoxLayout.TopToBottom)
        self._detail.setSpacing(12)
        laps_column = QVBoxLayout()
        self._real_laps_heading = QLabel(tr("race_catalog.laps_heading"))
        self._real_laps_heading.setWordWrap(True)
        self._real_laps_heading.setStyleSheet("font-size: 12px; font-weight: bold; color: #cbd5e1; margin-top: 4px;")
        laps_column.addWidget(self._real_laps_heading)

        self._real_laps_table = read_only_table((
            "race_catalog.col_lap_no",
            "race_catalog.col_lap_type",
            "race_catalog.col_lap_dur",
            "race_catalog.col_lap_dist",
            "race_catalog.col_lap_start_end",
            "race_catalog.col_lap_verification",
        ))
        self._real_laps_table.setMinimumHeight(110)
        self._real_laps_table.setMaximumHeight(220)
        laps_column.addWidget(self._real_laps_table)
        self._detail.addLayout(laps_column, 3)

        # =========================================================================
        # SECCIÓN 3: RELACIÓN CON REGLAJES GUARDADOS (.svm)
        # =========================================================================
        svm_box = QWidget()
        svm_box.setObjectName("SvmAssociationBox")
        svm_box.setStyleSheet(
            "QWidget#SvmAssociationBox { background: #0b0e14; border: 1px solid #1f2738; border-radius: 6px; }"
        )
        svm_layout = QVBoxLayout(svm_box)
        svm_layout.setContentsMargins(12, 10, 12, 10)
        svm_layout.setSpacing(8)

        svm_top = QHBoxLayout()
        svm_title = QLabel(tr("race_catalog.svm_heading"))
        svm_title.setStyleSheet("font-size: 13px; font-weight: bold; color: #38bdf8;")
        svm_title.setWordWrap(True)
        svm_layout.addWidget(svm_title)
        # RACE-ENGINEER-03: what the recording itself says about its setup, and the driver's memory.
        self._auto_setup = text_label("")
        self._auto_setup.setObjectName("RaceSetupAuto")
        self._auto_setup.setStyleSheet("font-size: 11px; color: #e2e8f0; padding: 4px;")
        svm_layout.addWidget(self._auto_setup)
        self._memory_label = text_label("")
        self._memory_label.setObjectName("RaceSetupMemory")
        self._memory_label.setStyleSheet("font-size: 11px; color: #cbd5e1; padding: 4px;")
        svm_layout.addWidget(self._memory_label)
        marks = QHBoxLayout()
        self._mark_favorite = QCheckBox(tr("race_memory.favorite"))
        self._mark_validated = QCheckBox(tr("race_memory.validated"))
        self._mark_objective = QComboBox()
        self._mark_objective.setAccessibleName(tr("race_memory.objective"))
        for key, value in (("race_memory.obj_none", None), ("race_memory.obj_qualifying", "qualifying"),
                           ("race_memory.obj_race", "race")):
            self._mark_objective.addItem(tr(key), value)
        self._mark_favorite.toggled.connect(lambda on: self._save_mark(favorite=on))
        self._mark_validated.toggled.connect(lambda on: self._save_mark(validated=on))
        self._mark_objective.activated.connect(
            lambda _: self._save_mark(objective=self._mark_objective.currentData()))
        marks.addWidget(self._mark_favorite)
        marks.addWidget(self._mark_validated)
        marks.addWidget(QLabel(tr("race_memory.objective")))
        marks.addWidget(self._mark_objective)
        marks.addStretch(1)
        self._marks_row = QWidget()
        self._marks_row.setLayout(marks)
        svm_layout.addWidget(self._marks_row)
        self._marks_row.setVisible(False)
        # RACE-ENGINEER-04: guided development of this car's setup on this track (own scroll).
        self._development = QTextBrowser()
        self._development.setObjectName("RaceSetupDevelopment")
        self._development.setOpenLinks(False)
        self._development.setMinimumHeight(220)
        self._development.setAccessibleName(tr("race_dev.heading"))
        svm_layout.addWidget(self._development)
        self._development.setVisible(False)


        self._btn_select_svm = QPushButton(tr("race_catalog.btn_select_svm"))
        self._btn_select_svm.setStyleSheet(btn_style)
        self._btn_select_svm.clicked.connect(self._choose_svm)
        svm_top.addWidget(self._btn_select_svm)

        self._btn_clear_svm = QPushButton(tr("race_catalog.btn_clear_svm"))
        self._btn_clear_svm.setStyleSheet(btn_style)
        self._btn_clear_svm.setEnabled(False)
        self._btn_clear_svm.clicked.connect(self._clear_svm)
        svm_top.addWidget(self._btn_clear_svm)
        svm_top.addStretch()
        svm_layout.addLayout(svm_top)

        svm_tags = QHBoxLayout()
        tag_manual = QLabel(f"[{tr('race_catalog.svm_tag_manual')}]")
        tag_manual.setStyleSheet(
            "font-size: 10px; font-weight: bold; color: #fbbf24; background: #451a03; "
            "padding: 2px 6px; border-radius: 4px; border: 1px solid #78350f;"
        )
        svm_tags.addWidget(tag_manual)

        tag_unverified = QLabel(f"[{tr('race_catalog.svm_tag_unverified')}]")
        tag_unverified.setStyleSheet(
            "font-size: 10px; font-weight: bold; color: #94a3b8; background: #0f172a; "
            "padding: 2px 6px; border-radius: 4px; border: 1px solid #334155;"
        )
        svm_tags.addWidget(tag_unverified)

        self._svm_relation_tag = QLabel("")
        self._svm_relation_tag.setVisible(False)
        svm_tags.addWidget(self._svm_relation_tag)

        for tag in (tag_manual, tag_unverified, self._svm_relation_tag):
            tag.setWordWrap(True)  # long provenance tags wrap instead of widening the panel
        svm_tags.addStretch()
        svm_layout.addLayout(svm_tags)

        self._svm_details_label = text_label(tr("race_catalog.svm_none"))
        self._svm_details_label.setStyleSheet("font-size: 11px; color: #94a3b8; padding: 4px;")
        svm_layout.addWidget(self._svm_details_label)

        svm_notice = text_label(tr("race_catalog.svm_notice"))
        svm_notice.setStyleSheet("font-size: 10px; color: #64748b; font-style: italic;")
        svm_layout.addWidget(svm_notice)

        self._detail.addWidget(svm_box, 2)
        self.setup_box = svm_box   # RE-UX-UNIFY-01: shown under Ingeniero by RaceEngineerView
        self._area.addLayout(self._detail)

        # =========================================================================
        # SECCIÓN 5: CUADERNO DE SESIONES MANUALES (PLEGABLE)
        # =========================================================================
        sep = QWidget()
        sep.setFixedHeight(1)
        sep.setStyleSheet("background: #1f2738; margin: 8px 0;")
        self._area.addWidget(sep)

        self._manual_toggle_btn = QPushButton(tr("race_catalog.manual_journal_toggle_show"))
        self._manual_toggle_btn.setStyleSheet(
            "QPushButton { background: #1e293b; color: #cbd5e1; font-weight: bold; font-size: 12px; "
            "border: 1px solid #334155; border-radius: 4px; padding: 6px 12px; text-align: left; }"
            "QPushButton:hover { background: #334155; color: #ffffff; }"
        )
        self._manual_toggle_btn.clicked.connect(self._on_toggle_manual_journal)
        self._area.addWidget(self._manual_toggle_btn)

        self._manual_container = QWidget()
        self._manual_container.setVisible(False)
        manual_area = QVBoxLayout(self._manual_container)
        manual_area.setContentsMargins(0, 8, 0, 0)
        manual_area.setSpacing(10)

        manual_area.addWidget(text_label(tr("race_history.notice")))
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.WrapAllRows)
        self._car, self._track = QLineEdit(), QLineEdit()
        for field, key in ((self._car, "car"), (self._track, "track")):
            field.setMaxLength(180)
            field.setAccessibleName(tr(f"race_history.{key}"))
            form.addRow(tr(f"race_history.{key}"), field)
        self._kind = QComboBox()
        for key in ("test", "practice", "qualifying", "race", "unknown"):
            self._kind.addItem(tr(f"race_history.{key}"), key)
        form.addRow(tr("race_history.kind"), self._kind)
        manual_area.addLayout(form)
        create = QPushButton(tr("race_history.create"))
        create.clicked.connect(self.create_session)
        manual_area.addWidget(create)
        row = QHBoxLayout()
        self._sessions = QComboBox()
        self._sessions.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self._sessions.setMinimumContentsLength(12)
        self._sessions.currentIndexChanged.connect(self._select)
        row.addWidget(self._sessions, 1)
        refresh = QPushButton(tr("race_history.refresh"))
        refresh.clicked.connect(self.refresh)
        row.addWidget(refresh)
        manual_area.addLayout(row)
        self._status = text_label()
        self._summary = text_label()
        manual_area.addWidget(self._status)
        manual_area.addWidget(self._summary)
        lap = QFormLayout()
        lap.setRowWrapPolicy(QFormLayout.WrapAllRows)
        self._lap_number = QSpinBox()
        self._lap_number.setRange(1, 10000)
        self._lap_status = QComboBox()
        for key in ("unverified", "partial", "verified_complete"):
            self._lap_status.addItem(tr(f"race_history.{key}"), key)
        self._seconds = QDoubleSpinBox()
        self._seconds.setDecimals(3)
        self._seconds.setRange(0, 86400)
        self._seconds.setSuffix(" s")
        self._seconds.setEnabled(False)
        self._lap_status.currentIndexChanged.connect(
            lambda: self._seconds.setEnabled(self._lap_status.currentData() == "verified_complete"))
        for widget, key in ((self._lap_number,"lap"), (self._lap_status,"lap_state"), (self._seconds,"seconds")):
            widget.setAccessibleName(tr(f"race_history.{key}"))
            lap.addRow(tr(f"race_history.{key}"), widget)
        manual_area.addLayout(lap)
        self._add_lap = QPushButton(tr("race_history.add_lap"))
        self._add_lap.clicked.connect(self.add_lap)
        manual_area.addWidget(self._add_lap)
        self._laps = read_only_table(("race_history.lap", "race_history.lap_state", "race_history.seconds"))
        manual_area.addWidget(self._laps)
        manual_area.addWidget(text_label(tr("race_variability.heading")))
        self._variability = text_label()
        manual_area.addWidget(self._variability)
        self._note = QLineEdit()
        self._note.setMaxLength(2000)
        self._note.setPlaceholderText(tr("race_history.note"))
        self._note.setAccessibleName(tr("race_history.note"))
        manual_area.addWidget(self._note)
        self._add_note = QPushButton(tr("race_history.add_note"))
        self._add_note.clicked.connect(self.add_note)
        manual_area.addWidget(self._add_note)
        self._notes = read_only_table(("race_history.note",))
        manual_area.addWidget(self._notes)

        self._area.addWidget(self._manual_container)
        self._refresh_real_catalog()
        if index_path is not None and settings is not None:
            from stintoryx.ui.widgets.race_catalog_watcher import CatalogWatcher
            self._watcher = CatalogWatcher(settings, index_path, self)
            self._watcher.sessions_changed.connect(self._on_watched_sessions)
            self._watcher.new_sessions.connect(self._on_new_sessions)
            self._watcher.state_changed.connect(self._on_watch_state)
            self._sync_watch_folders()
            self._watcher.start()
        self.refresh()
        retheme_lab_styles(self)

    # -- D2: watched folders --------------------------------------------------
    def _sync_watch_folders(self):
        folders = self._watcher.folders() if self._watcher else []
        self._watch_folders.clear()
        for folder in folders:
            self._watch_folders.addItem(folder, folder)
        if not folders:
            self._watch_folders.addItem(tr("race_catalog.watch_none"), None)
        self._watch_folders.setEnabled(bool(folders))
        self._btn_watch_remove.setEnabled(bool(folders))
        if self._catalog_status.property('state') == 'idle':
            self._set_load_state('idle')

    # -- FILES-01: detected LMU folders -----------------------------------------
    def set_lmu_folders(self, lmu):
        self.lmu_folders = lmu
        self.results_panel.lmu_folders = lmu
        self.log_panel.lmu_folders = lmu
        self.analysis_panel.lmu_folders = lmu
        self._update_lmu_status()
        self._auto_watch_lmu()

    def _auto_watch_lmu(self):
        """RACE-ENGINEER-03: watch the detected LMU Telemetry folder once; a later removal is respected."""
        watcher = self._watcher
        install = self.lmu_folders.install() if self.lmu_folders is not None else None
        folder = install.folder("telemetry") if install else None
        if watcher is None or folder is None or watcher.settings.get("race_catalog_lmu_auto_watch"):
            return
        if self.authorize_folder(folder):
            try:
                watcher.settings.set("race_catalog_lmu_auto_watch", True)
            except Exception:   # not remembered: at worst it is offered again next start
                pass

    def _update_lmu_status(self):
        lmu = self.lmu_folders
        install = lmu.install() if lmu is not None else None
        telemetry = install.folder("telemetry") if install else None
        if install is None or install.root is None:
            missing = install is not None and install.manual_missing
            text = tr("race_catalog.lmu_manual_missing" if missing else "race_catalog.lmu_not_found")
        elif telemetry is None:
            text = tr("race_catalog.lmu_no_telemetry").format(path=install.root)
        else:
            text = tr("race_catalog.lmu_found").format(
                source=tr(f"race_catalog.lmu_source_{install.source}"), path=install.root,
                recordings=install.count("telemetry"), setups=install.count("setups"))
        self._lmu_status.setText(text)
        self._btn_lmu_recordings.setEnabled(telemetry is not None)
        self._btn_lmu_locate.setEnabled(lmu is not None)

    def open_lmu_recordings(self) -> bool:
        """Load the detected Telemetry folder into the catalog (same path as 'choose folder')."""
        lmu = self.lmu_folders
        install = lmu.install(refresh=True) if lmu is not None else None
        folder = install.folder("telemetry") if install else None
        self._update_lmu_status()
        if folder is None:
            return False
        if install.count("telemetry") == 0:
            self._lmu_status.setText(tr("race_catalog.lmu_empty").format(path=folder))
        self._custom_folder = folder.resolve()
        self._refresh_real_catalog()
        return True

    def _locate_lmu(self):
        if self.lmu_folders is None:
            return
        root = self.lmu_folders.install().root
        folder = QFileDialog.getExistingDirectory(self, tr("race_catalog.lmu_locate"), str(root or ""))
        if folder:
            self.locate_lmu(folder)

    def locate_lmu(self, folder) -> bool:
        if self.lmu_folders is None or not self.lmu_folders.choose_install(folder):
            self._lmu_status.setText(tr("race_catalog.lmu_invalid").format(path=folder))
            return False
        self._update_lmu_status()
        self.lmu_install_changed.emit()
        return True

    def _authorize_folder(self):
        from stintoryx.core.lmu_paths import dialog_dir
        folder = QFileDialog.getExistingDirectory(self, tr("race_catalog.watch_add"),
                                                  dialog_dir(self.lmu_folders, "telemetry"))
        if folder:
            self.authorize_folder(folder)

    def authorize_folder(self, folder) -> bool:
        """Authorize one folder for watching (explicit user action); False with a message on error."""
        from stintoryx.sessions.race_catalog_index import CatalogIndexError
        if self._watcher is None:
            return False
        try:
            self._watcher.add_folder(folder)
        except CatalogIndexError as exc:
            self._watch_status.setText(self._watch_error(exc.code))
            return False
        self._sync_watch_folders()
        return True

    def _remove_watched_folder(self):
        folder = self._watch_folders.currentData()
        if self._watcher is None or not folder:
            return
        from stintoryx.sessions.race_catalog_index import CatalogIndexError
        try:
            self._watcher.remove_folder(folder)
        except CatalogIndexError as exc:
            self._watch_status.setText(self._watch_error(exc.code))
        self._sync_watch_folders()

    @staticmethod
    def _watch_error(code):
        return {
            'folder_invalid': tr("race_catalog.watch_error_folder_invalid"),
            'folder_limit': tr("race_catalog.watch_error_folder_limit"),
            'settings_failed': tr("race_catalog.watch_error_settings_failed"),
        }.get(code, tr("race_catalog.watch_error_write_failed"))

    def _on_watch_state(self, state, details):
        details = details or {}
        text = {
            'idle': lambda: tr("race_catalog.watch_state_idle").format(files=details.get('files', 0)),
            'scanning': lambda: tr("race_catalog.watch_state_scanning").format(count=details.get('count', 0)),
            'pending': lambda: tr("race_catalog.watch_state_pending").format(count=details.get('count', 0)),
            'recovered': lambda: tr("race_catalog.watch_state_recovered").format(file=details.get('file', '')),
            'missing_folders': lambda: tr("race_catalog.watch_state_missing").format(
                folders=", ".join(details.get('folders', ()))),
        }.get(state, lambda: tr("race_catalog.watch_state_error"))()
        self._watch_status.setText(text)
        self._watch_status.setProperty('state', state)

    def _on_watched_sessions(self, sessions):
        self._watched_sessions = list(sessions or [])
        self._publish_catalog()

    def _on_new_sessions(self, sessions):
        known = set(self._new_session_paths)
        self._set_new_sessions(self._new_session_paths + [s.file_path for s in sessions if s.file_path not in known])
        self.new_sessions_detected.emit(list(sessions))

    def _set_new_sessions(self, paths):
        self._new_session_paths = list(paths)
        names = [Path(p).name for p in self._new_session_paths]
        self._new_sessions_label.setText(tr("race_catalog.watch_new").format(
            count=len(names), names=", ".join(names[:3]) + (" …" if len(names) > 3 else "")) if names else "")
        for widget in (self._new_sessions_label, self._btn_show_new, self._btn_dismiss_new):
            widget.setVisible(bool(names))

    def _show_new_sessions(self):
        """Select the newest announced recording in the catalog; loading/analysis stays manual."""
        for path in reversed(self._new_session_paths):
            match = next((s for s in self._real_sessions if s.file_path == path), None)
            if match is not None:
                self._views.setCurrentIndex(0)
                self._real_sessions_table.selectRow(self._real_sessions.index(match))
                break
        self._set_new_sessions([])

    def _dismiss_new_sessions(self):
        self._set_new_sessions([])

    def _publish_catalog(self):
        """Explicit selection first, then watched folders; one entry per file."""
        merged, seen = [], set()
        for session in self._scan_sessions + self._watched_sessions:
            key = os.path.normcase(session.file_path)
            if key not in seen:
                seen.add(key)
                merged.append(session)
        self._apply_catalog(merged)
        if self._catalog_status.property('state') == 'idle':
            self._set_load_state('idle')   # the idle text depends on the watched folders

    def _on_toggle_manual_journal(self):
        is_vis = self._manual_container.isVisible()
        self._manual_container.setVisible(not is_vis)
        key = "race_catalog.manual_journal_toggle_hide" if not is_vis else "race_catalog.manual_journal_toggle_show"
        self._manual_toggle_btn.setText(tr(key))

    def _choose_files(self):
        from stintoryx.core.lmu_paths import dialog_dir, remember
        paths, _ = QFileDialog.getOpenFileNames(
            self, tr("race_catalog.dialog_select_files"), dialog_dir(self.lmu_folders, "telemetry"),
            "DuckDB Telemetry (*.duckdb);;All Files (*.*)"
        )
        if paths:
            remember(self.lmu_folders, "telemetry", paths[0])
            for p in paths:
                resolved = Path(p).resolve()
                if resolved not in self._custom_files:
                    self._custom_files.append(resolved)
            self._refresh_real_catalog()

    def _choose_folder(self):
        from stintoryx.core.lmu_paths import dialog_dir, remember
        folder = QFileDialog.getExistingDirectory(
            self, tr("race_catalog.dialog_select_folder"), dialog_dir(self.lmu_folders, "telemetry")
        )
        if folder:
            remember(self.lmu_folders, "telemetry", folder)
            self._custom_folder = Path(folder).resolve()
            self._refresh_real_catalog()

    def _clear_catalog(self):
        self._reader.cancel(silent=True)
        self._custom_files.clear()
        self._custom_folder = None
        self._refresh_real_catalog()

    def _choose_svm(self):
        from stintoryx.core.lmu_paths import dialog_dir, remember
        path, _ = QFileDialog.getOpenFileName(
            self, tr("race_catalog.dialog_select_svm"), dialog_dir(self.lmu_folders, "setups"),
            "SVM Setup Files (*.svm);;All Files (*.*)"
        )
        if path:
            remember(self.lmu_folders, "setups", path)
            self.choose_svm(path)

    def choose_svm(self, path):
        """Link a .svm; with a recording selected it is also the driver's lasting correction."""
        self._svm_path = Path(path).resolve()
        self._update_svm_association()
        self._store_correction(self._svm_path)

    def _clear_svm(self):
        self._svm_path = None
        self._associated_svm = None
        self._update_svm_association()
        self._store_correction(None)

    # -- RACE-ENGINEER-03: automatic association, correction and memory ----------------------
    def _saved_setups(self):
        """Read-only scan of the LMU setups folder (+ a manually linked file); unchanged files are cached."""
        from stintoryx.setups.race_engineer import read_setup
        install = self.lmu_folders.install() if self.lmu_folders is not None else None
        folder = install.folder("setups") if install else None
        try:
            paths = sorted(folder.glob("*/*.svm"))[:400] if folder else []
        except OSError:
            paths = []
        if self._svm_path is not None and self._svm_path not in paths:
            paths.append(self._svm_path)
        setups, self._setup_paths = [], {}
        for path in paths:
            try:
                stat = path.stat()
                cached = self._setup_cache.get(str(path))
                if cached is None or cached[0] != (stat.st_mtime_ns, stat.st_size):
                    cached = ((stat.st_mtime_ns, stat.st_size), read_setup(path))
                    self._setup_cache[str(path)] = cached
                setups.append(cached[1])
                self._setup_paths[cached[1].digest] = path
            except (OSError, ValueError, UnicodeError):
                continue
        return setups

    def _store_correction(self, path):
        session = self._selected_real_session
        if self._memory_path is None or session is None or not session.file_sha256:
            return
        from stintoryx.setups.race_engineer import read_setup
        from stintoryx.setups.race_setup_memory import save_correction
        try:
            save_correction(session.file_sha256, read_setup(path) if path else None, self._memory_path)
        except (OSError, ValueError) as exc:
            self._auto_setup.setText(tr("race_memory.error_save").format(error=type(exc).__name__))
            return
        self._update_auto_setup()

    def _restore_correction(self):
        """A recording the driver corrected before shows that .svm again (the manual card below)."""
        if self._memory_path is None or self._selected_real_session is None:
            return
        from stintoryx.setups.race_setup_memory import load_memory
        memory, _ = load_memory(self._memory_path)
        fix = memory["corrections"].get(self._selected_real_session.file_sha256)
        self._saved_setups()
        path = self._setup_paths.get(fix["svm_sha"]) if fix else None
        self._svm_path = path
        self._update_svm_association()

    def _update_auto_setup(self):
        from stintoryx.setups import race_setup_memory as mem
        session = self._selected_real_session
        enabled = self._memory_path is not None and session is not None and session.data_status == 'VERIFIED_READY'
        self._marks_row.setVisible(False)
        self._development.setVisible(False)
        self._memory_version = None
        if not enabled:
            self._auto_setup.setText("")
            self._memory_label.setText("")
            return
        memory, error = mem.load_memory(self._memory_path)
        setups = self._saved_setups()
        assoc = mem.associate(session.car_setup, setups, memory["corrections"].get(session.file_sha256))
        lines = [self._association_text(assoc)]
        if error:
            lines.append(tr("race_memory.error_unreadable"))
        self._auto_setup.setText("\n".join(lines))
        if self._memory_groups is None:
            self._memory_groups = mem.build_memory(self._real_sessions, memory)
        group, version = mem.recall(session, self._memory_groups)
        if version is None:
            self._memory_label.setText("")
            return
        for v in group["versions"]:        # marks may have changed since the memory was built
            v["mark"] = dict(memory["marks"].get(v["id"], {}))
        self._memory_label.setText(self._memory_text(group, version))
        objective = version["mark"].get("objective") or "race"
        self._development.setHtml(self._development_html(group, objective, memory))
        self._development.setVisible(True)
        self._memory_version = version["id"]
        mark = version["mark"]
        for widget, value in ((self._mark_favorite, mark.get("favorite", False)),
                              (self._mark_validated, mark.get("validated", False))):
            widget.blockSignals(True)
            widget.setChecked(bool(value))
            widget.blockSignals(False)
        index = self._mark_objective.findData(mark.get("objective"))
        self._mark_objective.setCurrentIndex(max(0, index))
        self._marks_row.setVisible(error is None)

    @staticmethod
    def _diff_items(diffs, limit=6):
        from stintoryx.setups.race_setup_memory import label
        items = [f"{label(k)}: {svm or '?'} → {rec or '?'}" for k, svm, rec in diffs[:limit]]
        return "; ".join(items) + (" …" if len(diffs) > limit else "")

    def _association_text(self, assoc):
        status, setup, diff = assoc["status"], assoc["setup"], assoc["diff"]
        values = {"svm": setup.name if setup else "", "folder": setup.folder_track if setup else "",
                  "n": diff["compared"] if diff else 0, "k": len(diff["core"]) if diff else 0,
                  "diffs": self._diff_items(diff["core"]) if diff else "", "rivals": ", ".join(assoc["rivals"]),
                  "name": assoc.get("missing_name", "")}
        if status == "unknown" and setup is None:
            status = "unknown_none"
        if status == "manual" and not values["k"]:
            status = "manual_same"
        lines = [tr(f"race_memory.status_{status}").format(**values)]
        if diff and diff["stint"]:
            lines.append(tr("race_memory.stint").format(items=self._diff_items(diff["stint"], 4)))
        if assoc["changed_in_session"]:
            lines.append(tr("race_memory.changed").format(
                items=", ".join(tr(f"race_memory.channel_{c}") for c in assoc["changed_in_session"])))
        if status != "no_data":
            lines.append(tr("race_memory.source"))
        return "\n".join(lines)

    def _memory_text(self, group, version):
        versions = group["versions"]
        lap = lambda s: f"{int(s // 60)}:{s % 60:06.3f}" if s else "—"
        best = tr("race_memory.best").format(best=lap(version["best_s"]), median=lap(version["median_s"])) \
            if version["laps"] else ""
        lines = [tr("race_memory.group").format(cars=", ".join(sorted(group["cars"])), circuit=group["circuit"],
                                                layout=group["layout"], n=len(versions)),
                 tr("race_memory.version").format(
                     idx=versions.index(version) + 1, n=len(versions), sessions=len(version["sessions"]),
                     laps=version["laps"], best=best,
                     objectives=", ".join(tr(f"race_memory.obj_{o}") for o in sorted(version["objectives"])),
                     weather=", ".join(sorted(version["weather"])) or "—")]
        if version["changes"]:
            lines.append(tr("race_memory.changes").format(n=len(version["changes"]),
                                                          items=self._diff_items(version["changes"])))
        validated = [str(versions.index(v) + 1) for v in versions if v["mark"].get("validated")]
        lines.append(tr("race_memory.validated_list").format(items=", ".join(validated)) if validated
                     else tr("race_memory.none_validated"))
        return "\n".join(lines)

    def _development_html(self, group, objective, memory):
        from html import escape
        from stintoryx.setups import race_setup_development as dev
        from stintoryx.setups.race_setup_memory import label
        g = dev.guide(group, self._memory_groups, objective, memory["marks"])
        t = lambda s: f"{int(s // 60)}:{s % 60:06.3f}" if s else "\u2014"
        sections = []

        def section(title, lines):
            body = "".join(f'<p style="margin:2px 0">{escape(line)}</p>' for line in lines if line)
            if body:
                sections.append(f'<p style="margin:8px 0 2px 0"><b>{escape(title)}</b></p>{body}')

        head = [tr(f"race_dev.stage_{g['stage']}").format(n=len(g["explored"]), total=len(g["levers"]),
                                                          need=min(dev.EXPLORE_MIN_LEVERS, len(g["levers"])))]
        ref = g["reference"]
        head.append(tr(f"race_dev.reference_{ref['source']}").format(
            version=ref["version"], time=t(ref["metric_s"]), laps=ref["laps"],
            metric=tr(f"race_dev.metric_{objective}")) if ref else
            tr("race_dev.no_reference").format(laps=dev.EXPLORE_LAPS))
        nxt = g["next"]
        if nxt:
            values = dict(nxt, lever=label(nxt["lever"]) if nxt.get("lever") else "")
            if nxt["action"] == "step":
                ev = nxt["evidence"]
                c = ev["changes"][0]
                values.update(circuit=ev["circuit"], old=c["old"], new=c["new"],
                              delta=f"{ev['measure']['delta_s']:+.2f}", noise=f"{ev['measure']['noise_s']:.2f}")
            head.append(tr(f"race_dev.next_{nxt['action']}").format(**values))
        section(tr("race_dev.heading").format(objective=tr(f"race_memory.obj_{objective}")), head)
        steps = []
        for s in reversed(g["steps"][-6:]):
            what = "; ".join(f"{label(c['key'])} {c['old']} \u2192 {c['new']}" for c in s["changes"][:3])
            what += " \u2026" if len(s["changes"]) > 3 else ""
            m = s["measure"]
            verdict = tr(f"race_dev.verdict_{m['verdict']}").format(
                delta=f"{m['delta_s']:+.2f}" if m["delta_s"] is not None else "", noise=f"{(m['noise_s'] or 0):.2f}",
                base=m["base_laps"], cand=m["cand_laps"], need=m["required"])
            line = tr("race_dev.step").format(a=s["from"], b=s["to"], kind=tr(f"race_dev.kind_{s['kind']}"),
                                              what=what or "\u2014", verdict=verdict)
            if not s["single"] and s["changes"]:
                line += tr("race_dev.package")
            if s["confirmed"]:
                line += tr("race_dev.confirmed")
            if s["caveats"] and m["verdict"] != "not_measured":
                line += tr("race_dev.caveats").format(items=", ".join(tr(f"race_dev.caveat_{c}") for c in s["caveats"]))
            steps.append(line)
        section(tr("race_dev.steps_heading"), steps or [tr("race_dev.no_steps")])
        learned = []
        for lever, rows in sorted(g["effects"].items()):
            items = "; ".join(tr("race_dev.effect").format(
                circuit=r["circuit"], old=r["changes"][0]["old"], new=r["changes"][0]["new"],
                verdict=tr(f"race_dev.verdict_{r['measure']['verdict']}").format(
                    delta=f"{r['measure']['delta_s']:+.2f}", noise=f"{r['measure']['noise_s']:.2f}",
                    base=0, cand=0, need=0)) for r in rows[-3:])
            learned.append(f"{label(lever)}: {items}")
        section(tr("race_dev.learned_heading"), learned[:6] or [tr("race_dev.nothing_learned")])
        section(tr("race_dev.rules_heading"), [tr("race_dev.rules").format(
            explore=dev.EXPLORE_LAPS, refine=dev.REFINE_LAPS, floor=f"{dev.NOISE_FLOOR_S:.2f}")])
        return "".join(sections)

    def _save_mark(self, **fields):
        if self._memory_path is None or not self._memory_version:
            return
        from stintoryx.setups.race_setup_memory import save_mark
        try:
            save_mark(self._memory_version, self._memory_path, **fields)
        except (OSError, ValueError) as exc:
            self._auto_setup.setText(tr("race_memory.error_save").format(error=type(exc).__name__))
            return
        self._update_auto_setup()

    def _update_svm_association(self):
        if not self._svm_path:
            self._associated_svm = None
            self._btn_clear_svm.setEnabled(False)
            self._svm_relation_tag.setVisible(False)
            self._svm_details_label.setText(tr("race_catalog.svm_none"))
            self._svm_details_label.setStyleSheet("font-size: 11px; color: #94a3b8; padding: 4px;")
            retheme_lab_styles(self._svm_details_label)  # also on this early path (Soft Light contrast)
            return

        self._btn_clear_svm.setEnabled(True)
        assoc = inspect_svm_file(self._svm_path, session=self._selected_real_session)
        self._associated_svm = assoc

        if assoc is None:
            self._svm_relation_tag.setVisible(False)
            self._svm_details_label.setText(tr("race_catalog.svm_read_error"))
            self._svm_details_label.setStyleSheet("font-size: 11px; color: #ef4444; padding: 4px;")
            retheme_lab_styles(self._svm_details_label)
            return

        # DATA-02J: Actualizar chip dinámico según estado de relación
        self._svm_relation_tag.setVisible(True)
        if assoc.relation_status == 'LITERAL_MATCH':
            self._svm_relation_tag.setText(f"[{tr('race_catalog.svm_tag_literal_match')}]")
            self._svm_relation_tag.setStyleSheet(
                "font-size: 10px; font-weight: bold; color: #34d399; background: #064e3b; "
                "padding: 2px 6px; border-radius: 4px; border: 1px solid #059669;"
            )
            self._svm_details_label.setStyleSheet(
                "font-size: 11px; color: #34d399; background: #022c22; border: 1px solid #065f46; border-radius: 4px; padding: 6px;"
            )
        elif assoc.relation_status == 'UNVERIFIED_EQUIVALENCE':
            self._svm_relation_tag.setText(f"[{tr('race_catalog.svm_tag_unverified_equiv')}]")
            self._svm_relation_tag.setStyleSheet(
                "font-size: 10px; font-weight: bold; color: #38bdf8; background: #0c4a6e; "
                "padding: 2px 6px; border-radius: 4px; border: 1px solid #0284c7;"
            )
            self._svm_details_label.setStyleSheet(
                "font-size: 11px; color: #94a3b8; background: #0f172a; border: 1px solid #1e293b; border-radius: 4px; padding: 6px;"
            )
        elif assoc.relation_status == 'VERIFIED_CONFLICT':
            self._svm_relation_tag.setText(f"[{tr('race_catalog.svm_tag_conflict')}]")
            self._svm_relation_tag.setStyleSheet(
                "font-size: 10px; font-weight: bold; color: #f87171; background: #450a0a; "
                "padding: 2px 6px; border-radius: 4px; border: 1px solid #991b1b;"
            )
            self._svm_details_label.setStyleSheet(
                "font-size: 11px; color: #f59e0b; background: #1c1917; border: 1px solid #78350f; border-radius: 4px; padding: 6px;"
            )
        else:
            self._svm_relation_tag.setVisible(False)
            self._svm_details_label.setStyleSheet("font-size: 11px; color: #94a3b8; padding: 4px;")

        status_str = assoc.status_message or (
            tr("race_catalog.svm_conflict").format(details=assoc.conflict_reason)
            if assoc.is_conflict
            else tr("race_catalog.svm_compatible")
        )
        txt = tr("race_catalog.svm_status_card").format(
            name=assoc.svm_name,
            params=assoc.param_count,
            svm_car=assoc.svm_car,
            svm_track=assoc.svm_track,
            duck_car=assoc.duckdb_car or tr("race_catalog.not_available"),
            duck_track=assoc.duckdb_track or tr("race_catalog.not_available"),
            status=status_str,
        )
        self._svm_details_label.setText(txt)
        retheme_lab_styles(self)

    def _refresh_real_catalog(self):
        """Start a read of the explicitly chosen files/folder; returns without blocking."""
        folder = self._custom_folder or self._samples_dir
        try:
            total = len(collect_catalog_paths(folder, self._custom_files, default_dir=False))
        except OSError:
            total = len(self._custom_files)
        if total == 0:
            self._reader.cancel(silent=True)
            self._set_load_state('idle')
            self._scan_sessions = []
            self._publish_catalog()
            return
        self._catalog_request = self._reader.start({
            'mode': 'scan',
            'files': [str(f) for f in self._custom_files],
            'directory': str(folder) if folder else None,
            'language': current_language(),
        }, item_count=total)
        self._set_load_state('loading', done=0, total=total)

    def cancel_catalog_load(self):
        self._reader.cancel()

    @property
    def catalog_loading(self):
        return self._reader.running

    def _set_load_state(self, state, done=0, total=0, reason=''):
        self._btn_cancel_scan.setVisible(state == 'loading')
        self._btn_retry_scan.setVisible(state in ('failed', 'cancelled'))
        watching = self._watcher is not None and bool(self._watcher.folders() or self._watched_sessions)
        text = {
            # D2: with watched folders "nothing selected" would be false; say what is shown.
            'idle': (tr("race_catalog.load_idle_watched").format(count=len(self._watched_sessions))
                     if watching else tr("race_catalog.load_idle")),
            'loading': tr("race_catalog.load_progress").format(done=done, total=total),
            'loaded': tr("race_catalog.load_done").format(count=len(self._real_sessions)),
            'failed': tr("race_catalog.load_failed").format(reason=tr(f"race_catalog.load_reason_{reason}")
                                                             if reason in ('timeout', 'too_large', 'missing_dependency')
                                                             else tr("race_catalog.load_reason_read_failed")),
            'cancelled': tr("race_catalog.load_cancelled"),
        }[state]
        self._catalog_status.setText(text)
        self._catalog_status.setProperty('state', state)

    def _on_catalog_progress(self, request_id, done, total):
        if request_id == self._catalog_request:
            self._set_load_state('loading', done=done, total=total)

    def _on_catalog_loaded(self, request_id, items):
        if request_id != self._catalog_request:
            return  # an older selection finished late: never overwrite the current one
        sessions = []
        for item in items:
            if item.get('type') == 'session':
                try:
                    sessions.append(RealSessionInfo.from_dict(item['session']))
                except (KeyError, TypeError, ValueError):
                    continue
        self._scan_sessions = sessions
        self._publish_catalog()
        self._set_load_state('loaded')

    def _on_catalog_failed(self, request_id, reason):
        if request_id == self._catalog_request:
            self._set_load_state('failed', reason=reason)  # previous valid catalog is kept

    def _on_catalog_cancelled(self, request_id):
        if request_id == self._catalog_request:
            self._set_load_state('cancelled')

    def _apply_catalog(self, sessions):
        previous = self._selected_real_session.file_path if self._selected_real_session else None
        self._real_sessions = sessions
        self._memory_groups = None    # RACE-ENGINEER-03: rebuilt lazily from the new catalog
        self._selected_real_session = next((s for s in sessions if s.file_path == previous), None)

        self._real_sessions_table.setRowCount(len(self._real_sessions))
        for row, sess in enumerate(self._real_sessions):
            duration_str = f"{sess.gps_duration_s:.2f} s" if sess.gps_duration_s > 0 else "—"
            values = (
                sess.session_date or sess.file_name,
                sess.circuit_id,
                sess.track_layout,
                sess.car_name,
                sess.car_class,
                sess.session_type,
                duration_str,
                str(sess.complete_lap_count),
                str(sess.partial_segment_count),
                _class_label(sess),
            )
            for col, val in enumerate(values):
                item = QTableWidgetItem(val)
                item.setToolTip(val)
                self._real_sessions_table.setItem(row, col, item)

        if self._real_sessions:
            if self._selected_real_session is None:
                self._selected_real_session = self._real_sessions[0]
            self._real_sessions_table.selectRow(self._real_sessions.index(self._selected_real_session))
            self._render_real_laps(self._selected_real_session)
        else:
            self._selected_real_session = None
            self._real_laps_table.setRowCount(0)

        self._update_svm_association()
        self._update_kpis()
        self._update_actions()
        self._apply_filter()
        self.catalog_changed.emit(list(self._real_sessions))

    def set_base_context(self, name, shas):
        """RACE-CONTEXT-03: the Base setup's recordings (its car model on its circuit, stintoryx.setups.setup_recordings) or None.
        A new Base is shown first again; choosing «whole catalogue» stays until then. Only the list is filtered."""
        ctx = None if name is None else (name, frozenset(shas or ()))
        if ctx is not None and (self._base_ctx is None or self._base_ctx[0] != name):
            self._base_scope.blockSignals(True)
            self._base_scope.setCurrentIndex(0)
            self._base_scope.blockSignals(False)
        self._base_ctx = ctx
        self._base_scope.setVisible(ctx is not None)
        self._apply_filter()

    def _apply_filter(self, *_):
        words = self._catalog_filter.text().casefold().split()
        table = self._real_sessions_table
        ctx = self._base_ctx
        only = ctx is not None and self._base_scope.currentData() == 'base' and bool(ctx[1])
        shown = 0
        for row in range(table.rowCount()):
            text = " ".join(table.item(row, c).text() for c in range(table.columnCount()) if table.item(row, c))
            sess = self._real_sessions[row] if row < len(self._real_sessions) else None
            mine = sess is not None and sess.file_sha256 in ctx[1] if only else True
            hide = not mine or not all(w in text.casefold() for w in words)
            table.setRowHidden(row, hide)
            shown += not hide
        if ctx is None:
            self._base_note.hide()
            return
        if not ctx[1]:
            note = tr("race_nav.scope_none", name=ctx[0])
        elif only:
            note = tr("race_nav.scope_on", name=ctx[0], n=shown, total=table.rowCount())
        else:
            note = tr("race_nav.scope_off", name=ctx[0])
        self._base_note.setText(note)
        self._base_note.setVisible(True)

    def _render_real_laps(self, session: Optional[RealSessionInfo]):
        if session is None or not session.laps:
            self._real_laps_table.setRowCount(0)
            return

        self._real_laps_table.setRowCount(len(session.laps))
        for row, lap in enumerate(session.laps):
            lap_type_text = tier_label(lap.verification_status)
            # D1: the official LMU Lap Time when it verified the lap, otherwise the measured GPS span.
            if lap.recorded_lap_time_s is not None:
                dur_text = f"{lap.recorded_lap_time_s:.3f} s · {tr('race_compare.src_lmu_lap_time')}"
            else:
                dur_text = (f"{lap.duration_s:.3f} s · {tr('race_compare.src_gps_time')}"
                            if lap.duration_s > 0 else "—")
            dist_text = f"{lap.distance_m:.1f} m" if lap.distance_m > 0 else "—"
            span_text = f"{lap.start_m:.0f} m → {lap.end_m:.0f} m"
            ver_text = lap.verification_note

            values = (
                f"#{lap.lap_number}",
                lap_type_text,
                dur_text,
                dist_text,
                span_text,
                ver_text,
            )
            for col, val in enumerate(values):
                item = QTableWidgetItem(val)
                item.setToolTip(val)
                self._real_laps_table.setItem(row, col, item)

    def _on_real_session_selected(self):
        rows = self._real_sessions_table.selectionModel().selectedRows()
        if rows and rows[0].row() < len(self._real_sessions):
            self._selected_real_session = self._real_sessions[rows[0].row()]
            self._render_real_laps(self._selected_real_session)
            if self._memory_path is not None:
                self._restore_correction()
            else:
                self._update_svm_association()
        else:
            self._selected_real_session = None
        self._update_auto_setup()
        self._update_actions()

    def _on_analyze_session(self):
        if not self._selected_real_session:
            return
        file_path = Path(self._selected_real_session.file_path)
        if not file_path.is_file():
            QMessageBox.warning(
                self,
                tr("race_catalog.heading"),
                tr("race_catalog.analyze_file_missing").format(path=str(file_path)),
            )
            return
        self.analyze_requested.emit(str(file_path))

    def _update_kpis(self):
        ready = [s for s in self._real_sessions if s.data_status == 'VERIFIED_READY']
        for key, value in (("files", len(self._real_sessions)), ("ready", len(ready)),
                           ("complete", sum(s.complete_lap_count for s in ready)),
                           ("partial", sum(s.partial_segment_count for s in ready))):
            self._kpi[key].setText(str(value))

    def _update_actions(self):
        ready = self._selected_real_session is not None and self._selected_real_session.data_status == 'VERIFIED_READY'
        self._btn_analyze_session.setEnabled(ready)
        self._btn_compare_session.setEnabled(ready)

    def open_compare(self):
        """Compare A/B view, preselecting the selected recording's verified laps if it has two."""
        if self._selected_real_session is not None:
            self.compare_panel.preselect_session(self._selected_real_session)
        self._views.setCurrentWidget(self.compare_panel)

    def show_catalog(self):
        self._views.setCurrentIndex(0)

    def show_recording(self, sha):
        """Select the requested catalogue entry, revealing it if a filter hides it."""
        row = next((i for i, session in enumerate(self._real_sessions) if session.file_sha256 == sha), None)
        if row is None:
            return False
        if self._real_sessions_table.isRowHidden(row):
            self._catalog_filter.clear()
        if self._real_sessions_table.isRowHidden(row):
            self._base_scope.setCurrentIndex(self._base_scope.findData('all'))
        self.show_catalog()
        self._real_sessions_table.selectRow(row)
        self._real_sessions_table.scrollToItem(self._real_sessions_table.item(row, 0))
        return True

    def set_studio(self):
        """Keep the catalogue and the selected recording's native detail together."""
        index = self._area.indexOf(self._real_sessions_table)
        self._area.removeWidget(self._real_sessions_table)
        self._area.removeItem(self._detail)
        self._detail.setParent(None)
        details = QFrame()
        details.setObjectName("Pillar")
        details.setLayout(self._detail)
        self._detail.setContentsMargins(11, 8, 11, 8)
        self._real_laps_heading.setStyleSheet("")
        self._real_laps_heading.setObjectName("CardTitle")
        split = self._studio_catalog = QSplitter(Qt.Vertical)
        split.setChildrenCollapsible(False)
        split.addWidget(self._real_sessions_table)
        split.addWidget(details)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        self._area.insertWidget(index, split)
        self.setup_box.setStyleSheet("")
        self.setup_box.setObjectName("StudioAssociation")
        for widget in (self._auto_setup, self._memory_label, self._svm_details_label):
            widget.setStyleSheet("")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        wide = self.width() >= 1280
        if hasattr(self, "_studio_catalog"):
            orientation = Qt.Horizontal if self.width() >= 1100 else Qt.Vertical
            if self._studio_catalog.orientation() != orientation:
                self._studio_catalog.setOrientation(orientation)
                self._studio_catalog.setSizes([720, 480] if orientation == Qt.Horizontal else [240, 190])
            self._detail.setDirection(QBoxLayout.TopToBottom)
        else:
            self._detail.setDirection(QBoxLayout.LeftToRight if wide else QBoxLayout.TopToBottom)
        self._reflow_flows()

    def _reflow_flows(self):
        """RE-UX-UNIFY-02: toolbar and counts take one row when wide, more rows when narrow."""
        # The panel's own width is current here (the scroll viewport is resized after it).
        margins = self._area.contentsMargins()
        width = max(320, self.width() - margins.left() - margins.right() - 40)   # scrollbar and frame
        for grid, widgets, current in self._flows:
            widest = max(w.sizeHint().width() for w in widgets)
            columns = max(1, min(len(widgets), (width + grid.spacing()) // (widest + grid.spacing())))
            if columns == current[0]:
                continue
            current[0] = columns
            for i, widget in enumerate(widgets):
                grid.addWidget(widget, i // columns, i % columns)
            for column in range(len(widgets)):
                grid.setColumnStretch(column, 1 if column < columns else 0)

    def _recordings_for_analysis(self):
        """RACE-LOG-02: the catalogue's recordings, for finding the one of a race (never a file outside it)."""
        return [{'path': s.file_path, 'file_name': s.file_name, 'circuit': s.circuit_id, 'session_type': s.session_type}
                for s in getattr(self, '_real_sessions', None) or ()]

    def stop(self):
        """Ends this panel's own work (catalogue scan and folder watcher); also when only its parent closes."""
        self._reader.cancel(silent=True)
        if self._watcher is not None:
            self._watcher.stop()

    def closeEvent(self, event):
        self.stop()
        super().closeEvent(event)

    def refresh(self, *_):
        selected = self._session_id
        self._sessions.blockSignals(True)
        self._sessions.clear()
        try:
            for s in self.store.list_sessions(limit=500):
                label = " | ".join((s.started_at or "—", s.car.label or "—", s.track.label or "—"))
                self._sessions.addItem(label, s.session_id)
            index = self._sessions.findData(selected)
            if index >= 0: self._sessions.setCurrentIndex(index)
        except HistoryError:
            self._sessions.blockSignals(False)
            self._select()
            self._status.setText(tr("race_history.error"))
            return
        self._sessions.blockSignals(False)
        self._select()

    def _select(self, *_):
        self._session_id = self._sessions.currentData()
        self._summary.clear()
        self._variability.clear()
        self._laps.setRowCount(0)
        self._notes.setRowCount(0)
        self._add_lap.setEnabled(self._session_id is not None)
        self._add_note.setEnabled(self._session_id is not None)
        self._status.setText(tr("race_history.empty") if self._session_id is None else "")
        if self._session_id is None:
            return
        try:
            summary = summarize_session(self.store, self._session_id)
            if summary is None: raise HistoryError("Missing session")
            self._summary.setText(tr("race_history.summary").format(
                car=summary.session.car.label or "—", car_origin=tr(f"race.source.{summary.session.car.origin}"),
                track=summary.session.track.label or "—", track_origin=tr(f"race.source.{summary.session.track.origin}"),
                count=summary.laps.recorded, complete=summary.laps.marked_complete,
                best="—" if summary.laps.best_seconds is None else f"{summary.laps.best_seconds:.3f}",
                median="—" if summary.laps.median_seconds is None else f"{summary.laps.median_seconds:.3f}"))
            laps = self.store.list_laps(self._session_id)
            variability = analyze_lap_variability(laps, session=summary.session)
            number = lambda x: "—" if x is None else f"{x:.3f}"
            numbers = lambda xs: ", ".join(map(str, xs)) or "—"
            self._variability.setText(tr("race_variability.metrics").format(
                std=number(variability.population_stddev_s),
                mad=number(variability.median_absolute_deviation_s),
                spread=number(variability.spread_s), trend=number(variability.trend_delta_seconds),
                included=numbers(variability.included_lap_numbers),
                excluded=numbers(variability.excluded_lap_numbers),
                run=numbers(variability.trend_lap_numbers)) + "\n" + "\n".join(
                    tr(f"race_variability.{key}") for key in variability.warning_codes))
            self._laps.setRowCount(len(laps))
            for row, item in enumerate(laps):
                for col, value in enumerate((str(item.lap_number), tr(f"race_history.{item.status}"),
                        "—" if item.duration_s is None else f"{item.duration_s:.3f}")):
                    self._laps.setItem(row, col, QTableWidgetItem(value))
            notes = self.store.list_notes(self._session_id)
            self._notes.setRowCount(len(notes))
            for row, item in enumerate(notes): self._notes.setItem(row, 0, QTableWidgetItem(item.message))
        except (HistoryError, ValueError):
            self._summary.clear()
            self._variability.clear()
            self._laps.setRowCount(0)
            self._notes.setRowCount(0)
            self._status.setText(tr("race_history.error"))

    def create_session(self):
        def identity(field):
            value = field.text().strip()
            return Identity(value, "user") if value else Identity()
        try:
            session = Session(new_id(), identity(self._car), identity(self._track),
                              self._kind.currentData(), datetime.now(timezone.utc).isoformat())
            self.store.add_session(session)
            self._session_id = session.session_id
            self.refresh()
        except (HistoryError, ValueError):
            self._status.setText(tr("race_history.error"))

    def add_lap(self):
        if self._session_id is None: return
        try:
            status = self._lap_status.currentData()
            self.store.add_lap(LapRecord(self._session_id, self._lap_number.value(), status,
                self._seconds.value() if status == "verified_complete" else None))
            self._lap_number.setValue(min(10000, self._lap_number.value() + 1))
            self._select()
        except (HistoryError, ValueError):
            self._status.setText(tr("race_history.error"))

    def add_note(self):
        if self._session_id is None: return
        try:
            self.store.add_note(Note(new_id(), self._session_id, "observation", self._note.text()))
            self._note.clear()
            self._select()
        except (HistoryError, ValueError):
            self._status.setText(tr("race_history.error"))


def _class_label(sess):
    """OFFLINE-TRAMOS-01: what a recording can give, so 'no complete lap' never reads as 'defective file'."""
    from stintoryx.ui.widgets.race_stint_texts import text as stint_text
    cls = getattr(sess, 'recording_class', 'unreadable')
    if cls == 'unreadable':
        return sess.status_reason or sess.data_status
    return stint_text(f'class.{cls}', reason=getattr(sess, 'analysis_reason', '') or '—')

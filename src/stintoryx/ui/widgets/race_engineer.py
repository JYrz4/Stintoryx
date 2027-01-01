"""Local LMU setup workbench. No game processes, APIs or setup writes."""
from pathlib import Path
from datetime import datetime, timezone
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QFileDialog, QTableWidget, QTableWidgetItem, QLineEdit, QComboBox, QHeaderView, QTabWidget, QInputDialog,
    QApplication)
from stintoryx.setups.race_engineer import read_setup, compare_setups, read_trials, record_trial, confirm_track, JOURNAL_PATH
from stintoryx.ui.i18n import tr
from stintoryx.ui.theme import COLORS
from stintoryx.ui.widgets.race_telemetry import TelemetryPreview
from stintoryx.ui.widgets.race_strategy_panel import RaceStrategyPanel
from stintoryx.sessions import HistoryError, HistoryStore
from stintoryx.ui.widgets.race_history_panel import RaceHistoryPanel
from stintoryx.ui.widgets.race_setup_panel import RaceSetupPanel
from stintoryx.ui.widgets.race_radio_panel import RaceRadioPanel
from stintoryx.ui.widgets.race_dashboard_shell import RaceDashboardShell
from stintoryx.ui.widgets.race_vehicle_panel import RaceVehiclePanel
from stintoryx.ui.widgets.race_track_status import RaceTrackStatus
from stintoryx.ui.widgets.race_track_view import RaceTrackView


from stintoryx.ui.widgets.race_setup_garage import SetupGarage, garage_key as _garage_key, garage_label


class RaceEngineerView(QWidget):
    engineer_opened = Signal(str, str)       # page and step asked for, also when that page was already the one shown

    def __init__(self, parent=None, *, journal_path=None, settings=None):
        super().__init__(parent)
        self._journal = Path(journal_path) if journal_path else JOURNAL_PATH
        self.setStyleSheet(
            f"QTableWidget {{ background:{COLORS['bg_input']}; color:{COLORS['text']}; "
            f"gridline-color:{COLORS['border']}; border:1px solid {COLORS['border']}; }}"
            f"QHeaderView::section {{ background:{COLORS['bg_panel']}; color:{COLORS['text_dim']}; "
            f"padding:6px 8px; border:none; border-bottom:1px solid {COLORS['border']}; }}")
        self._folder = None
        self._base = self._candidate = None
        self._eligible = False   # exactly one existing parameter differs between the setups
        self._saved_key = None   # AUD-03: last recorded trial (see _trial_key)
        layout = QVBoxLayout()  # title and notice now live in the dashboard header
        row = QHBoxLayout()
        folder = QPushButton(tr('race.folder'))
        folder.clicked.connect(self._choose_folder)
        row.addWidget(folder)
        compare = QVBoxLayout()   # RE-UX-UNIFY-02: Base/Candidate comparison, secondary page
        candidate_row = QHBoxLayout()
        # RE-UX-UNIFY-01: one selector per role, listing the .svm of the chosen setups folder.
        self._pickers = {}
        for candidate, key in ((False, 'base'), (True, 'candidate')):
            target = candidate_row if candidate else row
            picker = QComboBox()
            picker.setAccessibleName(tr(f'race.{key}'))
            picker.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            picker.setMinimumContentsLength(14)
            picker.activated.connect(lambda _i, c=candidate: self._pick(c))
            browse = QPushButton(tr('race_nav.browse'))
            browse.setAccessibleName(tr(f'race.{key}'))
            browse.clicked.connect(lambda _checked=False, c=candidate: self._choose_file(c))
            target.addWidget(QLabel(tr(f'race_nav.{key}')))
            target.addWidget(picker, 1)
            target.addWidget(browse)
            self._pickers[candidate] = picker
        layout.addLayout(row)
        compare.addLayout(candidate_row)
        track_row = QHBoxLayout()
        for candidate, key in ((False, 'confirm_base_track'), (True, 'confirm_candidate_track')):
            button = QPushButton(tr(f'race.{key}'))
            button.clicked.connect(lambda _checked=False, c=candidate: self._confirm_track(c))
            track_row.addWidget(button)
        compare.addLayout(track_row)
        self._summary = QLabel()
        self._summary.setTextFormat(Qt.PlainText)
        self._summary.setWordWrap(True)
        self._summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        compare.addWidget(self._summary)
        self._status = QLabel(tr('race.empty'))
        self._status.setTextFormat(Qt.PlainText)
        self._status.setWordWrap(True)
        compare.addWidget(self._status)
        self._table = QTableWidget(0, 6)
        self._table.setHorizontalHeaderLabels([tr(f'race.{key}') for key in
                                               ('group','parameter','raw_base','raw_candidate','annotation_base','annotation_candidate')])
        self._table.setEditTriggers(QTableWidget.NoEditTriggers)
        self._table.setWordWrap(True)
        self._table.setSelectionBehavior(QTableWidget.SelectRows)
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self._table.horizontalHeader().setStretchLastSection(True)
        self._comments = QTableWidget(0, 6)
        self._comments.setHorizontalHeaderLabels([self._table.horizontalHeaderItem(i).text() for i in range(6)])
        self._comments.setEditTriggers(QTableWidget.NoEditTriggers)
        self._comments.setWordWrap(True)
        self._comments.setSelectionBehavior(QTableWidget.SelectRows)
        self._comments.horizontalHeader().setStretchLastSection(True)
        self._tabs = QTabWidget()
        self._tabs.addTab(self._table, tr('race.internal_tab'))
        self._tabs.addTab(self._comments, tr('race.comments_tab'))
        compare.addWidget(self._tabs, 2)
        compare_page = QWidget()
        compare_page.setLayout(compare)
        # RE-UX-UNIFY-02: the visual garage of the active (Base) setup is the main view.
        from stintoryx.ui.widgets.race_dashboard_shell import sub_pages
        self._garage = SetupGarage()
        self._setup_views = sub_pages(((tr('race_nav.garage'), self._garage),
                                       (tr('race_nav.compare_setups'), compare_page)))
        layout.addWidget(self._setup_views, 1)
        setups = QWidget()
        setups.setLayout(layout)
        layout = QVBoxLayout()   # trial journal: shown under Ingeniero > Diario
        hint = QLabel(tr('race.trial_hint'))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self._symptom = QLineEdit()
        self._result = QLineEdit()
        for field, key in ((self._symptom,'symptom'), (self._result,'result')):
            field.setPlaceholderText(tr(f'race.{key}'))
            field.setAccessibleName(tr(f'race.{key}'))
            field.setMaxLength(1000)
            layout.addWidget(field)
        row = QHBoxLayout()
        self._decision = QComboBox()
        for key in ('keep','revert'):
            self._decision.addItem(tr(f'race.{key}'),key)
        row.addWidget(self._decision)
        self._save = QPushButton(tr('race.save'))
        self._save.setEnabled(False)
        self._save.clicked.connect(self._record)
        for signal in (self._symptom.textChanged, self._result.textChanged, self._decision.currentIndexChanged):
            signal.connect(self._update_save_state)
        row.addWidget(self._save)
        layout.addLayout(row)
        self._history = QTableWidget(0, 5)
        self._history.setHorizontalHeaderLabels([tr(f'race.{key}') for key in
                                                 ('baseline_name','change','symptom','result','decision')])
        self._history.setEditTriggers(QTableWidget.NoEditTriggers)
        self._history.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        layout.addWidget(self._history, 1)
        self._load_history()
        journal = QWidget()
        journal.setLayout(layout)
        self._pages = QTabWidget()
        # WINDOWS-APP-02: the shell is attached first and the pages are added into it afterwards, so each page subtree
        # is re-parented (styled, font and palette propagated) once; it used to be three times (~0.6-1.2 s at startup)
        root = QVBoxLayout(self)
        self._shell = RaceDashboardShell(self._pages)
        root.addWidget(self._shell)
        self._telemetry = TelemetryPreview()
        self._strategy = RaceStrategyPanel()
        self._session_store = HistoryStore(self._journal)
        self._load_history()                    # now with the read-only rows written before the single journal
        # D2: watched-folder consent lives in SettingsService (delta-merged saves, so this
        # instance never undoes the app's other settings); the index is only a cache.
        # Both sit next to the journal in tests (hermetic), in config/ and data/ in the app.
        from stintoryx.sessions.race_catalog_index import DEFAULT_INDEX_PATH
        from stintoryx.core.settings_service import SettingsService
        if journal_path:
            index_path = self._journal.with_name('race_catalog_index.json')
            settings = SettingsService(self._journal.with_name('settings.json'))
        else:
            # RACE-ENGINEER-03: the app's own SettingsService when given (one instance per file).
            index_path, settings = DEFAULT_INDEX_PATH, settings or SettingsService()
        # FILES-01: LMU found via Steam (or chosen by hand) seeds every file dialog; tests stay hermetic.
        from stintoryx.core.lmu_paths import LmuFolders
        self._lmu = LmuFolders(settings, **({'detect_steam': lambda: None} if journal_path else {}))
        self._telemetry.lmu_folders = self._strategy.lmu_folders = self._lmu
        from stintoryx.setups.race_setup_memory import MEMORY_PATH
        self._session_panel = RaceHistoryPanel(
            self._session_store, index_path=index_path, settings=settings,
            memory_path=self._journal.with_name('race_setup_memory.json') if journal_path else MEMORY_PATH)
        self._session_panel.set_lmu_folders(self._lmu)
        self._session_panel.lmu_install_changed.connect(self._use_lmu_setups)
        self._session_panel.analyze_requested.connect(self._open_telemetry_for_session)
        # RACE-LOG-02: an event of the post-race analysis opens its lap in that race's recording
        self._session_panel.analysis_panel.telemetry_requested.connect(self._open_race_moment)
        self._session_panel.analysis_panel.engineer_requested.connect(self._ask_engineer_about_race)
        # RACE-DATA-01: from a reconstructed race to Compare A/B, the Lab and the Competition Center
        self._session_panel.analysis_panel.ab_requested.connect(self._open_race_ab)
        self._session_panel.analysis_panel.lab_requested.connect(self._open_race_lab)
        self._session_panel.analysis_panel.competition_requested.connect(self._open_race_competition)
        # RACE-DATA-02: a lap or a run of laps in its exact source (a catalogue file or one recovered epoch)
        self._session_panel.analysis_panel.telemetry_selection_requested.connect(self._open_race_selection)
        self._race_focus = None
        # SEGMENT-01: extraction of a restarted recording's verifiable epoch, in its own read-only process
        from stintoryx.telemetry import race_segments
        from stintoryx.ui.widgets.race_catalog_worker import CatalogReader

        class SegmentReader(CatalogReader):
            MODULE = 'stintoryx.telemetry.race_segments'
            BASE_TIMEOUT_MS = 120000
            PER_ITEM_TIMEOUT_MS = 0
        self._segments = SegmentReader(self)
        self._segments.finished.connect(self._on_segment)
        self._segments.failed.connect(self._on_segment_failed)
        QApplication.instance().aboutToQuit.connect(lambda: race_segments.cleanup(everything=True))
        from stintoryx.telemetry import race_multi
        QApplication.instance().aboutToQuit.connect(lambda: race_multi.remove_work(stale_s=0))   # RACE-DATA-02
        # V2.1: other recordings of the History catalog can be trajectory references in 3D.
        self._session_panel.catalog_changed.connect(
            lambda sessions: self._track_view.set_catalog(sessions) if hasattr(self, '_track_view') else None)
        self._setup_panel = RaceSetupPanel(self._session_store, lambda: (self._base, self._candidate), show_saved=False)
        self._setup_panel.saved.connect(self._load_history)
        self._radio_panel = RaceRadioPanel()
        # RACE-ENGINEER-ADAPT-01: diagnosis + recommendations over the recording loaded in Telemetry
        # (or chosen in the tab), the Base setup linked here, and this view's trial journal.
        from stintoryx.engineering.race_engineer_coach import FEEDBACK_PATH, PROFILE_PATH
        from stintoryx.ui.widgets.race_coach_panel import RaceCoachPanel
        self._coach = RaceCoachPanel(lambda: (self._base, self._candidate), lambda: self._choose_file(False),
                                     self._journal, self._journal.with_name('race_driver_profile.json')
                                     if journal_path else PROFILE_PATH, on_recorded=self._load_history,
                                     feedback_path=self._journal.with_name('race_driver_feedback.json')
                                     if journal_path else FEEDBACK_PATH)
        self._coach.lmu_folders = self._lmu
        # RE-UX-UNIFY-01: six sections; Ingeniero gathers diagnosis, memory/development and journal.
        from stintoryx.ui.widgets.race_dashboard_shell import sub_pages
        memory = QWidget()
        memory_layout = QVBoxLayout(memory)
        memory_hint = QLabel(tr('race_nav.memory_hint'))
        memory_hint.setWordWrap(True)
        memory_layout.addWidget(memory_hint)
        memory_layout.addWidget(self._session_panel.setup_box)
        memory_layout.addStretch(1)
        diary = QWidget()
        diary_layout = QVBoxLayout(diary)
        diary_layout.setContentsMargins(0, 0, 0, 0)
        diary_layout.addWidget(journal, 1)
        diary_layout.addWidget(self._setup_panel, 1)
        # RACE-ENGINEER-05: the guided session (prepare -> feel -> propose -> test -> keep) comes first.
        from stintoryx.engineering.race_engineer_session import SESSIONS_PATH
        from stintoryx.ui.widgets.race_session_panel import RaceSessionPanel
        self._session = RaceSessionPanel(lambda: (self._base, self._candidate), lambda: self._choose_file(False),
                                         self._coach, self._journal.with_name('race_engineer_sessions.json')
                                         if journal_path else SESSIONS_PATH, self._journal,
                                         on_recorded=self._load_history, development=self._development_for,
                                         evidence=lambda: {self._base.car: self._garage_evidence()} if self._base else {},
                                         catalog=lambda: getattr(self._session_panel, '_real_sessions', None) or [],
                                         setups=self._folder_setups, corrections=self._setup_corrections)
        self._session_panel.catalog_changed.connect(lambda _sessions: self._session._fill_recordings())
        self._coach.setup_link = self._session.context_for_sha
        # ENGINEER-CONTEXT-01: one race opened from Historial > Análisis de carrera, with this driver's memory and the
        # Diagnosis of that race's recording (the existing coach); nothing new decides, nothing is saved from here
        from stintoryx.ui.widgets.race_analysis_texts import text as analysis_text
        from stintoryx.engineering.race_engineer_session import load_log
        from stintoryx.ui.widgets.race_context_panel import RaceContextPanel
        self._race_context = RaceContextPanel(
            lambda: (self._session._driver.text(), self._session._is_demo(), self._base),
            lambda: load_log(self._session._log_path)[0], self._coach, self._session)
        self._race_context.back_requested.connect(self._race_context_back)
        self._race_context.prepare_requested.connect(self._race_remarks_to_session)
        self._engineer = sub_pages(((tr('race_nav.session'), self._session), (tr('race_nav.diagnosis'), self._coach),
                                    (tr('race_nav.memory'), memory), (tr('race_nav.diary'), diary),
                                    (analysis_text('ctx.nav'), self._race_context)))
        # ENGINEER-V2: the whole cycle over these sub-pages; nothing new decides (stintoryx.engineering.engineer_cycle reads the
        # session's own facts), and the Stintoryx chat's read-only tool only sees the bar's published snapshot.
        from stintoryx.ui.widgets.engineer_cycle_panel import EngineerCyclePanel
        self._cycle = EngineerCyclePanel(self._session.cycle_facts)
        self._engineer.layout().insertWidget(0, self._cycle)
        self._session.changed.connect(self._cycle.refresh)
        self._cycle.page_requested.connect(self._open_engineer_page)
        self._cycle.resume_requested.connect(self._resume_test)
        # STINT-01: Telemetría = the protected TelemetryPreview (Vueltas) + the Stint view of the same recording
        from stintoryx.ui.widgets.race_stint_panel import RaceStintPanel
        from stintoryx.ui.widgets.race_stint_texts import text as stint_text
        self._stint = RaceStintPanel()
        if journal_path:                         # tests stay hermetic: the reference file sits next to the journal
            self._stint.reference_path = self._journal.with_name('race_reference_laps.json')
            self._session_panel.compare_panel.reference_path = self._stint.reference_path
        self._session.stint = self._stint
        # LIVE-SOURCE-01: En directo (read-only live source; only the synthetic demo while LIVE_BLOCKED)
        from stintoryx.ui.widgets.race_live_panel import RaceLivePanel
        from stintoryx.ui.widgets.race_live_texts import text as live_text
        self._live = RaceLivePanel()
        self._live.stint_changed.connect(self._stint.set_live)
        self._live.strategy_session_changed.connect(self._strategy.set_live_session)
        self._telemetry_page = sub_pages(((stint_text('nav_laps'), self._telemetry),
                                          (stint_text('nav_stint'), self._stint), (live_text('nav'), self._live)))
        self._stint.focus_lap.connect(self._focus_lap)
        self._stint.loaded.connect(lambda _r: self._session.show_strategy())
        from PySide6.QtWidgets import QScrollArea

        def scrolled(widget):                     # a short window scrolls a tall page instead of growing the view
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setFrameShape(QScrollArea.NoFrame)
            area.setWidget(widget)
            return area
        self._engineer_scroll = scrolled(self._engineer)
        self._history_scroll = scrolled(self._session_panel)
        self._setup_scroll = scrolled(setups)
        for page, key in ((self._setup_scroll, 'setup'), (self._engineer_scroll, 'engineer'), (self._telemetry_page, 'telemetry'),
                          (self._strategy, 'strategy'), (self._radio_panel, 'radio'), (self._history_scroll, 'history')):
            self._pages.addTab(page, tr(f'race_nav.{key}'))
        # PERFORMANCE-COACH-01: the driver's coach over the History catalogue and the Stint reader (read-only)
        from stintoryx.driving import performance_coach
        from stintoryx.ui.widgets.performance_coach_panel import PerformanceCoachPanel
        from stintoryx.ui.widgets.performance_coach_texts import text as coach_text
        self._coach_page = PerformanceCoachPanel(
            lambda: (self._session._driver.text(), self._session._is_demo()), index_path,
            self._journal.with_name('race_training.json') if journal_path else performance_coach.TRAINING_PATH,
            **({'profile_path': self._journal.with_name('race_driver_profile.json')} if journal_path else {}))
        self._coach_scroll = scrolled(self._coach_page)
        self._pages.insertTab(3, self._coach_scroll, coach_text('nav'))
        self._coach_page.open_lap.connect(self._open_race_moment)
        self._coach_page.open_segment.connect(self._open_lab_segment)     # COACH-02
        self._coach_page.open_ab.connect(self._open_lab_ab)
        # COACH-SETUP-LINK-01: the Base setup's recordings, opened through the navigation that already exists; the
        # Coach follows the History catalogue (it used to re-read it only when the Guided session changed)
        self._coach_page.open_recording.connect(self._open_telemetry_for_session)
        self._coach_page.open_diagnosis.connect(self._diagnose_recording)
        self._coach_page.open_setup.connect(lambda: self._open_engineer_page('setup'))
        self._coach_page.open_catalog.connect(self._open_history_recording)
        self._session_panel.catalog_changed.connect(lambda _sessions: self._coach_page.reload())
        self._send_base_to_coach()
        # ENGINEER-V3: physical diagnosis -> recommendation -> test -> A/B/A -> learning, inside the Guided session
        from stintoryx.engineering import engineer_v3
        from stintoryx.ui.widgets.engineer_v3_panel import EngineerV3Panel
        self._v3 = EngineerV3Panel(self._session, self._coach_page,
                                   self._journal.with_name('race_driver_style.json') if journal_path
                                   else engineer_v3.STYLE_PATH)
        self._session.add_section(self._v3)
        self._v3.open_evidence.connect(self._open_engineer_evidence)
        self._coach_page.history_shown.connect(self._v3.refresh)    # its A/B/A legs are the Coach's rows (COACH-03)
        self._coach_page.engineer_notes = self._v3.shared_notes      # ENGINEER-V5: one knowledge, read by both
        self._coach_page.lab.analysed.connect(self._v3.refresh)
        self._session.changed.connect(self._coach_page.reload)
        self._shell.sync_pages()                 # every page is in: one navigation button each
        # RACE-CONTEXT-03: one working context. The Coach's survey (setup spaces) is the only model evidence: the header
        # compares models with it, History lists the Base's recordings first; nothing is copied between modules.
        box = self._coach_page.setup_link
        self._shell.models = lambda: (box.recording_model(getattr(self, '_telemetry_path', None)), box.base_model())
        box.base_context.connect(lambda found: self._session_panel.set_base_context(
            box.base.name if box.base is not None and not box.demo else None, {f[3] for f in found}))
        box.base_context.connect(lambda _found: self._shell.set_recording(self._shell._ctx_meta))
        self._telemetry.identity_changed.connect(self._shell.set_recording)
        self._telemetry.identity_changed.connect(lambda identity: self._apply_race_focus(identity))
        # RE-VIS-03: instruments read the existing timeline (series + shared cursor) without
        # modifying TelemetryPreview, which stays read-only until its Windows validation.
        self._vehicle = RaceVehiclePanel()
        self._vehicle.bind_timeline(self._telemetry._timeline)
        self._track = RaceTrackStatus()
        for panel in (self._vehicle, self._track):
            self._telemetry.identity_changed.connect(panel.set_metadata)
        # RE-TRACK-01: recorded path, fed by the same timeline (positions + shared cursor).
        self._track_view = RaceTrackView()
        self._track_view.bind_timeline(self._telemetry._timeline)
        self._track_view.set_catalog(self._session_panel._real_sessions)   # catalog published before this
        # RE-TRACK-3D: the 3D viewer needs the loaded file for its verified laps. TelemetryPreview
        # (protected) loads every file through load_file(); wrap it on this instance only.
        load_file = self._telemetry.load_file
        self._telemetry_path = None

        def load_and_tell_track(path, *, expected_sha=None):
            if self._telemetry._process is None:      # load_file ignores calls while reading
                self._telemetry_path = str(path)
                self._telemetry_pending_evidence = (path, expected_sha) if expected_sha else None
                if not expected_sha:
                    self._tell_recording_views(path)
            return load_file(path, expected_sha=expected_sha) if expected_sha else load_file(path)
        self._telemetry.load_file = load_and_tell_track
        self._shell.set_instruments(self._telemetry_page, (self._vehicle, self._track, self._track_view), (3, 1, 2))
        # COMPETITION-CENTER-01: one event through Preparar -> Competir -> Analizar, over the existing pages
        from stintoryx.strategy import competition
        from stintoryx.ui.widgets.competition_panel import CompetitionBar
        self._competition = CompetitionBar(
            lambda: (self._session._driver.text(), self._session._is_demo(), self._base), self._strategy,
            self._live_identity, self._session_panel.analysis_panel,
            self._journal.with_name('race_events.json') if journal_path else competition.EVENTS_PATH)
        self._shell.layout().insertWidget(3, self._competition)      # under the setup cards, above the pages
        # STRATEGY-V3: Estrategia's evidence page reads Análisis de carrera's LMU results and freezes into this event
        self._strategy.v3.races = lambda: getattr(self._session_panel.analysis_panel, 'races', None) or []
        # PERF-STRATEGY-01: opened first, Strategy asks for the race list itself and refreshes when it arrives
        self._strategy.v3.request_races = self._session_panel.analysis_panel.ensure_races
        self._session_panel.analysis_panel.races_loaded.connect(self._strategy.v3.races_ready)
        self._strategy.v3.competition = self._competition
        self._session_panel.analysis_panel.strategy_requested.connect(self._open_strategy_evidence)
        self._competition.phase_requested.connect(self._open_phase)
        self._session.changed.connect(self._competition.refresh)       # driver, mode or Base: refresh() follows
        # ENGINEER-AI-01: the conversation reads the bar's labelled lines and hands remarks to Guided session
        self._cycle.extra = lambda: getattr(self._competition, 'chat_lines', {})
        self._cycle.driver = self._driver_answers(journal_path)
        self._cycle.link_requested.connect(self.open_link)
        self._live.plan_event = lambda: getattr(self._competition, 'current', None)   # PIT-WALL-02: its V3 plan
        self._cycle.words_requested.connect(self._words_to_session)
        self._cycle.report_heard.connect(self._v3.suggest_feel)       # ENGINEER-V4: chat -> A/B/A feeling
        self._cycle.goals_heard.connect(self._v3.set_goals)
        if journal_path:                         # tests stay hermetic: the opt-in sits next to the journal
            self._cycle.settings_path = self._journal.with_name('engineer_ai.json')
            self._cycle._show_ai()
        self._use_lmu_setups()

    def _open_telemetry_for_session(self, file_path: str, segment_checked: bool = False, *, expected_sha=None):
        """DATA-02J: switch to offline Telemetry and load exactly the selected recording."""
        path = Path(file_path)
        if not path.is_file():
            self._race_focus = self._race_note = None   # CODEX-UI-REVIEW-01: a focus never waits for another file
            return
        if not segment_checked and getattr(self, '_segment_rid', None) is not None:
            # RACE-DATA-02: a new navigation: a pending extraction must never replace what is asked now
            self._segments.cancel(silent=True)
            self._segment_rid = None
        if not expected_sha and not segment_checked and self._has_restart(path):
            # SEGMENT-01: D1 rejects it as a whole; its longest verifiable epoch is copied (read-only) and opened
            from stintoryx.ui.widgets.race_stint_texts import text as stint_text
            self.show_telemetry()
            self._telemetry.stop()
            self._telemetry._status.setText(stint_text('segment_opening', name=path.name))
            self._segment_source = str(path)
            want = getattr(self, '_segment_wanted', None)   # RACE-DATA-02: one chosen epoch of THIS file, not the longest
            if want and want[0] != str(path):
                want = self._segment_wanted = None
            self._segment_rid = self._segments.start({'path': str(path), 'segment': want[2]} if want else
                                                     {'path': str(path)})
            return
        self.show_telemetry()
        # A read still running for another file would make load_file a no-op: cancel it first.
        self._telemetry.stop()
        if expected_sha:
            self._telemetry.load_file(path, expected_sha=expected_sha)
        else:
            self._telemetry.load_file(path)
        # the pending focus belongs to THIS load (the file Telemetry really started reading), never to a later one
        self._race_focus_path = self._telemetry_path if getattr(self, '_race_focus', None) else None

    def _has_restart(self, path):
        sessions = getattr(self._session_panel, '_real_sessions', None) or []
        sess = next((s for s in sessions if Path(s.file_path) == path), None)
        return 'time_nonmonotonic' in (getattr(sess, 'analysis_reason', '') or '')

    def _on_segment(self, _rid, items):
        if _rid != getattr(self, '_segment_rid', _rid):
            return                                   # RACE-DATA-02: an answer to a request already replaced
        result = next((i for i in items if i.get('type') == 'result'), None)
        want, self._segment_wanted = getattr(self, '_segment_wanted', None), None
        if result and want:                         # RACE-DATA-02: exactly that recording and epoch, or nothing
            prov = result.get('provenance') or {}
            if (want[1] and prov.get('source_sha256') != want[1]) or prov.get('segment') != want[2]:
                self._race_focus = self._race_note = None
                self._on_segment_failed(_rid, 'segment_mismatch')
                return
        if result and Path(result.get('path', '')).is_file():
            self._segment_rid = None
            self._open_telemetry_for_session(result['path'], segment_checked=True)
        else:
            reason = next((i.get('reason') for i in items if i.get('type') == 'error'), 'read_failed')
            self._on_segment_failed(_rid, reason)

    def _on_segment_failed(self, _rid, reason):
        if _rid != getattr(self, '_segment_rid', _rid):
            return
        self._segment_rid = None
        from stintoryx.ui.widgets.race_stint_texts import text as stint_text
        source = getattr(self, '_segment_source', None)
        self._segment_wanted = None
        if source:                                   # the original as it is: D1 states its own reason
            self._open_telemetry_for_session(source, segment_checked=True)
            self._telemetry._status.setText(stint_text('segment_failed', name=Path(source).name, reason=reason))

    def show_telemetry(self):
        """Telemetría on its Vueltas page (the protected TelemetryPreview)."""
        self._pages.setCurrentWidget(self._telemetry_page)
        self._telemetry_page.stack.setCurrentIndex(0)

    def _ask_engineer_about_race(self, analysis, matches):
        """Análisis de carrera -> Ingeniero > Carrera, with that race and its recordings."""
        coverage = getattr(self._session_panel.analysis_panel, 'engineer_coverage', None)   # RACE-DATA-02
        self._race_context.set_race(analysis, matches, coverage=coverage)
        self._pages.setCurrentWidget(self._engineer_scroll)
        self._engineer.stack.setCurrentWidget(self._race_context)

    def _race_context_back(self):
        self._pages.setCurrentWidget(self._history_scroll)
        self._session_panel._views.setCurrentWidget(self._session_panel.analysis_panel)

    def _race_remarks_to_session(self, words):
        """The driver's remarks become the Guided session's sensations draft (its own identity checks then apply);
        ENGINEER-V2: the race's hypotheses and provenance go with them, to inform this preparation."""
        from stintoryx.engineering import engineer_cycle
        if words:
            self._session._feel.setPlainText(words)
        self._session.set_race_note(engineer_cycle.race_note(self._race_context.report))
        self._engineer.stack.setCurrentWidget(self._session)

    _ENGINEER_PAGES = ('session', 'diagnosis', 'memory', 'diary', 'race')

    def _words_to_session(self, words):
        """ENGINEER-AI-01: what the driver told the Engineer becomes the Guided session's draft; reading it, and
        everything after, stays the driver's step there."""
        if words:
            self._session._feel.setPlainText(words)
        self._open_engineer_page('session', 'diagnose')

    def _live_identity(self):
        """COMPETITION-CENTER-01: what En directo is showing (its source, state, car and circuit), read-only."""
        frame = ((self._live.hub.frame or {}).get('frame') or {})
        return {'source': self._live.source, 'state': (self._live.hub.status or {}).get('state'),
                'car': frame.get('car'), 'track': frame.get('track')}

    def _open_phase(self, phase):
        """Preparar -> Estrategia; Competir -> Telemetría > En directo; Analizar -> Historial > Análisis de carrera."""
        if phase == 'prepare':
            self._pages.setCurrentWidget(self._strategy)
        elif phase == 'compete':
            self._pages.setCurrentWidget(self._telemetry_page)
            self._telemetry_page.stack.setCurrentWidget(self._live)
        else:
            self._pages.setCurrentWidget(self._history_scroll)
            self._session_panel._views.setCurrentWidget(self._session_panel.analysis_panel)

    def _open_engineer_page(self, page, step=''):
        """ENGINEER-V2: where a step of the cycle or an answer of the Engineer points."""
        if page == 'competition':
            self._competition._btn_detail.setChecked(True)
            return
        if page == 'coach':
            self._pages.setCurrentWidget(self._coach_scroll)
            return
        if page == 'setup':
            self._pages.setCurrentIndex(0)
            self._setup_views.stack.setCurrentIndex(1)          # Comparar: Base and Candidate
            return
        self._pages.setCurrentWidget(self._engineer_scroll)
        self._engineer.stack.setCurrentIndex(self._ENGINEER_PAGES.index(page))
        if page == 'session' and step:
            self._session.show_step(step)
        self.engineer_opened.emit(page, step)

    def _resume_test(self, record):
        """Continue a pending test after a restart: its own Base (same bytes and circuit) from the setups folder,
        never another one; then its objective and conditions."""
        from stintoryx.core.race_identity import circuit_key
        from stintoryx.ui.widgets.engineer_cycle_texts import text as cycle_text
        if not record:
            return False
        track = circuit_key(record['context'][2] or '')
        files = sorted({*self._folder.glob('*.svm'), *self._folder.glob('*/*.svm')})[:400] if self._folder else []
        for path in files:
            try:
                setup = self._confirmed(read_setup(path))
            except (OSError, ValueError, UnicodeError):
                continue
            if setup.digest == record['setup']['digest'] and circuit_key(setup.track_identity[0] or '') == track:
                self.load_setup(path)
                self._session.restore_from(record)
                self._open_engineer_page('session', 'test')
                self._cycle.say(cycle_text('resumed', date=record['created'][:10]))
                return True
        self._cycle.say(cycle_text('resume_missing', setup=record['setup']['name']))
        return False

    def _open_race_moment(self, path, start, end, note=None, *, sha=None):
        """Open the race's recording and, once it is loaded, focus the lap (its session time = the GPS clock)."""
        self._race_focus, self._race_note, self._race_focus_path = (start, end), note, None
        if sha:
            self._open_telemetry_for_session(path, expected_sha=sha)
        else:
            self._open_telemetry_for_session(path)

    def _open_race_selection(self, sel):
        """RACE-DATA-02: a lap or a run of laps of a rebuilt race, in its own source and GPS interval. An epoch of a
        restarted recording is extracted by SEGMENT-01 (that epoch) and checked against its provenance first."""
        from stintoryx.ui.widgets.race_story_texts import text as story_text
        a, b = sel['laps']
        note = story_text('focus.lap', a=a, file=sel['file']) if a == b else \
            story_text('focus.range', a=a, b=b, file=sel['file'])
        if not sel.get('segment'):
            self._segment_wanted = None
            self._open_race_moment(sel['path'], sel['start'], sel['end'], note)
            return
        self._race_focus, self._race_note, self._race_focus_path = (sel['start'], sel['end']), note, None
        path = Path(sel['path'])
        self._segment_wanted = (str(path), sel.get('sha'), sel['segment'])
        if not path.is_file():
            self._race_focus = self._race_note = self._segment_wanted = None
            return
        self._open_telemetry_for_session(str(path))

    def _tell_recording_views(self, path):
        self._track_view.set_recording(path)
        self._coach.set_recording(path)
        self._stint.set_recording(path)

    def _apply_race_focus(self, identity):
        if identity is not None and getattr(self, '_telemetry_pending_evidence', None):
            path, expected = self._telemetry_pending_evidence
            self._telemetry_pending_evidence = None
            if self._telemetry.recording_sha == expected:
                self._tell_recording_views(path)
        if identity is None or self._race_focus is None:     # None: a recording being cleared, not the one loaded
            return
        focus, self._race_focus = self._race_focus, None
        note, self._race_note = getattr(self, '_race_note', None), None
        if getattr(self, '_race_focus_path', None) is None or self._race_focus_path != self._telemetry_path:
            return                               # CODEX-UI-REVIEW-01: loaded another file than the one asked for
        # select the lap that contains the interval first (its events and the lap list follow), then the sub-interval
        for index, entry in enumerate(getattr(self._telemetry, '_lap_entries', None) or []):
            span = entry.get('gps_span')
            if span and span[0] - 0.02 <= focus[0] and focus[1] <= span[1] + 0.02:
                combo = self._telemetry._lap_combo
                if combo.currentIndex() != index:
                    combo.setCurrentIndex(index)
                else:
                    self._telemetry._on_lap_selected(index)
                break
        else:
            # RACE-DATA-02: a run of laps fits no single trace: its FIRST lap is selected, the timeline shows them all
            for index, entry in enumerate(getattr(self._telemetry, '_lap_entries', None) or []):
                span = entry.get('gps_span')
                if span and span[0] - 0.02 <= focus[0] <= span[1] and entry.get('kind') == 'trace':
                    combo = self._telemetry._lap_combo
                    if combo.currentIndex() != index:
                        combo.setCurrentIndex(index)
                    else:
                        self._telemetry._on_lap_selected(index)
                    break
        self._telemetry._timeline.focus_interval(*focus)
        if note:
            from PySide6.QtCore import QTimer
            from stintoryx.ui.widgets.performance_lab_texts import text as lab_text
            status = self._telemetry._status    # Telemetry writes its «loaded» status right after this signal

            def tell():
                status.setText(f"{status.text()} · {lab_text('focus_note', what=note)}")
            QTimer.singleShot(0, tell)

    def _open_lab_segment(self, path, start, end, note):
        """COACH-02: one lab segment of one lap, opened on the Telemetry timeline at exactly its GPS interval; the
        Entrenador keeps its selection, and Telemetry says where it came from."""
        self._open_race_moment(path, start, end, note)

    def _open_lab_ab(self, ref_uid, cand_uid):
        """COACH-02: both laps preselected in History > Compare A/B (needs the History catalogue loaded)."""
        panel = self._session_panel.compare_panel
        known = {c.lap_uid for c in panel._choices}
        if ref_uid not in known or cand_uid not in known:  # CODEX-UI-REVIEW-01: check both before touching the pair
            self._coach_page.lab.ab_failed()
            return False
        panel.select('a', ref_uid)
        panel.select('b', cand_uid)
        self._pages.setCurrentWidget(self._history_scroll)
        self._session_panel._views.setCurrentWidget(panel)
        panel.run()
        return True

    def _open_race_ab(self, fast_uid, slow_uid):
        """RACE-DATA-01: the fastest and slowest confirmed laps of a race in History > Compare A/B."""
        from stintoryx.ui.widgets.race_story_texts import text as story_text
        if not self._open_lab_ab(fast_uid, slow_uid):
            self._session_panel.analysis_panel.story._status.setText(story_text('ab_none'))

    def _open_race_lab(self, sha):
        """RACE-DATA-01: the confirmed recording of a race in Entrenador > Laboratorio (its identity, type Race)."""
        coach = self._coach_page
        from stintoryx.driving import performance_coach as pc
        for ident in coach.identities:
            rows = pc.sessions(coach._index, ident['key'], 'Race')
            k = next((i for i, r in enumerate(rows) if r['sha'] == sha), None)
            if k is None:
                continue
            coach._identity.setCurrentIndex(coach._identity.findData(ident['key']))
            coach._type.setCurrentIndex(coach._type.findData('Race'))
            coach.analyse_history()
            coach.analyse_session(k)
            self._pages.setCurrentWidget(self._coach_scroll)
            return True
        from stintoryx.ui.widgets.race_story_texts import text as story_text
        self._session_panel.analysis_panel.story._status.setText(story_text('lab_none'))
        return False

    def _open_engineer_evidence(self, target):
        page, sha = target['page'], target.get('sha')
        if page == 'setup_parameter':
            for category, entries in self._garage._entries.items():
                for param, _slot, _candidate in entries:
                    if (param.section, param.key, param.raw) == (target['section'], target['param'], target['raw']):
                        self._pages.setCurrentWidget(self._setup_scroll)
                        self._setup_views.stack.setCurrentWidget(self._garage)
                        self._garage.show_category(category)
                        self._garage.select(param)
                        return
        elif page == 'history':
            self._open_history_recording(sha)
        elif page == 'coach':
            self._open_engineer_page('coach')
            if not self._coach_page.show_in_history(sha):
                self._coach_page.show_section('evolution')
                self._coach_page.short_tests.select_recording(sha)
        elif page == 'recording' and sha:
            session = self._session.context_for_sha(sha)
            path = next((s.file_path for s in self._session._sessions() if s.file_sha256 == sha), None)
            if path is None:
                row = self._v3._row(sha)
                path = (row or {}).get('path')
            if path and target.get('window'):
                self._open_race_moment(str(path), *target['window'], sha=sha)
            elif path and session.get('telemetry') == 'compatible':
                self._open_telemetry_for_session(str(path), expected_sha=sha)

    def _driver_answers(self, journal_path):
        """The Engineer's answers about the driver's own data; with a test journal everything sits next to it."""
        from stintoryx.engineering.driver_answers import DriverAnswers, Sources
        from stintoryx.engineering.driver_memory import MEMORY_PATH, DriverMemory
        folder = self._journal.parent if journal_path else None
        here = {} if folder is None else {k: folder / name for k, name in (
            ('index_path', 'race_catalog_index.json'), ('events_path', 'race_events.json'),
            ('engineer_log', 'race_engineer_sessions.json'), ('training_path', 'race_training.json'),
            ('plans_path', 'strategy_plans.json'), ('profile_path', 'race_driver_profile.json'),
            ('style_path', 'race_driver_style.json'), ('log_folder', 'race_logs'))}
        lmu = self._lmu
        return DriverAnswers(Sources(results_dir=lambda: lmu.install(refresh=True).folder('results'),
                                     journal_path=self._journal, **here),
                             memory=DriverMemory(folder / MEMORY_PATH.name if folder else MEMORY_PATH))

    def open_link(self, target):
        """CHAT-CORE-02: where an answer about the driver's data points, through the navigation that already exists. Returns
        False when the target is malformed or no longer valid (nothing is opened then)."""
        if not isinstance(target, dict):
            return False
        page = target.get('page')
        path = target.get('path')
        if page in ('lap', 'telemetry'):
            if not isinstance(path, str) or not path.lower().endswith('.duckdb') or not Path(path).is_file():
                return False
            if page == 'lap':
                start, end = target.get('start'), target.get('end')
                if not all(isinstance(v, (int, float)) for v in (start, end)) or start >= end:
                    return False
                self._open_race_moment(path, float(start), float(end), str(target.get('note') or '')[:120] or None)
            else:
                self._open_telemetry_for_session(path)
            return True
        if page == 'coach':
            key = target.get('key')
            combo = getattr(self._coach_page, '_identity', None)
            if isinstance(key, str) and combo is not None and combo.findData(key) >= 0:
                combo.setCurrentIndex(combo.findData(key))
            self._open_engineer_page('coach')
            return True
        if page == 'ab':
            a, b = target.get('a'), target.get('b')
            return isinstance(a, str) and isinstance(b, str) and self._open_lab_ab(a, b)
        if page == 'engineer':
            sub = target.get('sub')
            self._open_engineer_page(sub if sub in self._ENGINEER_PAGES else 'session')
            return True
        if page == 'competition':
            self._open_engineer_page('competition')
            return True
        if page == 'strategy':
            ident = target.get('identity')
            if isinstance(ident, (list, tuple)) and len(ident) == 2 and all(isinstance(x, str) for x in ident):
                self._open_strategy_evidence(tuple(ident))
            else:
                self._open_phase('prepare')
            return True
        if page in ('races', 'live'):
            self._open_phase('analyse' if page == 'races' else 'compete')
            return True
        return False

    def _open_strategy_evidence(self, identity):
        """STRATEGY-V3: from a rebuilt race to Estrategia › Alternativas con evidencia, its car and circuit read."""
        v3 = self._strategy.v3
        v3.refresh_identities(select=tuple(identity))
        self._pages.setCurrentWidget(self._strategy)
        self._strategy._sections.stack.setCurrentIndex(2)
        return v3.read(tuple(identity))

    def _open_race_competition(self):
        """RACE-DATA-01: the Competition Center's detail with this race on screen (it links it from there)."""
        self._competition._btn_detail.setChecked(True)
        self._competition.refresh()
        return True

    def _focus_lap(self, start, end):
        """STINT-01: a lap chosen in Stint opens on the Telemetry timeline (same lap list, same cursor)."""
        if self._stint.shown_path != self._telemetry_path:
            # Stint follows another recording (Guided session): load it, never focus a foreign timeline.
            self._open_telemetry_for_session(self._stint.shown_path)
            return
        self._telemetry_page.stack.setCurrentIndex(0)
        entries = getattr(self._telemetry, '_lap_entries', None) or []
        for index, entry in enumerate(entries):
            span = entry.get('gps_span')
            if span and abs(span[0] - start) < 0.02 and abs(span[1] - end) < 0.02:
                combo = getattr(self._telemetry, '_lap_combo', None)
                if combo is not None and combo.currentIndex() != index:
                    combo.setCurrentIndex(index)       # its own handler focuses the timeline
                else:
                    self._telemetry._on_lap_selected(index)
                return
        self._telemetry._timeline.focus_interval(start, end)

    @property
    def history_panel(self):
        return self._session_panel

    def shutdown(self):
        """Ends this view's own work: live reader and demo, readers, the second screen. Called when Stintoryx closes."""
        self._segment_rid = None                   # a late extraction never reopens Telemetry on a closed view
        self._segments.cancel(silent=True)
        self._session_panel.stop()
        self._strategy.v3.stop()                   # PERF-STRATEGY-01: no late reply starts another read
        self._telemetry.stop()
        self._coach.stop()
        self._v3.shutdown()
        self._stint.stop()
        self._live.stop()
        if self._live.window is not None:
            self._live.window.close()
        self._track_view.close_windows()
        self._session_panel.results_panel.stop()
        self._session_panel.log_panel.stop()
        self._session_panel.analysis_panel.stop()
        from stintoryx.engineering import engineer_cycle
        engineer_cycle.publish(None)
        from stintoryx.engineering import engineer_v4
        engineer_v4.publish(None)
        self._cycle._worker.cancel()
        self._cycle._lister.cancel()
        self._cycle._reader.shutdown()
        self._coach_page.shutdown()

    def closeEvent(self, event):
        self.shutdown()
        super().closeEvent(event)

    def _confirm_track(self, candidate):
        setup = self._candidate if candidate else self._base
        if setup is None:
            return
        # ENG-A: pick a known circuit (free text still allowed); one name per circuit keeps one memory.
        from stintoryx.core.race_identity import CIRCUITS, canonical_circuit, circuit_display
        names = [display for display, _ in CIRCUITS.values()]
        current = circuit_display(canonical_circuit(setup.track_identity[0])) or setup.confirmed_track
        text, accepted = QInputDialog.getItem(self, tr('race.confirm_track'), tr('race.confirm_track_notice'),
                                              names, names.index(current) if current in names else 0, True)
        if accepted:
            text = circuit_display(canonical_circuit(text)) or text.strip()
            try:
                confirmed = confirm_track(setup, text)
            except ValueError:
                self._status.setText(tr('race.track_conflict'))
                return
            path = self._memory_path()
            if path is not None:
                try:
                    from stintoryx.setups.race_setup_memory import save_track
                    save_track(confirmed, text, path)
                except (OSError, ValueError):
                    self._status.setText(tr('race.track_not_saved'))
            if candidate:
                self._candidate = confirmed
            else:
                self._base = confirmed
            self._setups_cache = (object(), [])          # folder setups re-read with the confirmation
            self._refresh()

    def _memory_path(self):
        return getattr(getattr(self, '_session_panel', None), '_memory_path', None)

    def _confirmed(self, setup):
        """The .svm with the driver's stored circuit confirmation applied (memory unreadable: as read)."""
        path = self._memory_path()
        if path is None or setup is None:
            return setup
        from stintoryx.setups.race_engineer import with_confirmation
        from stintoryx.setups.race_setup_memory import load_memory
        memory, error = load_memory(path)
        return setup if error else with_confirmation(setup, memory)

    def _clear_comparison(self):
        self._table.setRowCount(0)
        self._comments.setRowCount(0)
        self._tabs.setTabText(0, tr('race.internal_tab'))
        self._tabs.setTabText(1, tr('race.comments_tab'))

    def _use_lmu_setups(self):
        """Open the LMU setups folder unless the user already picked one."""
        setups = self._lmu.install().folder('setups')
        if self._folder is None and setups is not None:
            self.set_folder(setups)

    def _choose_folder(self):
        selected = QFileDialog.getExistingDirectory(self, tr('race.folder'),
                                                    str(self._folder or self._lmu.start_dir('setups')))
        if selected:
            self._lmu.remember('setups', selected)
            self.set_folder(Path(selected))

    def set_folder(self, path):
        self._base = self._candidate = None
        self._send_base_to_coach()
        self._summary.clear()
        self._shell.set_setups(None, None)
        self._track.set_svm_track(None)
        self._save.setEnabled(False)
        self._clear_comparison()
        path = Path(path)
        if not path.is_dir():
            self._folder = None
            self._status.setText(tr('race.empty'))
            self._fill_pickers()
            return
        self._folder = path
        self._status.setText(tr('race.folder_ready'))
        self._fill_pickers()

    def _fill_pickers(self):
        files = sorted({*self._folder.glob('*.svm'), *self._folder.glob('*/*.svm')})[:400] if self._folder else []
        for picker in self._pickers.values():
            picker.clear()
            picker.addItem(tr('race_nav.pick'), None)
            for path in files:
                picker.addItem(str(path.relative_to(self._folder)), str(path))

    def _pick(self, candidate):
        path = self._pickers[candidate].currentData()
        if path:
            self.load_setup(Path(path), candidate)

    def _choose_file(self, candidate):
        selected, _ = QFileDialog.getOpenFileName(self, tr('race.candidate' if candidate else 'race.base'),
                                                  str(self._folder or self._lmu.start_dir('setups')),
                                                  'LMU setup (*.svm)')
        if selected:
            self._lmu.remember('setups', selected)
            self.load_setup(Path(selected), candidate)

    def load_setup(self, path, candidate=False):
        try:
            setup = self._confirmed(read_setup(path))
            if candidate:
                self._candidate = setup
            else:
                self._base, self._candidate = setup, None
            self._refresh()
        except (OSError, ValueError, UnicodeError):
            if candidate:
                self._candidate = None
            else:
                self._base = self._candidate = None
            self._refresh_summary()
            self._clear_comparison()
            self._save.setEnabled(False)
            self._status.setText(tr('race.read_failed'))

    def _refresh_summary(self):
        lines = []
        for key, setup in (('baseline_name', self._base), ('candidate_name', self._candidate)):
            if setup:
                lines.append(tr('race.setup_summary', role=tr(f'race.{key}'), name=setup.name,
                                car=setup.car, track=(setup.track_identity[0] or tr('race.unknown_track')) + ' [' + tr(f'race.source.{setup.track_identity[1]}') + ']',
                                count=len(setup.parameters)))
        self._summary.setText('\n'.join(lines))
        self._garage.set_setups(self._base, self._candidate, self._garage_evidence())
        self._shell.set_setups(self._base, self._candidate)
        if hasattr(self, '_session'):        # first: the coach reads this setup's evidence contexts from it
            self._session.refresh_setup()
        if hasattr(self, '_coach'):
            self._coach.refresh_setup()
        self._send_base_to_coach()
        self._strategy.set_base(self._base)        # RACE-CONTEXT-03: Strategy's plan and evidence see the Base
        if hasattr(self, '_track'):
            # The circuit card attributes its value to the .svm file: only the circuit written inside
            # the file qualifies. User-confirmed and folder-derived names keep their own provenance
            # in the shell header card and are never presented as file content here.
            track, source = self._base.track_identity if self._base else ('', 'unknown')
            self._track.set_svm_track(track if source == 'internal' else None)

    def _garage_evidence(self):
        """(raw -> menu text) pairs of the driver's own .svm of the Base car: names hypothetical indices."""
        if self._base is None:
            return {}
        if getattr(self, '_evidence_cache', (object(),))[0] != self._folder:
            from stintoryx.engineering.race_engineer_coach import svm_evidence
            self._evidence_cache = (self._folder, svm_evidence(self._folder_setups()))
        loaded = [s for s in (self._base, self._candidate) if s is not None]
        from stintoryx.engineering.race_engineer_coach import svm_evidence
        merged = {k: dict(v) for k, v in self._evidence_cache[1].get(self._base.car, {}).items()}
        for key, values in svm_evidence(loaded).get(self._base.car, {}).items():
            merged.setdefault(key, {}).update(values)
        return merged

    def _folder_setups(self):
        """The driver's .svm files of the chosen folder (read-only, cached per folder)."""
        if getattr(self, '_setups_cache', (object(),))[0] != self._folder:
            setups, self._setups_saved = [], {}
            files = sorted({*self._folder.glob('*.svm'), *self._folder.glob('*/*.svm')})[:400] if self._folder else []
            memory = None
            if self._memory_path() is not None:
                from stintoryx.setups.race_setup_memory import load_memory
                memory, error = load_memory(self._memory_path())
                memory = None if error else memory
            from stintoryx.setups.race_engineer import with_confirmation
            for path in files:
                try:
                    setup = read_setup(path)
                except (OSError, ValueError, UnicodeError):
                    continue
                setups.append(with_confirmation(setup, memory) if memory else setup)
                try:                    # COACH-SETUP-LINK-01: when the file was last saved (UTC), to explain a short test
                    self._setups_saved[setup.digest] = datetime.fromtimestamp(
                        path.stat().st_mtime, timezone.utc).isoformat(timespec='seconds')
                except OSError:
                    pass
            self._setups_cache = (self._folder, setups)
        return self._setups_cache[1]

    def _send_base_to_coach(self):
        """COACH-SETUP-LINK-01: the Coach lists the recordings of this Base among the folder's .svm files."""
        if hasattr(self, '_coach_page'):
            setups = self._folder_setups() if self._base is not None else []
            self._coach_page.set_setup(self._base, setups, self._memory_path(), getattr(self, '_setups_saved', {}))

    def _diagnose_recording(self, path):
        """COACH-SETUP-LINK-01: Ingeniero > Diagnóstico over one recording (its partial segments when it has no
        complete lap: the Diagnosis' own rule)."""
        if Path(path).is_file():
            self._coach.analyze_paths([path])
            self._open_engineer_page('diagnosis')

    def _open_history_recording(self, sha):
        if not self._session_panel.show_recording(sha):
            from stintoryx.ui.widgets.performance_coach_texts import text as coach_text
            self._session_panel.show_catalog()
            self._session_panel._catalog_status.setText(coach_text('link.catalog_missing'))
        self._pages.setCurrentWidget(self._history_scroll)

    def _setup_corrections(self):
        """Recordings the driver linked to a .svm by hand (History memory), by recording SHA."""
        from stintoryx.setups.race_setup_memory import load_memory
        path = self._session_panel._memory_path
        return load_memory(path)[0]['corrections'] if path is not None else {}

    def _development_for(self, setup, objective):
        """RACE-ENGINEER-04 development of the recordings that started with this .svm (History memory), or ''."""
        from stintoryx.setups import race_setup_memory as mem
        panel = self._session_panel
        used = [s for s in getattr(panel, '_real_sessions', None) or []
                if (getattr(s, 'car_setup', None) or {}).get('values')
                and getattr(s, 'data_status', '') == 'VERIFIED_READY']
        used = [s for s in used for c in [mem.compare(s.car_setup, setup)]
                if c['coverage'] >= mem.MIN_COVERAGE and len(c['core']) <= mem.PROBABLE_MAX]
        if not used or panel._memory_path is None:
            return ''
        memory, _ = mem.load_memory(panel._memory_path)
        if panel._memory_groups is None:
            panel._memory_groups = mem.build_memory(panel._real_sessions, memory)
        group, _version = mem.recall(max(used, key=lambda s: s.session_date), panel._memory_groups)
        return panel._development_html(group, 'qualifying' if objective == 'qualifying' else 'race', memory) \
            if group else ''

    def _fit_difference_columns(self, table):
        table.resizeColumnsToContents()
        # Keep identifiers readable without allowing an arbitrary file value
        # to expand a column beyond the usable viewport. Full text is in tooltips.
        for column, maximum in enumerate((150, 240, 190, 190, 280, 280)):
            table.setColumnWidth(column, min(maximum, max(100, table.columnWidth(column))))
        table.resizeRowsToContents()

    def _trial_key(self):
        """Identity of the trial the form would record; None without both setups."""
        if not self._base or not self._candidate:
            return None
        return (self._base.digest, self._candidate.digest, self._symptom.text().strip(),
                self._result.text().strip(), self._decision.currentData())

    def _update_save_state(self, *_):
        # AUD-03: the trial just recorded cannot be recorded again; any change re-enables Save.
        key = self._trial_key()
        self._save.setEnabled(self._eligible and key is not None and key != self._saved_key)

    def _refresh(self):
        self._refresh_summary()
        self._eligible = False
        self._save.setEnabled(False)
        self._clear_comparison()
        if self._base is None:
            self._status.setText(tr('race.empty'))
            return
        base = self._base
        self._status.setText(tr('race.internal_values'))
        if self._candidate:
            try:
                differences = compare_setups(base, self._candidate)
                comments = compare_setups(base, self._candidate, comments_only=True)
            except ValueError:
                self._status.setText(tr('race.incompatible'))
                return
            self._status.setText(self._status.text() + '\n' + tr('race.compared',
                name=self._candidate.name, count=len(differences)))
            if base.track_identity[1] not in ('internal','user') or self._candidate.track_identity[1] not in ('internal','user'):
                self._status.setText(self._status.text() + '\n' + tr('race.track_unverified'))
            self._eligible = len(differences) == 1 and all(p is not None for p in differences[0])
            self._update_save_state()
        else:
            differences = [(p, None) for p in base.parameters]
        self._fill_table(self._table, sorted(differences, key=_garage_key))
        if self._candidate:
            self._fill_table(self._comments, comments)
            self._tabs.setTabText(0, tr('race.internal_tab') + f' ({len(differences)})')
            self._tabs.setTabText(1, tr('race.comments_tab') + f' ({len(comments)})')
            if comments:
                self._status.setText(self._status.text() + '\n' + tr('race.comments_warning'))

    def _fill_table(self, table, differences):
        for old, new in differences:
            p = old or new
            values = [garage_label(p.section), p.key, old.raw if old else '—', new.raw if new else '—',
                      old.annotation if old else '—', new.annotation if new else '—']
            row = table.rowCount()
            table.insertRow(row)
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                table.setItem(row,col,item)
        self._fit_difference_columns(table)

    def _load_history(self):
        """ARCH-FIX-03: the Diary is ONE list: every journal trial (manual, driving, guided, session comparison),
        then the read-only rows written before the single journal (session_history.trials). Test-mode rows stay
        out (read_trials keeps them apart)."""
        try:
            rows = list(read_trials(self._journal))
            store = getattr(self, '_session_store', None)     # the Diary list is built before the store exists
            try:
                rows += [{'base': '', 'change': ', '.join(t.changed_internal_keys), 'symptom': t.symptom,
                          'result': t.result, 'decision': t.decision} for t in (store.legacy_trials() if store else ())]
            except HistoryError:
                pass                                   # an unreadable legacy section never hides the journal
            self._history.setRowCount(0)
            for entry in rows:
                row = self._history.rowCount()
                self._history.insertRow(row)
                for col,key in enumerate(('base','change','symptom','result','decision')):
                    value = (tr(f'race_setup.{entry[key]}') if entry[key] == 'undecided'
                             else tr(f'race.{entry[key]}')) if key == 'decision' else entry[key]
                    item = QTableWidgetItem(value)
                    item.setToolTip(value)
                    self._history.setItem(row,col,item)
        except (OSError, ValueError):
            self._status.setText(tr('race.journal_failed'))

    def _record(self):
        if not self._base or not self._candidate or self._trial_key() == self._saved_key:
            return  # AUD-03: the same trial is never recorded twice, whatever triggered the save
        try:
            record_trial(self._base,self._candidate,self._symptom.text(),self._result.text(),
                         self._decision.currentData(),self._journal)
        except (OSError, ValueError):
            self._status.setText(tr('race.save_failed'))
            return  # nothing recorded: Save stays available to retry
        self._saved_key = self._trial_key()
        self._load_history()
        self._refresh()
        self._status.setText(tr('race.saved') + '\n' + self._status.text())

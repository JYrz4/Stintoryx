"""PERFORMANCE-COACH-01: the Entrenador page. Analizar historial -> Detectar oportunidad -> Preparar entrenamiento ->
Comparar resultados -> Evaluar progreso -> Recordar conclusiones, over the catalogue index and the existing Stint
reader (isolated process, read-only). The reasoning lives in stintoryx.driving.performance_coach; this page only shows it."""
from __future__ import annotations

from stintoryx.core.paths import USER_DIR
import json
from pathlib import Path

from PySide6.QtCore import QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
                               QPushButton, QSizePolicy, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from stintoryx.driving import performance_coach as pc
from stintoryx.driving import performance_lab as pl
from stintoryx.ui.widgets.performance_coach_texts import text
from stintoryx.ui.widgets.performance_lab_panel import DrivingLabPanel
from stintoryx.ui.widgets.performance_lab_texts import text as lab_text
from stintoryx.ui.widgets.race_history_panel import text_label
from stintoryx.ui.widgets.race_stint_panel import StintReader

PROFILE_PATH = USER_DIR / 'config' / 'race_driver_profile.json'
_GREEN, _BLUE, _GREY, _AMBER = '#22c55e', '#38bdf8', '#7d8590', '#f59e0b'


def _n(v, fmt='{:.3f}'):
    return text('na') if v is None else fmt.format(v)


class CoachChart(QWidget):
    """A small read-only chart: series of (x, y) points as lines or dots, plus an optional horizontal target."""

    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.title, self.series, self.target = title, [], None
        self.setMinimumHeight(170)
        self.setAccessibleName(title)

    def set_series(self, series, target=None):
        """series: [(label, colour, [(x, y)], 'line' | 'dots')]."""
        self.series, self.target = [s for s in series if s[2]], target
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h, left, top, bottom = self.width(), self.height(), 56, 20, 18
        studio = self.property("studio") is True
        if studio:
            from stintoryx.ui.studio.skin import COLORS, blend, readable
            p.fillRect(self.rect(), QColor(COLORS["bg_input"]))
            p.setPen(QColor(COLORS["text_dim"]))
            bottom = 26
        else:
            p.setPen(QColor(_GREY))
        p.drawText(left, 14, self.title)
        pts = [pt for s in self.series for pt in s[2]] + ([(0, self.target)] if self.target is not None else [])
        if not pts:
            p.drawText(left, h // 2, text('na'))
            return
        xs, ys = [x for x, _ in pts], [y for _, y in pts]
        x0, x1 = min(xs), max(xs) if max(xs) > min(xs) else min(xs) + 1
        y0, y1 = min(ys), max(ys)
        pad = (y1 - y0) * 0.1 or 0.5
        y0, y1 = y0 - pad, y1 + pad

        def at(x, y):
            return QPointF(left + (x - x0) / (x1 - x0) * (w - left - 12), top + (y1 - y) / (y1 - y0) * (h - top - bottom))
        p.drawText(4, top + 10, f'{y1:.2f}')
        p.drawText(4, h - bottom, f'{y0:.2f}')
        p.drawLine(left, top, left, h - bottom)
        if studio:
            p.setPen(QColor(blend(COLORS["bg_input"], COLORS["border"], .67)))
            for y in range(top, h - bottom + 1, max(1, (h - top - bottom) // 4)):
                p.drawLine(left, y, w - 12, y)
        if self.target is not None:
            p.setPen(QPen(QColor(COLORS["warn"] if studio else _AMBER), 1, Qt.DashLine))
            p.drawLine(at(x0, self.target), at(x1, self.target))
        lx = left + 8
        for label, colour, data, style in self.series:
            if studio:
                colour = readable(colour, COLORS["bg_input"], COLORS["text"])
            p.setPen(QPen(QColor(colour), 2))
            p.setBrush(QColor(colour))
            prev = None
            for x, y in data:
                q = at(x, y)
                if style == 'line' and prev is not None:
                    p.drawLine(prev, q)
                p.drawEllipse(q, 3, 3)
                prev = q
            p.drawText(lx, h - 2, label)
            lx += 14 + p.fontMetrics().horizontalAdvance(label) + 12
        p.end()


class ShortTestsBox(QWidget):
    """COACH-03: the short tests of the context (recordings with D1 partial segments and no eligible lap), newest
    first, read on demand with the Engineer's own reader (stintoryx.engineering.race_engineer_coach, isolated process, read-only):
    braking events, coasting, pedal overlap and speeds per D1 partial segment. CALCULATED and descriptive only: no
    lap time, sector, corner or improvement is made from them (the segments cover different parts of the track)."""
    MAX = 8

    def __init__(self, parent=None):
        super().__init__(parent)
        from stintoryx.ui.widgets.race_coach_panel import CoachReader
        self._reader = CoachReader(self)
        self._reader.finished.connect(self._on_read)
        self._reader.failed.connect(self._on_failed)
        self._reader.segments.connect(lambda _rid, seg: setattr(self, '_got', seg))   # sent before 'no_verified_lap'
        self.sessions, self.results, self._queue, self._reading = [], {}, [], None
        self._got, self._then = None, []
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 6, 0, 0)
        title = QLabel(text('short.heading'))
        title.setObjectName('RaceCoachTitle')
        box.addWidget(title)
        self._note = text_label('')
        box.addWidget(self._note)
        self._table = QTableWidget(0, 7)
        self._table.setHorizontalHeaderLabels([text(f'short.col.{c}') for c in
                                               ('date', 'segments', 'duration', 'brakes', 'coast', 'overlap', 'speed')])
        self._table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._table.verticalHeader().hide()
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self._table.horizontalHeader().setStretchLastSection(True)
        box.addWidget(self._table, 1)
        row = QHBoxLayout()
        self._btn = QPushButton(text('short.read'))
        self._btn.clicked.connect(self.read)
        row.addWidget(self._btn)
        row.addStretch(1)
        box.addLayout(row)
        self._status = text_label('')
        box.addWidget(self._status)
        self.set_sessions([])

    def set_sessions(self, sessions):
        """The context's catalogue sessions; only those with partial segments and no eligible lap are kept."""
        short = [x for x in sessions if not pc._laps(x)[0] and (x.get('partial_segment_count') or 0) > 0]
        rows = [x for x in short if x.get('file_path') and Path(x['file_path']).is_file()]
        rows.sort(key=lambda x: x.get('session_date') or '', reverse=True)
        missing = len(short) - len(rows)
        shas = [x['file_sha256'] for x in rows[:self.MAX]]
        if shas == [x['file_sha256'] for x in self.sessions]:
            return
        self._reader.cancel(silent=True)
        self._queue, self._reading, self._then = [], None, []
        self._got = None
        self.sessions = rows[:self.MAX]
        self._note.setText((text('short.note', n=len(rows)) if rows else text('short.none') if not missing else '')
                           + (text('short.missing', n=missing) if missing else ''))
        self._btn.setEnabled(bool(rows))
        self._status.setText('')
        self.render()

    def select_recording(self, sha):
        row = next((i for i, entry in enumerate(self.sessions) if entry['file_sha256'] == sha), None)
        if row is not None:
            self.read(then=lambda: self._table.selectRow(row)
                      if row < len(self.sessions) and self.sessions[row]['file_sha256'] == sha else None)

    def render_button(self):
        n = len(self.pending())
        self._btn.setText(text('short.read_n', n=n) if n else text('short.read_done'))
        self._btn.setEnabled(bool(n) and self._reading is None)

    def pending(self):
        return [x for x in self.sessions if x['file_sha256'] not in self.results]

    def read(self, then=None):
        """Read the unread short tests; `then` (ENGINEER-V5) is called once when none is left to read."""
        if then is not None:
            self._then.append(then)
        if self._reading is not None:
            return                                # already reading: the queue ends with the callbacks
        self._queue = self.pending()
        self._next()

    def _next(self):
        if not self._queue:
            self._reading = None
            self._status.setText('')
            self.render()
            then, self._then = self._then, []
            for f in then:
                f()
            return
        self._reading = self._queue.pop(0)
        self.render_button()
        self._status.setText(text('short.reading', file=self._reading.get('file_name')))
        self._reader.start({'path': self._reading['file_path']})

    def _on_read(self, _rid, items):          # a recording with complete laps answers 'result': not a short test
        self._store(next((i.get('segments') for i in items if i.get('type') == 'segments'), None))

    def _on_failed(self, _rid, _reason):
        # the reader reports 'no_verified_lap' as a failure and sends the segments just before it
        self._store(self._got)

    def _store(self, segments):
        if self._reading is not None:
            sha = self._reading['file_sha256']
            detail = (segments or {}).get('maneuver_analysis') or {}
            self.results[sha] = segments if segments and (not detail or detail.get('sha') == sha) else {}
        self._got = None
        self._next()

    def render(self):
        self.render_button()
        self._table.setRowCount(len(self.sessions))
        for r, x in enumerate(self.sessions):
            seg = self.results.get(x['file_sha256'])
            date = (x.get('session_date') or '')[:16].replace('T', ' ').replace('_', ':')
            if seg is None:
                cells = (date, str(x.get('partial_segment_count') or 0), '—', '—', '—', '—', text('short.unread'))
            elif not seg:
                cells = (date, '0', '—', '—', '—', '—', text('short.unusable'))
            else:
                rows = seg.get('segments') or []
                coast = [s['coasting_share'] for s in rows if isinstance(s.get('coasting_share'), (int, float))]
                overlap = [s['pedal_overlap_s'] for s in rows if isinstance(s.get('pedal_overlap_s'), (int, float))]
                lo = [s['min_kmh'] for s in rows if s.get('min_kmh') is not None]
                hi = [s['max_kmh'] for s in rows if s.get('max_kmh') is not None]
                cells = (date, str(seg.get('count')), f"{seg.get('duration_s')} s", str(seg.get('brake_events')),
                         f"{round(100 * sum(coast) / len(coast), 1)} %" if coast else '—',
                         f"{round(sum(overlap), 2)} s" if overlap else '—',
                         f"{min(lo)}–{max(hi)} km/h" if lo and hi else '—')
            for c, value in enumerate(cells):
                self._table.setItem(r, c, QTableWidgetItem(value))

    def shutdown(self):
        self._queue, self._reading = [], None
        self._reader.cancel(silent=True)


class PerformanceCoachPanel(QWidget):
    open_lap = Signal(str, float, float)          # recording path, GPS start and end of the lap
    open_segment = Signal(str, float, float, str)  # COACH-02: one lab segment of a lap, with what it is
    open_ab = Signal(str, str)                    # COACH-02: two catalogue lap uids for History > Compare A/B
    open_recording = Signal(str)                  # COACH-SETUP-LINK-01: a recording of the Base -> Telemetría
    open_diagnosis = Signal(str)                  # ... -> Ingeniero > Diagnóstico
    open_setup = Signal()                         # ... no Base yet -> Setup
    open_catalog = Signal(str)                    # selected recording -> History catalogue
    history_shown = Signal()                      # COACH-03: the history of the context was (re)analysed

    def set_studio(self):
        for chart in self.findChildren(CoachChart):
            chart.setProperty("studio", True)
        for splitter in self._work_splitters:
            right = splitter.widget(1)
            right.setObjectName("StudioCoachFocus")
            right.layout().setContentsMargins(12, 9, 12, 9)

    def __init__(self, context, index_path, training_path=pc.TRAINING_PATH, profile_path=PROFILE_PATH, parent=None):
        """`context()` -> (driver, demo) of the Guided session; nothing else of the Engineer is read here."""
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._context, self.index_path, self.training_path = context, Path(index_path), Path(training_path)
        self.profile_path = Path(profile_path)
        self._index, self.rows, self.details, self.current, self.opps, self.drills = {}, [], {}, None, [], []
        self._queue, self._reading, self._after_reads, self.evaluation = [], None, None, None
        self.compare_evidence = []                # ENGINEER-AI-04: the last A/B comparison as structured evidence
        self._reader = StintReader(self)
        self._reader.finished.connect(self._on_read)
        self._reader.failed.connect(self._on_failed)
        root = QVBoxLayout(self)
        head = QHBoxLayout()
        title = QLabel(text('heading'))
        title.setObjectName('RaceCoachTitle')
        title.setToolTip(text('intro'))           # COACH-03: the long rule stays one hover away
        head.addWidget(title)
        self._who = text_label('')
        self._who.setObjectName('RaceCardHint')
        head.addWidget(self._who, 1)
        root.addLayout(head)
        from stintoryx.ui.widgets.setup_recordings_panel import SetupRecordingsBox
        self._ident_models, self._contexts = {}, []
        self.setup_link = SetupRecordingsBox()      # COACH-SETUP-LINK-01: the Base setup's recordings come first
        self.setup_link.set_embedded()
        self.setup_link.open_recording.connect(self.open_recording)
        self.setup_link.open_diagnosis.connect(self.open_diagnosis)
        self.setup_link.open_setup.connect(self.open_setup)
        self.setup_link.open_catalog.connect(self.open_catalog)
        self.setup_link.open_history.connect(self.show_in_history)
        self.setup_link.models_changed.connect(self._models_changed)
        self.setup_link.base_context.connect(self._follow_base)
        self._base_ctx, self._manual, self._analysed = [], False, None
        # COACH-03: ONE training context for the four sections: car model, circuit and layout, LMU entry (only when
        # several share the model there) and session type. The LMU identity stays the comparison unit.
        bar = QGridLayout()
        self._model = QComboBox()
        self._model.setAccessibleName(text('ctx.model'))
        self._model.setMinimumContentsLength(22)
        self._circuit = QComboBox()
        self._circuit.setAccessibleName(text('ctx.circuit'))
        self._circuit.setMinimumContentsLength(22)
        self._identity = QComboBox()
        self._identity.setAccessibleName(text('identity'))
        self._identity.setMinimumContentsLength(28)
        self._entry_label = QLabel(text('ctx.entry'))
        self._type = QComboBox()
        self._type.setAccessibleName(text('type'))
        for t in pc.TYPES:
            self._type.addItem(text(f'type.{t}'), t)
        self._btn_history = QPushButton(text('history'))
        self._btn_history.clicked.connect(self.analyse_history)
        self._btn_history.setToolTip(text('history_tip'))
        for row, column, widget in (
                (0, 0, QLabel(text('ctx.model'))), (0, 1, self._model),
                (0, 2, QLabel(text('ctx.circuit'))), (0, 3, self._circuit),
                (1, 0, self._entry_label), (1, 1, self._identity),
                (1, 2, QLabel(text('type'))), (1, 3, self._type), (1, 4, self._btn_history)):
            bar.addWidget(widget, row, column)
        bar.setColumnStretch(1, 1)
        bar.setColumnStretch(3, 1)
        root.addLayout(bar)
        self._model.activated.connect(lambda _i: self._on_model())
        self._circuit.activated.connect(lambda _i: self._on_circuit())
        # RACE-CONTEXT-03: changing car or session type is a deliberate choice; it shows that history at once
        self._identity.activated.connect(lambda _i: self._chosen())
        self._type.activated.connect(lambda _i: self._chosen())
        row = QHBoxLayout()
        self._ctx = text_label('')
        self._btn_follow = QPushButton(text('ctx.back'))
        self._btn_follow.clicked.connect(lambda: self._follow_base(self._base_ctx, force=True))
        row.addWidget(self._ctx, 1)
        row.addWidget(self._btn_follow)
        root.addLayout(row)

        # -- 2 · Evolución: history (left) and the analysed session (right) ------------------------------------------
        evo = QSplitter(Qt.Horizontal)
        left, right = QWidget(), QWidget()
        lv, rv = QVBoxLayout(left), QVBoxLayout(right)
        lv.setContentsMargins(0, 0, 0, 0)
        rv.setContentsMargins(0, 0, 0, 0)
        history_title = text_label(text('work.history'))
        history_title.setObjectName('RaceCoachTitle')
        lv.addWidget(history_title)
        self._history_chart = CoachChart(text('chart.history'))
        self._history_chart.setMaximumHeight(260)
        lv.addWidget(self._history_chart)
        self._verdict = text_label('')
        self._verdict.setStyleSheet('font-weight:600;')
        lv.addWidget(self._verdict)
        self._summary = text_label('')
        lv.addWidget(self._summary)
        self._table = QTableWidget(0, 9)
        self._table.setHorizontalHeaderLabels([text(f'col.{c}') for c in ('date', 'type', 'weather', 'setup', 'laps',
                                                                          'excluded', 'best', 'median', 'spread')])
        self._table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self._table.verticalHeader().hide()
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self._table.horizontalHeader().setStretchLastSection(True)
        self._table.setMinimumHeight(160)
        self._table.cellDoubleClicked.connect(lambda r, _c: self.analyse_session(r))
        lv.addWidget(self._table, 1)
        row = QHBoxLayout()
        self._btn_session = QPushButton(text('session'))
        self._btn_session.clicked.connect(lambda: self.analyse_session())
        self._btn_compare = QPushButton(text('compare'))
        self._btn_compare.clicked.connect(self.compare)
        row.addWidget(self._btn_session)
        row.addWidget(self._btn_compare)
        row.addStretch(1)
        lv.addLayout(row)
        self._compare = text_label('')
        lv.addWidget(self._compare)
        session_title = text_label(text('work.session'))
        session_title.setObjectName('RaceCoachTitle')
        rv.addWidget(session_title)
        self._laps_chart = CoachChart(text('chart.laps'))
        self._laps_chart.setMaximumHeight(240)
        rv.addWidget(self._laps_chart)
        self._session_text = text_label(text('work.session_empty'))
        rv.addWidget(self._session_text)
        self._btn_to_drills = QPushButton()
        self._btn_to_drills.clicked.connect(lambda: self.show_section('drills'))
        self._btn_to_drills.setVisible(False)
        rv.addWidget(self._btn_to_drills, 0, Qt.AlignLeft)
        self.short_tests = ShortTestsBox()          # COACH-03: D1 partial segments of this context's short tests
        rv.addWidget(self.short_tests, 1)
        evo.addWidget(left)
        evo.addWidget(right)
        evo.setSizes([3, 2])

        # -- 3 · Ejercicios: what to work on (left), exercises and goals (right) -------------------------------------
        drills_page = QSplitter(Qt.Horizontal)
        dl, dr = QWidget(), QWidget()
        dlv, drv = QVBoxLayout(dl), QVBoxLayout(dr)
        dlv.setContentsMargins(0, 0, 0, 0)
        drv.setContentsMargins(0, 0, 0, 0)
        opportunities_title = text_label(text('work.opportunities'))
        opportunities_title.setObjectName('RaceCoachTitle')
        dlv.addWidget(opportunities_title)
        self._drills_head = text_label('')
        dlv.addWidget(self._drills_head)
        self._opps = QListWidget()
        self._opps.setWordWrap(True)
        self._opps.setAccessibleName(text('plan'))
        self._opps.currentRowChanged.connect(self._show_opportunity)
        self._opps.setMinimumHeight(150)
        dlv.addWidget(self._opps, 3)
        row = QHBoxLayout()
        self._lap_buttons = [QPushButton(), QPushButton()]
        for b in self._lap_buttons:
            b.clicked.connect(lambda _on=False, btn=b: self._open(btn.property('lap')))
            b.setVisible(False)
            row.addWidget(b)
        self._btn_investigate = QPushButton(lab_text('heading') + ' ›')
        self._btn_investigate.clicked.connect(self.investigate)
        self._btn_investigate.setVisible(False)
        row.addWidget(self._btn_investigate)
        self._btn_plan = QPushButton(text('plan'))
        self._btn_plan.clicked.connect(self.prepare)
        row.addWidget(self._btn_plan)
        row.addStretch(1)
        dlv.addLayout(row)
        training_title = text_label(text('work.training'))
        training_title.setObjectName('RaceCoachTitle')
        drv.addWidget(training_title)
        self._eng_notes = text_label('')           # ENGINEER-V5: what the Engineer knows (read-only, shared)
        drv.addWidget(self._eng_notes)
        self._prefs = text_label('')
        drv.addWidget(self._prefs)
        self._drills = QListWidget()
        self._drills.setWordWrap(True)
        self._drills.setAccessibleName(text('goal'))
        drv.addWidget(self._drills, 1)
        self._drill_note = text_label('')
        drv.addWidget(self._drill_note)
        row = QHBoxLayout()
        self._btn_goal = QPushButton(text('goal'))
        self._btn_goal.clicked.connect(lambda: self.set_goal(self._drills.currentRow()))
        self._btn_eval = QPushButton(text('evaluate'))
        self._btn_eval.clicked.connect(lambda: self.evaluate(self._goal_id()))
        self._conclusion = QLineEdit()
        self._conclusion.setMaxLength(300)
        self._conclusion.setPlaceholderText(text('conclusion_hint'))
        self._conclusion.setAccessibleName(text('conclusion_hint'))
        self._btn_close = QPushButton(text('close'))
        self._btn_close.clicked.connect(lambda: self.remember(self._goal_id(), self._conclusion.text()))
        self._btn_level = QPushButton(text('level_up'))
        self._btn_level.clicked.connect(lambda: self.level_up(self._goal_id()))
        self._btn_level.setVisible(False)
        for wdg in (self._btn_goal, self._btn_eval, self._btn_level):
            row.addWidget(wdg)
        row.addStretch(1)
        drv.addLayout(row)
        conclusion_row = QHBoxLayout()
        conclusion_row.addWidget(self._conclusion, 1)
        conclusion_row.addWidget(self._btn_close)
        drv.addLayout(conclusion_row)
        self._goals = QListWidget()
        self._goals.setWordWrap(True)
        self._goals.setAccessibleName(text('evaluate'))
        self._goals.currentRowChanged.connect(lambda _r: self._show_goal())
        drv.addWidget(self._goals, 1)
        self._goal_chart = CoachChart(text('chart.goal'))
        self._goal_chart.setMaximumHeight(200)
        drv.addWidget(self._goal_chart)
        self._progress = text_label('')
        drv.addWidget(self._progress)
        drills_page.addWidget(dl)
        drills_page.addWidget(dr)
        drills_page.setSizes([1, 1])

        # -- 4 · Laboratorio ----------------------------------------------------------------------------------------
        self.lab = DrivingLabPanel()             # COACH-02: the driving lab, inside this page
        self.lab.read_detail = self._detail_for
        self.lab.open_window.connect(self.open_segment)
        self.lab.open_ab.connect(self.open_ab)
        self.lab.analysed.connect(self._lab_analysed)
        self.lab.changed.connect(self._publish)   # CODEX-UI-REVIEW-01: never an older pair for the Engineer
        from stintoryx.ui.widgets.race_dashboard_shell import sub_pages
        self._sections = sub_pages(((text('sec.recordings'), self.setup_link), (text('sec.evolution'), evo),
                                    (text('sec.drills'), drills_page), (text('sec.lab'), self.lab)))
        self._section_pages = {'recordings': self.setup_link, 'evolution': evo, 'drills': drills_page, 'lab': self.lab}
        self._sections.stack.currentChanged.connect(self._section_shown)
        root.addWidget(self._sections, 1)
        self._status = text_label('')
        root.addWidget(self._status)
        self._work_splitters = (evo, drills_page)
        self._layout_timer = QTimer(self)
        self._layout_timer.setSingleShot(True)
        self._layout_timer.timeout.connect(self._reflow_work)
        self._reflow_work()
        self.reload()

    def _reflow_work(self):
        orientation = Qt.Vertical if self.width() < 1050 else Qt.Horizontal
        for splitter in self._work_splitters:
            if splitter.orientation() != orientation:
                splitter.setOrientation(orientation)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, '_layout_timer'):
            self._layout_timer.start(0)

    # -- context ---------------------------------------------------------------------------------------------------
    def _driver(self):
        driver, demo = self._context()
        return (driver or '').strip(), bool(demo)

    def _identity_row(self):
        key = self._identity.currentData()
        return next((i for i in self.identities if i['key'] == key), None)

    def reload(self, *_args):
        """Re-read the catalogue index (read-only, only when the file changed) and the driver's goals. Guided
        session emits `changed` on every edit: nothing is redone unless the driver, the mode or the index changed."""
        driver, demo = self._driver()
        try:
            st = self.index_path.stat()
            stamp = (st.st_size, st.st_mtime_ns)
        except OSError:
            stamp = None
        if getattr(self, '_seen', None) == (driver, demo, stamp):
            return
        self._seen = (driver, demo, stamp)
        self._who.setText(text('demo') if demo else text('who', driver=driver) if driver else text('no_driver'))
        if stamp != getattr(self, '_index_stamp', False):
            try:
                self._index = json.loads(self.index_path.read_text(encoding='utf-8'))
            except (OSError, ValueError, UnicodeError):
                self._index = {}
            self._index_stamp = stamp
            self._all_identities = pc.identities(self._index)
            self._all_contexts = pc.contexts(self._index)
        self.identities = [] if demo else self._all_identities
        self._contexts = [] if demo else self._all_contexts
        self._fill_identities()
        self.setup_link.set_index(self._index, stamp, demo)
        if not demo and not self.identities:
            self._summary.setText(text('no_index') if not self._index else text('no_identity'))
        for b in (self._btn_history, self._btn_session, self._btn_compare, self._btn_plan):
            b.setEnabled(not demo and bool(self.identities))
        self._show_goals()
        self._show_prefs()
        if self._contexts:
            self._chosen(deliberate=False)       # COACH-03: the selected context is shown at once (no extra click)
        else:
            self._sync_sections()

    # -- COACH-03: model -> circuit and layout -> LMU entry, grouped for the eye; the identity is never merged -------
    def _group(self, c):
        cid, _src = self._ident_models.get(c['key']) or (None, None)   # only when the setup ranges give one model
        return f'm:{cid}' if cid else f"e:{c['car']}|{c['car_class']}"

    @staticmethod
    def _place(c):
        return f"{c['circuit']}|{c['layout']}"

    def _group_label(self, g, members):
        from stintoryx.setups.setup_recordings import model_name
        if g.startswith('m:'):
            cid = g[2:]
            src = {(self._ident_models.get(c['key']) or (None, None))[1] for c in members}
            return model_name(cid) + ('?' if src == {'probable'} else '')   # a HYPOTHESIS is never shown as fact
        c = members[0]
        return text('ctx.unidentified', car=c['car'], cls=c['car_class'])

    def _fill_identities(self):
        self._fill_context(self._identity.currentData())

    def _fill_context(self, keep=None):
        """The three selectors from the catalogue contexts, newest first; `keep` (identity key) stays selected."""
        ctxs = self._contexts
        by_key = {c['key']: c for c in ctxs}
        keep = keep if keep in by_key else (ctxs[0]['key'] if ctxs else None)
        groups = {}
        for c in ctxs:                                   # already newest first
            groups.setdefault(self._group(c), []).append(c)
        # identified car models first (newest first), then the LMU entries whose model is not credited
        groups = dict(sorted(groups.items(), key=lambda kv: not kv[0].startswith('m:')))
        for combo in (self._model, self._circuit, self._identity):
            combo.blockSignals(True)
            combo.clear()
        for g, members in groups.items():
            self._model.addItem(self._group_label(g, members), g)
        if keep is not None:
            self._model.setCurrentIndex(self._model.findData(self._group(by_key[keep])))
            self._fill_places(self._place(by_key[keep]), keep)
        for combo in (self._model, self._circuit, self._identity):
            combo.blockSignals(False)

    def _members(self):
        g = self._model.currentData()
        return [c for c in self._contexts if self._group(c) == g]

    def _fill_places(self, place=None, keep=None):
        members = self._members()
        places = []
        for c in members:
            if self._place(c) not in places:
                places.append(self._place(c))
        self._circuit.blockSignals(True)
        self._circuit.clear()
        for pl in places:
            circuit, layout = pl.split('|', 1)
            n = sum(c['sessions'] for c in members if self._place(c) == pl)
            self._circuit.addItem(text('ctx.place', circuit=circuit, layout=f' · {layout}' if layout != circuit else '',
                                       n=n), pl)
        self._circuit.setCurrentIndex(max(0, self._circuit.findData(place)) if place else 0)
        self._circuit.blockSignals(False)
        self._fill_entries(keep)

    def _fill_entries(self, keep=None):
        pl = self._circuit.currentData()
        entries = [c for c in self._members() if self._place(c) == pl]
        self._identity.blockSignals(True)
        self._identity.clear()
        for c in entries:
            self._identity.addItem(text('ctx.entry_item', car=c['car'], cls=c['car_class'], n=c['sessions'],
                                        laps=c['laps'], partial=c['partial']), c['key'])
        k = self._identity.findData(keep) if keep else -1
        if k < 0:                                        # newest entry with valid laps, else the newest
            k = next((i for i, c in enumerate(entries) if c['laps']), 0)
        self._identity.setCurrentIndex(k)
        self._identity.blockSignals(False)
        several = len(entries) > 1                       # one entry: nothing to choose, nothing shown
        self._identity.setVisible(several)
        self._entry_label.setVisible(several)

    def _select_identity(self, key):
        """Put the three selectors on one identity (the Base's, a History link)."""
        if key in {c['key'] for c in self._contexts}:
            self._fill_context(key)

    def _on_model(self):
        self._fill_places()                              # newest circuit and entry of that model
        self._chosen()

    def _on_circuit(self):
        self._fill_entries()
        self._chosen()

    def show_section(self, name):
        self._sections.stack.setCurrentWidget(self._section_pages[name])

    def _section_shown(self, _index):
        """ENGINEER-V5: opening Evolution reads the context's pending short tests (isolated, read-only); opening
        Exercises refreshes what the Engineer knows."""
        page = self._sections.stack.currentWidget()
        if page is self._section_pages['evolution'] and self.short_tests.pending():
            self.short_tests.read()
        elif page is self._section_pages['drills']:
            self._show_engineer_notes()

    def _show_engineer_notes(self):
        """The Engineer's shared knowledge (declared preferences, what you told it, what was learnt) for the Base's
        car and circuit only: another context is never given the Base's lessons."""
        get = getattr(self, 'engineer_notes', None)
        key = self._identity.currentData()
        base = self.setup_link.base is not None and key in {f[0] for f in self._base_ctx}
        lines = list(get() or ()) if get and base else []
        if not base:
            self._eng_notes.setText(text('eng.other') if get else '')
        else:
            self._eng_notes.setText(text('eng.head') + '\n' + ('\n'.join(t for _c, t in lines) or text('eng.none')))

    def _show_drills_state(self):
        """Exercises (and its head) say what to do when they are empty."""
        if self.opps:
            return
        if self.current is not None:
            msg = text('drills.none_found', file=self.current['file'])
        elif self.rows:
            msg = text('drills.none', min=pc.MIN_LAPS)
        else:
            ctx = next((c for c in self._contexts if c['key'] == self._identity.currentData()), None)
            msg = text('drills.none_short', min=pc.MIN_LAPS) if ctx and ctx.get('partial') else \
                text('drills.none_ctx', min=pc.MIN_LAPS)
        self._drills_head.setText(msg)

    def _models_changed(self, models):
        self._ident_models = dict(models or {})
        self._fill_identities()
        self._sync_sections()

    def set_setup(self, base, setups, memory_path, saved_at=None):
        """COACH-SETUP-LINK-01: the Base setup of the Setup page (host), with the driver's .svm files and the History
        memory where corrections live."""
        if getattr(base, 'digest', None) != getattr(self.setup_link.base, 'digest', None):
            self._manual = False                   # a new Base: the history follows it again
        self.setup_link.set_setup(base, setups, memory_path, saved_at)
        self._show_context()

    # -- RACE-CONTEXT-03: one working context (the Base car on its circuit) unless the driver looks elsewhere ------------
    def _follow_base(self, found, force=False):
        """found: [(identity key, session type, eligible laps)] of the Base, newest first (setup_recordings)."""
        self._base_ctx = list(found or ())
        if force:
            self._manual = False
        keys = {c['key'] for c in self._contexts}        # COACH-03: short tests only count too
        pick = (next((f for f in self._base_ctx if f[0] in keys and f[2]), None)       # with valid laps first
                or next((f for f in self._base_ctx if f[0] in keys), None))
        if pick and not self._manual:
            self._select_identity(pick[0])
            if self._type.findData(pick[1]) >= 0:
                self._type.setCurrentIndex(self._type.findData(pick[1]))
            self._chosen(deliberate=False)
        self._show_context()
        self._sync_sections()

    def _chosen(self, deliberate=True):
        """The car or type changed: its history replaces the previous one; a session of another context is closed."""
        if deliberate:
            self._manual = True
        now = (self._identity.currentData(), self._type.currentData())
        if now != self._analysed and self._identity.currentData() is not None:
            if self.current is not None:
                self._close_session()
            self.analyse_history()
        self._show_context()
        self._sync_sections()

    def _sync_sections(self):
        """COACH-03: Recordings shows the Base's own list while the context is the Base's, else this context's
        recordings (nothing associated); the short tests are this context's."""
        key = self._identity.currentData()
        base_keys = {f[0] for f in self._base_ctx}
        ctx = next((c for c in self._contexts if c['key'] == key), None)
        other = key is not None and (self.setup_link.base is None or key not in base_keys)
        self.setup_link.set_focus({key} if other else None,
                                  f"{self._model.currentText()} · {self._circuit.currentText()}" if other else '')
        sessions = [x for x in self.setup_link.sessions if ctx and pc.ident_key(pc.identity_of(x)) == key]
        self.short_tests.set_sessions(sessions)
        if self._sections.stack.currentWidget() is self._section_pages['evolution'] and self.short_tests.pending():
            self.short_tests.read()
        self._show_drills_state()
        if self._sections.stack.currentWidget() is self._section_pages['drills']:
            self._show_engineer_notes()            # else when Exercises is opened (_section_shown)

    def _close_session(self):
        self.current, self.opps = None, []
        self._opps.clear()
        self._session_text.setText(text('work.session_empty'))
        self._btn_to_drills.setVisible(False)
        self._laps_chart.set_series([])
        for b in self._lap_buttons + [self._btn_investigate]:
            b.setVisible(False)
        self.lab.set_session(None, None)

    def _show_context(self):
        base = self.setup_link.base
        if base is None or self._driver()[1] or self.setup_link.surveyed is None:   # nothing before the survey answers
            self._ctx.setText('')
            self._btn_follow.setVisible(False)
            return
        from stintoryx.setups.setup_recordings import model_name
        track = (base.track_identity[0] if base.track_identity else '') or text('link.no_track')
        keys = {f[0] for f in self._base_ctx}
        here = self._identity.currentData() in keys
        bm = self.setup_link.base_model()
        fields = {'name': base.name, 'track': track, 'model': model_name(bm[0]) if bm else base.car}
        known = any(k in {c['key'] for c in self._contexts} for k in keys)
        self._ctx.setText(text('ctx.follow' if here else 'ctx.other' if known else 'ctx.none', **fields))
        from stintoryx.ui.theme import COLORS
        self._ctx.setStyleSheet(f"color:{COLORS['text_dim'] if here else COLORS['warn']}; font-weight:600;")
        self._btn_follow.setVisible(known and not here)

    def show_in_history(self, sha):
        """A recording of the Base in this Coach's history (its identity and session type), when it has eligible laps."""
        for ident in self.identities:
            for kind in pc.TYPES:
                rows = pc.sessions(self._index, ident['key'], kind)
                k = next((i for i, r in enumerate(rows) if r['sha'] == sha), None)
                if k is None:
                    continue
                self._select_identity(ident['key'])
                self._type.setCurrentIndex(self._type.findData(kind))
                self.analyse_history()
                self.show_section('evolution')
                self._table.selectRow(k)
                self.analyse_session(k)
                return True
        self._status.setText(text('link.not_in_history'))
        return False

    # -- 1 · history --------------------------------------------------------------------------------------------------
    def analyse_history(self):
        ident = self._identity_row()
        if ident is None:
            key = self._identity.currentData()
            self._analysed = (key, self._type.currentData()) if key else None
            self.rows = []                                   # never the previous context's history on screen
            self._table.setRowCount(0)
            self._history_chart.set_series([])
            self._verdict.setText('')
            ctx = next((c for c in self._contexts if c['key'] == key), None)
            self._summary.setText(text('ctx.no_laps', partial=ctx['partial']) if ctx else '')
            self.history_shown.emit()
            return []
        kind = self._type.currentData()
        self._analysed = (ident['key'], kind)
        self.rows = pc.sessions(self._index, ident['key'], kind)
        self._verdict.setText(self.verdict_text(pc.history_verdict(self.rows)))
        evo = pc.evolution(self.rows)
        self._history_chart.set_series([
            (text('legend.best'), _GREEN, [(k, e['best']) for k, e in enumerate(evo)], 'line'),
            (text('legend.median'), _BLUE, [(k, e['median']) for k, e in enumerate(evo) if e['n'] >= pc.MIN_LAPS],
             'line')])
        self._table.setRowCount(len(self.rows))
        for r, (s, e) in enumerate(zip(self.rows, evo)):
            why = sorted({w for _n2, w in s['excluded']})
            cells = (s['date'][:16].replace('T', ' ').replace('_', ':'), text(f"type.{s['type']}"), s['weather'] or '—',
                     s['setup'] or '—', str(e['n']), f"{len(s['excluded'])} ({', '.join(text('ex.' + w) for w in why)})"
                     if why else '0', _n(e['best']), _n(e['median']), _n(e['spread']))
            for c, value in enumerate(cells):
                self._table.setItem(r, c, QTableWidgetItem(value))
        lines = []
        if self.rows:
            laps = [l['t'] for s in self.rows for l in s['laps']]
            enough = [e for e in evo if e['n'] >= pc.MIN_LAPS]
            lines.append(text('hist.summary', n=len(self.rows), type=text(f'type.{kind}').lower(), laps=len(laps),
                              best=_n(min(laps)), last=_n(enough[-1]['median'] if enough else None), min=pc.MIN_LAPS))
            lines.append(text('hist.trend', min=pc.MIN_LAPS, delta=_n(enough[-1]['median'] - enough[0]['median'], '{:+.3f}'),
                              first=_n(enough[0]['median']), last=_n(enough[-1]['median'])) if len(enough) >= 2
                         else text('hist.trend_na', min=pc.MIN_LAPS))
            split = pc.setup_split(self.rows)
            lines.append(text('hist.setups', rows='; '.join(f"{k}: {_n(v['median'])} s ({v['n']})"
                                                            for k, v in sorted(split.items(), key=lambda kv: kv[1]['median'])[:5]))
                         if split else text('hist.setups_na'))
        self._summary.setText('\n'.join(lines))
        self._publish()
        self.history_shown.emit()
        return self.rows

    @staticmethod
    def verdict_text(v):
        """COACH-03: an observed change is never shown as a supported improvement."""
        if v['status'] == 'insufficient':
            return text('verdict.insufficient', min=pc.MIN_LAPS)
        why = text(f"verdict.why.{v['why']}") if v.get('why') else ''
        return text(f"verdict.{v['status']}", delta=_n(v['delta'], '{:+.3f}'), noise=_n(v.get('noise')), why=why)

    # -- 2 · one session ----------------------------------------------------------------------------------------------
    def _selected(self):
        return sorted({i.row() for i in self._table.selectedIndexes()})

    def analyse_session(self, row=None):
        rows = self._selected() if row is None else [row]
        if not rows or rows[0] >= len(self.rows):
            self._status.setText(text('pick_session'))
            return None
        self.current = self.rows[rows[0]]
        for b in self._lap_buttons + [self._btn_investigate]:
            b.setVisible(False)                    # the previous session's actions end with it
        if self.current['sha'] in self.details:
            self._show_session()
        else:
            self._read([self.current], self._show_session)
        return self.current

    def _read(self, sessions, then):
        # CODEX-UI-REVIEW-01: a failed read (None) is read again, never taken as a session without laps
        self._queue = [s for s in sessions if self.details.get(s['sha']) is None and s.get('path')]
        self._after_reads = then
        self._next_read()

    def _next_read(self):
        if not self._queue:
            self._reading, then, self._after_reads = None, self._after_reads, None
            if then:
                then()
            return
        self._reading = self._queue.pop(0)
        self._status.setText(text('reading', file=self._reading['file']))
        self._reader.start({'path': self._reading['path']})

    def _on_read(self, _rid, items):
        s = self._reading
        result = next((i.get('result') for i in items if i.get('type') == 'result'), None)
        if isinstance(result, dict) and s is not None:
            laps, excluded = pc.detail_laps(result, s)
            self.details[s['sha']] = {'laps': laps, 'excluded': excluded, 'zones': pc.zones(laps)}
            self._status.setText('')
        elif s is not None:
            self.details[s['sha']] = None
            self._status.setText(text('read_failed', file=s['file'], why='read_failed'))
        self._next_read()

    def _on_failed(self, _rid, reason):
        s = self._reading
        if s is not None:
            self.details[s['sha']] = None
            self._status.setText(text('read_failed', file=s['file'], why=reason))
        self._next_read()

    def _show_session(self):
        s, d = self.current, self.details.get(self.current['sha']) if self.current else None
        self.opps, self.drills = [], []
        self._opps.clear()
        self._drills.clear()
        if d is None:
            return
        laps = d['laps']
        excluded = s['excluded'] + d['excluded']
        why = sorted({w for _x, w in excluded})
        lines = [text('sess.head', file=s['file'], type=text(f"type.{s['type']}"), weather=s['weather'] or '—',
                      n=len(laps), x=len(excluded), why=', '.join(text('ex.' + w) for w in why) or '—')]
        fast = set(sorted((l['n'] for l in laps), key=lambda n: next(l['t'] for l in laps if l['n'] == n))
                   [:max(2, len(laps) // 3)])
        self._laps_chart.set_series([
            (text('legend.lap'), _BLUE, [(l['n'], l['t']) for l in laps if l['n'] not in fast], 'dots'),
            (text('legend.fast'), _GREEN, [(l['n'], l['t']) for l in laps if l['n'] in fast], 'dots')])
        if not laps:
            lines.append(text('sess.none'))
        elif len(laps) < pc.MIN_LAPS:
            lines.append(text('sess.few', n=len(laps), min=pc.MIN_LAPS))
        else:
            if d['zones']:
                lines.append(text('zones', rows=', '.join(f"{z['id']} ~{z['at_m']} m" for z in d['zones'])))
            self.opps = pc.opportunities(laps, d['zones'])
            for o in self.opps:
                self._opps.addItem(self.opportunity_text(o))
            lines.append(text('op.note'))
        self._session_text.setText('\n'.join(lines))
        self.lab.set_session(s, d, self.rows)
        if self.opps:
            self._opps.setCurrentRow(0)
        self._btn_to_drills.setText(text('to_drills', n=len(self.opps)))
        self._btn_to_drills.setVisible(bool(self.opps))
        if self.opps:
            self._drills_head.setText(text('drills.head', file=s['file'], n=len(self.opps)))
        else:
            self._show_drills_state()
        self._publish()

    @staticmethod
    def opportunity_text(o):
        if o['kind'] == 'consistency':
            body = text('op.consistency', median=_n(o['median']), best=_n(o['best']), size=_n(o['size']), value=_n(o['value']))
        elif o['kind'] == 'sector':
            body = text('op.sector', sector=o['sector'], value=_n(o['value']), best=_n(o['best']), size=_n(o['size']),
                        losing=o['losing'], n=o['n'])
        else:
            body = text(f"op.zone.{o['metric']}", zone=o['zone'], at=o['at_m'], value=o['value'], best=o['best'],
                        gap=o['gap_fast'])
        cls = text('class.execution') if o['class'] == 'execution' else \
            text('class.conditions', why=text(f"why.{o['why']}"), r=o['r'])
        return f'{body}\n{cls}'

    def _show_opportunity(self, row):
        o = self.opps[row] if 0 <= row < len(self.opps) else None
        laps = {l['n']: l for l in (self.details.get(self.current['sha']) or {}).get('laps', ())} if o else {}
        for b, n in zip(self._lap_buttons, (o or {}).get('laps') or ()):
            b.setText(text('open_lap', n=n))
            lap = laps.get(n)                      # the recording travels with its interval (never self.current later)
            b.setProperty('lap', dict(lap, path=self.current['path']) if lap else None)
        for k, b in enumerate(self._lap_buttons):
            b.setVisible(o is not None and k < len(o.get('laps') or ()) and b.property('lap') is not None)
        self._btn_investigate.setVisible(o is not None and o['kind'] == 'zone')

    def _open(self, lap):
        if lap and lap.get('path') and lap['gps'][0] is not None:
            self.open_lap.emit(lap['path'], float(lap['gps'][0]), float(lap['gps'][1]))

    # -- COACH-02 · lab -------------------------------------------------------------------------------------------
    def investigate(self):
        """An Entrenador zone opportunity opens its segment in the lab (reading the laps first if needed)."""
        row = self._opps.currentRow()
        o = self.opps[row] if 0 <= row < len(self.opps) else None
        if o is None or o['kind'] != 'zone':
            return False
        self._pending_focus = o['zone']
        self.show_section('lab')
        if self.lab.diag is not None and self.lab.session is self.current:
            self.lab.focus(o['zone'])
            self._pending_focus = None
            return True
        return self.lab.analyse()

    def _lab_analysed(self):
        if getattr(self, '_pending_focus', None):
            self.lab.focus(self._pending_focus)
            self._pending_focus = None
        self._publish()

    def _detail_for(self, sessions, then):
        """The Entrenador's own detail (Stint: pits, impacts) of other sessions, for the lab's history reference:
        then({sha: detail or None})."""
        self._read(sessions, lambda: then({s['sha']: self.details.get(s['sha']) for s in sessions}))

    # -- comparison ---------------------------------------------------------------------------------------------------
    def compare(self):
        rows = self._selected()
        if len(rows) != 2:
            self._compare.setText(text('cmp.pick'))
            return None
        a, b = self.rows[rows[0]], self.rows[rows[1]]
        why = pc.comparable(a, b)
        if why != 'ok':
            self._compare.setText(text(f'cmp.no.{why}', a=a.get('weather'), b=b.get('weather')))
            return why
        self._read([a, b], lambda: self._show_compare(a, b))
        return 'ok'

    def _show_compare(self, a, b):
        from stintoryx.engineering import engineer_evidence
        self.compare_evidence = []
        sa, sb = pc.stats([l['t'] for l in a['laps']]), pc.stats([l['t'] for l in b['laps']])
        lines = [text('cmp.head', a=a['date'][:16], b=b['date'][:16]),
                 text('cmp.laps', a=_n(sa['median']), b=_n(sb['median']), d=round(sb['median'] - sa['median'], 3),
                      sa=_n(sa['spread']), sb=_n(sb['spread']), na=sa['n'], nb=sb['n'])]
        da, db = self.details.get(a['sha']), self.details.get(b['sha'])
        if da and db and len(da['laps']) >= pc.MIN_LAPS and len(db['laps']) >= pc.MIN_LAPS:
            for k in (1, 2, 3):
                va = pc.metric_value({'metric': 'sector_median', 'sector': k}, da['laps'], [])
                vb = pc.metric_value({'metric': 'sector_median', 'sector': k}, db['laps'], [])
                if va is not None and vb is not None:
                    lines.append(text('cmp.sector', k=k, a=_n(va), b=_n(vb), d=round(vb - va, 3)))
                    self.compare_evidence.append(('calculated', f"{lines[0]} {lines[-1]}", [engineer_evidence.from_compare(
                        'sector_time', round(va, 3), round(vb, 3), a['date'][:16], b['date'][:16], sector=k)]))
            for z in da['zones']:
                zb = next((y for y in db['zones'] if abs(y['at_m'] - z['at_m']) <= pc.ZONE_TOL_M), None)
                if zb is None:
                    continue
                med = pc.st.median

                def m(zone, metric):
                    v = list(pc.zone_values(zone, metric).values())
                    return round(med(v), 1) if v else None
                lines.append(text('cmp.zone', zone=z['id'], at=z['at_m'], a=m(z, 'min_kmh'), b=m(zb, 'min_kmh'),
                                  ba=m(z, 'brake_m'), bb=m(zb, 'brake_m')))
        else:
            lines.append(text('cmp.detail_na'))
        lines.append(text('op.note'))
        self._compare.setText('\n'.join(lines))
        self._publish()

    # -- 3 · drills and 4 · goals -------------------------------------------------------------------------------------
    def _show_prefs(self, profile=None):
        profile = self._profile() if profile is None else profile
        prio = [text(f'prio.{p}') for p in profile.get('priorities') or () if p in pc.PRIORITY]
        self._prefs.setText(text('prefs', prio=', '.join(prio)) if prio else text('prefs.none'))

    def _profile(self):
        try:
            return json.loads(self.profile_path.read_text(encoding='utf-8'))
        except (OSError, ValueError, UnicodeError):
            return {}

    def prepare(self):
        profile = self._profile()
        lab = pl.drills(self.lab.diag, self.lab.profiles, self.current) \
            if self.lab.diag is not None and self.lab.session is self.current else []
        self.drills = lab + pc.drills(self.opps, profile)
        self._show_prefs(profile)
        self._drills.clear()
        for d in self.drills:
            self._drills.addItem(self.drill_text(d))
        prio = [text(f'prio.{p}') for p in profile.get('priorities') or () if p in pc.PRIORITY]
        self._drill_note.setText(text('drill.none') if not self.drills else text('drill.prio', prio=', '.join(prio))
                                 if prio else '')
        if self.drills:
            self._drills.setCurrentRow(0)
        self._publish()
        return self.drills

    @staticmethod
    def drill_text(d):
        if d['metric'] == 'zone_time':
            f = d.get('focus')
            focus = text('drill.focus', metric=lab_text(f"metric.{f['metric']}"), fast=f['fast'], slow=f['slow']) \
                if f else text('drill.nofocus')
            refs = ', '.join(str(n) for n in (d.get('ref_lap') or {}).get('laps') or ())
            return text('drill.segment', zone=d['zone'], a=f"{d['lab']['from_m']:.0f}", b=f"{d['lab']['to_m']:.0f}",
                        level=d.get('level', 1), laps=d['laps'], target=d['target'], need=d['success']['need'],
                        ref=d['reference'], refs=refs, base=d['baseline'], focus=focus)
        if d['category'] == 'consistency':
            return text('drill.consistency', laps=d['laps'], metric=text(f"metric.{d['metric']}", sector=d.get('sector')),
                        base=_n(d['baseline']), target=_n(d['target']))
        return text(f"drill.{d['category']}", zone=d['zone'], at=d['at_m'], laps=d['laps'], ref=d.get('reference'),
                    base=d['baseline'], target=d['target'])

    def set_goal(self, row=0):
        driver, demo = self._driver()
        if not (0 <= row < len(self.drills)) or self.current is None:
            return None
        try:
            g = pc.create_goal(driver, demo, self.current['identity'], self.current['type'], self.drills[row],
                               self.current, self.training_path)
        except (OSError, ValueError) as exc:
            self._status.setText(text('goal.failed', why=text(f'err.{exc}') if str(exc) in (
                'unreadable', 'foreign', 'driver', 'demo') else str(exc)))
            return None
        self._status.setText(text('goal.created', type=text(f"type.{g['type']}").lower()))
        self._show_goals(select=g['id'])
        return g

    def _goal_list(self):
        driver, demo = self._driver()
        if demo or not driver:
            return []
        data, _error = pc.load(self.training_path)
        return pc.goals_for(data, driver)

    def _show_goals(self, select=None):
        goals = self._goal_list()
        self._goal_ids = [g['id'] for g in goals]
        self._goals.blockSignals(True)
        self._goals.clear()
        for g in goals:
            status = 'closed' if g.get('closed') else (g.get('evaluation') or {}).get('status') or 'open'
            where = text('goal.where', zone=g['zone'], at=g['at_m']) if g.get('zone') else ''
            line = text('goal.line', date=g['created'][:10], cat=text(f"cat.{g['category']}"),
                        metric=text(f"metric.{g['metric']}", sector=g.get('sector'), zone=g.get('zone')), where=where,
                        base=g['baseline'],
                        target=g['target'], status=text(f'st.{status}'))
            if g.get('conclusion'):
                line += f"\n«{g['conclusion']}»"
            self._goals.addItem(line)
        self._goals.blockSignals(False)
        if select in self._goal_ids:
            self._goals.setCurrentRow(self._goal_ids.index(select))
        elif goals:
            self._goals.setCurrentRow(0)
        self._show_goal()
        self._publish()

    def _goal_id(self):
        r = self._goals.currentRow()
        return self._goal_ids[r] if 0 <= r < len(getattr(self, '_goal_ids', [])) else None

    def _goal(self, goal_id):
        return next((g for g in self._goal_list() if g['id'] == goal_id), None)

    # -- 5 · progress and 6 · conclusions -----------------------------------------------------------------------------
    def _later(self, g):
        """The goal's later sessions of ITS identity (circuit included); none when that identity is not verifiable."""
        full = pc.goal_identity(g, self._index)
        if full is None:
            return None
        return [s for s in pc.sessions(self._index, pc.ident_key(full), g['type'])
                if s['date'] > g['base_session']['date']][-6:]

    def evaluate(self, goal_id):
        g = self._goal(goal_id)
        if g is None:
            return None
        later = self._later(g)                    # the same exclusions as the baseline: every session read in detail
        if later is None:                         # saved without its circuit and not recoverable: stays descriptive
            self._progress.setText(text('ev.identity_incomplete'))
            return None
        if g['metric'] == 'zone_time':
            self._progress.setText(text('ev.reading', n=len(later)))
            self._read(later, lambda: self._evaluate_lab(g, later))
            return g
        if later:
            self._progress.setText(text('ev.reading', n=len(later)))
            self._read(later, lambda: self._finish_evaluation(g, later))
        else:
            self._finish_evaluation(g, later)
        return g

    def _failed_reads(self, later, results=None):
        """Sessions whose detail (Stint) or lab read FAILED (not 'read with few laps'): their files' names."""
        bad = [s['file'] for s in later if self.details.get(s['sha']) is None]
        bad += [s['file'] for s, profiles, _why in (results or ()) if profiles is None and s['file'] not in bad]
        return bad

    def _keep_saved(self, g, failed):
        """CODEX-UI-REVIEW-01: an evaluation is only saved from complete reads; the last valid one stays."""
        self.evaluation = None
        self._show_goals(select=g['id'])             # shows the saved evaluation as it was
        self._progress.setText(text('ev.read_failed', files=', '.join(failed)) + '\n' + self._progress.text())
        return None

    def _finish_evaluation(self, g, later):
        failed = self._failed_reads(later)
        if failed:
            return self._keep_saved(g, failed)
        rows = []
        for s in later:
            d = self.details.get(s['sha']) or {'laps': [], 'zones': []}
            rows.append({'date': s['date'], 'sha': s['sha'], 'n': len(d['laps']),
                         'value': pc.metric_value(g, d['laps'], d['zones'])})
        ev = pc.evaluate(g, rows)
        self.evaluation = ev
        try:
            pc.update_goal(g['id'], self.training_path, evaluation={'status': ev['status'], 'why': ev['why'],
                                                                   'rows': [{k: r[k] for k in ('date', 'sha', 'value', 'n')}
                                                                            for r in rows]})
        except (OSError, ValueError) as exc:
            self._status.setText(text('goal.failed', why=str(exc)))
        self._show_goals(select=g['id'])
        return ev

    def _evaluate_lab(self, g, later):
        """COACH-02: a segment goal over the later sessions' laps (Entrenador exclusions), on the goal's own stored
        segment bounds; only comparable sessions (pc.certifiable) can certify it."""
        jobs = [(s, self.lab._usable_uids(s, self.details.get(s['sha']))[:2 * pl.BLOCK]) for s in later
                if self.details.get(s['sha'])]      # a block uses the first 5 covering laps: 10 leave room for gaps
        if not self.lab.read_profiles(jobs, lambda res: self._finish_lab_evaluation(g, later, res),
                                      starts=g['lab']['starts'], zone_at=g['lab']['zone_at']):
            self._progress.setText(lab_text('busy'))

    def _finish_lab_evaluation(self, g, later, results):
        now = self._goal(g['id'])
        if now is None or (now.get('level'), now['target']) != (g.get('level'), g['target']):
            return None                           # the goal moved to another level while its sessions were read
        base = {'identity': g['identity'], 'type': g['type'], 'weather': g['base_session'].get('weather'),
                'setup': g['base_session'].get('setup'), 'setup_changed': g['base_session'].get('setup_changed')}
        failed = self._failed_reads(later, results)
        if failed:
            return self._keep_saved(g, failed)
        found = {s['sha']: profiles for s, profiles, _why in results}
        rows = []
        for s in later:
            why = pc.certifiable(base, s)
            rows.append(dict(pl.goal_block(g, found.get(s['sha']) or []), date=s['date'], sha=s['sha'],
                             comparable=why == 'ok', why=None if why == 'ok' else why))
        ev = pl.evaluate(g, rows)
        self.evaluation = ev
        try:
            pc.update_goal(g['id'], self.training_path, evaluation={'status': ev['status'], 'why': ev['why'],
                                                                   'trend': ev['trend'], 'rows': rows})
        except (OSError, ValueError) as exc:
            self._status.setText(text('goal.failed', why=str(exc)))
        self._show_goals(select=g['id'])
        return ev

    def level_up(self, goal_id):
        """A reached segment goal moves to its next level (tighter target); its evaluation starts again."""
        g = self._goal(goal_id)
        if g is None or g['metric'] != 'zone_time' or g.get('level', 1) >= len(g.get('levels') or ()):
            return None
        level = g.get('level', 1) + 1
        try:
            g = pc.update_goal(goal_id, self.training_path, level=level, target=g['levels'][level - 1], evaluation=None)
        except (OSError, ValueError) as exc:
            self._status.setText(text('goal.failed', why=str(exc)))
            return None
        self._status.setText(text('level_done', level=level, target=g['target']))
        self._show_goals(select=goal_id)
        return g

    def _show_goal(self):
        g = self._goal(self._goal_id())
        if g is None:
            self._goal_chart.set_series([])
            self._progress.setText('')
            self._btn_level.setVisible(False)
            return
        ev = g.get('evaluation') or {}
        rows = ev.get('rows') or []
        pts = [(0, g['baseline'])] if g['baseline'] is not None else []
        pts += [(k, r['value']) for k, r in enumerate(rows, 1) if r['value'] is not None]
        self._goal_chart.set_series([(text('legend.value'), _BLUE, pts, 'line')], target=g['target'])
        metric = text(f"metric.{g['metric']}", sector=g.get('sector'), zone=g.get('zone'))
        self._btn_level.setVisible(g['metric'] == 'zone_time' and ev.get('status') == 'reached'
                                   and g.get('level', 1) < len(g.get('levels') or ()) and not g.get('closed'))
        lines = [text('ev.head', metric=metric, base=g['baseline'], target=g['target'], n=len(rows), last=6,
                      type=text(f"type.{g['type']}").lower(), date=g['base_session']['date'][:10])]
        for r in rows:
            if g['metric'] == 'zone_time':
                cert = text('ev.block.met') if r.get('met') else '' if r.get('complete') else text('ev.block.incomplete')
                if not r.get('comparable'):
                    cert += text('ev.block.cert_no', why=text(f"why.{r.get('why')}") if r.get('why') else '—')
                lines.append(text('ev.block', date=r['date'][:16], n=r['n'], laps=pl.BLOCK, hits=r.get('success', 0),
                                  target=g['target'], value=r['value'] if r['value'] is not None else text('na'), cert=cert))
                continue
            lines.append(text('ev.row', date=r['date'][:16], value=r['value'], n=r['n']) if r['value'] is not None
                         else text('ev.row_na', date=r['date'][:16], why=text('ev.na.laps')))
        status = ev.get('status')
        if status:
            lines.append(text(f'st.{status}') + (' · ' + text(f"ev.why.{ev['why']}", min=pc.MIN_LAPS)
                                                 if ev.get('why') else ''))
            lines.append(text('ev.noise', noise=pc.NOISE[g['metric']]))
        if g['metric'] == 'zone_time':
            lines.append(text('ev.success_rule', need=pl.NEED, laps=pl.BLOCK))
            if ev.get('trend'):
                lines.append(text('ev.trend', label=text(f"ev.trend.{ev['trend']['label']}"), slope=ev['trend']['slope']))
        self._progress.setText('\n'.join(lines))

    def remember(self, goal_id, note=''):
        g = self._goal(goal_id)
        if g is None:
            return None
        try:
            g = pc.update_goal(goal_id, self.training_path, conclusion=(note or '').strip()[:300] or None,
                               closed=pc._now())
        except (OSError, ValueError) as exc:
            self._status.setText(text('goal.failed', why=str(exc)))
            return None
        self._conclusion.clear()
        self._status.setText(text('closed'))
        self._show_goals(select=goal_id)
        return g

    # -- the Engineer reads these conclusions on request -------------------------------------------------------------
    def _publish(self):
        ident = self._identity_row() if self.identities else None
        if ident is None:
            pc.publish(None)
            return
        from stintoryx.engineering import engineer_evidence
        lines = [l for l in self._summary.text().splitlines() if l][:2]
        lines += [self.opportunity_text(o).split('\n')[0] for o in self.opps[:3]]
        goals = []
        for g in self._goal_list():
            full = pc.goal_identity(g, self._index)
            if full is not None and pc.ident_key(full) == ident['key']:
                status = 'closed' if g.get('closed') else (g.get('evaluation') or {}).get('status') or 'open'
                line = (f"{text('eng.goal')}: {text('metric.' + g['metric'], sector=g.get('sector'), zone=g.get('zone'))}"
                        + (text('goal.where', zone=g['zone'], at=g['at_m']) if g.get('zone') else '')
                        + f" · base {g['baseline']} → {g['target']} · {text('st.' + status)}"
                        + (f" · «{g['conclusion']}» ({text('eng.said')})" if g.get('conclusion') else ''))
                lines.append(line)
                ev = g.get('evaluation') or {}
                rows = [r for r in ev.get('rows') or () if r.get('value') is not None]
                goals.append(('calculated', line + (f" · {text('eng.rows', n=len(rows))}: " + ', '.join(
                    f"{r['date'][:10]} {r['value']}" for r in rows[-4:]) if rows else ''),
                    [engineer_evidence.from_goal(g)]))
        session = []
        same = self.current is not None and pc.ident_key(self.current['identity']) == ident['key']
        if same and self.current['sha'] in self.details and self.details[self.current['sha']]:
            d = self.details[self.current['sha']]
            session.append(('measured', text('eng.session', file=self.current['file'], n=len(d['laps']),
                                             zones=', '.join(f"{z['id']} ~{z['at_m']} m" for z in d['zones']))))
            for o in self.opps:
                body, cls = self.opportunity_text(o).split('\n')
                ev = engineer_evidence.from_opportunity(o)
                note = f" {text('class_note.correlation')}" if ev['cls'] == 'correlation' else ''
                session.append(('calculated', f"{body} {cls}{note}", [ev]))
            session += self.compare_evidence
            session += self._lab_evidence()
        drills = [('hypothesis', f"{text('eng.drill')}: {self.drill_text(d)}") for d in self.drills] if same else []
        pc.publish({'identity': ident, 'lines': lines, 'session': session, 'drills': drills, 'goals': goals})

    def _lab_evidence(self):
        """COACH-02: the lab's top segments (structured segment_time evidence), their correlations (text) and the
        chosen two-lap comparison of those segments, for this very session only."""
        from stintoryx.engineering import engineer_evidence
        lab = self.lab
        if lab.diag is None or lab.session is not self.current:
            return []
        out = []
        for t in lab.diag['top']:
            out.append(('calculated', lab_text('eng.segment', seg=t['seg'], a=f"{t['from_m']:.0f}", b=f"{t['to_m']:.0f}",
                                               median=t['median'], fast=t['fast'], gap=t['gap'])
                        + ' ' + lab_text(f"assoc.{t['assoc']}", r=t['r']), [engineer_evidence.from_segment(t)]))
            for c in t['corr'][:2]:
                out.append(('calculated', lab_text('eng.corr', seg=t['seg'], metric=lab_text(f"metric.{c['metric']}"),
                                                   state=lab_text('corr.validated' if c['validated'] else 'corr.exploratory'),
                                                   fast=c['fast'], slow=c['slow'], rho=c['rho'])))
        if lab.cmp:
            names = tuple(f"#{p['n']} ({lab._session_of(p)['file']})" for p in (lab.ref, lab.cand))
            top = {t['seg'] for t in lab.diag['top']}
            for r in lab.cmp['rows']:
                if r['delta'] is not None and r['seg'] in top:
                    out.append(('calculated', lab_text('eng.cmp', cand=names[1], ref=names[0], seg=r['seg'], a=r['ref'],
                                                       b=r['cand']),
                                [engineer_evidence.from_compare('segment_time', r['ref'], r['cand'], names[0], names[1],
                                                                zone=r['seg'])]))
        return out

    def shutdown(self):
        self._queue = []
        self._reader.cancel(silent=True)
        self.lab.shutdown()
        self.setup_link.shutdown()                 # WINDOWS-APP-02: its survey helper process ends with the view
        self.short_tests.shutdown()

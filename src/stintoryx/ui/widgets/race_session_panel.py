"""RACE-ENGINEER-05: Ingeniero > Sesión, the guided loop from preparation to the kept/reverted result.

All logic lives in stintoryx.engineering.race_engineer_session (and the coach it reuses); this widget words it.
Setups stay read-only; only the driver's session log and the existing trial journal are written.
"""
from __future__ import annotations

from html import escape
from pathlib import Path

from PySide6.QtCore import QPoint, QSize, QTimer, Qt, Signal
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFormLayout, QGridLayout, QHBoxLayout, QLayout,
                               QLineEdit, QListWidget,
                               QListWidgetItem, QPlainTextEdit, QPushButton, QScrollArea, QTabWidget, QTextBrowser,
                               QVBoxLayout, QWidget)

from stintoryx.engineering import engineer_cycle as cycle
from stintoryx.engineering import race_engineer_session as ses
from stintoryx.engineering import trial_context
from stintoryx.ui.widgets import engineer_cycle_texts as cycle_texts
from stintoryx.ui.widgets.engineer_cycle_texts import text as cycle_text
from stintoryx.ui.widgets.race_coach_texts import driving_lines, text
from stintoryx.ui.widgets.race_history_panel import text_label


def _identity(setup):
    """Which Base this is: its bytes AND its declared circuit (the same .svm copied to another circuit's folder
    is another Base, with its own recordings, evidence and memory)."""
    return (setup.digest, setup.folder_track, *setup.track_identity) if setup is not None else None


def _html(sections):
    out = []
    for title, lines in sections:
        body = ''.join(f'<p style="margin:2px 0">{escape(line)}</p>' for line in lines if line)
        if body:
            out.append(f'<p style="margin:8px 0 2px 0"><b>{escape(title)}</b></p>{body}')
    return ''.join(out)


def _declared(corners):
    """ENG-CTX: the driver's corner labels, always shown as the driver's numbering (never official or detected)."""
    return text('ses.declared_corners', corners=' '.join(corners)) if corners else ''


class _Fit:
    """Asks only for its minimum height and grows into free space: the page fits 1440p, the box scrolls inside."""

    def sizeHint(self):
        return QSize(super().sizeHint().width(), self.minimumHeight())


class _Browser(_Fit, QTextBrowser):
    pass


class _List(_Fit, QListWidget):
    pass


def _browser(min_height):
    box = _Browser()
    box.setOpenLinks(False)
    box.setMinimumHeight(min_height)
    return box


def _combo(values, prefix, name):
    box = QComboBox()
    for value in values:
        box.addItem(text(f'{prefix}.{value}'), value)
    box.setAccessibleName(name)
    return box


class RaceSessionPanel(QWidget):
    changed = Signal()                  # ENGINEER-V2: anything the cycle bar shows may have changed

    def __init__(self, get_setups, choose_setup, coach_panel, log_path=ses.SESSIONS_PATH, journal_path=None,
                 on_recorded=None, development=None, evidence=None, catalog=None, setups=None, corrections=None,
                 parent=None):
        super().__init__(parent)
        self._get_setups, self._choose_setup, self._coach = get_setups, choose_setup, coach_panel
        self._log_path, self._journal_path = Path(log_path), journal_path
        self._on_recorded, self._development, self._evidence = on_recorded, development, evidence
        # ING-02: History catalog, the driver's .svm files and manual links decide which recording is evidence.
        self._catalog, self._setups, self._corrections = catalog, setups, corrections
        self._contexts, self._linked, self._setup_ev = {}, None, (None, None)
        self._measured = {}         # ARCH-FIX-03: Diagnosis results kept by file SHA-256 (most recent last, 8 max)
        self.parsed = {'items': [], 'positives': [], 'questions': []}
        self.options, self.relations, self.pending = [], [], None
        self._digest = None
        self.race_note, self._past, self._open_tests = None, [], []   # ENGINEER-V2: race brought here; memory
        self._headings = {}
        self._step_target = None
        self._step_timer = QTimer(self)
        self._step_timer.setSingleShot(True)
        self._step_timer.timeout.connect(self._reveal_step)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self._work = QTabWidget()
        self._work.setDocumentMode(True)
        root.addWidget(self._work)

        def page(title):
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            content = QWidget()
            content.setObjectName('StintoryxScrollContent')
            scroll.viewport().setObjectName('StintoryxScrollViewport')
            scroll.setWidget(content)
            content.setAutoFillBackground(False)
            grid = QGridLayout(content)
            grid.setSizeConstraint(QLayout.SetMinimumSize)
            grid.setContentsMargins(4, 14, 12, 12)
            grid.setHorizontalSpacing(28)
            self._work.addTab(scroll, title)
            return scroll, grid

        self._prepare_scroll, grid = page(text('ses.tab_prepare'))
        self._trial_scroll, trial_grid = page(text('ses.tab_trial'))
        self.v3_measured = None     # ENGINEER-V3: an A/B/A evaluation to keep with the pending test (None = A/B only)
        def column():
            widget = QWidget()
            layout = QVBoxLayout(widget)
            layout.setContentsMargins(0, 0, 0, 0)
            return widget, layout

        prepare_widget, left = column()
        feel_widget, feel = column()
        proposal_widget, proposal = column()
        trial_widget, trial = column()
        self._work_grids = ((grid, prepare_widget, feel_widget),
                            (trial_grid, proposal_widget, trial_widget))
        self._work_narrow = None
        self._layout_timer = QTimer(self)
        self._layout_timer.setSingleShot(True)
        self._layout_timer.timeout.connect(self._reflow_work)
        self._reflow_work()

        def heading(key, column):
            label = text_label(text(key))
            label.setObjectName('RaceCoachTitle')
            column.addWidget(label)
            self._headings[key] = label

        heading('ses.h_prepare', left)
        left.addWidget(text_label(text('ses.notice')))
        self._setup_label = text_label()
        left.addWidget(self._setup_label)
        row = QHBoxLayout()
        self._btn_setup = QPushButton(text('link_setup'))
        self._btn_setup.clicked.connect(self._link_setup)
        self._btn_profile = QPushButton(text('profile'))
        self._btn_profile.clicked.connect(self._edit_profile)
        row.addWidget(self._btn_setup)
        row.addWidget(self._btn_profile)
        # Test mode: the same log and journal, but its sessions are marked `demo` and form a separate memory.
        self._demo = QCheckBox(text('ses.demo'))
        self._demo.setToolTip(text('ses.demo_hint'))
        self._demo.toggled.connect(self._demo_toggled)
        row.addWidget(self._demo)
        left.addLayout(row)
        row = QHBoxLayout()
        self._recording = QComboBox()
        self._recording.setAccessibleName(text('ses.recording'))
        self._recording.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self._recording.setMinimumContentsLength(20)
        self._recording.activated.connect(self._pick_recording)
        self._btn_other = QPushButton(text('ses.other_recording'))
        self._btn_other.clicked.connect(lambda: self._coach._choose_recordings())
        row.addWidget(text_label(text('ses.recording')))
        row.addWidget(self._recording, 1)
        row.addWidget(self._btn_other)
        left.addLayout(row)
        self._evidence_label = text_label()
        left.addWidget(self._evidence_label)
        if hasattr(coach_panel, 'analyzed'):
            coach_panel.analyzed.connect(self._on_analyzed)
        form = QFormLayout()
        self._driver = QLineEdit()
        self._driver.setMaxLength(60)
        self._driver.setAccessibleName(text('ses.driver'))
        self._driver.editingFinished.connect(self.refresh_setup)
        self._objective = _combo(ses.OBJECTIVES, 'ses.obj', text('ses.objective'))
        self._conditions = QLineEdit()
        self._conditions.setMaxLength(300)
        self._conditions.setPlaceholderText(text('ses.conditions_hint'))
        self._conditions.setAccessibleName(text('ses.conditions'))
        self._kerbs = _combo(ses.KERBS, 'ses.kerbs', text('ses.kerbs'))
        self._stiffness = _combo(ses.STIFFNESS, 'ses.stiff', text('ses.stiffness'))
        for row in ((('ses.driver', self._driver), ('ses.objective', self._objective)),
                    (('ses.conditions', self._conditions),),
                    (('ses.kerbs', self._kerbs), ('ses.stiffness', self._stiffness))):
            line = QHBoxLayout()                 # two fields per row: less height at 1440p
            for i, (key, widget) in enumerate(row):
                if i:
                    second = text_label(text(key))
                    second.setMinimumWidth(min(110, second.fontMetrics().horizontalAdvance(second.text()) + 4))
                    line.addWidget(second)
                line.addWidget(widget, 1)
            form.addRow(text(row[0][0]), line)
        self._kerbs.activated.connect(self._save_prefs)
        self._stiffness.activated.connect(self._save_prefs)
        self._objective.activated.connect(self._objective_changed)
        left.addLayout(form)
        heading('ses.h_feel', feel)
        feel.addWidget(text_label(text('ses.feel_hint')))
        self._feel = QPlainTextEdit()
        self._feel.setPlaceholderText(text('ses.feel_example'))
        self._feel.setAccessibleName(text('ses.h_feel'))
        self._feel.setMaximumHeight(90)
        feel.addWidget(self._feel)
        self._planned_words = None                # the words a planned test already used
        self._read_words = None                   # V2-QA: the words the current proposals were made from
        self._feel.textChanged.connect(self._feel_changed)
        row = QHBoxLayout()
        self._btn_read = QPushButton(text('ses.interpret'))
        self._btn_read.clicked.connect(self.interpret)
        self._btn_ai_feel = QPushButton(text('ses.ai.feel'))      # same worker/engine, on the initial sensations
        self._btn_ai_feel.clicked.connect(self.run_ai_feel)
        row.addWidget(self._btn_read, 1)
        row.addWidget(self._btn_ai_feel)
        feel.addLayout(row)
        self._parsed = text_label()
        feel.addWidget(self._parsed)
        self._btn_proposals = QPushButton(text('ses.show_proposals'))
        self._btn_proposals.clicked.connect(lambda: self.show_step('propose'))
        feel.addWidget(self._btn_proposals)
        # ENG-CTX: a short answer to the engineer's first open question completes THAT remark
        row = QHBoxLayout()
        self._ask_label = text_label()
        self._reply = QLineEdit()
        self._reply.setMaxLength(300)
        self._reply.setPlaceholderText(text('ses.answer_hint'))
        self._reply.setAccessibleName(text('ses.answer_hint'))
        self._reply.returnPressed.connect(self.answer_question)
        self._btn_reply = QPushButton(text('ses.answer'))
        self._btn_reply.clicked.connect(self.answer_question)
        self._btn_unreply = QPushButton(text('ses.answer_undo'))      # correct the last answer (it is kept)
        self._btn_unreply.clicked.connect(self.undo_answer)
        row.addWidget(self._reply, 1)
        row.addWidget(self._btn_reply)
        row.addWidget(self._btn_unreply)
        feel.addWidget(self._ask_label)
        feel.addLayout(row)
        self._answers = []                        # [(ask, text)] for exactly the words in self._read_words
        self._superseded = []                     # answers the driver corrected: kept, never applied
        self._ask = None
        self._ai_feel = text_label()
        feel.addWidget(self._ai_feel)
        self._btn_ai_use = QPushButton(text('ses.ai.adopt'))      # ENG-V2: the driver confirms the AI reading
        self._btn_ai_use.setToolTip(text('ses.ai.adopt_hint'))
        self._btn_ai_use.clicked.connect(self.adopt_ai_reading)
        self._btn_ai_use.setVisible(False)
        feel.addWidget(self._btn_ai_use)
        self._adopted = None

        self._strategy = _browser(70)
        self._strategy.setAccessibleName(text('ses.h_strategy'))
        feel.addWidget(self._strategy, 1)
        left.addStretch(1)
        right = proposal
        heading('ses.h_proposal', right)
        self._list = _List()
        self._list.setMinimumHeight(130)
        self._list.setAccessibleName(text('ses.h_proposal'))
        self._list.currentRowChanged.connect(self._show_detail)
        self._list.itemChanged.connect(lambda _item: self._sync())
        right.addWidget(self._list)
        self._detail = _browser(140)
        self._detail.setAccessibleName(text('ses.h_proposal'))
        right.addWidget(self._detail, 1)
        right = trial
        heading('ses.h_plan', right)
        self._btn_plan = QPushButton(text('ses.plan'))
        self._btn_plan.clicked.connect(self.plan_test)
        right.addWidget(self._btn_plan)
        self._plan = _browser(60)
        self._plan.setMaximumHeight(150)
        self._plan.setAccessibleName(text('ses.h_plan'))
        right.addWidget(self._plan)
        # AI-ENG-HOST-01: optional offline AI on the planned session's debrief; the engineer never waits for it.
        row = QHBoxLayout()
        self._ai_status = text_label()
        self._btn_ai = QPushButton(text('ses.ai.run'))
        self._btn_ai.clicked.connect(self.run_ai)
        self._btn_ai_cancel = QPushButton(text('ses.ai.cancel'))
        self._btn_ai_cancel.clicked.connect(self._ai_cancel)
        row.addWidget(self._ai_status, 1)
        row.addWidget(self._btn_ai)
        row.addWidget(self._btn_ai_cancel)
        right.addLayout(row)
        from stintoryx.ui.widgets.race_ai_worker import AiWorker
        self._ai = AiWorker(self)
        self._ai.finished.connect(self._ai_finished)
        self._ai.failed.connect(self._ai_failed)
        self._ai.idle.connect(self._sync)
        self.ai_job = None           # job factory (binding, context, text) -> job; None = AI unavailable
        self.ai_metrics = None
        self._ai_message = None      # last run/result/failure text; None shows the current status
        self._ai_avail = None        # (available, code), checked once
        self._ai_mode = None         # 'feel' (initial sensations) or 'debrief' (planned test's report)
        self._ai_ctx = None          # (driver, car, track) the running job was asked for
        self._seen_driver = None
        self._ai_feel_message = None
        self._feel_ai = None         # (attachment, sensations, setup digest, answers): kept with the test planned
        self._ai_answers = ()
        if QApplication.instance() is not None:
            QApplication.instance().aboutToQuit.connect(self._ai.shutdown)
        heading('ses.h_result', right)
        row = QGridLayout()
        self._verdict = _combo(ses.VERDICTS, 'ses.verdict', text('ses.h_result'))
        self._decision = _combo(ses.DECISIONS, 'ses.decision', text('ses.h_result'))
        # ENG-V2: what the driver really applied (declared; the measured check stays in the evaluation)
        self._applied = QComboBox()
        self._applied.setAccessibleName(text('ses.applied_q'))
        self._applied.addItem(text('ses.applied_unset'), None)
        for key in ses.APPLIED:
            self._applied.addItem(text(f'ses.applied_opt.{key}'), key)
        self._notes = QLineEdit()
        self._notes.setMaxLength(1000)
        self._notes.setPlaceholderText(text('ses.notes_hint'))
        self._notes.setAccessibleName(text('ses.notes_hint'))
        self._btn_result = QPushButton(text('ses.record'))
        self._btn_result.clicked.connect(self.record_result)
        row.addWidget(self._applied, 0, 0, 1, 2)
        row.addWidget(self._verdict, 1, 0)
        row.addWidget(self._decision, 1, 1)
        row.addWidget(self._notes, 2, 0)
        row.addWidget(self._btn_result, 2, 1)
        right.addLayout(row)
        self._status = text_label()
        right.addWidget(self._status)
        heading('ses.h_memory', right)
        self._memory = _List()
        self._memory.setMinimumHeight(70)
        self._memory.setWordWrap(True)
        self._memory.setMaximumHeight(110)
        self._memory.setAccessibleName(text('ses.h_memory'))
        right.addWidget(self._memory)
        log, _ = ses.load_log(self._log_path)
        real = [s for s in log['sessions'] if not s.get('demo') and ses.readable(s)]
        if real:
            self._driver.setText(max(real, key=lambda s: s['created'])['context'][0] or '')
        self.refresh_setup()

    def _reflow_work(self):
        narrow = self.width() < 1100
        if narrow == self._work_narrow:
            return
        self._work_narrow = narrow
        for grid, first, second in self._work_grids:
            grid.addWidget(first, 0, 0)
            grid.addWidget(second, 1 if narrow else 0, 0 if narrow else 1)
            grid.setColumnStretch(0, 1)
            grid.setColumnStretch(1, 0 if narrow else 1)
        if self._step_target is not None:
            self._step_timer.start(50)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, '_layout_timer'):
            self._layout_timer.start(0)

    # -- context ---------------------------------------------------------------------------------
    def _setup(self):
        return self._get_setups()[0]

    def _ctx(self):
        return ses.context(self._driver.text(), self._setup())

    def _is_demo(self):
        return self._demo.isChecked()

    def _forget_reading(self):
        """Another memory (test mode or driver): nothing planned, interpreted or proposed here carries over."""
        self.pending, self._feel_ai, self._ai_message, self._ai_feel_message = None, None, None, None
        self.options, self._answers, self._superseded = [], [], []
        self.race_note = None
        self._list.clear()
        self._detail.setText('')
        self._plan.setText('')
        self._parsed.setText('')
        self._show_ask(None)

    def _identity_key(self):
        """Who and what a draft, a plan or a running analysis belongs to: driver, car and circuit, mode and Base."""
        driver, car, track = self._ctx()
        return (driver.casefold(), car, track, self._is_demo(), _identity(self._setup()))

    def _clear_drafts(self):
        """AUDIT-FIX-02: what was typed or chosen for one driver or mode never stays to be saved for another."""
        for box in (self._conditions, self._notes):
            box.clear()
        self._feel.clear()
        for box in (self._verdict, self._decision, self._applied):
            box.setCurrentIndex(0)
        self._read_words, self._adopted, self._planned_words = None, None, None
        self.parsed = {'items': [], 'positives': [], 'questions': []}

    def _pending_on_base(self):
        return self.pending is not None and self._setup() is not None \
            and self.pending['setup']['digest'] == self._setup().digest

    def _demo_toggled(self, on):
        self._forget_reading()
        self._clear_drafts()
        self._status.setText(text('ses.demo_on' if on else 'ses.demo_off'))
        self.refresh_setup()

    def _log(self):
        log, error = ses.load_log(self._log_path)
        if error:
            self._status.setText(text('ses.log_unreadable'))
        return log, error

    def refresh_setup(self):
        """Base .svm, driver or log changed: context, track preferences, memory, pending test."""
        driver = self._driver.text().strip().casefold()
        if driver != self._seen_driver:
            if self._seen_driver is not None:
                self._forget_reading()
                self._clear_drafts()
                self._status.setText('')
            self._seen_driver = driver
        setup = self._setup()
        if setup is None:
            self._setup_label.setText(text('ses.no_setup'))
        else:
            track, source = setup.track_identity
            self._setup_label.setText(text('ses.setup', car=setup.car, name=setup.name,
                                           track=track or text('ses.no_track'), source=text(f'ses.src.{source}')))
        log, _ = self._log()
        ctx, demo = self._ctx(), self._is_demo()
        prefs = ses.track_prefs(log, ctx, demo)
        for box, key, default in ((self._kerbs, 'kerbs', 'medium'), (self._stiffness, 'stiffness', 'balanced')):
            box.setCurrentIndex(max(0, box.findData(prefs.get(key, default))))
        past = ses.history(log, ctx, demo) if setup else []
        self._past = past
        self._open_tests = cycle.resumable(log, self._driver.text(), demo)     # any car/circuit: «Continuar»
        self.pending = next((s for s in past if not s.get('result') and ses.usable(s)), None)
        if self.race_note is not None and not cycle.race_note_applies(self.race_note, setup):
            self.race_note = None                 # another car or circuit: the race no longer informs this Base
            self._status.setText(cycle_text('race_dropped'))
        self._memory.clear()
        if demo:
            self._memory.addItem(text('ses.demo_memory'))
        for s in past[:30]:
            self._memory.addItem(self._memory_line(s))
        if not past:
            self._memory.addItem(text('ses.memory_none'))
        self._plan.setText(self._plan_text(self.pending) if self.pending else '')
        digest = _identity(setup)               # ENG-A: same bytes in another circuit's folder = another Base
        if digest != self._digest:              # another Base: its proposals no longer apply
            self._digest, self.options = digest, []
            self._list.clear()
            self._detail.setText('')
            self._fill_recordings()
        self.show_strategy()
        self._sync()

    def _save_prefs(self, *_):
        if self._setup() is None:
            return
        try:
            ses.save_prefs(self._ctx(), self._log_path, self._is_demo(), kerbs=self._kerbs.currentData(),
                           stiffness=self._stiffness.currentData())
        except (OSError, ValueError):
            self._status.setText(text('ses.save_failed'))
            return
        self.show_strategy()

    # -- 1 · strategy --------------------------------------------------------------------------------
    def show_strategy(self, *_):
        setup = self._setup()
        if setup is None:
            self._strategy.setHtml(_html([(text('ses.h_strategy'), [text('ses.no_setup')])]))
            return
        log, _ = self._log()
        ctx, objective, demo = self._ctx(), self._objective.currentData(), self._is_demo()
        prefs = ses.track_prefs(log, ctx, demo)
        st = ses.strategy(objective, self._coach.profile, ses.history(log, ctx, demo), prefs)
        lines = [text(f'ses.strat.{objective}', laps=ses.TEST_LAPS)]
        prios = ', '.join(text(f'prio.{p}') for p in st['priorities']) or '—'
        lines.append(text('ses.strat.priorities', items=prios))
        lines.append(text('ses.strat.track', kerbs=text(f"ses.kerbs.{prefs.get('kerbs', 'medium')}"),
                          stiffness=text(f"ses.stiff.{prefs.get('stiffness', 'balanced')}")))
        if self._conditions.text().strip():
            lines.append(text('ses.strat.conditions', text=self._conditions.text().strip()))
        memory = []
        if st['pending']:
            memory.append(text('ses.strat.pending', date=st['pending'][0]['created'][:10]))
        for s in st['last']:
            memory.append(self._memory_line(s))
        if st['avoid']:
            memory.append(text('ses.strat.avoid', items='; '.join(self._change_label(c) for c in st['avoid'])))
        if st['kept']:
            memory.append(text('ses.strat.kept', items='; '.join(self._change_label(c) for c in st['kept'])))
        sections = [(text('ses.h_strategy'), lines),
                    (text('ses.h_memory'), memory or [text('ses.memory_none')])]
        sections.append((text('ses.h_telemetry'), self._recording_lines()))
        last = cycle.last_closed(self._past)
        if last is not None:
            sections.append((cycle_text('h_last'), [self.conclusion_text(cycle.conclude(last))]))
        if self.race_note is not None:
            sections.append((cycle_text('h_race'), self.race_note_lines()))
        html = _html(sections)
        dev = self._development(setup, objective) if self._development else ''
        self._strategy.setHtml(html + (dev or _html([(text('ses.h_recordings'), [text('ses.recordings_none')])])))

    def _objective_changed(self):
        self.show_strategy()
        if self._read_words and self._feel.toPlainText() == self._read_words:
            self._reinterpret_keeping_choices()

    # -- 2 · sensations and 3 · proposal -----------------------------------------------------------------
    def interpret(self):
        if self._feel_ai and not self._current_feel_ai():      # other words or Base: that AI reading no longer applies
            self._feel_ai, self._ai_feel_message = None, None
        self._read_words = self._feel.toPlainText()
        self._read_identity = self._identity_key()
        track = self._setup().track_identity[0] if self._setup() is not None else None
        self.parsed = ses.parse_sensations(self._read_words, track)
        from stintoryx.engineering.engineer_v4 import short_intent
        intent = short_intent(self._read_words)
        if intent['areas']:
            self.parsed['questions'] = [q for q in self.parsed['questions'] if q != 'nothing']
            self.parsed['asks'] = [a for a in self.parsed['asks'] if a['code'] != 'nothing']
        for ask, reply in self._answers:          # ENG-CTX: the driver's answers to THESE words, in order
            try:
                self.parsed = ses.answer(self.parsed, ask, reply, track)
            except ValueError:
                pass                              # that question is no longer open (the Base changed)
        self.parsed['answers_superseded'] = [{'code': a['code'], 'item': a['item'], 'text': r}
                                             for a, r in self._superseded]
        adopted = self._adopted_item()
        if adopted is not None:                       # ENG-V2: the AI reading the driver confirmed for these words
            self.parsed['items'].append(adopted)
            self.parsed['questions'] = [q for q in self.parsed['questions'] if q != 'nothing']
            self.parsed['asks'] = [a for a in self.parsed['asks'] if a['code'] != 'nothing']
        self.relations = ses.relate(self._measured_result(), self.parsed['items'])
        log, _ = self._log()
        ctx, demo = self._ctx(), self._is_demo()
        prefs = dict(ses.track_prefs(log, ctx, demo), positives=self.parsed['positives'])
        evidence = self._evidence() if self._evidence else {}
        relations = self._relations_for_proposal()
        identity = self._words_identity()
        self.options = [] if identity['blocked'] else ses.propose(
            self.parsed['items'], self._setup(), self._coach.profile, evidence, prefs, ses.history(log, ctx, demo),
            relations, elsewhere=ses.history_elsewhere(log, ctx, demo), current=self.memory_context())
        for o in self.options:
            o['tier'] = ses.tier(o, relations[o['item']] if o['item'] < len(relations) else None)
        lines = [text('ses.item', label=self._item_origin(it), what=self._item_label(it),
                      rel=self._relation_text(self.relations[i])) for i, it in enumerate(self.parsed['items'])]
        lines += [text('ses.positive', area=text(f"ses.area.{p['area']}")) for p in self.parsed['positives']]
        lines += [self._question_text(a['code'], a['item']) for a in self.parsed['asks']]
        lines += [text('ses.answered', text=a['text']) for a in self.parsed.get('answers', ())]
        lines += [text('ses.answer_superseded', text=a['text']) for a in self.parsed['answers_superseded']]
        self._show_ask(next((a for a in self.parsed['asks'] if a['code'].startswith(ses.ANSWERABLE)), None))
        if self._setup() is None and self.parsed['items']:
            lines.append(text('ses.no_setup'))
        lines += identity['lines']
        if self.pending and self.options:        # V2-QA: the plan shown in 4 is an earlier one, not this reading
            lines.append(text('ses.pending_other', date=self.pending['created'][:10]))
        self._parsed.setText('\n'.join(lines))
        chosen = {id(o) for o in ses.package(self.options)}
        self._list.blockSignals(True)
        self._list.clear()
        for o in self.options:
            item = QListWidgetItem(self._option_title(o))
            flags = item.flags() | Qt.ItemIsUserCheckable
            item.setFlags(flags if not o['blocked'] else flags & ~Qt.ItemIsEnabled)
            item.setCheckState(Qt.Checked if id(o) in chosen else Qt.Unchecked)
            self._list.addItem(item)
        self._list.blockSignals(False)
        if self.options:
            self._list.setCurrentRow(0)
        else:
            self._detail.setText('\n'.join(identity['lines']) if identity['blocked']
                                 else text('ses.no_options') if self.parsed['items'] else '')
        self._sync()

    def _show_ask(self, ask):
        self._ask = ask
        self._ask_label.setText(text('ses.ask', q=self._question_text(ask['code'], ask['item'])) if ask else '')
        for w in (self._reply, self._btn_reply):
            w.setVisible(ask is not None)
        self._btn_unreply.setVisible(bool(self._answers))

    def _reinterpret_keeping_choices(self):
        """ENG-CTX: after an answer, only the proposals that changed are reset; an option that is still the
        same (same remark, setting and direction) keeps the driver's tick. Memory and plans are untouched."""
        same = lambda o: (o['item'], o['code'], o['key'], o['section'], o['direction'])
        before = {same(o): self._list.item(n).checkState() for n, o in enumerate(self.options)
                  if not o['blocked']}            # a blocked option was never the driver's choice
        self.interpret()
        self._list.blockSignals(True)
        for n, o in enumerate(self.options):
            if same(o) in before and not o['blocked']:
                self._list.item(n).setCheckState(before[same(o)])
        self._list.blockSignals(False)
        self._sync()

    def undo_answer(self):
        """Correct the last answer: it stops applying (kept as superseded, with the plan) and its question reopens."""
        if not self._answers or self._feel.toPlainText() != self._read_words:
            return
        self._superseded.append(self._answers.pop())
        self._reinterpret_keeping_choices()

    def answer_question(self):
        """ENG-CTX: the reply completes the remark the open question is about; the description stays as written.
        It passes the same identity check as the description (another car/circuit is refused)."""
        from stintoryx.core.race_identity import text_identity
        reply, setup = self._reply.text().strip(), self._setup()
        if not self._ask or not reply or self._feel.toPlainText() != self._read_words:
            return
        if setup is not None:
            seen = text_identity(reply, setup.car, setup.track_identity[0])
            if 'other' in (seen['car'], seen['track']):
                self._status.setText(text('ses.answer_other_context'))
                return
        try:
            ses.answer(self.parsed, self._ask, reply, setup.track_identity[0] if setup else None)
        except ValueError:
            self._status.setText(text('ses.answer_unusable'))
            return
        self._answers.append((self._ask, reply))
        self._reply.clear()
        self._status.setText('')
        self._reinterpret_keeping_choices()

    def _feel_changed(self):
        """V2-QA: other words = the proposals on screen no longer belong to them; never leave them selectable."""
        if self._read_words is None or self._feel.toPlainText() == self._read_words:
            return
        self._read_words, self.options, self._answers, self._superseded = None, [], [], []
        self._show_ask(None)
        self._list.clear()
        self._detail.setText(text('ses.stale'))
        self._parsed.setText('')
        self._sync()

    def _words_identity(self):
        """ENG-A: car/circuit the driver's words name vs the Base .svm. Another car or circuit blocks the
        proposals for this Base (no cross-context evidence); a commercial name of the same one is shown."""
        from stintoryx.core.race_identity import CARS, circuit_display, text_identity
        setup, words = self._setup(), self._feel.toPlainText()
        out = {'blocked': False, 'lines': []}
        if setup is None or not words.strip():
            return out
        seen = text_identity(words, setup.car, setup.track_identity[0])
        cars = ', '.join(CARS[c][0] for c in seen['cars'])
        tracks = ', '.join(circuit_display(t) for t in seen['tracks'])
        if seen['car'] == 'other':
            out['lines'].append(text('ses.id.other_car', named=cars, car=setup.car))
        if seen['track'] == 'other':
            out['lines'].append(text('ses.id.other_track', named=tracks, track=setup.track_identity[0] or '—'))
        out['blocked'] = bool(out['lines'])
        if seen['car'] == 'unconfirmed':          # brand only: the .svm keeps the context, the model is not confirmed
            out['lines'].append(text('ses.id.brand_only', named=cars, car=setup.car))
        same = [n for n, v in ((cars, seen['car']), (tracks, seen['track'])) if v == 'ok']
        if same and not out['blocked']:
            out['lines'].append(text('ses.id.same', named=' · '.join(same)))
        return out

    @staticmethod
    def _item_origin(it):
        """SUBJECTIVE (the driver's words); an adopted AI reading says so: confirmed by the driver, from the AI."""
        return text('ses.subjective') + (' · ' + text('ses.ai.adopted_tag') if it.get('origin') == 'ai' else '')

    def _question_text(self, q, item=None):
        kind, _, what = q.partition(':')
        if kind == 'contradiction':
            return text('ses.q.contradiction', phase=text(f'fbphase.{what}').lower() if what != 'any'
                        else text('ses.q.contradiction_any'))
        if kind == 'place':                      # ENG-CTX: a named place the catalogue cannot settle alone
            from stintoryx.tracks.race_corners import entry
            from stintoryx.core.race_identity import canonical_circuit, circuit_display
            items = self.parsed['items'] if getattr(self, 'parsed', None) else []
            p = next((p for p in (items[item].get('places', ()) if item is not None and item < len(items) else ())
                      if p['said'] == what), {})
            if p.get('status') == 'ambiguous':
                setup = self._setup()
                cid = canonical_circuit(setup.track_identity[0] or '') if setup else None
                names = ' / '.join((entry(cid, o) or {}).get('name', o) for o in p['options'])
                return text('ses.q.place_ambiguous', said=what, options=names)
            setup = self._setup()
            return text('ses.q.place_other', said=what, name=p.get('name', what),
                        circuit=circuit_display(p.get('circuit', '')),
                        track=(setup.track_identity[0] if setup else '') or '—')
        return text(f'ses.q.{kind}', what=text(f'ses.sym.{what}') if what else '')

    def _can_adopt(self):
        """Offer 'use the AI reading' only when the AI has one for these words that the engineer did not find."""
        from stintoryx.engineering import race_ai_engineer as ai
        att = self._current_feel_ai()
        if att is None or getattr(self, '_adopted', None) or self._ai.busy:
            return False
        if ai.hypothesis_item(att.get('hypothesis'), '') is None:
            return False
        return ai.relate_hypothesis(att.get('hypothesis'), self.parsed['items'])[0] not in ('agrees', 'related')

    def _adopted_item(self):
        """The AI interpretation the driver adopted, while it still belongs to exactly these words and Base."""
        adopted = getattr(self, '_adopted', None)
        if not adopted or self._current_feel_ai() is None:
            self._adopted = None
            return None
        return dict(adopted)

    def adopt_ai_reading(self):
        """ENG-V2: the driver confirms the AI reading as THEIR sensation (HOST could not classify the words).
        It enters as a SUBJECTIVE remark marked as coming from the AI; its proposals stay EXPLORATORY unless the
        usual measured rules back them (tier() never reads the AI). No value or action comes from the AI."""
        from stintoryx.engineering import race_ai_engineer as ai
        att = self._current_feel_ai()
        item = ai.hypothesis_item((att or {}).get('hypothesis'), self._feel.toPlainText()) if att else None
        if item is None:
            return
        self._adopted = item
        self.interpret()

    def _item_label(self, it):
        parts = ([text('ses.order', n=it['order'])] if it.get('order') else []) + [text(f"ses.sym.{it['symptom']}")]
        parts += [text(f'fbphase.{p}').lower() for p in it['phases']]
        if it['speed']:
            parts.append(text(f"ses.speed.{it['speed']}"))
        if it.get('declared_axle'):
            parts.append(text(f"ses.declared_axle.{it['declared_axle']}"))
        if it['corners']:                        # ENG-CTX: the driver's own numbering, never the detector's
            parts.append(text('ses.declared_corners', corners=' '.join(it['corners'])))
        for p in it.get('places', ()):
            parts.append(p['name'] if p['status'] == 'resolved' else text(f"ses.place.{p['status']}", said=p['said']))
        parts += [text(f'ses.cond.{c}') for c in it.get('conditions', ())]
        if it.get('alternates'):
            parts.append(text('ses.alternates'))
        if it.get('dominated'):
            parts.append(text('ses.dominated'))
        return ' · '.join(parts)

    def _relation_text(self, rel):
        if rel is None:
            return ''
        where = rel['seen'] if rel['status'] == 'agrees' else rel['opposite']
        places = ', '.join(text('rel.share', corner=c, share=round(v * 100)) for c, v in where.items())
        if places:                               # ENG-CTX: C<n> = n-th corner the detector found, not the driver's
            places = text('ses.detected_corners', places=places)
        return ' — ' + text('label.measured') + ': ' + text(f"rel.{rel['status']}", where=places)

    def _change_label(self, c):
        return f"{c['key']} ({text('dir.' + c['direction'])})"

    def _option_title(self, o):
        tag = text('ses.conflict') if not o['blocked'] and (o['conflicts'] or o['notes']) else ''
        prev = ''.join(text('ses.prev_short', verdict=text(f"ses.verdict.{p['verdict']}")) for p in o['previous'][:1])
        return text(f"ses.tier.{o.get('tier', 'exploratory')}") + ' · ' + text('ses.option', what=text(f"ses.code.{o['code']}"), param=o['key'], current=o['annotation'] or o['raw'],
                    direction=text('dir.' + o['direction'])) + tag + prev

    @staticmethod
    def _past_text(p):
        """One earlier test: date, verdict, decision and (ENG-V2) objective, what was applied and conditions."""
        extra = []
        if p.get('objective'):
            extra.append(text(f"ses.obj.{p['objective']}"))
        if p.get('applied'):
            extra.append(text(f"ses.applied_short.{p['applied']}"))
        if p.get('conditions'):
            extra.append(p['conditions'][:60])
        if 'objective' in p.get('revalidate', ()):
            extra.append(text('ses.prev_revalidate_objective'))
        return text('ses.prev', date=p['date'], verdict=text(f"ses.verdict.{p['verdict']}"),
                    decision=text(f"ses.decision.{p['decision']}")) + (f" ({'; '.join(extra)})" if extra else '')

    def _checked(self):
        return [o for i, o in enumerate(self.options) if self._list.item(i).checkState() == Qt.Checked]

    def _show_detail(self, row):
        if not 0 <= row < len(self.options):
            self._detail.setText('')
            return
        o = self.options[row]
        it = self.parsed['items'][o['item']]
        why = [text('ses.why_subjective', label=text('ses.subjective'), what=self._item_label(it), quote=it['text'])]
        rel = self.relations[o['item']] if o['item'] < len(self.relations) else None
        context = self._linked_context()[1]
        if rel is None:
            why.append(text('ses.why_no_telemetry') if context['telemetry'] in ('none', 'compatible')
                       else text('ses.why_not_evidence', status=text(f"ses.tel.{context['telemetry']}")))
        else:
            why.append(self._relation_text(rel).lstrip(' —'))
            if context['link'] != 'exact_values':
                why.append(text('ses.why_not_this_file', link=text(f"ses.link.{context['link']}")))
            if rel['status'] in ('not_seen', 'no_data'):
                why.append(text('ses.why_driver_kept'))       # the driver may feel what the data cannot show
        why.append(text('ses.why_cause', label=text('label.hypothesis')))
        change = [text('ses.change', param=o['key'], section=o['section'], raw=o['raw'], annotation=o['annotation'],
                       direction=text('dir.' + o['direction'])) + (text('setup.paired') if o['axle_paired'] else '')]
        m = o['mapping']
        observed = ', '.join(f'{r} «{a}»' for r, a in m.get('observed', []))
        if m['status'] == 'verified_quantity':
            expected = m.get('expected')
            exp = text('map.expected', value=expected.lstrip('~'), unit=m.get('unit', '')) if isinstance(expected, str) \
                else ''
            change.append(text('map.verified_quantity', points=m['points'], observed=observed, param=o['key'],
                               raw=o['raw'], target=m['target_raw'], expected=exp)
                          + ('' if m.get('inside_observed', True) else text('map.outside')))
        else:
            change.append(text(f"map.{m['status']}", observed=observed))
        effect = [text('ses.effect', goal=text(f"ses.code.{o['code']}")), text('ses.risk', risk=text(f"risk.{o['risk']}"))]
        if o['conflicts']:
            effect.append(text('setup.conflict', prio=', '.join(text(f'prio.{p}') for p in o['conflicts'])).strip())
        effect += [text(f'ses.note.{n}') for n in o['notes']]
        if o['blocked']:
            effect.append(text(f"ses.block.{o['blocked']}"))
        previous = [self._past_text(p) for p in o['previous']]
        if any(ses.counts_as_worse(p) for p in o['previous']):
            previous.append(text('ses.prev_worse_rule'))     # why it is not in the coordinated package
        elif any(p['verdict'] == 'worse' for p in o['previous']):
            previous.append(text('ses.prev_worse_not_applied'))
        previous += [text('ses.elsewhere', track=p['track'] or '—') + ' ' + self._past_text(p)
                     for p in o.get('elsewhere', ())[:3]]
        if o.get('elsewhere'):
            previous.append(text('ses.elsewhere_rule'))
        check = [text('ses.check', laps=ses.TEST_LAPS, goal=text(f"ses.code.{o['code']}"),
                      corners=_declared(it['corners']) or text('fb_all')), text('setup.physics')]
        tier = o.get('tier', 'exploratory')
        kind = [text(f'ses.tier_why.{tier}')]
        if tier != 'backed' and (self._feel_ai or (None,))[0]:
            kind.append(text('ses.tier_ai'))             # an AI hypothesis or abstention never accredits it
        self._detail.setHtml(_html([(text('ses.h_tier', tier=text(f'ses.tier.{tier}')), kind),
                                    (text('ses.h_why'), why), (text('sec.setup'), change),
                                    (text('ses.h_effect'), effect),
                                    (text('ses.h_previous'), previous or [text('ses.prev_none')]),
                                    (text('sec.check'), check)]))

    # -- 4 · plan and 5 · result -----------------------------------------------------------------------
    def plan_test(self):
        changes = self._checked()
        if any(c['blocked'] for c in changes) or self._feel.toPlainText() != self._read_words:
            return                               # defensive: the list never offers these (V2-QA)
        if getattr(self, '_read_identity', None) != self._identity_key():
            self._status.setText(text('ses.identity_changed'))     # read for another driver, mode or Base
            return
        feel_ai = self._current_feel_ai()
        try:
            test = ses.plan(changes, self.parsed['items'], self._objective.currentData())
            card = getattr(self, 'v4_card', None)
            if card and card.get('for') == [(c['key'], c['section'], c['direction']) for c in changes]:
                test = dict(test, laps=card['laps'], card=card)    # ENGINEER-V4: the test card shown is the plan kept
            self.v4_card = None
            self.pending = ses.save_plan(self._ctx(), self._setup(), self._objective.currentData(),
                                         self._conditions.text(), self._feel.toPlainText(), self.parsed, changes,
                                         test, self._log_path, reference=self._reference(), demo=self._is_demo(),
                                         session_id=feel_ai['binding']['host_session_id'] if feel_ai else None,
                                         race=self.race_note)
            if feel_ai:          # the interpretation these proposals came with stays with this test
                ses.attach_ai(self.pending['id'], feel_ai, self._log_path)
            self._feel_ai = None
        except ValueError as exc:
            self._status.setText(text('ses.plan_failed', reason=text('ses.same_twice') if 'twice' in str(exc)
                                      else text('ses.plan_incomplete')))
            return
        except OSError:
            self._status.setText(text('ses.save_failed'))
            return
        self._planned_words = self._read_words     # ENGINEER-V2: this reading is used; the next cycle needs new words
        self._status.setText(text('ses.planned_demo' if self._is_demo() else 'ses.planned'))
        self.refresh_setup()

    def _plan_text(self, s):
        p = s['plan']
        lines = [text('ses.plan_pending_head', date=s['created'][:10],
                      words=(s.get('sensations') or '—')[:90]),        # V2-QA: earlier plan, never the current reading
                 text('ses.plan_head', laps=p['laps'], date=s['created'][:10], n=len(s['changes']))]
        lines += ['• ' + text(f"ses.tier.{c.get('tier', 'exploratory')}") + ' · '
                  + text('ses.change', param=c['key'], section=c['section'], raw=c['raw'],
                              annotation=c['annotation'], direction=text('dir.' + c['direction']))
                  + (f" #{c['target']}" + (f" ({c['expected']})" if c.get('expected') else '')
                     if c.get('target') is not None else '') for c in s['changes']]
        if p['package']:
            lines.append(text('ses.plan_package'))
        lines += [text('ses.plan_check', goal=text(f"ses.code.{c['code']}"), corners=_declared(c['corners']) or
                       text('fb_all')) for c in p['checks']]
        lines.append(text('ses.plan_watch', items=', '.join(text(f'risk.{r}') for r in p['watch'])))
        lines.append(text('ses.plan_close'))
        return '\n'.join(lines)

    def record_result(self):
        if not self.pending:
            return
        if not self._pending_on_base():          # the test was planned on another Base: never closed with this one
            self._status.setText(text('ses.base_changed'))
            self._sync()
            return
        measured = self.evaluation()
        try:
            saved = ses.record_result(self.pending['id'], self._verdict.currentData(), self._decision.currentData(),
                                      self._notes.text(), self._log_path, self._journal_path, measured,
                                      applied=self._applied.currentData())
        except (OSError, ValueError):
            self._status.setText(text('ses.save_failed'))
            return
        result = saved['result']                 # what was really saved (a retry shows the journal's own result)
        self._status.setText(text('ses.recorded_demo' if self._is_demo() else 'ses.recorded',
                                  decision=text(f"ses.decision.{result['decision']}"))
                             + '\n' + self._measured_text(result.get('measured'))
                             + '\n' + self.conclusion_text(cycle.conclude(dict(self.pending, result=result)))
                             + ('\n' + text('ses.result_conflict') if result.get('conflict') else ''))
        if not result.get('conflict'):           # a conflicting retry keeps the driver's new words on screen
            self._notes.clear()
        self._applied.setCurrentIndex(0)
        self._plan.setText('')
        self.pending = None
        self.v3_measured = None
        self._ai_message = None
        self.refresh_setup()
        if self._on_recorded:
            self._on_recorded()

    def _memory_line(self, s):
        changes = '; '.join(self._change_label(c) for c in s['changes'][:3]) + (' …' if len(s['changes']) > 3 else '')
        r = s.get('result')
        outcome = text('ses.mem_result', verdict=text(f"ses.verdict.{r['verdict']}"),
                       decision=text(f"ses.decision.{r['decision']}")) if r else text('ses.mem_pending')
        if r and r.get('applied'):
            outcome += ' · ' + text(f"ses.applied_short.{r['applied']}")
        c = cycle.conclude(s) if r else None
        if c:                                  # ENGINEER-V2: what this result allows to conclude
            outcome += ' · ' + cycle_text(f"out.{c['outcome']}") + ' (' + cycle_text(f"basis.{c['basis']}") + ')'
        m = (r or {}).get('measured') or {}
        if m.get('status') == 'measured':
            key = 'ses.mem_measured' if m.get('attributable') else 'ses.mem_descriptive'
            outcome += ' · ' + text(key, verdict=text(f"ses.mv.{m['measure']['verdict']}"))
        if s.get('ai'):
            from stintoryx.engineering import race_ai_engineer as ai
            item = ai.hypothesis_item(s['ai'][-1].get('hypothesis'), '')
            outcome += ' · ' + (text('ses.ai.mem', label=text('label.hypothesis'), verdict=self._item_label(item))
                                if item else text('ses.ai.mem_none'))
        return text('ses.mem_line', date=s['created'][:10], objective=text(f"ses.obj.{s['objective']}"),
                    changes=changes, outcome=outcome)

    # -- ING-02: evidence from a compatible recording ------------------------------------------------
    # Two separate axes (stintoryx.engineering.race_engineer_session.recording_context): `telemetry` says whether the
    # recording's measurements describe this car on this circuit; `link` says how its recorded setup relates
    # to this .svm. Measurements are shown when compatible; they only weigh on a proposal for this file when
    # the recorded values are exactly the file's (and even then it is not proof that the file was loaded).
    NO_CONTEXT = {'telemetry': 'none', 'link': 'unknown', 'checks': []}

    def _sessions(self):
        return [s for s in (self._catalog() if self._catalog else []) if s.data_status == 'VERIFIED_READY']

    def _context_of(self, session):
        setup = self._setup()
        if setup is None or session is None:
            return dict(self.NO_CONTEXT)
        if self._setup_ev[0] != _identity(setup):
            self._setup_ev = (_identity(setup), ses.setup_evidence(setup, self._setups() if self._setups else [setup],
                                                               self._sessions()))
        corrections = self._corrections() if self._corrections else {}
        return ses.recording_context(session, setup, self._setup_ev[1], corrections.get(session.file_sha256))

    def context_for_sha(self, sha):
        """recording_context() of a recording by SHA (catalog), for Diagnosis too; missing -> unknown."""
        if sha in self._contexts:
            return self._contexts[sha][1]
        session = next((s for s in self._sessions() if s.file_sha256 == sha), None)
        context = self._context_of(session) if session else {'telemetry': 'unknown', 'link': 'unknown',
                                                              'checks': [('catalog', 'missing')]}
        self._contexts[sha] = (session, context)
        return context

    _ORDER = ('compatible', 'unknown', 'other_circuit')
    _LINKS = ('exact_values', 'declared', 'near_values', 'different', 'unknown')

    def _fill_recordings(self):
        """This car's recordings, compatible first (exact setup values first): other cars are left out."""
        box = self._recording
        box.clear()
        box.addItem(text('ses.rec_none'), None)
        self._contexts = {}
        self._setup_ev = (None, None)
        if self._setup() is not None:
            rows = [(s, self._context_of(s)) for s in self._sessions()]
            rows = [r for r in rows if r[1]['telemetry'] in self._ORDER]
            rows.sort(key=lambda r: r[0].session_date, reverse=True)
            rows.sort(key=lambda r: (self._ORDER.index(r[1]['telemetry']), self._LINKS.index(r[1]['link'])))
            for session, context in rows[:80]:
                self._contexts[session.file_sha256] = (session, context)
                box.addItem(text('ses.rec_item', date=session.session_date[:19].replace('T', ' '),
                                 circuit=session.circuit_id, type=session.session_type,
                                 status=text(f"ses.tel.{context['telemetry']}") + ' · ' +
                                 text(f"ses.link.{context['link']}")), session.file_sha256)
        index = box.findData(self._linked) if self._linked else -1
        if index < 0:
            self._linked = None
        box.setCurrentIndex(max(0, index))
        self._show_evidence()

    def _pick_recording(self, *_):
        self._linked = self._recording.currentData()
        session = self._contexts.get(self._linked, (None,))[0]
        if (session is not None and self._linked not in self._measured
                and [session.file_path] != getattr(self._coach, '_paths', None)):
            # the Diagnosis analysis, run once per recording (its result is then kept by SHA, see _on_analyzed)
            self._coach.analyze_paths([session.file_path], origin='session')
        if session is not None and getattr(self, 'stint', None) is not None:
            self.stint.prefetch(session.file_path)   # ARCH-FIX-03: cached by SHA; Telemetría keeps its own view
        self._show_evidence()
        self.show_strategy()

    def _on_analyzed(self, ok=True):
        """A recording analysed in Diagnosis (here or there): link it and check it against this setup.

        A failed analysis leaves the previous result in Diagnosis: it must not re-link that older recording.
        """
        result = getattr(self._coach, 'result', None)
        if ok and result and '+' not in result['file_sha256']:
            # ARCH-FIX-03: the measures of every single-file analysis are kept by the file's SHA-256 ...
            self._measured[result['file_sha256']] = result
            while len(self._measured) > 8:
                self._measured.pop(next(iter(self._measured)))
            # ... but only an analysis asked for here or in Diagnosis re-links the session: Diagnosis following the
            # recording shown in Telemetría never replaces the recording the Engineer is working with.
            if getattr(self._coach, 'result_origin', 'user') != 'telemetry':
                self._linked = result['file_sha256']
                self.context_for_sha(self._linked)
                index = self._recording.findData(self._linked)
                if index >= 0:
                    self._recording.setCurrentIndex(index)
        self._show_evidence()
        self.show_strategy()

    def _linked_context(self):
        return self._contexts.get(self._linked, (None, dict(self.NO_CONTEXT)))

    def _measured_result(self):
        """The Diagnosis analysis of the linked recording when its telemetry is compatible; else None."""
        result = self._measured.get(self._linked)            # ARCH-FIX-03: by SHA, not "what Diagnosis shows now"
        context = self._linked_context()[1]
        if result and context['telemetry'] == 'compatible' and result['file_sha256'] == self._linked:
            return result
        return None

    def _relations_for_proposal(self):
        """Measured relations may block/raise options for THIS file only with exactly its recorded values."""
        if self._linked_context()[1]['link'] == 'exact_values':
            return self.relations
        return [None] * len(self.relations)

    def _reference(self):
        context = self._linked_context()[1]
        return dict(context, trial_context=self.trial_snapshot()) if context['telemetry'] == 'compatible' else None

    def memory_context(self):
        return dict(self.trial_snapshot(), objective=self._objective.currentData())

    def trial_snapshot(self, session=None):
        if session is None:
            session, context = self._linked_context()
            if context['telemetry'] != 'compatible':
                return {}
        report = self._measured.get(getattr(session, 'file_sha256', None))
        out = trial_context.snapshot(session, trial_context.observed(report))
        if report and report.get('game_version'):
            out['game_version'] = report['game_version']
        return out

    def _show_evidence(self):
        session, context = self._linked_context()
        if context['telemetry'] == 'none':
            self._evidence_label.setText(text('ses.ev.none'))
            return
        checks = ', '.join(text(f'ses.chk.{name}.{value}') for name, value in context['checks'])
        line = text(f"ses.ev.{context['telemetry']}", file=context.get('file') or '—', checks=checks)
        if context['telemetry'] == 'compatible':
            line += ' ' + text(f"ses.use_link.{context['link']}")
            line += ' ' + (text('ses.ev.analysed') if self._linked in self._measured else text('ses.ev.analysing'))
        self._evidence_label.setText(line)

    def _recording_lines(self):
        """MEASURED / CALCULATED facts of the linked recording, labelled with what they may be used for."""
        session, context = self._linked_context()
        if session is None:
            return [text('ses.na', what=text('ses.recording'))]
        lines = [text(f"ses.use.{context['telemetry']}")]
        if context['telemetry'] != 'compatible':
            return lines                        # never shown as evidence: no numbers to mix in
        lines.append(text(f"ses.use_link.{context['link']}"))
        times = ses.lap_times(session)
        fmt = lambda s: f"{int(s // 60)}:{s % 60:06.3f}" if s else '—'
        if times:
            from statistics import median
            lines.append(text('ses.meas_laps', label=text('label.measured'), n=len(times), best=fmt(min(times)),
                              median=fmt(median(times)), type=session.session_type))
            if len(times) > 1:
                lines.append(text('ses.calc_spread', label=text('ses.calculated'), s=f'{max(times) - min(times):.3f}'))
        else:
            lines.append(text('ses.na', what=text('ses.laps')))
        result = self._measured_result()
        if result:
            s = result['summary']
            lines.append(text('ses.meas_corners', label=text('label.measured'), corners=s['corners'],
                              laps=s['verified_laps'], stable=text('stable_yes' if s['conditions']['stable']
                                                                   else 'stable_no')))
            lines.append(text('ses.calc_balance', label=text('ses.calculated')) if s['balance_available']
                         else text('ses.na', what=text('ses.balance')))
            lines += driving_lines(result.get('driving_review'))     # PRACTICE-COACH-01: driving before setup
        lines += self._stint_lines(session)
        return lines

    def _stint_lines(self, session):
        """STINT-01: descriptive stint measurements of exactly this compatible recording (never a cause)."""
        stint = getattr(self, 'stint', None)
        result = stint.result_for(session.file_sha256) if stint is not None else None
        if result is None:
            return [text('ses.stint.na')]
        from stintoryx.telemetry.race_stint import engineer_facts
        lines = []
        for f in engineer_facts(result):
            label = text('label.measured') if f['label'] == 'measured' else text('ses.calculated')
            if f['topic'] == 'ride_height_min':
                lines.append(text('ses.stint.ride_height_min', label=label, min=f['min'],
                                  n=f['samples_at_or_below_zero'], laps=f['laps']))
            elif f['topic'] == 'impacts':
                lines.append(text('ses.stint.impacts', label=label, count=f['count'], laps=f['laps']))
            else:
                lines.append(text(f"ses.stint.{f['topic']}", label=label, front=f['front'], rear=f['rear'],
                                  laps=f['laps']))
        lines.append(text('ses.stint.no_cause'))
        return lines

    def add_section(self, widget):
        """Keep the detailed engineering workflow available in its own workspace."""
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(widget)
        self._work.addTab(scroll, text('ses.tab_advanced'))
        self._advanced_scroll = scroll

    def show_advanced(self, focus=None):
        self._work.setCurrentWidget(self._advanced_scroll)
        if focus is None:
            self._advanced_scroll.verticalScrollBar().setValue(0)
        else:
            self._step_target = focus
            self._step_timer.start(50)

    def evaluation(self):
        """evaluate() of the linked run against the pending test's reference, or why it cannot be measured.
        ENGINEER-V3: an A/B/A evaluation prepared for THIS pending test replaces it (it keeps the A->B check inside)."""
        v3 = self.v3_measured
        if v3 is not None and self.pending and v3.get('session_id') == self.pending['id']:
            return {k: v for k, v in v3.items() if k != 'session_id'}
        reference = (self.pending or {}).get('reference')
        if not reference:
            return {'status': 'not_available', 'reason': 'no_reference'}
        sessions = {s.file_sha256: s for s in self._sessions()}
        ref = sessions.get(reference['sha'])
        run = self._contexts.get(self._linked, (None,))[0]
        if ref is None:
            return {'status': 'not_available', 'reason': 'reference_missing'}
        if run is None:
            return {'status': 'not_available', 'reason': 'no_run'}
        measured = ses.evaluate(ref, run, self.pending['changes'], self.pending['objective'])
        if measured['status'] == 'measured':
            measured['trial_legs'] = {'A': self.trial_snapshot(ref), 'B': self.trial_snapshot(run)}
        return measured

    def _measured_text(self, m):
        if not m or m.get('status') != 'measured':
            return text('ses.na', what=text('ses.eval')) + ': ' + text(f"ses.why.{(m or {}).get('reason') or 'no_reference'}")
        ms = m['measure']
        attributable = m.get('attributable', False)          # records before this rule: never attributed
        out = [text('ses.eval_line' if attributable else 'ses.eval_descriptive', label=text('ses.calculated'),
                    verdict=text(f"ses.mv.{ms['verdict']}"),
                    delta='—' if ms['delta_s'] is None else f"{ms['delta_s']:+.3f}",
                    noise='—' if ms['noise_s'] is None else f"{ms['noise_s']:.3f}",
                    a=ms['base_laps'], b=ms['cand_laps'], need=ms['required'], file=m['run']['file'])]
        out.append(text(f"ses.chrono.{m.get('chronology', 'unknown')}"))
        out.append(text('ses.applied', label=text('label.measured'), n=m['applied'],
                        missing='; '.join(m['missing']) or '—', other='; '.join(m['unplanned']) or '—'))
        if not attributable:
            out.append(text('ses.not_attributed', why=', '.join(text(f'ses.block.{b}') for b in m.get('blocks') or
                                                                ['legacy'])))
        if m['caveats']:
            out.append(text('ses.caveats', items=', '.join(text(f'ses.cav.{c}') for c in m['caveats'])))
        return '\n'.join(out)

    # -- reuse ----------------------------------------------------------------------------------------
    def _link_setup(self):
        self._choose_setup()
        self.refresh_setup()

    def _edit_profile(self):
        self._coach._edit_profile()
        self.show_strategy()

    # -- AI-ENG-HOST-01 ------------------------------------------------------------------------------------
    def _ai_state(self):
        """(can run, status text): the reason is always shown; without AI everything else works as before."""
        from stintoryx.engineering import race_ai_engineer as ai
        if self._ai.busy:
            return False, text('ses.ai.busy')
        if self._ai_avail is None:
            # Verified once per page, never on every refresh. A job set from outside (tests) counts as ready.
            self._ai_avail = (True, None) if self.ai_job is not None else ai.availability()
            if self._ai_avail[0] and self.ai_job is None:
                self.ai_job = ai.job_factory(ai.load_config(), self._setups or (lambda: []))
        available, code = self._ai_avail
        if not available:
            return False, text('ses.ai.off', why=self._ai_why(code))
        return True, text('ses.ai.ready') + (' ' + text('ses.ai.no_model') if code == 'no_model' else '')

    @staticmethod
    def _ai_why(code):
        key = f'ses.ai.why.{code}'
        return text(key) if text(key) != key else text('ses.ai.why.engine_code', code=code)

    def _ai_say(self, message):
        if self._ai_mode == 'feel':
            self._ai_feel_message = message
        else:
            self._ai_message = message

    def _start_ai(self, mode, bind, ctx, report, debrief_answers=()):
        from stintoryx.engineering import race_ai_engineer as ai
        self._ai_mode, self._ai_binding, self._ai_report = mode, bind, report
        self._ai_base = _identity(self._setup())        # the Base these words were sent with
        self._ai_ctx = self._identity_key()
        # ENG-CTX: the sensations go with the driver's answers to them (structured, never concatenated)
        answers = list(self._answers) if mode == 'feel' else list(debrief_answers)
        self._ai_answers = self._answers_key() if mode == 'feel' else ()
        job = self.ai_job(bind, ctx, report, answers=answers) if answers else self.ai_job(bind, ctx, report)
        self._ai.start(job, ai.DEFAULT_TIMEOUT_S)
        self._ai_say(text('ses.ai.running'))
        self._sync()

    def run_ai(self):
        """The planned test's debrief (the driver's report after driving it)."""
        from stintoryx.engineering import race_ai_engineer as ai
        if not self._ai_state()[0] or self.pending is None:
            return
        setup = self._setup()
        track = setup.track_identity[0] if setup is not None else None
        # ENG-SYM: the run's own report alone; without one, the PLANNED sensations with the answers the driver
        # confirmed for them (never whatever text is in the sensations box now, never old answers on new words)
        notes = self._notes.text().strip()
        answers = [] if notes else [({'code': a['code'], 'item': a['item']}, a['text'])
                                    for a in self.pending.get('answers') or () if 'code' in a and 'text' in a]
        try:
            if setup is not None and self.pending['setup']['digest'] != setup.digest:
                raise ai.AiUnavailable('setup_changed')    # the planned test belongs to the Base it was made on
            report = ai.debrief(notes or self.pending.get('sensations') or '')
            if setup is not None:
                ai.check_words(report, setup)
            items = ai.effective_reading(report, answers, track)[0]['items']
            ctx = ai.context(setup, self.pending['objective'], items, self._linked_context()[1], words=report)
            bind = ai.binding(self._ctx(), setup, self.pending, ctx)
        except ai.AiUnavailable as exc:
            self._ai_message = text('ses.ai.off', why=self._ai_why(exc.code))
            self._sync()
            return
        self._start_ai('debrief', bind, ctx, report, answers)

    def run_ai_feel(self):
        """The initial sensations, before any test is planned. Bound to a fresh HOST session id that the test
        planned from these proposals then takes, so the interpretation is kept with it (never on its own)."""
        import uuid
        from stintoryx.engineering import race_ai_engineer as ai
        if self._ai.busy:
            if self._ai_mode == 'feel':
                self._ai.cancel()
            return
        if not self._ai_state()[0]:
            return
        self.interpret()           # the engineer's own reading first: the AI is related to it, never replaces it
        setup = self._setup()
        self._ai_mode = 'feel'
        try:
            if setup is None:
                raise ai.AiUnavailable('needs_setup')
            report = ai.debrief(self._feel.toPlainText())
            ai.check_words(report, setup)
            ctx = ai.context(setup, self._objective.currentData(), self.parsed['items'], self._linked_context()[1],
                             words=report)
            bind = ai.binding(self._ctx(), setup, {'id': uuid.uuid4().hex[:12]}, ctx)
        except ai.AiUnavailable as exc:
            self._ai_feel_message = text('ses.ai.off', why=self._ai_why(exc.code))
            self._sync()
            return
        self._feel_ai = None
        self._start_ai('feel', bind, ctx, report)

    def _current_feel_ai(self):
        """The interpretation of exactly these sensations on this Base, or None (stale ones are never kept)."""
        att, feel, digest, *answers = self._feel_ai or (None, None, None)
        setup = self._setup()
        if att and setup is not None and digest == _identity(setup) and feel == self._feel.toPlainText().strip() \
                and (answers[0] if answers else ()) == self._answers_key():    # ENG-CTX: and the same answers
            return att
        return None

    def _answers_key(self):
        return tuple((a['code'], a['item'], r) for a, r in self._answers)

    def _feel_text(self, att, metrics):
        from stintoryx.engineering import race_ai_engineer as ai
        lines = [text('ses.ai.feel_result', label=text('label.hypothesis'), ms=f"{metrics['elapsed_ms']:.0f}",
                      origin=att['origin'] or '—')] + self._ai_plain(att)
        status, i = ai.relate_hypothesis(att.get('hypothesis'), self.parsed['items'])
        if status in ('agrees', 'related'):
            lines.append(text(f'ses.ai.rel.{status}', what=self._item_label(self.parsed['items'][i])))
            rel = self.relations[i] if i < len(self.relations) else None
            lines.append(self._relation_text(rel).lstrip(' —') if rel else text('ses.ai.unmeasured'))
        elif status == 'differs':
            lines.append(text('ses.ai.rel.differs'))
        # ENG-V2: one plain conclusion instead of three ways of saying "abstains"
        if self.parsed['items'] and status not in ('agrees', 'related'):
            lines.append(text('ses.ai.host_stands'))
        elif not self.parsed['items'] and (att.get('verdict') or '').startswith('ABSTAIN') \
                and ai.hypothesis_item(att.get('hypothesis'), '') is None:
            lines.append(text('ses.ai.hint_words'))
        if ai.reason(att) in ('VEHICLE_INCOMPATIBLE', 'TRACK_INCOMPATIBLE'):
            lines += self._ai_hint(att)
        if att['fallback']:
            lines.append(text('ses.ai.fallback'))
        n = (att.get('bridge') or {}).get('answers', 0)
        if n:                                # ENG-CTX: the bridge linked the description AS COMPLETED by them
            lines.append(text('ses.ai.with_answers', n=n))
        elif self._answers:                  # a release without the bridge reads the description only
            lines.append(text('ses.ai.no_answers'))
        lines.append(text('ses.ai.not_accredit'))
        return '\n'.join(lines)

    def _ai_cancel(self):
        self._ai.cancel()

    def _ai_finished(self, _job, result, metrics):
        from stintoryx.engineering import race_ai_engineer as ai
        self.ai_metrics = metrics
        feel = self._ai_mode == 'feel'
        try:
            att = ai.attachment(ai.guard(result if isinstance(result, dict) else {}), self._ai_binding)
            att['kind'] = 'interpretation' if feel else 'debrief'
            att['mode'] = 'demo' if self._ai_ctx[3] else 'real'      # the mode it was asked in, checked when saved
            if self._ai_stale():                # driver, mode or Base changed while it ran: nothing is kept
                self._ai_say(None)
                self._sync()
                return
            if not feel:
                ses.attach_ai(self._ai_binding['host_session_id'], att, self._log_path)
        except (ai.AiUnavailable, ValueError, OSError) as exc:
            code = getattr(exc, 'code', 'save_failed')
            self._ai_say(text('ses.ai.off', why=self._ai_why(code)))
            self._sync()
            return
        if feel:
            self._feel_ai = (att, self._ai_report, self._ai_base, self._ai_answers)
            self._ai_feel_message = self._feel_text(att, metrics)
            self._show_detail(self._list.currentRow())
            self._sync()
            return
        lines = [text('ses.ai.result', label=text('label.hypothesis'), ms=f"{metrics['elapsed_ms']:.0f}",
                      origin=att['origin'] or '—')] + self._ai_plain(att)
        if att['fallback']:
            lines.append(text('ses.ai.fallback'))
        self._ai_message = '\n'.join(lines + self._ai_hint(att))
        self.refresh_setup()

    def _ai_stale(self):
        """The driver or the Base changed while the engine ran: its answer is not shown for the new context."""
        return self._identity_key() != self._ai_ctx

    def _ai_plain(self, att):
        """ENG-V2: the engine's result in the driver's words (its raw summary stays in the stored attachment)."""
        import re
        from stintoryx.engineering import race_ai_engineer as ai
        out = []
        bridge = att.get('bridge') or {}
        if att.get('per_symptom'):                   # ENG-SYM: each remark evaluated on its own
            out.append(text('ses.ai.per_symptom', n=len(att['per_symptom'])))
            out += [self._symptom_line(r) for r in att['per_symptom']]
            if bridge.get('linker') == 'host_bridge':
                out.append(text('ses.ai.bridge_e2' if bridge.get('e2_used') else 'ses.ai.bridge_no_e2'))
            return out
        item = ai.hypothesis_item(att.get('hypothesis'), '')
        if item is not None:
            # V2-QA: through the bridge the symptom is Stintoryx's reading of the words, not the model's inference
            out.append(text('ses.ai.reads_bridge' if bridge.get('linker') == 'host_bridge' else 'ses.ai.reads',
                            label=text('label.hypothesis'), what=self._item_label(item)))
        if bridge.get('linker') == 'host_bridge':
            out.append(text('ses.ai.bridge_e2' if bridge.get('e2_used') else 'ses.ai.bridge_no_e2'))
        reason = ai.reason(att)
        if bridge.get('status') in ('CONTRADICTION', 'ASK'):
            out.append(text(f"ses.ai.r.{bridge['status'].lower()}"))
        elif reason:
            key = f'ses.ai.r.{reason}'
            out.append(text(key) if reason in ai.REASONS else text('ses.ai.r.other', code=reason))
        checked = sum(1 for s in att.get('summary') or () if re.match(r'^[A-Z0-9_]+/[A-Za-z0-9_]+: ', str(s)))
        if checked:
            out.append(text('ses.ai.catalogue', n=checked))
        return out

    def _symptom_line(self, r):
        """One remark -> its own outcome: engine hypothesis, pending question or explained abstention."""
        from stintoryx.engineering import race_ai_engineer as ai
        what = self._item_label({'symptom': r['symptom'], 'phases': r['phases'], 'speed': r['speed'],
                                 'corners': [], 'conditions': r.get('conditions') or ()})
        hyp = ai.hypothesis_item(r.get('hypothesis'), '')
        if r['status'] == 'not_evaluated':
            outcome = text('ses.ai.sym.not_evaluated')
        elif r['status'] == 'CANCELLED':          # interrupted run: whatever it carries is not a result
            outcome = text('ses.ai.sym.cancelled')
        elif hyp is not None:
            outcome = text('ses.ai.sym.hypothesis', label=text('label.hypothesis'), what=self._item_label(hyp))
        elif r.get('bridge') in ('CONTRADICTION', 'ASK'):
            outcome = text(f"ses.ai.r.{r['bridge'].lower()}")
        else:
            reason = (r.get('verdict') or '').rsplit('/', 1)[-1]
            outcome = text(f'ses.ai.r.{reason}') if reason in ai.REASONS else text('ses.ai.r.other', code=reason or '—')
        return text('ses.ai.sym.line', what=what, outcome=outcome)

    @staticmethod
    def _ai_hint(att):
        """The engine confirms only literal wording (never rewritten by HOST: the report stays the driver's)."""
        reason = (att.get('verdict') or '').rsplit('/', 1)[-1]
        key = {'SYMPTOM_UNCONFIRMED': 'ses.ai.hint_words', 'TRACK_INCOMPATIBLE': 'ses.ai.hint_track',
               'VEHICLE_INCOMPATIBLE': 'ses.ai.hint_vehicle'}.get(reason)
        return [text(key)] if key else []

    def _ai_failed(self, _job, code, metrics):
        self.ai_metrics = metrics
        key = code.split(':')[0]
        self._ai_say(None if self._ai_stale() else text(f'ses.ai.{key}') if key in ('cancelled', 'timeout', 'busy')
                     else text('ses.ai.off', why=self._ai_why(code.split(':', 1)[-1])))
        self._sync()

    def _sync(self):
        if hasattr(self, '_ai'):
            can, status = self._ai_state()
            busy, feel = self._ai.busy, self._ai_mode == 'feel'
            self._btn_ai.setEnabled(can and self.pending is not None)
            self._btn_ai_cancel.setEnabled(busy)
            self._ai_status.setText(self._ai_message or (status if not can or self.pending is not None
                                                         else text('ses.ai.needs_plan')))
            self._btn_ai_feel.setEnabled((can and self._setup() is not None) or (busy and feel))
            self._btn_ai_feel.setText(text('ses.ai.cancel') if busy and feel else text('ses.ai.feel'))
            self._ai_feel.setText(self._ai_feel_message or '')
            self._btn_ai_use.setVisible(self._can_adopt())
        self._btn_read.setEnabled(True)
        self._btn_plan.setEnabled(self._setup() is not None and bool(self._checked()) and self.pending is None)
        self._btn_result.setEnabled(self._pending_on_base())
        self.changed.emit()

    # -- ENGINEER-V2: the whole cycle ------------------------------------------------------------------
    conclusion_text = staticmethod(cycle_texts.conclusion_text)

    def race_note_lines(self):
        return cycle_texts.race_lines(self.race_note) if self.race_note else []

    def set_race_note(self, note):
        """A race from Engineer > Race (stintoryx.engineering.engineer_cycle.race_note): it informs this preparation and is saved
        with the test planned from it, only while the Base is of that car and circuit."""
        self.race_note = note if cycle.race_note_applies(note, self._setup()) else None
        self.show_strategy()
        self._sync()

    def restore_from(self, record):
        """Continue a pending test after a restart: its objective and conditions (its Base is loaded by the view)."""
        index = self._objective.findData(record.get('objective'))
        if index >= 0:
            self._objective.setCurrentIndex(index)
        self._conditions.setText(record.get('conditions') or '')
        self.show_strategy()

    def show_step(self, step):
        """Open the workspace containing this cycle step and reveal its heading."""
        key = {'prepare': 'ses.h_prepare', 'diagnose': 'ses.h_feel', 'propose': 'ses.h_proposal', 'test': 'ses.h_plan',
               'evaluate': 'ses.h_result', 'remember': 'ses.h_memory'}.get(step)
        if key in self._headings:
            scroll = self._prepare_scroll if step in ('prepare', 'diagnose') else self._trial_scroll
            self._work.setCurrentWidget(scroll)
            self._step_target = {'prepare': self._btn_setup, 'diagnose': self._feel,
                                 'propose': self._list, 'test': self._btn_plan,
                                 'evaluate': self._verdict, 'remember': self._memory}[step]
            self._step_timer.start(50)  # allow the selected page and responsive layout to settle

    def _reveal_step(self):
        target = self._step_target
        self._step_target = None
        if target is None or not target.isVisible():
            return
        parent = target.parentWidget()
        while parent is not None:
            if isinstance(parent, QScrollArea):
                parent.ensureWidgetVisible(target, 0, 20)
                # A parent scroll area can contain another one whose viewport
                # is taller than the visible page. Keep the actual control,
                # not only its centre, inside each viewport when it fits.
                top = target.mapTo(parent.viewport(), QPoint()).y()
                height = parent.viewport().height()
                bar = parent.verticalScrollBar()
                if top < 0:
                    bar.setValue(bar.value() + top - 20)
                elif target.height() <= height and top + target.height() > height:
                    bar.setValue(bar.value() + top + target.height() - height + 20)
            parent = parent.parentWidget()

    def cycle_facts(self):
        """What the cycle bar and the Engineer's answers may use: only what this page holds, nothing derived elsewhere."""
        setup = self._setup()
        read = self._read_words is not None and self._feel.toPlainText() == self._read_words \
            and (self.pending is not None or self._read_words != self._planned_words)
        last = cycle.last_closed(self._past)
        candidate = self._get_setups()[1]
        context = self._linked_context()[1]
        active_conflicts = [self._item_label(it) for i, it in enumerate(self.parsed['items']) if read and (
            it.get('conflict') or any(o['item'] == i and o.get('blocked') == 'feedback_contradicts' for o in self.options))]
        return {'driver': self._driver.text(), 'demo': self._is_demo(),
                'setup': None if setup is None else {'name': setup.name, 'car': setup.car,
                                                      'track': setup.track_identity[0], 'digest': setup.digest},
                'read': read, 'items': len(self.parsed['items']) if read else 0,
                'questions': len(self.parsed.get('asks') or ()) if read else 0,
                'identity_blocked': read and self._words_identity()['blocked'],
                'options': len(self.options), 'checked': len(self._checked()) if self.options else 0,
                'proposals': [{'key': o['key'], 'section': o['section'], 'direction': o['direction'],   # ENGINEER-AI-02
                               'symptom': self.parsed['items'][o['item']]['symptom']
                               if o['item'] < len(self.parsed.get('items') or ()) else None,
                               'tier': o.get('tier', 'exploratory')} for o in self.options[:12]],
                'pending': self.pending, 'pending_on_base': self._pending_on_base(),
                'candidate_check': cycle.candidate_check(self.pending['changes'], setup, candidate)
                if self._pending_on_base() else None,
                'last': last, 'last_conclusion': cycle.conclude(last) if last else None,
                'memory_n': len(self._past), 'race_note': self.race_note, 'resumable': self._open_tests,
                'telemetry': {'telemetry': context['telemetry'], 'link': context['link']},
                'channel_report': self._measured_result(), 'active_conflicts': active_conflicts,
                'analysed': self._linked in self._measured}

"""ENGINEER-V2: the cycle bar above Ingeniero. Preparar -> Diagnosticar -> Proponer -> Probar -> Evaluar -> Recordar,
where the session stands and why, «Continuar» for a pending test after a restart, and «Pregunta al Ingeniero»:
deterministic answers built from the session's own facts (stintoryx.engineering.engineer_cycle), with a page to look at.
ENGINEER-AI-01: a conversation (stintoryx.engineering.engineer_chat): follow-ups, provenance, context per driver/mode/Base, remarks
carried to Guided session, and an optional local model that only rewords the engine's lines, checked, cancellable.
ENGINEER-AI-02: the local model (opt-in here, Ollama on this computer) answers in claims that cite the engine's facts,
may look up more read-only topics, and every claim is checked before it is shown; the stages show as they happen."""
from __future__ import annotations

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QComboBox, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from stintoryx.core.command_cancellation import CommandCancelled, command_scope
from stintoryx.engineering import engineer_chat as chat
from stintoryx.engineering import engineer_cycle as cycle
from stintoryx.engineering import engineer_v4 as v4
from stintoryx.ui.i18n import current_language
from stintoryx.ui.widgets.race_ai_worker import AiWorker
from stintoryx.ui.widgets.engineer_cycle_texts import candidate_text, next_text, text
from stintoryx.ui.widgets.race_analysis_texts import text as analysis_text
from stintoryx.ui.widgets.race_history_panel import text_label

_COLOR = {'done': '#22c55e', 'current': '#38bdf8', 'todo': '#7d8590', 'blocked': '#f59e0b'}
DRIVER_TIMEOUT_S = 120           # the races and one recording are read in the isolated process
MODEL_TIMEOUT_S = 180            # up to three model calls (two read-only lookups and the answer)


def _coach(key):
    from stintoryx.ui.widgets.race_coach_texts import text as coach_text
    return coach_text(key)


def line_text(line):
    """One answer line in the driver's words, with its kind in front (MEDIDO, CALCULADO, SUBJETIVO, ...)."""
    k = line['key']
    v = {key: value for key, value in line.items() if key not in ('kind', 'key')}
    if k == 'raw':
        return v['text']                         # a Competition bar line: it already carries its own label
    if k == 'v4_report':
        body = text('a.v4_report', said=text(f"v4.said.{v['said']}"), text=v['text'],
                    areas_txt=f" ({', '.join(text(f'v4.area.{a}') for a in v['areas'])})" if v['areas'] else '')
    elif k == 'v4_goals':
        body = text('a.v4_goals', goals=', '.join(text(f'v4.goal.{g}') for g in v['goals']) or '—',
                    areas=', '.join(text(f'v4.area.{a}') for a in v['areas']) or '—')
    elif k == 'heard':
        where = [_coach(f'fbphase.{p}').lower() for p in v['phases']] + ([_coach(f"ses.speed.{v['speed']}")]
                                                                           if v['speed'] else [])
        if v.get('declared_axle'):
            where.append(_coach(f"ses.declared_axle.{v['declared_axle']}"))
        body = text('a.heard', symptom=_coach(f"ses.sym.{v['symptom']}"), where=f" ({', '.join(where)})" if where else '')
    elif k == 'identity':
        from stintoryx.ui.widgets.competition_texts import text as comp_text
        body = text('a.identity', driver=v['driver'], mode=comp_text('mode.demo' if v['demo'] else 'mode.real'),
                    base=v['base'], car=v['car'], track=v['track'])
    elif k == 'proposal':
        body = text('a.proposal', symptom=_coach(f"ses.sym.{v['symptom']}") if v['symptom'] else '—', param=v['param'],
                    section=v['section'], dir=_coach(f"dir.{v['direction']}"), tier=text(f"tier.{v['tier']}"))
    elif k in ('hyp_one', 'hyp_list'):
        body = text(f'a.{k}', n=v.get('n', ''), text=v['text'], origin=text(f"origin.{v['origin']}"))
    elif k == 'go':
        body = text('a.go', page=text(f"page.{v['page']}"))
    elif k == 'step':
        step, status = text(f"step.{v['step']}"), text(f"status.{v['status']}")
        body = text('a.step', step=step, status=status, why=text(f"why.{v['why']}")) if v['why'] \
            else text('a.step_plain', step=step, status=status)
    elif k == 'next_test':
        body = text('a.next_test', next=next_text(v['next']))
    elif k == 'candidate':
        body = candidate_text(v)
    elif k == 'outcome':
        body = text('a.outcome', outcome=text(f"out.{v['outcome']}"), basis=text(f"basis.{line['kind']}"),
                    date=v['date'], reasons=' '.join(text(f'rs.{r}') for r in v['reasons']))
    elif k in ('feel_row', 'feel_new'):
        body = text(f'a.{k}', symptom=_coach(f"ses.sym.{v['symptom']}"),
                    status=text(f"feel.{v['status']}") if 'status' in v else '')
    elif k == 'memory':
        body = text('a.memory', n=v['n'], demo=text('a.memory_demo') if v['demo'] else '')
    elif k == 'evidence':
        body = text('a.evidence', telemetry=text(f"tel.{v['telemetry']}"), link=_coach(f"ses.link.{v['link']}"),
                    analysed=text('a.analysed' if v['analysed'] else 'a.not_analysed'))
    else:
        body = text(f'a.{k}', **v)
    if k.startswith('src_') or k in ('context_changed', 'to_session', 'to_session_no_base', 'clarify', 'v4_report_fill', 'v4_report_areas', 'v4_report_no_test'):
        return body                              # where a line comes from, or where to go: not a fact to label
    label = text('label.rule') if line['kind'] == 'rule' else analysis_text(f"ctx.label.{line['kind']}")
    return label + ' · ' + body


def _facts(lines):
    """(kind, text[, structured evidence]) of the lines that are facts (guidance lines only say where to go)."""
    return [(l['kind'], line_text(l)) + ((l['data'],) if l.get('data') else ())
            for l in lines if l.get('key') not in chat._GUIDANCE]


class EngineerCyclePanel(QWidget):
    page_requested = Signal(str, str)        # page, step of the cycle ('' when none)
    resume_requested = Signal(object)        # the pending record to continue
    words_requested = Signal(str)            # the driver's remarks, as a draft for Guided session (never read for them)
    report_heard = Signal(object)            # ENGINEER-V4: a test result said in the chat (SUBJECTIVE), with its test id
    goals_heard = Signal(object)             # ENGINEER-V4: goals and priority areas said in the chat (DECLARED)
    answered = Signal()                      # the answer on screen changed: written, read from disk or worded by the model
    said = Signal(str)                       # the Engineer speaks without being asked (say)
    link_requested = Signal(object)          # where an answer about the driver's data points (RaceEngineerView.open_link)

    def __init__(self, facts, parent=None):
        """`facts()`: RaceSessionPanel.cycle_facts (its 'resumable': open tests of this driver in this mode)."""
        super().__init__(parent)
        self._facts = facts
        self._resume_record, self._answer_page, self._words = None, None, None
        self.extra = lambda: {}                  # the Competition bar's labelled lines, set by the view
        self.settings_path = chat.SETTINGS_PATH  # the driver's opt-in for the local model (tests: tmp_path)
        self.provider = lambda: chat.local_provider(settings_path=self.settings_path)   # replaceable in tests
        self.server = chat.server                # the local Ollama server, for listing its models
        self._chat, self._said, self._job, self._shown = chat.Conversation(), [], 0, ''
        self._progress, self._model = [], ''
        self._worker = AiWorker(self)
        self._worker.finished.connect(self._model_done)
        self._worker.failed.connect(self._model_failed)
        self.driver = None                       # driver_answers.DriverAnswers, set by the view: laps, races, journal...
        self._driver_job, self._driver_turn, self._driver_last, self._link = 0, None, False, None
        self._reader = AiWorker(self)            # its files are read off the GUI thread
        self._reader.finished.connect(self._driver_done)
        self._reader.failed.connect(self._driver_failed)
        self._lister = AiWorker(self)
        self._lister.finished.connect(self._models_found)
        self._lister.failed.connect(lambda _j, _c, _m: self._ai_note.setText(text('ai.found_none')))
        self._stages = QTimer(self)
        self._stages.setInterval(100)
        self._stages.timeout.connect(self._show_stage)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 4)
        title = QLabel(text('heading'))
        title.setObjectName('RaceCoachTitle')
        root.addWidget(title)
        self._steps_grid = QGridLayout()
        self._step_columns = 0
        self._studio = False
        self._layout_timer = QTimer(self)
        self._layout_timer.setSingleShot(True)
        self._layout_timer.timeout.connect(self._reflow_steps)
        self._steps = {}
        for n, step in enumerate(cycle.STEPS, 1):
            button = QPushButton()
            button.setObjectName('RaceNavButton')
            button.setAccessibleName(text(f'step.{step}'))
            button.clicked.connect(lambda _on=False, s=step: self.page_requested.emit(
                {'prepare': 'session', 'remember': 'memory'}.get(s, 'session'), s))
            self._steps[step] = (n, button)
        root.addLayout(self._steps_grid)
        self._reflow_steps()
        row = QHBoxLayout()
        self._next = text_label('')
        self._btn_resume = QPushButton()
        self._btn_resume.clicked.connect(lambda: self.resume_requested.emit(self._resume_record))
        self._conversation_toggle = QPushButton(text('conversation'))
        self._conversation_toggle.setCheckable(True)
        self._conversation_toggle.setChecked(True)
        row.addWidget(self._next, 1)
        row.addWidget(self._btn_resume)
        row.addWidget(self._conversation_toggle)
        root.addLayout(row)
        self._conversation = QWidget()
        conversation = QVBoxLayout(self._conversation)
        conversation.setContentsMargins(0, 0, 0, 0)
        conversation.setSpacing(4)
        root.addWidget(self._conversation)
        self._conversation_toggle.toggled.connect(self._conversation.setVisible)
        self._history = text_label('')
        self._history.setVisible(False)
        conversation.addWidget(self._history)
        row = QHBoxLayout()
        self._question = QLineEdit()
        self._question.setMaxLength(300)
        self._question.setPlaceholderText(text('ask_hint'))
        self._question.setAccessibleName(text('ask_hint'))
        self._question.returnPressed.connect(self.ask)
        self._btn_ask = QPushButton(text('ask'))
        self._btn_ask.clicked.connect(self.ask)
        self._btn_go = QPushButton()
        self._btn_go.clicked.connect(self._go)
        row.addWidget(self._question, 1)
        row.addWidget(self._btn_ask)
        row.addWidget(self._btn_go)
        self._btn_carry = QPushButton(text('carry'))
        self._btn_carry.clicked.connect(lambda: self.words_requested.emit(self._words or ''))
        self._btn_cancel = QPushButton(text('cancel'))
        self._btn_cancel.clicked.connect(self._cancel)
        row.addWidget(self._btn_carry)
        row.addWidget(self._btn_cancel)
        conversation.addLayout(row)
        self._answer = text_label('')
        conversation.addWidget(self._answer)
        self._source = text_label('')
        self._source.setStyleSheet('color:#7d8590;')
        conversation.addWidget(self._source)
        row = QHBoxLayout()
        self._ai_state = QLabel()
        self._btn_find = QPushButton(text('ai.find'))
        self._btn_find.clicked.connect(self.find_models)
        self._models = QComboBox()
        self._models.setMinimumContentsLength(18)
        self._models.setAccessibleName(text('ai.row'))
        self._btn_use = QPushButton(text('ai.use'))
        self._btn_use.clicked.connect(lambda: self.set_model(self._models.currentText()))
        self._btn_off = QPushButton(text('ai.off'))
        self._btn_off.clicked.connect(lambda: self.set_model(None))
        self._ai_note = QLabel()
        for w in (self._ai_state, self._btn_find, self._models, self._btn_use, self._btn_off):
            row.addWidget(w)
        row.addWidget(self._ai_note, 1)
        conversation.addLayout(row)
        if not chat.MODEL_AVAILABLE:
            for i in range(row.count()):
                row.itemAt(i).widget().hide()
        for w in (self._btn_go, self._btn_carry, self._btn_cancel, self._source):
            w.setVisible(False)
        self.refresh()
        if chat.MODEL_AVAILABLE:
            self._show_ai()

    def set_studio(self):
        self._studio = True
        for _, button in self._steps.values():
            button.setObjectName("StudioStep")
            button.setStyleSheet("")
        self._step_columns = 0
        self._reflow_steps()
        self.refresh()

    def _reflow_steps(self):
        columns = 6 if self.width() >= (900 if self._studio else 1250) else 3 if self.width() >= 650 else 2
        if columns == self._step_columns:
            return
        self._step_columns = columns
        for index, (_number, button) in enumerate(self._steps.values()):
            self._steps_grid.addWidget(button, index // columns, index % columns)
        for column in range(6):
            self._steps_grid.setColumnStretch(column, 1 if column < columns else 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, '_layout_timer'):
            self._layout_timer.start(0)

    def refresh(self):
        f = self._facts()
        rows = cycle.steps(f)
        for r in rows:
            n, button = self._steps[r['step']]
            state = r['status']
            name = text('step.' + r['step'])
            description = text('status.' + state)
            reason = text(f"why.{r['why']}") if r['why'] else ''
            if self._studio:
                button.setText(f"{n:02d}  {name}")
                button.setAccessibleName(f"{name} · {description}")
                if button.property("stage") != state:
                    button.setProperty("stage", state)
                    button.style().unpolish(button)
                    button.style().polish(button)
                button.setToolTip(f"{description} · {reason}" if reason else description)
            else:
                button.setText(f"{n} · {name} · {description}")
                button.setStyleSheet(f"color:{_COLOR[state]};" + ('font-weight:bold;' if state == 'current' else ''))
                button.setToolTip(reason)
        now = next((r for r in rows if r['status'] in ('current', 'blocked')), None)
        self._next.setText('' if now is None else text('next', step=text(f"step.{now['step']}"), why=text(f"why.{now['why']}"))
                           if now['why'] else text('next_none', step=text(f"step.{now['step']}")))
        pending = f.get('pending') if f.get('pending_on_base') else None
        open_ = [s for s in f.get('resumable') or () if pending is None or s['id'] != pending['id']]
        self._resume_record = open_[0] if open_ and pending is None else None
        if self._resume_record is not None:
            s = self._resume_record
            self._btn_resume.setText(text('resume', date=s['created'][:10], setup=s['setup']['name'],
                                          track=s['context'][2] or '—'))
        self._btn_resume.setVisible(self._resume_record is not None)
        cycle.publish(self.brief(f))             # the chat's read-only tool reads this snapshot, never the widgets
        return rows

    def say(self, message):
        self._conversation_toggle.setChecked(not self._studio)   # Studio has its own conversation
        self._answer.setText(message)
        self.said.emit(message)

    def ask(self, question=None):
        if not isinstance(question, str):            # the button's `checked` or the line edit's own text
            question = self._question.text()
        question = question.strip()
        if not question:
            return None
        self._question.clear()
        self._driver_job, self._link = 0, None
        self._reader.cancel()                    # a new question: the earlier reading is no longer wanted
        if self.driver is not None and self._driver_last and self.driver.expects(question):
            return self._to_driver(question)
        turn = self._chat.ask(question, self._facts(), self.extra())
        if turn['notice'] == 'context_changed':
            self._said, self._engine_only = [], set()
        texts = [line_text(l) for l in turn['lines']]
        self._history.setText('\n'.join(f"{text('you')}: {q}\n{text('engineer')}: {a.splitlines()[0]}"
                                         for q, a in self._said[-3:]))
        self._history.setVisible(bool(self._said))
        self._shown = '\n'.join(texts)
        self._answer.setText(self._shown)
        self._said.append((question, self._shown))
        if any(i in v4.INTENTS for i in turn['intents']):
            self._engine_only = getattr(self, '_engine_only', set()) | {len(self._said) - 1}
        self._answer_page, self._words = turn['page'], turn['words']
        go = turn['intents'] == ['go']
        self._btn_go.setVisible(turn['page'] is not None and not go)
        if turn['page']:
            self._btn_go.setText(text('go_to', page=text(f"page.{turn['page']}")))
        self._btn_carry.setVisible(bool(self._words))
        self._chat.note_hypotheses({'text': line_text(l).split(' · ', 1)[-1] if l['key'] != 'raw' else l['text'],
                                    'origin': 'engine'} for l in turn['lines']
                                   if l.get('kind') == 'hypothesis' and not l['key'].startswith('hyp_'))
        if turn.get('report'):
            self.report_heard.emit(turn['report'])
        if turn.get('goals'):
            self.goals_heard.emit(turn['goals'])
        if self.driver is not None and turn['intents'] == ['unknown']:
            return self._to_driver(question, turn)
        self._driver_last = False
        self._explain(question, turn)
        if go:
            self.page_requested.emit(turn['page'], '')
        return dict(turn, intent=turn['intents'][0])

    def forget_words(self):
        """The driver withdrew what the earlier turns carried: a follow-up must not bring it back."""
        for turn in self._chat.turns:
            turn['words'] = None
        self._chat.hypotheses = []

    def _go(self):
        if self._link is not None:
            self.link_requested.emit(self._link)
        else:
            self.page_requested.emit(self._answer_page, '')

    def _cancel(self):
        self._reader.cancel()
        self._worker.cancel()

    # -- the driver's own data: what the open session cannot answer (driver_answers) ------------------------------
    def _to_driver(self, question, turn=None):
        """`turn` None: a reply to its last answer, which the Engineer's own topics never see."""
        if turn is None:
            turn = {'intents': ['unknown'], 'page': None, 'lines': [cycle._line('na', 'clarify')], 'words': None,
                    'notice': None}
            self._said.append((question, ''))
            for w in (self._btn_go, self._btn_carry):
                w.setVisible(False)
        self._worker.cancel()
        self._job, self._driver_turn = 0, (question, turn)
        answers = self.driver

        def read(cancel, timeout_s):
            try:
                with command_scope(cancel, timeout_s):
                    return answers.ask(question)
            except CommandCancelled:
                raise TimeoutError from None
        self._source.setVisible(True)
        if self._reader.busy:
            self._source.setText(text('driver.busy'))
            return dict(turn, intent='unknown')
        self._answer.setText(self._noticed(turn, text('driver.reading')))
        self._source.setText(text('src.engine'))
        self._btn_cancel.setVisible(True)
        self._driver_job = self._reader.start(read, DRIVER_TIMEOUT_S)
        return dict(turn, intent='unknown')

    @staticmethod
    def _noticed(turn, shown):
        """A new context is always said, whoever answers."""
        return f"{text('a.context_changed')}\n{shown}" if turn['notice'] == 'context_changed' else shown

    def _driver_done(self, job_id, reply, _metrics):
        if job_id != self._driver_job:
            return
        self._driver_job = 0
        self._btn_cancel.setVisible(False)
        question, turn = self._driver_turn
        self._driver_last = reply is not None
        if reply is None:                         # not about the driver's data: as before
            self._shown = '\n'.join(line_text(l) for l in turn['lines'])
            self._answer.setText(self._shown)
            self._said[-1] = (question, self._shown)
            self._explain(question, turn)
            self.answered.emit()
            return
        self._shown = self._noticed(turn, reply.plain())
        self._answer.setText(self._shown)
        self._said[-1] = (question, self._shown)
        if reply.links:
            self._link = reply.links[0]['target']
            self._btn_go.setText(reply.links[0]['label'])
        self._btn_go.setVisible(bool(reply.links))
        self.answered.emit()

    def _driver_failed(self, job_id, code, _metrics):
        if job_id != self._driver_job:
            return
        self._driver_job = 0
        self._btn_cancel.setVisible(False)
        self._answer.setText(text('driver.cancelled') if code == 'cancelled' else text('driver.failed', code=code))
        self.answered.emit()

    def _explain(self, question, turn):
        """The optional local model words the engine's lines, when it may."""
        if (not chat.MODEL_AVAILABLE or turn['intents'] in chat.NO_MODEL or chat.ses.has_correction(question)
                or any(i in v4.INTENTS for i in turn['intents'])):
            self._job = 0
            self._worker.cancel()
            self._btn_cancel.setVisible(False)
            self._source.setVisible(True)
            self._source.setText(text('src.engine'))
        else:
            self._start_model(question, turn['lines'])

    # -- the optional local model: claims that cite the engine's facts, checked before they are shown ------------
    def _start_model(self, question, lines):
        self._job = 0
        self._worker.cancel()                     # a new question: the earlier answer is no longer wanted
        self._stages.stop()
        provider, why = self.provider()
        self._btn_cancel.setVisible(False)
        self._source.setVisible(True)
        if provider is None:
            off = text('ai.state.error') if why in ('unreadable', 'foreign') else text(f'src.off.{why}')
            self._source.setText(text('src.engine') + ' ' + off)
            return
        if self._worker.busy:
            self._source.setText(text('src.engine') + ' ' + text('src.busy'))
            return
        f = self._facts()                         # built here, on the GUI thread: the job only reads them
        base = _facts([chat.identity_line(f)] + lines)
        topics = {t: _facts(ls) for t, ls in chat.topic_lines(f, self.extra()).items()}
        self._model, self._progress = getattr(provider, '_model', '') or '?', []
        keep = getattr(self, '_engine_only', set())    # ENGINEER-V4 turns stay with the engine, never in a prompt
        history = [t for k, t in enumerate(self._said[:-1]) if k not in keep]
        self._job = self._worker.start(chat.model_job(provider, question, base, topics, history,
                                                      current_language(), self._progress,
                                                      unavailable=chat.unavailable_channels(f.get('channel_report')),
                                                      contradictions=[text('m.contradiction_fact', item=item)
                                                                      for item in f.get('active_conflicts', ())]),
                                       MODEL_TIMEOUT_S)
        self._source.setText(text('src.engine') + ' ' + text('stage.thinking', model=self._model))
        self._btn_cancel.setVisible(True)
        self._stages.start()

    def _show_stage(self):
        if self._job and self._progress:          # progressive: what the model is doing now
            self._source.setText(text(f'stage.{self._progress[-1]}', model=self._model))
            self.answered.emit()

    def _model_done(self, job_id, result, _metrics):
        if job_id != self._job:
            return
        self._stages.stop()
        self._btn_cancel.setVisible(False)
        result = result or {'error': 'empty'}
        if result.get('error'):
            self._source.setText(text('rej.format') if result['error'] == 'format' else
                                 text('src.failed', code=result.get('detail') or result['error']))
            self.answered.emit()
            return
        claims, rejected = result['claims'], result['rejected']
        out = []
        if result.get('abstained'):               # the whole answer is withheld: the engine's answer above stands
            out.append(text('m.abstained', why=text(f"abst.{result['abstained']}"), n=len(result.get('withheld') or ())))
        elif claims:
            out.append(text('m.head', model=result['model'], n=len(claims)))
            out += [text('m.claim', label=text(f"claim.{c['kind']}"), text=c['text'].strip(),
                         sources=', '.join(c['sources'])) for c in claims]
        else:
            out.append(text('m.none'))
        if rejected:
            whys = sorted({w for _c, w in rejected})
            out.append(text('m.rejected', n=len(rejected), why='; '.join(text(f'rej.{w}') for w in whys)))
        corrected = [c['_correction'] for c, _w in rejected if isinstance(c, dict) and c.get('_correction')]
        for k in {c['fact']: c for c in corrected}.values():    # what Stintoryx itself says, never the model's rewording
            out.append(text('m.corrected', fact=k['fact'], text=k['text']))
        cited = {i for c in claims for i in c['sources']}
        if result['asked']:
            out.append(text('m.asked', topics=', '.join(text(f'topic.{t}') for t in result['asked'])))
        out += [text('m.fact', id=x['id'], text=x['text']) for x in result['facts'] if x['id'] in cited]
        st = result.get('stats') or {}
        if st.get('calls'):
            out.append(text('m.stats', calls=st['calls'], s=st['latency_s'], inp=st['input_tokens'],
                            out=st['output_tokens'], facts=st['facts'], dropped=st['dropped']))
        self._answer.setText(self._shown + '\n\n' + '\n'.join(out))
        if claims:
            self._said[-1] = (self._said[-1][0], '\n'.join(c['text'] for c in claims))
            facts = {x['id']: x['text'] for x in result['facts']}
            self._chat.note_hypotheses({'text': c['text'].strip(), 'origin': 'model',
                                        'sources': [f"{i} · {facts[i]}" for i in c['sources'] if i in facts]}
                                       for c in claims if c['kind'] in ('hypothesis', 'test'))
        self.last_result = result
        self._source.setText(text('src.both') if claims else text('src.engine'))
        self.answered.emit()

    def _model_failed(self, job_id, code, _metrics):
        if job_id != self._job:
            return
        self._stages.stop()
        self._btn_cancel.setVisible(False)
        self._source.setText(text('src.cancelled') if code == 'cancelled' else text('src.failed', code=code))
        self.answered.emit()

    # -- the driver's opt-in: which local model, if any -----------------------------------------------------------
    def _show_ai(self):
        s = chat.load_settings(self.settings_path)
        state = text('ai.state.error') if s['error'] else text('ai.state.on', model=s['model']) if s['enabled'] \
            else text('ai.state.off')
        self._ai_state.setText(f"{text('ai.row')}: {state}")
        self._btn_off.setEnabled(s['enabled'] and not s['error'])
        self._btn_use.setEnabled(self._models.count() > 0 and not s['error'])
        return s

    def find_models(self):
        """Ask the local Ollama server which models it has (the driver's click; Stintoryx never starts the server)."""
        srv = self.server()
        if srv is None:
            self._ai_note.setText(text('ai.not_local'))
            return 0
        self._ai_note.setText(text('ai.searching'))
        return self._lister.start(lambda _cancel, _t: srv.list_models(), 15)

    def _models_found(self, _job, names, _m):
        self._models.clear()
        self._models.addItems(list(names or ()))
        self._ai_note.setText(text('ai.found', n=len(names)) if names else text('ai.found_none'))
        self._show_ai()

    def set_model(self, model):
        """`model` turns the local model on with it; None turns it off (the model name is kept, reversible)."""
        s = chat.load_settings(self.settings_path)
        try:
            chat.save_settings(model is not None, model if model is not None else s['model'], self.settings_path)
        except (OSError, ValueError):
            pass                                  # an unreadable file is never overwritten: _show_ai says so
        return self._show_ai()

    def brief(self, f=None):
        """The accredited state in plain lines, for the Stintoryx chat's read-only `engineer.context` tool."""
        f = self._facts() if f is None else f
        out = []
        for question in ('qué hago', 'última prueba', 'candidato', 'carrera', 'telemetría', 'memoria'):
            out += [line_text(l) for l in cycle.answer(question, f)['lines']]
        return out

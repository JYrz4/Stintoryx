"""ENGINEER-V3: a full-width section of the Guided session page: Diagnose -> Propose -> Prepare test -> Evaluate A/B/A
-> Keep the learning, plus the driver's declared style with its history.

It reuses what exists: the Guided session's reading, options, plan and result (race_session_panel), the Coach's Lab
and its detail reads (performance_coach_panel), the isolated lab reader (performance_lab_panel) and the Guided
session's A/B check (race_engineer_session.evaluate). The reasoning lives in stintoryx.engineering.engineer_v3."""
from __future__ import annotations

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QPushButton, QVBoxLayout)

from stintoryx.engineering import engineer_v3 as v3
from stintoryx.engineering import engineer_v4 as v4
from stintoryx.driving import performance_lab as pl
from stintoryx.engineering import race_engineer_session as ses
from stintoryx.engineering import setup_interactions
from stintoryx.ui.widgets.engineer_v3_texts import TEXTS, text, trial_label as _trial_label
from stintoryx.ui.widgets.performance_lab_texts import text as lab_text
from stintoryx.ui.widgets.race_coach_texts import text as coach_text
from stintoryx.ui.widgets.race_history_panel import text_label


def _coach(key, **kw):
    """A Guided session / coach text, or the key itself when that catalog has no entry."""
    try:
        return coach_text(key, **kw)
    except KeyError:
        return key.split('.')[-1]


class EngineerV3Panel(QFrame):
    evaluated = Signal()                     # the A/B/A reading on screen changed (its runs are read apart)
    open_evidence = Signal(dict)

    def __init__(self, session_panel, coach_page, style_path=v3.STYLE_PATH, parent=None):
        super().__init__(parent)
        from stintoryx.ui.widgets.performance_lab_panel import DrivingLabPanel
        self.setObjectName('StatusCard')
        self._ses, self._coach_page, self.style_path = session_panel, coach_page, style_path
        self.diag, self.recs, self.proto, self.result, self.measured = [], [], None, None, None
        self.card, self.book, self.rows, self.goals, self.heard = None, {}, [], {}, None   # ENGINEER-V4
        self.prefs = {}                                                                    # ENGINEER-V5
        self._io = DrivingLabPanel()             # its isolated reader only (never shown)
        self._gen = 0
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        self._review_title = title = QLabel(text('heading'))
        title.setObjectName('RaceCoachTitle')
        title.setWordWrap(True)
        root.addWidget(title)
        self._review_intro = text_label(text('intro'))
        root.addWidget(self._review_intro)
        self._dossier = text_label(text('v4.dossier_none'))
        root.addWidget(self._dossier)
        self._learned = text_label('')            # ENGINEER-V5: what this car and circuit taught, for reuse
        root.addWidget(self._learned)
        grid = QGridLayout()
        root.addLayout(grid)
        left, right = QVBoxLayout(), QVBoxLayout()
        self._review_grid = grid
        self._review_panes = (QFrame(), QFrame())
        for index, (pane, layout) in enumerate(zip(self._review_panes, (left, right))):
            pane.setLayout(layout)
            layout.setContentsMargins(0, 0, 0, 0)
            grid.addWidget(pane, 0, index, Qt.AlignTop)
        self._studio_range = self._studio_maneuvers = None
        self._studio_positions = None
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        # 1 · diagnose and propose
        self._btn_diag = QPushButton(text('diagnose'))
        self._btn_diag.setObjectName('AccentButton')
        self._btn_diag.clicked.connect(self.diagnose)
        left.addWidget(self._btn_diag)
        self._lab = text_label('')
        left.addWidget(self._lab)
        self._diag = text_label(text('need_read'))
        left.addWidget(self._diag)
        left.addWidget(text_label(text('propose')))
        self._recs = QListWidget()
        self._recs.setWordWrap(True)
        self._recs.setMinimumHeight(150)
        self._recs.setAccessibleName(text('propose'))
        self._recs.currentRowChanged.connect(self._show_rec)
        left.addWidget(self._recs)
        self._detail = text_label('')
        left.addWidget(self._detail)
        self._rec_links = QComboBox()
        self._rec_links.activated.connect(lambda index: self._follow_evidence(self._rec_links, index))
        self._rec_links.hide()
        left.addWidget(self._rec_links)
        self._review_left = left
        # 2 · prepare a test
        row = QHBoxLayout()
        self._kind = QComboBox()
        for k in ('short', 'full'):
            self._kind.addItem(text(f'kind.{k}'), k)
        self._btn_prep = QPushButton(text('prepare'))
        self._btn_prep.clicked.connect(self.prepare)
        row.addWidget(self._btn_prep)
        row.addWidget(self._kind)
        row.addStretch(1)
        left.addLayout(row)
        self._proto = text_label('')
        left.addWidget(self._proto)
        self._btn_to_ses = QPushButton(text('to_session'))
        self._btn_to_ses.clicked.connect(self.to_session)
        left.addWidget(self._btn_to_ses, 0, Qt.AlignLeft)
        # 3 · A/B/A and 4 · keep
        form = QGridLayout()
        form.setColumnStretch(1, 1)
        self._legs = {}
        for r, leg in enumerate(('A', 'B', 'A2')):
            box = QComboBox()
            box.setMinimumContentsLength(21)
            box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            box.currentTextChanged.connect(box.setToolTip)
            box.setAccessibleName(text(f'leg.{leg}'))
            form.addWidget(QLabel(text(f'leg.{leg}')), r, 0)
            form.addWidget(box, r, 1)
            self._legs[leg] = box
        self._feel = QComboBox()
        self._feel.addItem(text('feel.none'), None)
        for f in v3.FEELS:
            self._feel.addItem(text(f'feel.{f}'), f)
        form.addWidget(QLabel(text('feel')), 3, 0)
        form.addWidget(self._feel, 3, 1)
        right.addLayout(form)
        self._btn_aba = QPushButton(text('aba'))
        self._btn_aba.clicked.connect(self.evaluate)
        right.addWidget(self._btn_aba, 0, Qt.AlignLeft)
        self._aba = text_label(text('need_rows'))
        right.addWidget(self._aba)
        self._recover = QCheckBox(text('maneuver.recover'))
        self._recover.toggled.connect(self.evaluate)
        self._recover.hide()
        right.addWidget(self._recover)
        self._maneuver_links = QComboBox()
        self._maneuver_links.activated.connect(lambda index: self._follow_evidence(self._maneuver_links, index))
        self._maneuver_links.hide()
        right.addWidget(self._maneuver_links)
        self._review_right = right
        self._btn_keep = QPushButton(text('keep'))
        self._btn_keep.clicked.connect(self.keep)
        right.addWidget(self._btn_keep, 0, Qt.AlignLeft)
        right.addWidget(text_label(text('keep_hint')))
        # style
        right.addWidget(text_label(text('style')))
        sform = QGridLayout()
        self._style = {}
        for r, (key, values) in enumerate(v3.STYLE.items()):
            box = QComboBox()
            box.addItem('—', None)
            for v in values:
                box.addItem(text(f'sv.{v}'), v)
            box.setAccessibleName(text(f'st.{key}'))
            sform.addWidget(QLabel(text(f'st.{key}')), r, 0)
            sform.addWidget(box, r, 1)
            self._style[key] = box
        right.addLayout(sform)
        self._style_note = QLineEdit()
        self._style_note.setMaxLength(300)
        self._style_note.setPlaceholderText(text('style_note_hint'))
        right.addWidget(self._style_note)
        self._btn_style = QPushButton(text('style_save'))
        self._btn_style.clicked.connect(self.save_style)
        right.addWidget(self._btn_style, 0, Qt.AlignLeft)
        self._style_info = text_label('')
        right.addWidget(self._style_info)
        self._status = text_label('')
        root.addWidget(self._status)
        self.refresh()

    def set_studio(self):
        from stintoryx.ui.studio.instruments import Maneuvers, SetupRange
        from stintoryx.ui.studio.texts import ui

        self.setObjectName("Inset")
        self._review_title.setText(ui("Evaluación del reglaje"))
        self._review_title.setToolTip(self._review_intro.text())
        self._review_intro.hide()
        self._dossier.setObjectName("EvidenceLedger")
        self._learned.setObjectName("Caption")
        self._lab.setObjectName("Caption")
        self._detail.setObjectName("EvidenceLedger")
        self._aba.setObjectName("EvidenceLedger")
        self._review_panes[0].setObjectName("FlightDeck")
        self._review_panes[1].setObjectName("Pillar")
        for layout in (self._review_left, self._review_right):
            layout.setContentsMargins(13, 11, 13, 11)
            layout.setSpacing(8)
        self._studio_range = SetupRange(self)
        self._review_left.insertWidget(self._review_left.indexOf(self._detail), self._studio_range)
        self._studio_maneuvers = Maneuvers(self)
        self._review_right.insertWidget(self._review_right.indexOf(self._aba), self._studio_maneuvers)
        self._studio_layout = QTimer(self)
        self._studio_layout.setSingleShot(True)
        self._studio_layout.timeout.connect(self._reflow_studio)
        self._reflow_studio()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_studio_layout"):
            self._studio_layout.start(0)

    def _reflow_studio(self):
        narrow = self.width() < 860
        if narrow == self._studio_positions:
            return
        self._studio_positions = narrow
        left, right = self._review_panes
        self._review_grid.addWidget(left, 0, 0, Qt.AlignTop)
        self._review_grid.addWidget(right, 1 if narrow else 0, 0 if narrow else 1, Qt.AlignTop)
        self._review_grid.setColumnStretch(1, 0 if narrow else 1)

    # -- context ---------------------------------------------------------------------------------------------------
    def _driver(self):
        return (self._ses._driver.text() or '').strip(), bool(self._ses._is_demo())

    def _lab_diag(self):
        """The Coach's Lab result when its recording is of the Base's circuit and its car is not another one, else
        None. The car check is the Guided session's own (recording_context: class and setup space of the recording):
        LMU gives no car model, so a recording of an incompatible class or setup space is never evidence."""
        from stintoryx.core.race_identity import same_circuit
        lab, setup = self._coach_page.lab, self._ses._setup()
        if lab.diag is None or lab.session is None or setup is None:
            return None
        track = setup.track_identity[0]
        circuit = lab.session['identity'].get('circuit') or lab.session['identity']['layout']
        context = self._ses.context_for_sha(lab.session.get('sha'))
        if dict(context.get('checks') or ()).get('class') == 'mismatch' or context.get('telemetry') == 'incompatible':
            return None                            # another car: its correlations are not evidence for this Base
        return lab.diag if track and same_circuit(track, circuit) is True else None

    def _car_setup(self):
        """The linked compatible recording's CarSetup (its ranges are this car's real limits), else None."""
        session, context = self._ses._linked_context()
        return getattr(session, 'car_setup', None) if session is not None and context['telemetry'] == 'compatible' else None

    def refresh(self, *_):
        """Leg choices from the Coach's history rows; the driver's style and its history."""
        rows = list(getattr(self._coach_page, 'rows', None) or ())
        for leg, box in self._legs.items():
            keep = box.currentData()
            box.blockSignals(True)
            box.clear()
            box.addItem('—', None)
            for r in rows:
                box.addItem(f"{r['date'][:16].replace('T', ' ').replace('_', ':')} · {r['type']} · {len(r['laps'])} · "
                            f"{r['setup'] or '—'}", r['sha'])
            for r in self._short_rows():
                box.addItem(text('v5.leg_short', date=r['date'][:16].replace('T', ' ').replace('_', ':'),
                                 type=r['type'] or '—', n=r['n']), r['sha'])
            if keep is not None and box.findData(keep) >= 0:
                box.setCurrentIndex(box.findData(keep))
            box.blockSignals(False)
        self._btn_aba.setEnabled(bool(rows) or bool(self._short_rows()))
        self._show_style()
        self._show_learned()

    # -- 1 · diagnose and propose -------------------------------------------------------------------------------------
    def diagnose(self):
        items = self._ses.parsed.get('items') or []
        if not items:
            self._diag.setText(text('need_read'))
            return []
        lab = self._lab_diag()
        labp = self._coach_page.lab
        self._lab.setText(text('lab_on', file=labp.session['file'], n=len(labp.profiles)) if lab else text('lab_off'))
        self.diag = v3.diagnose(items, self._ses.relations, self._ses.options, lab)
        data, _err = v3.load_style(self.style_path)
        style = v3.current_style(data, self._driver()[0])
        self.recs = v3.recommend(self.diag, self._ses.options, style, self._car_setup())
        log, _err = self._ses._log()
        self.book = v4.ledger(getattr(self._ses, '_past', None) or [],
                              len((log or {}).get('sessions') or ()) >= ses.MAX_SESSIONS, self._ses.memory_context())
        self.prefs = self._prefs()
        setup = self._ses._setup()
        v4.annotate(self.recs, self._ses.options, self.book, self.goals.get('areas') or (), self.prefs, items,
                    parameters=setup.parameters if setup else ())
        lines = []
        for d in self.diag:
            it = items[d['item']]
            lines.append(text('diag.row', n=d['item'] + 1, what=it.get('text', '')[:70], cat=text(f"cat.{d['category']}")))
            for label, key, data_ in d['evidence']:
                k = f'ev.{label}.{key}'
                if key.startswith('relation.'):
                    status_key = f'hyp.{key}'
                    lines.append(text('hyp.relation', status=text(status_key if status_key in TEXTS['es-ES']
                                                                  else 'hyp.relation.unmeasured')))
                elif k in TEXTS['es-ES']:
                    kw = dict(data_)
                    if 'phases' in kw:
                        kw['phases'] = ', '.join(kw['phases']) or '—'
                    if 'metric' in kw:
                        kw['metric'] = lab_text(f"metric.{kw['metric']}")
                    if 'assoc' in kw:
                        kw['assoc'] = text(f"assoc.{kw['assoc']}")
                    lines.append(text(k, **kw))
            for h in d['hypotheses']:
                lines.append(text('hyp.row', family=text('hyp.' + h['family']),
                                  support=len(h['support']), contradiction=len(h['contradiction']),
                                  unknown=text(h['unknowns']), test=text(h['discriminating_test'])))
            lines += self._physics_lines(d, items, lab is not None)
        if setup_interactions.fast_slow_tension(items):
            lines.append(text('interaction.tension'))
        self._diag.setText('\n'.join(lines))
        self._recs.clear()
        for r in self.recs:
            why = r['blocked'] if r['blocked'] in ('outside_range', 'feedback_contradicts', 'contradiction') else 'other'
            self._recs.addItem(text('rec.row', n=r['priority'], param=r['param'], section=r['section'],
                                    direction=_coach('dir.' + r['direction']), cat=text(f"cat.{r['category']}").split(':')[0],
                                    tier=_coach(f"ses.tier.{r['tier']}"),
                                    blocked=text('rec.blocked', why=text(f'why.{why}')) if r['blocked'] else ''))
        if self.recs:
            self._recs.setCurrentRow(0)
        self._show_dossier()
        self.publish()
        return self.diag

    # -- ENGINEER-V4 ---------------------------------------------------------------------------------------------
    def _physics_lines(self, d, items, lab_available):
        """A POSSIBLE mechanism per code (RULE), the metrics that would show the driving side, and what evidence
        would move the sensation out of its category. The category is where to look first, never a cause."""
        out = []
        for code in d['codes']:
            ph = v4.physics(code)
            if ph:
                out.append(text('v4.physics', mech=text(f"v4.mech.{ph['mechanism']}"),
                                metrics=', '.join(lab_text(f'metric.{m}') for m in ph['driving_metrics']) or '—'))
        nxt = v4.next_evidence(d, lab_available)
        if nxt:
            out.append(text('v4.next', items='; '.join(text(f'v4.next.{k}') for k in nxt)))
        return out

    def _prefs(self):
        """ENGINEER-V5: the declared preferences that hold on the Base's circuit (profile, this circuit's own
        preference in the Guided session, what was said in this conversation)."""
        setup = self._ses._setup()
        log, _e = self._ses._log()
        track_prefs = ses.track_prefs(log, self._ses._ctx(), self._ses._is_demo()) if setup and log else {}
        spoken = self.goals if getattr(self, '_goal_context', None) == self._identity() else {}
        return v4.preferences(getattr(self._ses._coach, 'profile', None), setup.track_identity[0] if setup else None,
                              track_prefs, spoken, car=setup.car if setup else None,
                              car_class=self._ses.trial_snapshot().get('class'),
                              session_goal=self._ses._objective.currentData())

    def _prefs_text(self, prefs):
        parts = [text('v5.pref_area', area=text(f'v4.area.{a}'), speed=text(f'v5.speed.{sp}') if sp else '')
                 for a, sp in prefs.get('areas', {}).items()]
        source = prefs.get('stiffness_from')
        if source in ('car_class', 'car', 'circuit', 'car_circuit'):
            parts.append(text('prefs.scoped_stiffness', stiffness=text(f"v5.stiff.{prefs['stiffness']}"),
                              scope=_coach(f'p.scope.{source}')))
        elif prefs.get('stiffness'):
            parts.append(text(f'v5.pref_stiff.{source}', stiff=text(f"v5.stiff.{prefs['stiffness']}"),
                              circuit=prefs.get('excepted') or ''))
        elif prefs.get('excepted'):
            parts.append(text('prefs.exception', scope=prefs['excepted']))
        if prefs.get('area_scope'):
            parts.append(text('prefs.scoped_areas', scope=_coach(f"p.scope.{prefs['area_scope']}")))
        goals = [g for g in prefs.get('session_goal', ()) if f'v4.goal.{g}' in TEXTS['es-ES']]
        if goals:
            parts.append(text('prefs.session_goal', goals=', '.join(text(f'v4.goal.{goal}') for goal in goals)))
        return ', '.join(parts)

    def lessons_lines(self):
        """What was learnt with this car on this circuit ((cls, text) lines, for this page, the chat and the Coach)."""
        out = []
        for l in v4.lessons(self.book):
            extra = []
            if l['feels']:
                extra.append(text('v5.feels', items=', '.join(f"{text(f'v4.area.{a}')} {_coach('ses.verdict.' + f)}"
                                                              for a, f in l['feels'])))
            if l['conditions']:
                extra.append(text('v5.conditions', items='; '.join(c[:60] for c in l['conditions'][-2:])))
            if l['short']:
                extra.append(text('v5.with_short'))
            out.append((l['cls'], text('v5.lesson', lesson=text(f"v5.lesson.{l['lesson']}"),
                                       cls=text(f"v5.cls.{l['cls']}"), param=l['param'], section=l['section'],
                                       direction=_coach('dir.' + l['direction']), n=l['n'], last=l['last'],
                                       extra=(' · ' + ' · '.join(extra)) if extra else '')))
        return out

    def _show_learned(self):
        log, _err = self._ses._log()               # the Base or the log may have changed: always re-read
        self.book = v4.ledger(getattr(self._ses, '_past', None) or [],
                              len((log or {}).get('sessions') or ()) >= ses.MAX_SESSIONS, self._ses.memory_context())
        lines = [t for _c, t in self.lessons_lines()]
        self._learned.setText(text('v5.learned', items='\n'.join(lines)) if lines else text('v5.learned_none'))

    def shared_notes(self):
        """ENGINEER-V5 · for the Coach (same driver, Base car and circuit): the declared preferences that hold here,
        the last sensations told to the Engineer (SUBJECTIVE) and what was learnt. Read-only views of the existing
        profile, Guided session log and ledger; nothing is copied or stored."""
        self._show_learned()
        out = []
        prefs = self._prefs()
        if prefs.get('areas') or prefs.get('stiffness'):
            out.append(('declared', text('v5.share_prefs', items=self._prefs_text(prefs))))
        said = [s for s in getattr(self._ses, '_past', None) or () if (s.get('sensations') or '').strip()]
        for s in said[:3]:
            out.append(('subjective', text('v5.share_said', date=(s.get('created') or '')[:10],
                                           text=s['sensations'].strip()[:140])))
        out += self.lessons_lines()
        return out

    def _dossier_parts(self):
        driver, demo = self._driver()
        data, _err = v3.load_style(self.style_path)
        labp, lab = self._coach_page.lab, self._lab_diag()
        setup = self._ses._setup()
        session, context = self._ses._linked_context()
        log, _e = self._ses._log()
        return {'driver': driver, 'demo': demo, 'profile': bool(getattr(self._ses._coach, 'profile', None)),
                'style': v3.style_history(data, driver),
                'traits': v3.measured_traits(labp.profiles, labp.session) if lab is not None else [],
                'lab': {'file': labp.session['file'], 'n': len(labp.profiles)} if lab is not None else None,
                'lab_other': lab is None and labp.diag is not None,
                'history': [s for s in getattr(self._ses, '_past', None) or () if s.get('result')],
                'truncated': len((log or {}).get('sessions') or ()) >= ses.MAX_SESSIONS,
                'sessions': len(getattr(self._coach_page, 'rows', None) or ()),
                'setup': {'name': setup.name, 'car': setup.car, 'track': setup.track_identity[0]} if setup else None,
                'ranges': bool((self._car_setup() or {}).get('values')),
                'linked': {'file': getattr(session, 'file_name', None), 'telemetry': context.get('telemetry')}
                if session is not None else None,
                'goals': self.goals.get('goals') or [], 'areas': self.goals.get('areas') or [],
                'prefs': self._prefs(),
                'said': sum(1 for x in getattr(self._ses, '_past', None) or () if (x.get('sensations') or '').strip())}

    def _show_dossier(self):
        self.rows = v4.dossier(self._dossier_parts())

        def one(r):
            if r['source'] == 'prefs':
                return text(f"v4.src.prefs.{r['status']}", items=self._prefs_text(r['data'].get('prefs') or {}))
            return text(f"v4.src.{r['source']}.{r['status']}", **{
                k: (', '.join(text(f'v4.{"goal" if k == "goals" else "area"}.{x}') for x in v) or '—'
                    if isinstance(v, list) else v) for k, v in r['data'].items()})
        self._dossier.setText(text('v4.dossier', items=' · '.join(one(r) for r in self.rows)))
        return self.rows

    def _identity(self):
        setup = self._ses._setup()
        driver, demo = self._driver()
        from stintoryx.engineering.engineer_chat import identity
        return identity({'driver': driver, 'demo': demo, 'setup': {
            'name': setup.name, 'car': setup.car, 'track': setup.track_identity[0],
            'digest': setup.digest} if setup else None})

    def publish(self):
        """What the conversation may answer from V4: the panel's own rendered lines, for this driver, mode and Base."""
        know = []
        for e in self.book.values():
            know.append(('calculated', text('v4.knowledge', param=e['param'], section=e['section'],
                                            direction=_coach('dir.' + e['direction']),
                                            status=text(f"v4.status.{e['status']}"), n=len(e['entries']),
                                            entries=self._entries(e['entries']))))
        diag = [('hypothesis', l) for l in (self._diag.text() or '').splitlines() if l.strip()]
        if getattr(self, '_card_identity', None) != self._identity():
            self.card, self._card_identity = None, None       # a card of another driver, mode or Base is no plan here
            self._proto.setText('')
        card = [('hypothesis', l) for l in (self._proto.text() or '').splitlines() if l.strip()]
        dossier = [('calculated', self._dossier.text())] if self.rows else []
        know += [(('measured' if c == 'measured' else 'subjective'), t) for c, t in self.lessons_lines()]
        v4.publish({'identity': self._identity(), 'pending': (self._ses.pending or {}).get('id'),
                    'topics': {'knowledge': know, 'diagnosis': diag, 'test_plan': card, 'dossier': dossier}})

    def _entries(self, entries):
        return '; '.join(text('v4.entry', date=x['date'], verdict=_coach('ses.verdict.' + x['verdict']),
                              measured=text(f"v4.att.{x['attributed']}") if x['attributed'] else
                              text('v4.att.measured' if x['measured'] else 'v4.att.none'),
                              repeat=text('v4.repeat') if x['repeat'] else '',
                              package=text('v4.package') if x['package'] else '')
                         + (' · ' + text('v5.feels', items=', '.join(f"{text(f'v4.area.{a}')} {_coach('ses.verdict.' + f)}"
                                                                     for a, f in x['feels'])) if x.get('feels') else '')
                         + (' · ' + text('v5.with_short') if x.get('short') else '')
                         + self._entry_context(x) for x in entries[-4:])

    def _entry_context(self, entry):
        trial = entry.get('trial_context') or {}
        grade = trial.get('grade')
        if not grade:
            return ''
        leg = (trial.get('legs') or {}).get('A') or {}
        details = [text(f'trial.grade.{grade}')]
        if leg.get('game_version'):
            details.append(text('trial.version', version=leg['game_version']))
        if leg.get('conditions'):
            details.extend(f'{_trial_label(k)} {v}' for k, v in leg['conditions'].items())
        if trial.get('confounders'):
            details.append(text('maneuver.confounders', items=', '.join(
                _trial_label(code) for code in trial['confounders'])))
        matching = (entry.get('similarity') or {}).get('matching') or ()
        if matching:
            details.append(text('trial.similarity', items=', '.join(_trial_label(k) for k in matching)))
        if entry.get('revalidate'):
            details.append(text('trial.revalidate', items=', '.join(
                _trial_label(code) for code in entry['revalidate'])))
        return ' · ' + ' · '.join(details)

    def set_goals(self, goals):
        """Goals and priority areas DECLARED in the conversation (kept for this panel's session, never stored)."""
        self.goals = {'goals': list(goals.get('goals') or ()), 'areas': list(goals.get('areas') or ())}
        self._goal_context = self._identity()
        if goals.get('area_speed'):
            self.goals['area_speed'] = dict(goals['area_speed'])                    # ENGINEER-V5: "in fast corners"
        self._show_dossier()

    def suggest_feel(self, report):
        """A test result said in the chat: it fills B's feeling only for the SAME pending test and only when every
        clause says the same; otherwise it is shown, per area, for the driver to choose (SUBJECTIVE)."""
        pending = (self._ses.pending or {}).get('id')
        self._clear_chat_feel()                          # an earlier suggestion never survives a new report
        if not pending or report.get('pending') != pending:
            self.heard = None
            self._status.setText(text('v4.heard_other'))
            return False
        self.heard = dict(report)
        feel = report.get('feel')
        if feel in v3.FEELS:
            self._feel.setCurrentIndex(max(0, self._feel.findData(feel)))
            self._feel_for = pending
        self._status.setText(text('v4.heard', items='; '.join(
            f"{r['text']}" for r in report.get('reports') or ()), filled=text('v4.filled') if feel in v3.FEELS
            else text('v4.not_filled')))
        return feel in v3.FEELS

    def _clear_chat_feel(self):
        if getattr(self, '_feel_for', None) is not None:
            self._feel.setCurrentIndex(0)
            self._feel_for = None

    def _rec(self):
        r = self._recs.currentRow()
        return self.recs[r] if 0 <= r < len(self.recs) else None

    def _follow_evidence(self, combo, index):
        target = combo.itemData(index)
        if target:
            self.open_evidence.emit(target)
        combo.setCurrentIndex(0)

    def _show_rec(self, _row=None):
        self._rec_links.clear()
        self._rec_links.addItem(text('evidence.open'))
        self._rec_links.hide()
        r = self._rec()
        if r is None:
            if self._studio_range is not None:
                self._studio_range.bind()
            self._detail.setText('')
            return
        self._rec_links.addItem(text('evidence.garage'), {
            'page': 'setup_parameter', 'section': r['section'], 'param': r['param'], 'raw': r['raw']})
        session, linked = self._ses._linked_context()
        if session is not None and linked.get('telemetry') == 'compatible':
            sha = session.file_sha256
            for page in ('recording', 'history', 'coach'):
                self._rec_links.addItem(text('evidence.' + page), {'page': page, 'sha': sha})
        self._rec_links.show()
        m, lim = r['mapping'], r['limits']
        if self._studio_range is not None:
            self._studio_range.bind(lim)
        target = text('rec.target', target=m['target_raw'], expected=f" ({m['expected']})" if m.get('expected') else '') \
            if m.get('target_raw') is not None else text('rec.no_target')
        rng = text(f"range.{lim['status']}", lo=lim['min'], hi=lim['max'], cur=lim['current'])
        eff = r['effect']
        effect = text(f"effect.{eff['direction']}", metric=lab_text(f"metric.{eff['metric']}")) if eff else text('effect.none')
        prev = ', '.join(f"{p['date']} {_coach('ses.verdict.' + p['verdict'])}" for p in r['previous'][:3]) or '—'
        interaction = r.get('interaction') or {}
        extras = [text('hyp.test_one')]
        if interaction.get('mechanism'):
            extras.append(text('hyp.mech.' + interaction['mechanism']))
        if lim.get('headroom'):
            extras.append(text('interaction.headroom', **lim['headroom']))
        if interaction.get('side_effect'):
            extras.append(text(f"interaction.effect.{interaction['side_effect']}"))
        if interaction.get('coupled'):
            extras.append(text('interaction.coupled', items=', '.join(interaction['coupled'])))
        for key in ('regime_risk', 'regime_specific'):
            if interaction.get(key):
                extras.append(text(f'interaction.{key}'))
        self._detail.setText(text('rec.detail', param=r['param'], section=r['section'], raw=r['raw'],
                                  annotation=r['annotation'], direction=_coach('dir.' + r['direction']), target=target,
                                  range=rng, objective=_coach(f"ses.code.{r['code']}"), effect=effect,
                                  risk=_coach(f"risk.{r['risk']}"),
                                  style=text('style_note', items=', '.join(text(f'sv.{v}') for _k, v in r['style']))
                                  if r['style'] else '',
                                  conflicts=text('conflict_note', items=', '.join(_coach(f'prio.{p}') for p in r['conflicts']))
                                  if r['conflicts'] else '',
                                  segments=', '.join(r['segments']) or text('measure.segment_time'), previous=prev)
                             + '\n' + '\n'.join(extras + [self._knowledge_text(r)]))

    def _knowledge_text(self, r):
        k = r.get('knowledge')
        out = text('v4.know_none') if not k else text('v4.know', status=text(f"v4.status.{k['status']}"),
                                                       entries=self._entries(k['entries']),
                                                       truncated=text('v4.truncated') if k['truncated'] else '')
        notes = [text(f'v5.fit.{f}', circuit=(getattr(self, 'prefs', None) or {}).get('excepted') or '')
                 for f in r.get('pref') or ()]
        return out + (('\n' + text('v5.fit', items=' '.join(notes))) if notes else '')

    # -- 2 · prepare a test ------------------------------------------------------------------------------------------
    def prepare(self):
        r = self._rec()
        if r is None:
            self._proto.setText(text('pick_rec'))
            return None
        prefs = self._prefs()
        objective = next((goal for goal in prefs['session_goal'] if goal in ('qualifying', 'race')),
                         self._ses._objective.currentData())
        self.proto = v3.protocol(r['area'] or 'braking', self._lab_diag(), self._kind.currentData(),
                                 'qualifying' if objective == 'qualifying' else 'race')
        p = self.proto
        self._proto.setText(text('proto', area=text(f"area.{p['area']}"), kind=text(f"kind.{p['kind']}").split(' (')[0],
                                 laps=p['laps'], segments=', '.join(p['segments']) or '—',
                                 measures=', '.join(text('measure.segment_time') if m == 'segment_time'
                                                    else lab_text(f'metric.{m}') for m in p['measures']),
                                 ask_area=text(f"area.{p['area']}")) + '\n' + self._card_text(r, p))
        if p['kind'] == 'short':
            self._proto.setText(self._proto.text() + '\n' + text('maneuver.protocol'))
        self.publish()
        return p

    def _card_text(self, r, p):
        self.card = c = v4.test_card(r, p)
        lab = self._coach_page.lab
        # the segmentation the card's Z<n> belong to (checked against leg A before they are reused)
        c['zone_at'] = list(lab.profiles[0]['zone_at']) if self._lab_diag() is not None and lab.profiles else None
        self._card_identity = self._identity()
        h = c['hypothesis']
        change = text('v4.card.to', frm=h['from'], to=h['to']) if h['to'] is not None else text('v4.card.no_to')
        eff = c['expect']
        return text('v4.card', param=h['param'], section=h['section'], direction=_coach('dir.' + h['direction']),
                    change=change, rng=f"[{h['range'][0]}–{h['range'][1]}]" if h['range'] else '—',
                    expect=text(f"effect.{eff['direction']}", metric=lab_text(f"metric.{eff['metric']}")) if eff
                    else text('effect.none'),
                    questions='; '.join(text(f'v4.q.{q}') for q in c['questions']),
                    void='; '.join(text(f'v4.void.{x}') for x in c['void']),
                    exploratory=text('v4.card.exploratory') if c['exploratory'] else '')

    def to_session(self):
        """The chosen recommendation becomes the Guided session's only ticked option and its plan (step 4 there)."""
        r = self._rec()
        if r is None or r['blocked']:
            self._status.setText(text('pick_rec'))
            return False
        self._ses.v4_card = self.card if self.card and self.card['for'] == [(r['param'], r['section'], r['direction'])] \
            else None                              # ENGINEER-V4: the card shown is stored with the plan
        lst = self._ses._list
        for i in range(lst.count()):
            lst.item(i).setCheckState(Qt.Checked if i == r['option'] else Qt.Unchecked)
        self._ses.plan_test()
        ok = bool(self._ses.pending)
        self._status.setText(text('planned' if ok else 'plan_failed'))
        if ok:
            self._ses.show_step('test')
        self.publish()
        return ok

    # -- 3 · A/B/A ------------------------------------------------------------------------------------------------------
    def _row(self, sha):
        return next((r for r in list(getattr(self._coach_page, 'rows', None) or ()) + self._short_rows()
                     if r['sha'] == sha), None)

    def _short_rows(self):
        """ENGINEER-V5: the Coach context's short tests (D1 partial segments, no eligible lap) as legs, in the
        Coach row shape (no laps); `short` marks them. Read with the Coach's own short-test reader."""
        from stintoryx.driving import performance_coach as pc
        box = getattr(self._coach_page, 'short_tests', None)
        out = []
        for x in getattr(box, 'sessions', None) or ():
            meta = x.get('raw_metadata') or {}
            out.append({'sha': x['file_sha256'], 'file': x.get('file_name'), 'path': x.get('file_path'),
                        'date': x.get('session_date') or '', 'type': x.get('session_type'),
                        'weather': meta.get('WeatherConditions'), 'setup': pc.setup_print(x.get('car_setup')),
                        'setup_changed': list((x.get('car_setup') or {}).get('changed_in_session') or ()),
                        'laps': [], 'excluded': [], 'identity': pc.identity_of(x), 'short': True,
                        'n': x.get('partial_segment_count') or 0})
        return out

    def evaluate(self):
        legs = {k: self._row(box.currentData()) for k, box in self._legs.items()}
        self._maneuver_links.hide()
        self._recover.hide()
        self.measured = None                       # a new evaluation: the previous measurement is no longer current
        self._gen += 1                             # ...and a read still running for an older one is dropped
        gen = self._gen
        pending = self._ses.pending
        if getattr(self, '_feel_for', None) not in (None, (pending or {}).get('id')):
            self._clear_chat_feel()                      # suggested for another test: never read for this one
        self._aba_for = ((pending or {}).get('id'), self._changes())
        # the card stored with the plan decides segments, area and expected effect (never the list's selection)
        self._aba_card = ((pending or {}).get('plan') or {}).get('card') or (None if pending else self.card)
        self._aba_feel = self._feel.currentData()
        if any(v is not None and v.get('short') for v in legs.values()):
            return self._evaluate_short(legs, gen)
        if any(v is None for v in legs.values()):
            self.result = v3.aba(legs, {}, self._feel.currentData())
            self._show_aba()
            return self.result
        if self._studio_maneuvers is not None:
            self._studio_maneuvers.bind()
        self._aba.setText(text('aba_reading'))
        rows = list(legs.values())

        def with_details(details):
            if gen != self._gen:
                return
            a = details.get(legs['A']['sha'])
            zone_at = [z['at_m'] for z in (a or {}).get('zones') or ()]
            jobs = [(r, self._coach_page.lab._usable_uids(r, details.get(r['sha']))) for r in rows
                    if details.get(r['sha'])]
            if not zone_at or len(jobs) < 3:
                self.result = v3.aba(legs, {}, self._feel.currentData())
                self._show_aba()
                return
            self._io.read_profiles(jobs, lambda res: gen == self._gen and self._aba_read(legs, res),
                                   starts=pl.bounds(zone_at), zone_at=zone_at)
        self._coach_page._detail_for(rows, with_details)
        return None

    def _aba_read(self, legs, results):
        by_sha = {s['sha']: (profiles or []) for s, profiles, _why in results}
        profs = {k: by_sha.get(r['sha'], []) for k, r in legs.items()}
        every = [p for v in profs.values() for p in v]
        seg_times = {}
        if every and all(profs.values()):
            segs = pl.segments(every)
            card = getattr(self, '_aba_card', None) or {}
            watch = v4.watch_segments(card.get('segments'), card.get('zone_at'), profs['A'][0]['zone_at'])
            wanted = watch or {s[0] for s in segs if s[0] != 'S0'}
            for k, (zid, a, b) in enumerate(segs):
                if zid in wanted:
                    seg_times[zid] = {leg: [t[k] for t in (pl.seg_times(p, segs) for p in ps) if t[k] is not None]
                                      for leg, ps in profs.items()}
        changes = self._changes()
        test_id, started = getattr(self, '_aba_for', (None, None))
        if ((self._ses.pending or {}).get('id'), changes) != (test_id, started):
            self.result, self.measured = None, None  # the test or its changes changed while the runs were read
            if self._studio_maneuvers is not None:
                self._studio_maneuvers.bind()
            self._aba.setText(text('aba_stale'))
            self.evaluated.emit()
            return None
        infos = {s.file_sha256: s for s in self._ses._sessions()}
        objective = self._ses._objective.currentData()
        ab = ses.evaluate(infos.get(legs['A']['sha']), infos.get(legs['B']['sha']), changes, objective) if changes else None
        # B->A2 must undo the change: the planned values back to the Base's (raw index), when the plan knows them
        back = [dict(c, target=int(c['raw'])) if c.get('target') is not None and str(c.get('raw', '')).lstrip('-').isdigit()
                else c for c in changes]
        ba = ses.evaluate(infos.get(legs['B']['sha']), infos.get(legs['A2']['sha']), back, objective) if changes else None
        a_info = infos.get(legs['A']['sha'])
        base_ok = v4.a_is_base(changes, getattr(a_info, 'car_setup', None)) if changes else None
        feel = getattr(self, '_aba_feel', None)
        self.result = v3.aba(legs, seg_times, feel, ab, ba)
        extra = (['a_not_base'] if base_ok is False else []) + ([] if self._legs_on_base(legs) else ['other_track'])
        if extra:
            self.result = dict(self.result, verdict='undecided', clean=False, reasons=self.result['reasons'] + extra)
        card = getattr(self, '_aba_card', None) or {}
        area = card.get('area')
        if area and every and all(profs.values()):
            rows = v4.area_metrics(profs, segs, area, set(seg_times), card.get('expect'))
            self.result = dict(self.result, metrics=rows, metric_summary=v4.metric_summary(rows), area=area)
        if self.heard and self.heard.get('pending') == test_id:
            self.result = dict(self.result, reports=[{k: x[k] for k in ('said', 'areas', 'text')}
                                                     for x in self.heard.get('reports') or ()])   # SUBJECTIVE
        measured = v3.measured_record(self.result, ab, changes, legs, ba)
        measured['trial_legs'] = {k: self._ses.trial_snapshot(infos[r['sha']]) for k, r in legs.items()
                                  if r['sha'] in infos}
        if base_ok is not True and measured.get('attributable'):
            measured = dict(measured, attributable=False, blocks=sorted(set(measured['blocks']) | {'base_unverified'}))
        self.measured = dict(measured, for_test=test_id, for_changes=changes)
        self._show_aba()
        return self.result

    def _evaluate_short(self, legs, gen):
        """Read the D1 partial summaries and try to align manoeuvres across A/B and optional A2."""
        box = self._coach_page.short_tests
        if legs.get('A') is None or legs.get('B') is None:
            self.result = dict(v3.aba(legs, {}, self._feel.currentData()), short=None)
            self._show_aba()
            return self.result
        if any(l is not None and l.get('short') and l['sha'] not in box.results for l in legs.values()):
            if self._studio_maneuvers is not None:
                self._studio_maneuvers.bind()
            self._aba.setText(text('v5.short_reading'))
            box.read(then=lambda: gen == self._gen and self._short_done(legs))
            return None
        return self._short_done(legs)

    def _short_done(self, legs):
        box = self._coach_page.short_tests
        test_id, started = getattr(self, '_aba_for', (None, None))
        changes = self._changes()
        if ((self._ses.pending or {}).get('id'), changes) != (test_id, started):
            self.result, self.measured = None, None
            if self._studio_maneuvers is not None:
                self._studio_maneuvers.bind()
            self._aba.setText(text('aba_stale'))
            self.evaluated.emit()
            return None
        card = getattr(self, '_aba_card', None) or {}
        pending = self._ses.pending or {}
        intent = v4.short_intent(pending.get('sensations') or self._ses._feel.toPlainText(), card)
        short = v4.short_compare({k: box.results.get(l['sha']) for k, l in legs.items()
                                  if l is not None and l.get('short')}, intent, recover=self._recover.isChecked())
        res = v3.aba(legs, {}, getattr(self, '_aba_feel', None))
        extra = ['short_test'] + ([] if self._legs_on_base({k: l for k, l in legs.items() if l}) else ['other_track'])
        self.result = dict(res, verdict='undecided', clean=False, short=short,
                           reasons=[r for r in res['reasons'] if r != 'no_segments'] + extra,
                           area=(getattr(self, '_aba_card', None) or {}).get('area'))
        if self.heard and self.heard.get('pending') == test_id:
            self.result['reports'] = [{k: x[k] for k in ('said', 'areas', 'text')}
                                      for x in self.heard.get('reports') or ()]          # SUBJECTIVE
        measured = v3.measured_record(self.result, None, changes, legs, None)
        measured['trial_legs'] = {}
        for key, leg in legs.items():
            if not leg:
                continue
            data = (box.results.get(leg['sha']) or {}).get('maneuver_analysis') or {}
            identity, setup = data.get('identity') or {}, data.get('setup') or {}
            measured['trial_legs'][key] = {'layout': identity.get('track_layout'), 'class': identity.get('car_class'),
                                           'session_type': identity.get('session_type'), 'space': setup.get('space'),
                                           'conditions': data.get('conditions') or {}, 'game_version': data.get('game_version'),
                                           'in_session_changes': setup.get('changed_in_session') or []}
        if short.get('comparison', {}).get('matched_maneuvers'):
            ref_context = self._ses.context_for_sha(legs['A']['sha'])
            if ref_context.get('telemetry') != 'compatible' or ref_context.get('link') != 'exact_values':
                measured['trial_context_caveats'] = ['base_unverified']
        self.measured = dict(measured, for_test=test_id, for_changes=changes)
        self._show_aba()
        return self.result

    def _legs_on_base(self, legs):
        """Every leg is of the Base's circuit (a test elsewhere is never this Base's evidence)."""
        from stintoryx.core.race_identity import same_circuit
        setup = self._ses._setup()
        track = setup.track_identity[0] if setup else None
        return bool(track) and all(same_circuit(track, (l['identity'].get('circuit') or l['identity'].get('layout') or ''))
                                   is True for l in legs.values())

    def _changes(self):
        """What is being tested: the Guided session's pending plan, else the chosen recommendation's option."""
        if self._ses.pending:
            return list(self._ses.pending['changes'])
        r = self._rec()
        return [self._ses.options[r['option']]] if r is not None else []

    def _show_aba(self):
        res = self.result
        reasons = '; '.join(text(f'reason.{x}') for x in res['reasons'] if f'reason.{x}' in TEXTS['es-ES'])
        lines = [text('aba.head', verdict=text(f"aba.{res['verdict']}"), reasons=reasons)]
        for seg, r in (res.get('segments') or {}).items():
            lines.append(text('aba.seg', seg=seg, A=r['A'], B=r['B'], A2=r['A2'], drift=r['drift'], margin=r['margin'],
                              v=text(f"aba.v.{r['verdict']}")) if 'A' in r else text('aba.seg_na', seg=seg))
        if res.get('metrics') is not None:
            lines.append(text('v4.metrics', area=text(f"area.{res['area']}"),
                              summary=text(f"v4.ms.{res['metric_summary']}"))
                         + ('' if res.get('clean') else ' ' + text('v4.metrics_unclean')))
            for m in res['metrics']:
                lines.append(text('v4.metric', seg=m['seg'], metric=lab_text(f"metric.{m['metric']}"), A=m['A'],
                                  B=m['B'], A2=m['A2'], margin=m['margin'], moved=text(f"v4.moved.{m['moved']}"),
                                  hyp=text(f"v4.hyp.{m['hypothesis']}") if 'hypothesis' in m else '')
                             if 'A' in m else text('v4.metric_na', seg=m['seg'], metric=lab_text(f"metric.{m['metric']}")))
        sh = res.get('short')
        self._maneuver_links.clear()
        self._maneuver_links.addItem(text('evidence.open'))
        if sh:
            self._recover.setVisible(any(sh.get('candidates', {}).values()))
            for leg, candidates in sh.get('candidates', {}).items():
                for candidate in candidates:
                    lines.append(text('maneuver.candidate', leg=leg, id=candidate['maneuver_id'],
                                      duration=candidate['duration_s'],
                                      reasons=', '.join(text('maneuver.filter.' + k)
                                                        for k in candidate['exclusion_reasons'])))
                    source = sh['sources'][leg]
                    window = candidate.get('gps_window_s')
                    if window and candidate.get('anchors') and source.get('sha'):
                        self._maneuver_links.addItem(f"{leg} · {candidate['maneuver_id']}", {
                            'page': 'recording', 'sha': source['sha'], 'window': window})
            legs = [k for k in ('A', 'B', 'A2') if k in sh['legs']]
            lines.append(text('v5.short_head', legs=' · '.join(legs)))
            for row in sh['rows']:
                lines.append(text('v5.short_row', metric=text(f"v5.sm.{row['metric']}"), values=' · '.join(
                    f"{k} {row[k] if row[k] is not None else '—'}" for k in legs)))
            if len(legs) < 2:
                lines.append(text('v5.short_one'))
            for k, n in sh.get('maneuvers', {}).items():
                filtered = [text(f'maneuver.filter.{code}') for code in sh['filtered'].get(k, ())]
                lines.append(text('maneuver.count', leg=k, n=n, filtered=', '.join(filtered) or '—'))
            comparison = sh.get('comparison')
            if comparison:
                lines.append(text(f"maneuver.{comparison['evidence_level']}"))
                for key in ('blockers', 'confounders', 'confirm_issues'):
                    if comparison[key]:
                        lines.append(text(f'maneuver.{key}', items=', '.join(
                            _trial_label(code) for code in comparison[key])))
                if comparison.get('pending_pairs'):
                    lines.append(text('maneuver.pending', count=len(comparison['pending_pairs'])))
                for m in comparison['matched_maneuvers']:
                    for leg, window in (m.get('windows_s') or {}).items():
                        context = (m.get('context') or {}).get(leg) or {}
                        conditions = ', '.join(k for k in context if k not in ('source', 'coverage_s'))
                        if conditions:
                            lines.append(text('maneuver.context', leg=leg, id=m[leg], items=conditions))
                        source = sh.get('sources', {}).get(leg) or {}
                        if window and source.get('sha'):
                            self._maneuver_links.addItem(f"{leg} · {m[leg]}", {
                                'page': 'recording', 'sha': source['sha'], 'window': window})
                    deltas = ', '.join(f"{text(f'maneuver.metric.{key}')} {value:+g}"
                                       for key, value in m['deltas'].items())
                    drift = ', '.join(f"{text(f'maneuver.metric.{key}')} {value:+g}"
                                      for key, value in m['drift'].items())
                    lines.append(text('maneuver.delta', a=m['A'], b=m['B'], d=m['apex_m'],
                                      band=text(f"maneuver.band.{m['speed_band']}"), deltas=deltas,
                                      drift=text('maneuver.drift', deltas=drift) if drift else '',
                                      outside=text('maneuver.outside') if m['within_intent_speed'] is False else ''))
            if not (comparison or {}).get('matched_maneuvers'):
                for leg, maneuvers in sh.get('individual', {}).items():
                    for m in maneuvers:
                        values = ', '.join(f"{text(f'maneuver.metric.{key}')} {m[key]:g}"
                                           for key in ('entry_kmh', 'min_kmh', 'exit_kmh_plus100m') if m[key] is not None)
                        lines.append(text('maneuver.individual', leg=leg, id=m['maneuver_id'], d=m['apex_m'],
                                          band=text(f"maneuver.band.{m['speed_band']}"), values=values))
            if self.measured and 'base_unverified' in self.measured.get('trial_context_caveats', ()):
                lines.append(text('maneuver.base_unverified'))
            if (sh.get('intent') or {}).get('areas'):
                lines.append(text('maneuver.intent', areas=', '.join(
                    text(f'v4.area.{area}') for area in sh['intent']['areas'])))
            else:
                lines.append(text('maneuver.ask_intent'))
            lines.append(text('v5.short_ask'))
        self._maneuver_links.setVisible(self._maneuver_links.count() > 1)
        for x in res.get('reports') or ():
            lines.append(text('v4.report_line', text=x['text']))
        if self.measured is not None and not self.measured.get('attributable'):
            why = [b for b in self.measured.get('blocks') or () if f'v4.block.{b}' in TEXTS['es-ES']]
            if why:
                lines.append(text('v4.not_attributable', why='; '.join(text(f'v4.block.{b}') for b in why)))
        if self._studio_maneuvers is not None:
            self._studio_maneuvers.bind((sh or {}).get('comparison'))
        self._aba.setText('\n'.join(lines))
        self.evaluated.emit()

    # -- 4 · keep the learning --------------------------------------------------------------------------------------
    def keep(self):
        """Close the Guided session's pending test with the driver's verdict and decision there, and this A/B/A."""
        pending = self._ses.pending
        if not pending:
            self._status.setText(text('no_pending'))
            return None
        m = self.measured
        if m is not None and (m.get('for_test') != pending['id'] or m.get('for_changes') != list(pending['changes'])):
            self.measured = None                   # evaluated for another test: never stamped onto this one
            self._status.setText(text('aba_stale'))
            return False
        if m is not None:
            self._ses.v3_measured = dict({k: v for k, v in m.items() if k not in ('for_test', 'for_changes')},
                                         session_id=pending['id'])
        self._ses.record_result()
        done = self._ses.pending is None
        self._status.setText(text('kept') if done else self._ses._status.text())
        if done:
            self._goal_context = None
            self._show_learned()                   # ENGINEER-V5: the new conclusion is reused at once
        return done

    # -- style ----------------------------------------------------------------------------------------------------------
    def save_style(self):
        driver, demo = self._driver()
        choices = {k: box.currentData() for k, box in self._style.items() if box.currentData()}
        try:
            v3.declare_style(driver, demo, choices, self._style_note.text(), self.style_path)
        except (OSError, ValueError) as exc:
            why = str(exc)
            self._status.setText(text('style_failed', why=text(f'err.{why}') if why in (
                'demo', 'driver', 'choice', 'unreadable', 'foreign') else why))
            return None
        self._style_note.clear()
        data, _ = v3.load_style(self.style_path)
        self._status.setText(text('style_saved', n=len(v3.style_history(data, driver))))
        self._show_style()
        return v3.current_style(data, driver)

    def _show_style(self):
        driver, _demo = self._driver()
        data, _err = v3.load_style(self.style_path)
        hist = v3.style_history(data, driver)
        cur = hist[-1]['choices'] if hist else {}
        for k, box in self._style.items():
            box.setCurrentIndex(max(0, box.findData(cur.get(k))))
        lines = [text('style_hist', n=len(hist), date=hist[-1]['at'][:10]) if hist else text('style_none')]
        lab = self._coach_page.lab
        if self._lab_diag() is not None:
            traits = v3.measured_traits(lab.profiles, lab.session)
            if traits:
                lines.append(text('traits', file=lab.session['file'], items=', '.join(
                    text(f"trait.{t['key']}", value=t['value']) for t in traits)))
        self._style_info.setText('\n'.join(lines))

    def shutdown(self):
        self._gen += 1
        self._io.shutdown()

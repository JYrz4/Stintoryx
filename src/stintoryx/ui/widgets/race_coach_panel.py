"""RACE-ENGINEER-ADAPT-01: race-engineer tab (diagnosis, recommendations, profile, trial loop).

All analysis runs in stintoryx.engineering.race_engineer_coach inside a helper process (CatalogReader: one read at
a time, killed on cancel/close); this widget only words the result. Setups stay read-only.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QLabel, QLayout, QLineEdit, QListWidget, QPushButton, QScrollArea, QTextBrowser,
                               QVBoxLayout, QWidget)

from stintoryx.engineering import race_engineer_coach as coach
from stintoryx.ui.widgets.race_catalog_worker import CatalogReader
from stintoryx.ui.widgets.race_coach_texts import driving_lines, segment_lines, text
from stintoryx.ui.widgets.race_history_panel import text_label


class CoachReader(CatalogReader):
    MODULE = 'stintoryx.engineering.race_engineer_coach'
    BASE_TIMEOUT_MS = 30000
    PER_ITEM_TIMEOUT_MS = 30000
    segments = Signal(int, object)   # OFFLINE-TRAMOS-01: partial segments of a recording without a complete lap

    def _read(self, process, request_id):
        super()._read(process, request_id)
        for item in [i for i in self._items if i.get('type') == 'segments']:
            self._items.remove(item)
            self.segments.emit(request_id, item.get('segments'))


def _fmt(value, digits=3, unit=''):
    if value is None:
        return '—'
    return f'{value:.{digits}f}{unit}' if isinstance(value, (int, float)) else str(value)


def _signed(value):
    return '—' if value is None else f'{value:+.3f}'


class _Detail(QTextBrowser):
    """Read-only detail box with sections and its own scroll (never clipped by the page layout)."""

    def __init__(self):
        super().__init__()
        self.setOpenLinks(False)
        self.setMinimumHeight(300)

    def text(self):
        return self.toPlainText()

    def setText(self, value):
        self.setPlainText(value)


def _section(title, lines):
    from html import escape
    body = ''.join(f'<p style="margin:2px 0 2px 0">{escape(line)}</p>' for line in lines if line)
    return f'<p style="margin:10px 0 2px 0"><b>{escape(title)}</b></p>{body}' if body else ''


class ProfileDialog(QDialog):
    def __init__(self, profile, parent=None, context=None):
        super().__init__(parent)
        self.setWindowTitle(text('profile_title'))
        layout = QVBoxLayout(self)
        layout.addWidget(text_label(text('profile_hint')))
        self._original = coach.validate_profile(profile)
        self._scope_context = context or {}
        self._scopes = QComboBox()
        self._scopes.addItem(text('p.scope.global'), None)
        rules = self._original.get('scoped_preferences', [])
        for index, rule in enumerate(rules):
            name = ' / '.join(rule[key] for key in coach.PREFERENCE_SCOPES[rule['scope']])
            self._scopes.addItem(f"{text(f'p.scope.{rule['scope']}')} · {name}", (rule['scope'], index))
        for scope in coach.PREFERENCE_SCOPES:
            self._scopes.addItem(text('p.scope.new', scope=text(f'p.scope.{scope}')), (scope, None))
        scope_form = QFormLayout()
        scope_form.addRow(text('p.scope'), self._scopes)
        self._scope_fields = {}
        for key in ('car_class', 'car', 'circuit'):
            field = QLineEdit()
            field.setMaxLength(120)
            self._scope_fields[key] = field
            scope_form.addRow(text(f'p.scope.{key}'), field)
        self._scope_priorities = QCheckBox(text('p.scope.priorities'))
        self._remove_scope = QCheckBox(text('p.scope.remove'))
        scope_form.addRow(self._scope_priorities)
        scope_form.addRow(self._remove_scope)
        layout.addLayout(scope_form)
        self._scope_form = scope_form
        form = QFormLayout()
        self._boxes = {}
        for key, choices in coach._CHOICES.items():
            box = QComboBox()
            for value in choices:
                box.addItem(text(f'v.{value}'), value)
            box.setCurrentIndex(max(0, box.findData(profile[key])))
            box.setAccessibleName(text(f'p.{key}'))
            form.addRow(text(f'p.{key}'), box)
            self._boxes[key] = box
        layout.addLayout(form)
        self._global_form = form
        layout.addWidget(QLabel(text('p.priorities')))
        self._prios, self._focus = {}, {}
        for prio in coach.PRIORITIES:
            row = QHBoxLayout()
            box = QCheckBox(text(f'prio.{prio}'))
            box.setChecked(prio in profile['priorities'])
            row.addWidget(box, 1)
            self._prios[prio] = box
            # ENGINEER-V5: a priority may hold only in fast or slow corners (DECLARED)
            where = QComboBox()
            where.addItem(text('p.focus.any'), None)
            for sp in coach.SPEEDS:
                where.addItem(text(f'p.focus.{sp}'), sp)
            where.setCurrentIndex(max(0, where.findData((profile.get('focus') or {}).get(prio))))
            where.setAccessibleName(text('p.focus', prio=text(f'prio.{prio}')))
            row.addWidget(where)
            self._focus[prio] = where
            layout.addLayout(row)
        sform = QFormLayout()
        self._stiff = QComboBox()
        self._stiff.addItem(text('p.stiff.none'), None)
        for v in coach.STIFFNESS:
            self._stiff.addItem(text(f'p.stiff.{v}'), v)
        self._stiff.setCurrentIndex(max(0, self._stiff.findData(profile.get('stiffness'))))
        self._stiff.setAccessibleName(text('p.stiffness'))
        sform.addRow(text('p.stiffness'), self._stiff)
        self._except = QLineEdit(', '.join(profile.get('stiffness_except') or ()))
        self._except.setMaxLength(300)
        self._except.setPlaceholderText(text('p.except_hint'))
        self._except.setAccessibleName(text('p.except'))
        sform.addRow(text('p.except'), self._except)
        layout.addLayout(sform)
        layout.addWidget(text_label(text('p.declared_note')))
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText(text('save'))
        buttons.button(QDialogButtonBox.Cancel).setText(text('cancel'))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._scopes.currentIndexChanged.connect(self._load_scope)
        self._load_scope()

    def _load_scope(self, *_):
        selected = self._scopes.currentData()
        scope, index = selected if selected else (None, None)
        rule = self._original['scoped_preferences'][index] if index is not None else {}
        for key, field in self._scope_fields.items():
            self._scope_form.setRowVisible(field, key in coach.PREFERENCE_SCOPES.get(scope, ()))
            field.setText(rule.get(key) or self._scope_context.get(key) or '')
        self._scope_priorities.setVisible(bool(scope))
        self._scope_priorities.setChecked('priorities' in rule)
        self._remove_scope.setChecked(False)
        self._remove_scope.setVisible(index is not None)
        for box in self._boxes.values():
            self._global_form.setRowVisible(box, not scope)
        profile = rule if scope else self._original
        for key, box in self._prios.items():
            box.setChecked(key in profile.get('priorities', ()))
            self._focus[key].setCurrentIndex(max(0, self._focus[key].findData(profile.get('focus', {}).get(key))))
        if scope and self._stiff.findData('excepted') < 0:
            self._stiff.addItem(text('p.scope.excepted'), 'excepted')
        elif not scope and self._stiff.findData('excepted') >= 0:
            self._stiff.removeItem(self._stiff.findData('excepted'))
        self._stiff.setCurrentIndex(max(0, self._stiff.findData(profile.get('stiffness'))))
        self._except.setEnabled(not scope)

    def accept(self):
        selected = self._scopes.currentData()
        if selected and not self._remove_scope.isChecked():
            scope, _ = selected
            for key in coach.PREFERENCE_SCOPES[scope]:
                if not self._scope_fields[key].text().strip():
                    self._scope_fields[key].setFocus()
                    return
        super().accept()

    def profile(self):
        priorities = [p for p, box in self._prios.items() if box.isChecked()]
        focus = {p: box.currentData() for p, box in self._focus.items() if box.currentData()}
        selected = self._scopes.currentData()
        scoped = list(self._original.get('scoped_preferences', ()))
        if selected:
            scope, index = selected
            if index is not None:
                scoped.pop(index)
            if not self._remove_scope.isChecked():
                rule = {'scope': scope, **{k: self._scope_fields[k].text() for k in coach.PREFERENCE_SCOPES[scope]}}
                if self._scope_priorities.isChecked():
                    rule.update(priorities=priorities, focus=focus)
                if self._stiff.currentData():
                    rule['stiffness'] = self._stiff.currentData()
                scoped.append(rule)
            return coach.validate_profile(dict(self._original, scoped_preferences=scoped))
        out = {key: box.currentData() for key, box in self._boxes.items()}
        out.update(priorities=priorities, focus=focus, scoped_preferences=scoped)
        out['stiffness'] = self._stiff.currentData()
        out['stiffness_except'] = [c.strip() for c in self._except.text().split(',') if c.strip()]
        return coach.validate_profile(out)


class RaceCoachPanel(QWidget):
    lmu_folders = None   # FILES-01 LmuFolders, set by the host view
    # ING-02: sha -> recording_context() of this recording vs the Base .svm (set by the host view). Setup changes
    # of the linked .svm are only proposed from a recording that is compatible telemetry with exactly its values.
    setup_link = None
    analyzed = Signal(bool)  # ING-02: an analysis finished (True) or failed (False); Sesión guiada re-checks

    def __init__(self, get_setups, choose_setup, journal_path, profile_path=coach.PROFILE_PATH,
                 on_recorded=None, parent=None, feedback_path=coach.FEEDBACK_PATH):
        super().__init__(parent)
        self._get_setups, self._choose_setup = get_setups, choose_setup
        self._journal_path, self._profile_path = journal_path, Path(profile_path)
        self._on_recorded = on_recorded
        self.profile = coach.load_profile(self._profile_path)
        self.result = None
        self.recs = []
        self._feedback_path = Path(feedback_path)
        self._svm_evidence = None   # RACE-ENGINEER-02: (raw, annotation) pairs from the user's own SVM files
        self.feedback = []          # driver remarks of the current stint (persisted per file SHA)
        self.relations, self.findings = [], []
        self._paths = []
        # ARCH-FIX-03: who asked for the analysis being run / shown: 'telemetry' (Diagnosis following the recording
        # loaded in Telemetría), 'session' (Sesión guiada) or 'user' (chosen here). Only the last two may re-link.
        self._origin = self.result_origin = 'user'
        self._base = None          # (result, test, title) fixed as the trial baseline
        self._comparison = None
        self._reader = CoachReader(self)
        self._reader.segments.connect(self._on_segments)
        self._reader.finished.connect(self._on_finished)
        self._reader.failed.connect(self._on_failed)

        root = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        content.setObjectName('StintoryxScrollContent')
        scroll.viewport().setObjectName('StintoryxScrollViewport')
        scroll.setWidget(content)
        content.setAutoFillBackground(False)
        root.addWidget(scroll)
        area = QVBoxLayout(content)
        area.setSizeConstraint(QLayout.SetMinimumSize)
        title = text_label(text('title'))
        title.setObjectName('RaceCoachTitle')
        area.addWidget(title)
        area.addWidget(text_label(text('notice')))
        row = QHBoxLayout()
        self._btn_analyze = QPushButton(text('analyze'))
        self._btn_analyze.clicked.connect(self._choose_recordings)
        self._btn_profile = QPushButton(text('profile'))
        self._btn_profile.clicked.connect(self._edit_profile)
        self._btn_setup = QPushButton(text('link_setup'))
        self._btn_setup.clicked.connect(self._link_setup)
        for button in (self._btn_analyze, self._btn_profile, self._btn_setup):
            row.addWidget(button)
        area.addLayout(row)
        self._status = text_label(text('idle'))
        self._status.setObjectName('RaceCoachStatus')
        self._recording, self._summary, self._balance, self._conditions, self._driving, self._setup = (
            text_label() for _ in range(6))      # _driving: PRACTICE-COACH-01 "driving before setup"
        # The report below may belong to an EARLIER analysis while another one runs or after one failed: say so.
        self._previous = text_label()
        self._previous.setObjectName('RaceCoachStatus')
        self._previous.hide()
        self._segments = text_label()     # OFFLINE-TRAMOS-01: what a recording without a complete lap still shows
        self._segments.hide()
        self._shown_paths = []        # recordings of the report on screen (self._paths = the one asked for last)
        self._failed = False
        for label in (self._status, self._segments, self._previous, self._recording, self._summary, self._balance, self._conditions,
                      self._driving, self._setup):
            area.addWidget(label)
        area.addWidget(text_label(text('recs_heading')))
        self._list = QListWidget()
        self._list.setMinimumHeight(140)
        self._list.setAccessibleName(text('recs_heading'))
        self._list.currentRowChanged.connect(self._show_detail)
        area.addWidget(self._list)
        self._detail = _Detail()
        self._detail.setAccessibleName(text('recs_heading'))
        self._detail.setObjectName('RaceCoachDetail')
        area.addWidget(self._detail)
        area.addWidget(text_label(text('fb_heading')))
        area.addWidget(text_label(text('fb_hint')))
        row = QHBoxLayout()
        self._fb_symptom, self._fb_phase = QComboBox(), QComboBox()
        for value in coach.FEEDBACK_SYMPTOMS:
            self._fb_symptom.addItem(text(f'fb.{value}'), value)
        for value in coach.FEEDBACK_PHASES:
            self._fb_phase.addItem(text(f'fbphase.{value}'), value)
        self._fb_symptom.currentIndexChanged.connect(self._sync_buttons)
        self._fb_corners = QLineEdit()
        self._fb_corners.setPlaceholderText(text('fb_corners'))
        self._fb_corners.setAccessibleName(text('fb_corners'))
        self._fb_corners.setMaxLength(60)
        self._fb_corners.returnPressed.connect(self.add_feedback)
        self._btn_fb_add = QPushButton(text('fb_add'))
        self._btn_fb_add.clicked.connect(self.add_feedback)
        for widget in (self._fb_symptom, self._fb_phase, self._fb_corners, self._btn_fb_add):
            row.addWidget(widget)
        area.addLayout(row)
        self._fb_list = QListWidget()
        self._fb_list.setMinimumHeight(120)
        self._fb_list.setMaximumHeight(170)
        self._fb_list.setAccessibleName(text('fb_heading'))
        area.addWidget(self._fb_list)
        self._btn_fb_remove = QPushButton(text('fb_remove'))
        self._btn_fb_remove.clicked.connect(self.remove_feedback)
        area.addWidget(self._btn_fb_remove)
        self._fb_status = text_label()
        area.addWidget(self._fb_status)
        area.addWidget(text_label(text('learning_heading')))
        self._base_label = text_label(text('no_base'))
        area.addWidget(self._base_label)
        row = QHBoxLayout()
        self._btn_base = QPushButton(text('set_base'))
        self._btn_base.clicked.connect(self.set_base)
        self._btn_compare = QPushButton(text('compare'))
        self._btn_compare.clicked.connect(self.compare_with_base)
        row.addWidget(self._btn_base)
        row.addWidget(self._btn_compare)
        area.addLayout(row)
        self._compare_label = text_label()
        area.addWidget(self._compare_label)
        row = QHBoxLayout()
        self._decision = QComboBox()
        for key in ('keep', 'revert'):
            self._decision.addItem(text(f'decision.{key}'), key)
        self._btn_record = QPushButton(text('record'))
        self._btn_record.clicked.connect(self.record)
        row.addWidget(self._decision)
        row.addWidget(self._btn_record)
        area.addLayout(row)
        self._record_status = text_label()
        area.addWidget(self._record_status)
        area.addStretch(1)
        self._sync_buttons()

    # -- analysis ---------------------------------------------------------------------------
    def _choose_recordings(self):
        from stintoryx.core.lmu_paths import dialog_dir, remember
        paths, _ = QFileDialog.getOpenFileNames(self, text('dialog_recordings'),
                                                dialog_dir(self.lmu_folders, 'telemetry'), 'LMU (*.duckdb)')
        if paths:
            remember(self.lmu_folders, 'telemetry', paths[0])
            self.analyze_paths(paths[:8])

    def set_recording(self, path):
        """Follow the recording loaded in Offline telemetry."""
        if path and [str(path)] != self._paths:
            self.analyze_paths([path], origin='telemetry')

    def analyze_paths(self, paths, origin='user'):
        self._origin = origin
        self._paths = [str(p) for p in paths]
        self._status.setText(text('running', files=', '.join(Path(p).name for p in self._paths)))
        self._failed = False
        self._segments.hide()
        self._reader.start({'paths': self._paths, 'profile': self.profile}, item_count=len(self._paths))
        self._mark_previous()
        self._sync_buttons()

    def stop(self):
        self._reader.cancel(silent=True)

    def _on_finished(self, _request_id, items):
        result = next((item.get('result') for item in items if item.get('type') == 'result'), None)
        if not isinstance(result, dict):
            self._on_failed(_request_id, 'read_failed')
            return
        self.result, self.result_origin = result, self._origin
        self.feedback = coach.load_feedback(result['file_sha256'], self._feedback_path)
        self._fb_status.setText('')
        self._comparison = None
        self._compare_label.setText('')
        self._status.setText('')
        self._shown_paths = list(self._paths)
        self._previous.hide()
        self.render()
        self.analyzed.emit(True)

    def _on_failed(self, _request_id, reason):
        key = f'reason.{reason}'
        message = text(key) if key in _known_reasons() else text('reason.other', code=reason)
        failed = ', '.join(Path(p).name for p in self._paths)
        self._status.setText(text('failed_file', files=failed, reason=message) if failed
                             else text('failed', reason=message))
        # The report on screen stays (it is still valid) but is named as the earlier analysis, and the panel points
        # back at its recordings: re-analysing (e.g. after saving the profile) re-reads what is shown, not the failure.
        self._paths = list(self._shown_paths)
        self._failed = True
        self._mark_previous()
        self._sync_buttons()
        self.analyzed.emit(False)

    def _on_segments(self, _request_id, segments):
        """A recording without a complete verified lap: show its synchronized partial segments (CALCULATED from
        MEASURED pedals, speed and distance), never a lap time, a sector, a comparison or a setup proposal."""
        name = ', '.join(Path(p).name for p in self._paths)
        self._segments.setText('\n'.join(segment_lines(segments, name)))
        self._segments.setVisible(bool(segments))

    def _mark_previous(self):
        """Name the report on screen as the earlier analysis while another runs or after one failed."""
        shown = (self.result or {}).get('file')
        self._previous.setText(text('previous_report', file=shown) if shown else '')
        self._previous.setVisible(bool(shown) and (self._reader.running or self._failed))

    # -- rendering ----------------------------------------------------------------------------
    def refresh_setup(self):
        if self.result:
            self.render()

    def render(self):
        r = self.result
        s, ident = r['summary'], r['identity']
        self._recording.setText(text('recording', files=r['file'], car=ident.get('car_id') or '—',
                                     cls=ident.get('car_class') or '—', circuit=ident.get('circuit_id') or '—',
                                     layout='' if ident.get('track_layout') in (None, '', ident.get('circuit_id'))
                                     else f" ({ident['track_layout']})", laps=s['verified_laps']))
        self._summary.setText(text('summary', best=_fmt(s['best_s']), median=_fmt(s['median_s']),
                                   spread=_fmt(s['spread_s']), ideal=_fmt(s['ideal_s']), corners=s['corners'],
                                   ref=s['reference_lap_number']))
        check, model = s.get('g_channel_check'), s.get('balance_model')
        if s['balance_available']:
            self._balance.setText(text('balance_ok', r2=_fmt(model['r2'], 2), samples=model['samples'],
                                       lat=_fmt(check['lateral_corr'], 2), lon=_fmt(check['longitudinal_corr'], 2)))
        else:
            why = 'balance_why.g' if not (check and check.get('ok')) else 'balance_why.fit'
            self._balance.setText(text('balance_off', why=text(why)))
        c = s['conditions']
        rng = lambda v: '—' if not v else (f"{v['min']:.0f}" if abs(v['max'] - v['min']) < 0.5
                                         else f"{v['min']:.0f}–{v['max']:.0f}")
        first = lambda key: ' → '.join('—' if v is None else str(v) for v in c.get(key) or [None])
        bias = ' → '.join(f'{v * 100:.1f} %' if isinstance(v, (int, float)) else '—' for v in c.get('brake_bias_rear') or [None])
        self._conditions.setText(text('conditions', track=rng(c['track_temp_c']), tyre=rng(c['tyre_temp_c']),
                                      fuel=rng(c['fuel_start_l']), bias=bias, tc=first('tc_level'),
                                      abs=first('abs_level'), stable=text('stable_yes' if c['stable'] else 'stable_no')))
        self._driving.setText('\n'.join(driving_lines(r.get('driving_review'), coach.MIN_REPEAT_LAPS)))
        self._driving.setVisible(bool(r.get('driving_review')))
        base_setup = self._get_setups()[0]
        if base_setup is None:
            self._setup.setText(text('setup_none'))
        else:
            fp = coach.setup_fingerprint(r, base_setup)
            checks = ', '.join(text(f'check.{name}', a=a, b=b) for name, a, b, _ok in fp['checks'])
            status = text(f"fp.{fp['status']}", checks=checks)
            if fp['changed_in_session']:
                status += text('fp.changed', keys=', '.join(fp['changed_in_session']))
            self._setup.setText(text('setup_linked', name=base_setup.name, car=base_setup.car, status=status))
        link = self.setup_link(r['file_sha256']) if base_setup is not None and self.setup_link else None
        demonstrated = link is None or (link['telemetry'] == 'compatible' and link['link'] == 'exact_values')
        if link is not None:
            self._setup.setText(self._setup.text() + '\n' + text('link_line', tel=text(f"ses.tel.{link['telemetry']}"),
                                                                  link=text(f"ses.link.{link['link']}"))
                                + ('' if demonstrated else ' ' + text('link_blocked')))
        self.relations, self.findings = coach.relate_feedback(r, self.feedback)
        self._render_feedback()
        self.recs = coach.recommendations(r, base_setup if demonstrated else None, findings=self.findings,
                                          evidence=self._evidence())
        if not demonstrated:
            for rec in self.recs:
                if rec['setup_block'] == 'no_setup_linked':
                    rec['setup_block'] = 'setup_not_demonstrated'
        self._list.clear()
        for rec in self.recs:
            self._list.addItem(self._title(rec))
        if self.recs:
            self._list.setCurrentRow(0)
        else:
            few = s['verified_laps'] < coach.MIN_REPEAT_LAPS
            self._detail.setText(text('few_laps', n=s['verified_laps'], min=coach.MIN_REPEAT_LAPS) if few
                                 else text('no_findings'))
        self._sync_buttons()

    def _finding(self, rec):
        return next(f for f in self.findings if f['code'] == rec['finding'] and f['corners'] == rec['corners'])

    def _evidence(self):
        """Read-only scan of the LMU setups folder, once per panel (raw index -> annotation pairs)."""
        if self._svm_evidence is None:
            from stintoryx.setups.race_engineer import read_setup
            setups = []
            folder = self.lmu_folders.install().folder('setups') if self.lmu_folders is not None else None
            for path in sorted(folder.glob('*/*.svm'))[:400] if folder else []:
                try:
                    setups.append(read_setup(path))
                except (OSError, ValueError, UnicodeError):
                    continue
            self._svm_evidence = coach.svm_evidence(setups)
        return self._svm_evidence

    def _title(self, rec):
        f = self._finding(rec)
        corners = ', '.join(rec['corners'])
        label = text(f"label.{f.get('attribution_label') or f['label']}")
        if rec['finding'] == 'corner_time_loss':
            body = text('title.corner_time_loss', corner=corners, loss=_fmt(f['evidence']['median_loss_s']),
                        phase=text(f"phase.{f['evidence']['phase']}"))
        else:
            body = text(f"title.{rec['finding']}", corners=corners)
        if rec.get('feedback'):
            body += text(f"tag.{rec['feedback']}")
        return text('list_item', conf=text(f"conf.{f.get('confidence_level', 'low')}"),
                    score=_fmt(f['priority'], 2), label=label, body=body)

    def _show_detail(self, row):
        if not 0 <= row < len(self.recs):
            self._detail.setText('')
            return
        rec = self.recs[row]
        f = self._finding(rec)
        ev = f['evidence']
        corner_pos = {c['id']: c['apex_m'] for c in self.result['corners']}
        what, why, drive, setup, check, prio = [], [], [], [], [], []
        if rec['finding'] == 'corner_time_loss':
            d = ev['fast_vs_slow']
            g = lambda k, side, digits=1: _fmt(d.get(k, {}).get(side), digits)
            what.append(text('ev.fast_slow', corner=rec['corners'][0], bf=g('brake_m', 'fast', 0), bs=g('brake_m', 'slow', 0),
                             vf=g('vmin_kmh', 'fast'), vs=g('vmin_kmh', 'slow'), tf=g('throttle_m', 'fast', 0),
                             ts=g('throttle_m', 'slow', 0), cf=g('coast_s', 'fast', 2), cs=g('coast_s', 'slow', 2)))
        elif rec['finding'] == 'inconsistent_corners':
            for cid, v in ev['corners'].items():
                what.append(text('ev.inconsistent', corner=cid, brake=_fmt(v['brake_iqr_m'], 1), vmin=_fmt(v['vmin_iqr_kmh'], 1)))
        else:
            share = ', '.join(f"{cid} {round(v * 100)} %" for cid, v in ev['share_by_corner'].items())
            line = text('ev.vehicle', hit=ev['laps_with_symptom'], laps=ev['laps'], rep=ev['corners_repeated'],
                        share=share, speed=_fmt(ev.get('corner_speed_kmh'), 0))
            if ev.get('cold_tyre_laps'):
                line += text('ev.cold', n=len(ev['cold_tyre_laps']))
            what.append(line)
        if f.get('model_dependent'):
            what.append(text('model_dependent'))
        others = [text(f'cause.{c}') for c in rec['possible_causes'] if c != rec['cause_primary']]
        primary = text(f"cause.{rec['cause_primary']}")
        why.append(text('ev.causes', label=text('label.hypothesis'), primary=primary, others=', '.join(others))
                   if others else text('ev.cause_only', primary=primary))
        if rec.get('feedback'):
            why.append(text(f"fb_detail.{rec['feedback']}"))
        for adv in rec['driving']:
            drive.append('• ' + text(f"advice.{adv['advice']}", target=_fmt(adv.get('target'), 1),
                                     current=_fmt(adv.get('current'), 1), delta=_fmt(abs(adv.get('delta') or 0), 1),
                                     corner=adv.get('corner', '')))
        if rec['benefit_s']:
            drive.append(text('benefit', s=_fmt(rec['benefit_s'], 2)))
        if rec['setup']:
            setup += self._setup_lines(rec['setup'])
            if rec.get('setup_alternatives'):
                setup.append(text('setup.alternatives', items='; '.join(
                    f"{a['key']} ({text('dir.' + a['direction'])})" for a in rec['setup_alternatives'])))
        elif rec['setup_block']:
            setup.append(text(f"block.{rec['setup_block']}"))
        worth = rec.get('worth_testing')
        if worth:
            setup.append(text('worth.title') + ' ' + (text('worth.yes') if worth['worth'] else text('worth.no')))
            setup += [('✓ ' if ok else '✗ ') + text(f'worth.{name}') for name, ok in worth['checks']]
        test = rec['test']
        if test:
            corner = test.get('corner') or '—'
            if corner in corner_pos:
                corner = f'{corner} ({corner_pos[corner]:.0f} m)'
            metric = self._metric_name(test['metric'])
            if test['kind'] == 'setup':
                check.append(text('test.setup', laps=test['laps'], metric=metric, corner=corner))
            else:
                target = text('test.target', target=_fmt(test['target'])) if test.get('target') else ''
                check.append(text('test.driving', laps=test['laps'], metric=metric, corner=corner, target=target))
        parts = f.get('priority_parts')
        if parts:
            prio.append(text('priority_line', impact=_fmt(parts['impact_s'], 2), rep=round(parts['repetition'] * 100),
                             conf=_fmt(parts['confidence'], 2), style=_fmt(parts['style'], 2), score=_fmt(f['priority'], 3),
                             halves=round(parts['halves_stable'] * 100), laps=ev.get('laps', len(self.result['lap_conditions']))))
        html = ''.join((_section(text('sec.what'), what), _section(text('sec.why'), why),
                        _section(text('sec.drive'), drive), _section(text('sec.setup'), setup),
                        _section(text('sec.check'), check), _section(text('sec.priority'), prio)))
        self._detail.setHtml(html)
        self._sync_buttons()

    def _setup_lines(self, o):
        line = text('setup.proposal2', param=o['key'], section=o['section'], raw=o['raw'], annotation=o['annotation'],
                    direction=text(f"dir.{o['direction']}"), risk=text(f"risk.{o['risk']}"))
        if o['conflicts_with']:
            line += text('setup.conflict', prio=', '.join(text(f'prio.{p}') for p in o['conflicts_with']))
        if o['paired']:
            line += text('setup.paired')
        lines = ['• ' + line]
        m = o.get('mapping') or {'status': 'unverified'}
        observed = ', '.join(f'{r} «{a}»' for r, a in m.get('observed', []))
        if m['status'] == 'verified_quantity':
            expected = m.get('expected')
            exp = text('map.expected', value=expected.lstrip('~') if isinstance(expected, str) else expected,
                       unit=m.get('unit', '')) if expected else ''
            line = text('map.verified_quantity', points=m['points'], observed=observed, param=o['key'], raw=o['raw'],
                        target=m['target_raw'], expected=exp)
            if not m.get('inside_observed', True):
                line += text('map.outside')
            lines.append(line)
        else:
            lines.append(text(f"map.{m['status']}", observed=observed))
        lines.append(text('setup.physics'))
        lines.append(self._history_line(o))
        return lines

    def _history_line(self, o):
        from stintoryx.setups.race_engineer import read_trials
        try:
            rows = [row for row in read_trials(self._journal_path)
                    if row['change'].startswith(f"{o['section']}/{o['key']}:")]
        except (OSError, ValueError):
            rows = []
        if not rows:
            return text('history.none', param=o['key'])
        items = ', '.join(f"{row['change'].split(': ', 1)[-1]} → {text('decision.' + row['decision'])}" for row in rows[-3:])
        return text('history', n=len(rows), param=o['key'], items=items)

    @staticmethod
    def _metric_name(metric):
        if metric in coach.SYMPTOMS:
            name = text(f'title.{metric}', corners='').rstrip(' ·')
            return name[:1].lower() + name[1:]
        return text(f'metric.{metric}')

    # -- driver feedback ------------------------------------------------------------------------
    def _entry_label(self, entry):
        parts = [text(f"fb.{entry['symptom']}")]
        if entry['phase'] != 'any':
            parts.append(text(f"fbphase.{entry['phase']}").lower())
        parts.append(' '.join(entry['corners']) or text('fb_all'))
        return ' · '.join(parts)

    def _render_feedback(self):
        self._fb_list.clear()
        for rel in self.relations:
            status = rel['status']
            where = rel['seen'] if status == 'agrees' else rel['opposite']
            places = ', '.join(text('rel.share', corner=cid, share=round(v * 100)) for cid, v in where.items())
            self._fb_list.addItem(f"{self._entry_label(rel['entry'])} → {text(f'rel.{status}', where=places)}")
        if not self.relations:
            self._fb_list.addItem(text('fb_none'))

    def add_feedback(self):
        if not self.result:
            return
        corners = self._fb_corners.text().replace(',', ' ').split()
        entry = {'symptom': self._fb_symptom.currentData(), 'phase': self._fb_phase.currentData(), 'corners': corners}
        if self._save_feedback(self.feedback + [entry]):
            self._fb_corners.clear()

    def remove_feedback(self):
        row = self._fb_list.currentRow()
        if self.result and 0 <= row < len(self.feedback):
            self._save_feedback(self.feedback[:row] + self.feedback[row + 1:])

    _base_segment = False

    def _from_segment(self):
        from stintoryx.telemetry.race_segments import is_segment
        return any(is_segment(p) for p in self._paths)

    def _save_feedback(self, entries):
        if self._from_segment():            # SEGMENT-01: the temporary copy is deleted; nothing is stored for it
            self._fb_status.setText(text('segment_not_saved'))
            return False
        try:
            self.feedback = coach.save_feedback(self.result['file_sha256'], entries, self.result['file'],
                                                self._feedback_path)
        except (OSError, ValueError):
            self._fb_status.setText(text('fb_save_failed'))
            return False
        self._fb_status.setText(text('fb_saved'))
        row = self._list.currentRow()
        self.render()                       # remarks re-rank findings instantly; no re-analysis
        if 0 <= row < self._list.count():
            self._list.setCurrentRow(row)
        return True

    # -- learning loop ------------------------------------------------------------------------
    def _current_rec(self):
        row = self._list.currentRow()
        return self.recs[row] if 0 <= row < len(self.recs) else None

    def set_base(self):
        rec = self._current_rec()
        if not self.result or not rec or not rec['test']:
            return
        self._base = (self.result, rec['test'], self._title(rec), rec, list(self.feedback))
        self._base_segment = self._from_segment()
        test = rec['test']
        self._base_label.setText(text('base_line', file=self.result['file'], metric=self._metric_name(test['metric']),
                                      corner=test.get('corner') or '—'))
        self._comparison = None
        self._compare_label.setText('')
        self._sync_buttons()

    def compare_with_base(self):
        if not self._base or not self.result:
            return
        base, test, _title, _rec, base_feedback = self._base
        out = coach.compare(base, self.result, {'corner': test.get('corner'), 'metric': test['metric']})
        out['feedback'] = {'base': base_feedback, 'candidate': list(self.feedback)}
        self._comparison = out
        if not out['comparable']:
            self._compare_label.setText(text('not_comparable', reasons=', '.join(text(f'why.{r}') for r in out['reasons'])))
        else:
            tgt = out.get('target') or {}
            self._compare_label.setText(text(
                'compare_detail', verdict=text(f"verdict.{out['verdict']}"),
                median=_signed(out['race']['median_delta_s']), spread=_signed(out['race']['spread_delta_s']),
                best=_signed(out['qualifying']['best_delta_s']), metric=self._metric_name(test['metric']),
                corner=test.get('corner') or '—', base=_fmt(tgt.get('base')), cand=_fmt(tgt.get('candidate')),
                noise=_fmt(tgt.get('noise'))) + self._feedback_compare(base_feedback))
        self._sync_buttons()

    def _feedback_compare(self, base_feedback):
        if not base_feedback and not self.feedback:
            return ''
        names = lambda entries: ', '.join(self._entry_label(e) for e in entries) or '—'
        return text('fb_compare', a=names(base_feedback), b=names(self.feedback))

    def record(self):
        from stintoryx.setups.race_engineer import record_measured_trial, record_trial
        if not self._comparison or not self._comparison['comparable']:
            return
        if self._from_segment() or self._base_segment:     # SEGMENT-01: base or candidate is a temporary copy
            self._compare_label.setText(text('segment_not_saved'))
            return
        base, test, title, rec, _base_feedback = self._base
        decision = self._decision.currentData()
        result_text = self._compare_label.text()[:1000]
        evidence = {'comparison': self._comparison, 'finding': rec['finding'], 'corners': rec['corners'],
                    'profile': self.profile, 'base_file': base['file'], 'candidate_file': self.result['file']}
        try:
            if test['kind'] == 'setup':
                setups = self._get_setups()
                if None in setups:
                    self._record_status.setText(text('setup_trial_needs'))
                    return
                record_trial(setups[0], setups[1], title[:1000], result_text, decision, self._journal_path,
                             evidence=evidence)
            else:
                change = '; '.join(text(f"advice.{a['advice']}", target=_fmt(a.get('target'), 1),
                                        current=_fmt(a.get('current'), 1), delta=_fmt(abs(a.get('delta') or 0), 1),
                                        corner=a.get('corner', '')) for a in rec['driving'])[:1000]
                record_measured_trial(base['file'], base['file_sha256'], self.result['file'],
                                      self.result['file_sha256'], change, title[:1000], result_text, decision,
                                      evidence, self._journal_path)
        except (ValueError, OSError) as exc:
            self._record_status.setText(text('record_failed', reason=str(exc)[:200]))
            return
        self._record_status.setText(text('recorded'))
        if self._on_recorded:
            self._on_recorded()

    # -- profile / setup ------------------------------------------------------------------------
    def _edit_profile(self):
        base = self._get_setups()[0]
        report = self.result or {}
        linked = self.setup_link(report.get('file_sha256')) if base and report and self.setup_link else {}
        context = {'car': base.car, 'circuit': base.track_identity[0]} if base else {}
        if (linked or {}).get('telemetry') == 'compatible':
            context['car_class'] = (report.get('identity') or {}).get('car_class')
        dialog = ProfileDialog(self.profile, self, context=context)
        if dialog.exec() == QDialog.Accepted:
            self.apply_profile(dialog.profile())

    def apply_profile(self, profile):
        try:
            self.profile = coach.save_profile(profile, self._profile_path)
        except (OSError, ValueError):
            self._status.setText(text('profile_failed'))
            return
        self._status.setText(text('profile_saved'))
        if self._paths:
            self.analyze_paths(self._paths, origin=self._origin)

    def _link_setup(self):
        self._choose_setup()
        self.refresh_setup()

    def _sync_buttons(self):
        rec = self._current_rec()
        self._btn_base.setEnabled(bool(self.result and rec and rec['test']))
        self._btn_compare.setEnabled(bool(self._base and self.result and self._base[0] is not self.result))
        self._btn_record.setEnabled(bool(self._comparison and self._comparison['comparable']))
        self._btn_fb_add.setEnabled(bool(self.result))
        self._btn_fb_remove.setEnabled(bool(self.result and self.feedback))
        self._fb_phase.setEnabled(self._fb_symptom.currentData() in ('understeer', 'oversteer'))


def _known_reasons():
    from stintoryx.ui.widgets.race_coach_texts import TEXTS
    return {k for k in TEXTS['es-ES'] if k.startswith('reason.')}

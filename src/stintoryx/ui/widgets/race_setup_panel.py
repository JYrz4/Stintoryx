"""Explicit session/SVM association and descriptive comparison, never advice."""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QFormLayout, QComboBox,
    QCheckBox, QLineEdit, QPushButton, QTableWidgetItem, QScrollArea, QLayout)
from stintoryx.setups.race_engineer import compare_setups
from stintoryx.sessions import HistoryError, SetupTrial, new_id
from stintoryx.setups.trial_evidence import assess_trial
from stintoryx.ui.i18n import tr
from stintoryx.ui.widgets.race_history_panel import text_label, read_only_table


class RaceSetupPanel(QWidget):
    saved = Signal()    # ARCH-FIX-03: a comparison was written to the single journal

    def __init__(self, store, get_setups, parent=None, show_saved=True):
        super().__init__(parent)
        self.store, self.get_setups = store, get_setups
        self._evidence = None
        root = QVBoxLayout(self)
        scroll = QScrollArea(); scroll.setWidgetResizable(True)
        content = QWidget();content.setObjectName('StintoryxScrollContent')
        scroll.viewport().setObjectName('StintoryxScrollViewport');scroll.setWidget(content)
        content.setAutoFillBackground(False);root.addWidget(scroll)
        area = QVBoxLayout(content);area.setSizeConstraint(QLayout.SetMinimumSize)
        area.addWidget(text_label(tr('race_setup.notice')))
        form = QFormLayout();form.setRowWrapPolicy(QFormLayout.WrapAllRows)
        self._base, self._candidate = QComboBox(), QComboBox()
        for box, key in ((self._base,'base'),(self._candidate,'candidate')):
            box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            box.setMinimumContentsLength(12)
            form.addRow(tr(f'race_setup.{key}'), box)
            box.currentIndexChanged.connect(self._invalidate)
        area.addLayout(form)
        self._association = QCheckBox(tr('race_setup.confirm_association'))
        self._conditions = QCheckBox(tr('race_setup.confirm_conditions'))
        for box,key in ((self._association,'association'),(self._conditions,'conditions')):
            area.addWidget(text_label(tr(f'race_setup.{key}')))
            box.toggled.connect(self._invalidate); area.addWidget(box)
        self._symptom, self._feedback = QLineEdit(), QLineEdit()
        for field,key in ((self._symptom,'symptom'),(self._feedback,'result')):
            field.setMaxLength(1000);field.setPlaceholderText(tr(f'race.{key}'))
            field.setAccessibleName(tr(f'race.{key}'));field.textChanged.connect(self._invalidate)
            area.addWidget(field)
        self._decision = QComboBox()
        for key in ('undecided','keep','revert'): self._decision.addItem(tr(f'race_setup.{key}'),key)
        self._decision.currentIndexChanged.connect(self._invalidate)
        area.addWidget(self._decision)
        calculate = QPushButton(tr('race_setup.evaluate')); calculate.clicked.connect(self.evaluate)
        area.addWidget(calculate)
        self._status = text_label();area.addWidget(self._status)
        self._save = QPushButton(tr('race_setup.save'));self._save.setEnabled(False)
        self._save.clicked.connect(self.save);area.addWidget(self._save)
        heading = text_label(tr('race_setup.saved_heading'))
        area.addWidget(heading)
        self._trials = read_only_table(('race.change','race.symptom','race.result','race.decision'))
        area.addWidget(self._trials)
        # ARCH-FIX-03: inside the Diary the single journal list shows these rows; the own list stays for other hosts
        heading.setVisible(show_saved);self._trials.setVisible(show_saved)
        refresh = QPushButton(tr('race_history.refresh'));refresh.clicked.connect(self.refresh)
        area.addWidget(refresh)
        self.refresh()

    def _invalidate(self, *_):
        self._evidence = None
        if hasattr(self,'_save'): self._save.setEnabled(False)
        if hasattr(self,'_status'): self._status.setText(tr('race_setup.pending'))

    def showEvent(self, event):
        self._association.setChecked(False)
        self._conditions.setChecked(False)
        self.refresh()
        super().showEvent(event)

    def refresh(self, *_):
        self._invalidate()
        self._trials.setRowCount(0)
        try:
            sessions = self.store.list_sessions(limit=500)
            for box in (self._base,self._candidate):
                selected = box.currentData();box.blockSignals(True);box.clear()
                for s in sessions:
                    box.addItem(' | '.join((s.started_at or '—',s.car.label or '—',s.track.label or '—')),s.session_id)
                index = box.findData(selected)
                if index >= 0: box.setCurrentIndex(index)
                box.blockSignals(False)
            order = {s.session_id: i for i,s in enumerate(sessions)}
            rows = sorted((t for t in self.store.list_all_trials() if t.session_id in order),
                          key=lambda t: order[t.session_id])
            self._trials.setRowCount(min(200,len(rows)))
            for row,trial in enumerate(rows[:200]):
                for col,value in enumerate((', '.join(trial.changed_internal_keys),trial.symptom,
                                            trial.result,tr(f'race_setup.{trial.decision}'))):
                    self._trials.setItem(row,col,QTableWidgetItem(value))
        except HistoryError:
            self._status.setText(tr('race_history.error'))

    def _compute(self):
        self._evidence = None;self._save.setEnabled(False)
        base_svm, candidate_svm = self.get_setups()
        if base_svm is None or candidate_svm is None or not self._association.isChecked():
            raise ValueError('Association required')
        base = self.store.get_session(self._base.currentData())
        candidate = self.store.get_session(self._candidate.currentData())
        if base is None or candidate is None: raise ValueError('Sessions required')
        for session, setup in ((base,base_svm),(candidate,candidate_svm)):
            if not session.car.label or session.car.label.casefold() != setup.car.casefold():
                raise ValueError('Car does not match setup')
            track, origin = setup.track_identity
            if origin in ('internal','user') and (not session.track.label or session.track.label.casefold() != track.casefold()):
                raise ValueError('Track does not match setup')
        changes = compare_setups(base_svm,candidate_svm)
        if any(a is None or b is None for a,b in changes): raise ValueError('Incomplete parameter pair')
        trial = SetupTrial(new_id(),candidate.session_id,
            tuple(f'{a.section}.{a.key}' for a,b in changes),True,
            self._symptom.text(),self._feedback.text(),self._decision.currentData())
        result = assess_trial(trial,base,candidate,self.store.list_laps(base.session_id),
            self.store.list_laps(candidate.session_id),conditions_comparable=self._conditions.isChecked())
        self._evidence = result
        if result.comparison_available:
            percent = '—' if result.median_delta_percent is None else f'{result.median_delta_percent:.3f}'
            self._status.setText(tr('race_setup.result').format(delta=f'{result.median_delta_seconds:.3f}',percent=percent)
                + '\n' + tr('race_setup.cautions'))
            self._save.setEnabled(True)
        else:
            self._status.setText(tr('race_setup.blocked'))
        return result,base,base_svm,candidate_svm

    def evaluate(self):
        try: self._compute()
        except (HistoryError,ValueError,TypeError):
            self._status.setText(tr('race_setup.invalid'))

    def save(self):
        try:
            result,base,a,b = self._compute()  # Recheck current files/inputs; never save a stale preview.
            if not result.comparison_available: return
            self.store.add_comparison(result.trial,base.session_id,a.digest,b.digest)
            self.refresh();self._status.setText(tr('race_setup.saved'));self.saved.emit()
        except (HistoryError,ValueError,TypeError):
            self._save.setEnabled(False)
            self._status.setText(tr('race_history.error'))

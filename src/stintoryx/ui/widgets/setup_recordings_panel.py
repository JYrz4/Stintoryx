"""COACH-SETUP-LINK-01: Entrenador > recordings of the Base setup. The associations are stintoryx.setups.setup_recordings (over
stintoryx.setups.race_setup_memory.associate); the driver's corrections use the History memory (race_setup_memory.save_correction).
The survey of every recording against every .svm runs off the Qt thread; a late answer for an older context is dropped."""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QLabel, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from stintoryx.setups import setup_recordings as sr
from stintoryx.ui.widgets.performance_coach_texts import text
from stintoryx.ui.widgets.race_history_panel import text_label

_SHOWN_DIFFS = 12


class _Relay(QObject):
    done = Signal(int, object)


def _survey_reader(parent):
    """WINDOWS-APP-02: sr.survey in a helper process (the existing reader), so it never holds the Qt thread's GIL."""
    from stintoryx.ui.widgets.race_catalog_worker import CatalogReader

    class SurveyReader(CatalogReader):
        MODULE = 'stintoryx.setups.setup_recordings'
        BASE_TIMEOUT_MS = 60000
        PER_ITEM_TIMEOUT_MS = 0
    return SurveyReader(parent)


class SetupRecordingsBox(QWidget):
    open_recording = Signal(str)       # recording path -> Telemetría (the host's existing navigation)
    open_diagnosis = Signal(str)       # recording path -> Ingeniero > Diagnóstico
    open_history = Signal(str)         # recording SHA-256 -> this Coach's history, when it has eligible laps
    open_catalog = Signal(str)         # recording SHA-256 -> the product's History catalogue
    open_setup = Signal()              # no Base: Setup page
    models_changed = Signal(object)    # {identity key: (car id, source)} once the survey knows the car models
    base_context = Signal(object)      # RACE-CONTEXT-03: [(identity key, session type, eligible laps, sha)] of the Base, newest first

    def __init__(self, parent=None):
        super().__init__(parent)
        self.base, self.setups, self.memory_path, self.saved_at = None, [], None, {}
        self.sessions, self.surveyed, self.result, self.rows, self.demo = [], None, None, [], False
        self._index_stamp, self._key, self._generation, self.memory_error = None, None, 0, False
        self._pending = None                       # the recording just declared stays selected once re-surveyed
        self._note, self._busy, self._active_line = '', False, None
        self.focus = None                          # COACH-03: {'keys', 'label'} of another context chosen on purpose
        self._relay = _Relay()
        self._relay.done.connect(self._on_survey)
        self._reader = _survey_reader(self)
        self._reader.finished.connect(self._on_reader)
        self._reader.failed.connect(self._on_reader_failed)
        self._requests = {}                        # reader request id -> (generation, inputs for the thread fallback)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        title = QLabel(text('link.heading'))
        title.setObjectName('RaceCoachTitle')
        root.addWidget(title)
        self._title = title
        self._head = text_label('')
        root.addWidget(self._head)
        row = QHBoxLayout()
        self._scope = QComboBox()
        self._scope.setAccessibleName(text('link.scope'))
        for s in sr.SCOPES:
            self._scope.addItem(text(f'link.scope.{s}'), s)
        self._scope.setCurrentIndex(1)
        self._kind = QComboBox()
        self._kind.setAccessibleName(text('type'))
        self._kind.addItem(text('link.kind.all'), None)
        for t in ('Practice', 'Qualify', 'Race'):
            self._kind.addItem(text(f'type.{t}'), t)
        self._btn_setup = QPushButton(text('link.go_setup'))
        self._btn_setup.clicked.connect(self.open_setup)
        self._kind_label = QLabel(text('type'))
        for wdg in (QLabel(text('link.scope')), self._scope, self._kind_label, self._kind, self._btn_setup):
            row.addWidget(wdg)
        row.addStretch(1)
        root.addLayout(row)
        self._scope.currentIndexChanged.connect(lambda _i: self.render())
        self._kind.currentIndexChanged.connect(lambda _i: self.render())
        self._filters = text_label('')
        root.addWidget(self._filters)
        cols = ('date', 'type', 'circuit', 'entry', 'assoc', 'diffs', 'laps', 'analyses')
        self._table = QTableWidget(0, len(cols))
        self._table.setHorizontalHeaderLabels([text(f'link.col.{c}') for c in cols])
        self._table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SingleSelection)
        self._table.verticalHeader().hide()
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self._table.horizontalHeader().setStretchLastSection(True)   # RACE-CONTEXT-03: no dead width after the columns
        self._table.setWordWrap(False)
        self._cols = cols
        self._table.itemSelectionChanged.connect(self._show_row)
        self._table.cellDoubleClicked.connect(lambda r, _c: self._emit(self.open_recording, r))
        root.addWidget(self._table)
        # RACE-CONTEXT-03: under the full-width table, the chosen recording's detail and, on its right, its actions
        below = QHBoxLayout()
        self._detail = text_label('')
        self._detail.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        below.addWidget(self._detail, 1)
        side_box = QVBoxLayout()
        below.addLayout(side_box)
        root.addLayout(below)
        self._btn_open = QPushButton(text('link.open'))
        self._btn_open.clicked.connect(lambda: self._emit(self.open_recording))
        self._btn_diag = QPushButton(text('link.diagnosis'))
        self._btn_diag.clicked.connect(lambda: self._emit(self.open_diagnosis))
        self._btn_hist = QPushButton(text('link.history'))
        self._btn_hist.clicked.connect(lambda: self._emit(self.open_history, key='sha'))
        self._btn_catalog = QPushButton(text('link.catalog'))
        self._btn_catalog.clicked.connect(lambda: self._emit(self.open_catalog, key='sha'))
        self._btn_declare = QPushButton(text('link.declare'))
        self._btn_declare.clicked.connect(lambda: self.declare(True))
        self._btn_auto = QPushButton(text('link.auto'))
        self._btn_auto.clicked.connect(lambda: self.declare(False))
        self._buttons = (self._btn_open, self._btn_diag, self._btn_hist, self._btn_catalog,
                         self._btn_declare, self._btn_auto)
        for b in self._buttons:
            side_box.addWidget(b)
        side_box.addStretch(1)
        self._status = text_label('')
        root.addWidget(self._status)
        self.render()

    # -- inputs from the host ---------------------------------------------------------------------------------------
    def set_index(self, index, stamp, demo):
        if stamp != self._index_stamp:
            self._index_stamp, self.sessions = stamp, sr.catalogue(index)
        self.demo = bool(demo)
        self.refresh()

    def set_setup(self, base, setups, memory_path, saved_at=None):
        changed = (getattr(base, 'digest', None), getattr(base, 'track_identity', None)) != \
            (getattr(self.base, 'digest', None), getattr(self.base, 'track_identity', None))
        self.base, self.setups = base, list(setups or ())
        self.memory_path, self.saved_at = (Path(memory_path) if memory_path else None), dict(saved_at or {})
        if changed:
            self._table.clearSelection()           # never a row of the previous Base
            self._pending, self._note = None, ''
        self.refresh()
        if changed and (self.surveyed is not None or self.base is None):
            self._emit_context()                   # same folder: no new survey, but a new Base to follow

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()                             # a correction saved in History since: re-surveyed

    # -- survey (off the Qt thread) ---------------------------------------------------------------------------------
    def _corrections(self):
        from stintoryx.setups.race_setup_memory import load_memory
        if self.memory_path is None:
            return {}, None
        try:
            st = self.memory_path.stat()
            stamp = (st.st_size, st.st_mtime_ns)
        except OSError:
            stamp = None
        memory, error = load_memory(self.memory_path)
        self.memory_error = bool(error)
        return memory['corrections'], stamp

    def refresh(self):
        """Re-survey only when the catalogue, the .svm files or the driver's corrections changed."""
        if self.base is None or self.demo or not self.sessions:
            self.render()
            return
        corrections, stamp = self._corrections()
        setups = list(self.setups or [self.base])
        if all(s.digest != self.base.digest for s in setups):
            setups.append(self.base)               # a Base chosen outside the folder is still one of the candidates
        key = (self._index_stamp, tuple(sorted(s.digest for s in setups)), stamp)
        if key == self._key and (self.surveyed is not None or self._busy):
            self.render()                          # up to date, or its survey is already running
            return
        self._key, self.surveyed, self._busy = key, None, True   # never the previous context meanwhile
        self._generation += 1
        generation, sessions = self._generation, list(self.sessions)
        self._status.setText(text('link.surveying', n=len(sessions)))

        payload = {'sessions': sessions, 'setups': [sr.setup_to_json(x) for x in setups], 'corrections': corrections}
        rid = self._reader.start(payload)          # a newer survey kills the older helper first
        self._requests = {rid: (generation, sessions, setups, corrections)}

    def _on_reader(self, rid, items):
        generation = self._requests.pop(rid, (None,))[0]
        result = next((i.get('survey') for i in items if i.get('type') == 'result'), None)
        if generation is not None:
            self._on_survey(generation, result)

    def _on_reader_failed(self, rid, _reason):
        """The helper could not run (or timed out): the same survey in a thread, as before WINDOWS-APP-02."""
        job = self._requests.pop(rid, None)
        if job is None:
            return
        generation, sessions, setups, corrections = job

        def work():
            try:
                result = sr.survey(sessions, setups, corrections)
            except Exception:                       # never a half survey on screen
                result = None
            self._relay.done.emit(generation, result)
        threading.Thread(target=work, name='stintoryx-setup-recordings', daemon=True).start()

    def shutdown(self):
        self._requests = {}
        self._reader.cancel(silent=True)

    def _on_survey(self, generation, result):
        if generation != self._generation:
            return                                 # an older context answered late
        self.surveyed, self._busy = result, False
        self._status.setText(self._note if result is not None else text('link.survey_failed'))
        if result is not None:
            self.models_changed.emit(sr.identity_models(self.sessions, result))
        self.render()
        self._emit_context()

    def _emit_context(self):
        """RACE-CONTEXT-03: the Coach's history follows the Base (its car on its circuit, newest first) unless the driver
        deliberately looks elsewhere; empty without a Base, in DEMO or before the survey."""
        found = []
        if self.base is not None and self.surveyed is not None and not self.demo:
            for r in sr.link(self.base, self.sessions, self.surveyed, 'circuit')['rows']:
                found.append((r['identity'], r['type'], r['avail']['eligible'], r['sha']))
        self.base_context.emit(found)

    def set_embedded(self):
        """COACH-03: inside the Coach's Recordings section its tab names it and every session type is listed (the
        type column says it); the Coach's own session selector is for its history."""
        self._title.hide()
        self._kind.setCurrentIndex(0)
        self._kind.hide()
        self._kind_label.hide()

    def set_focus(self, keys, label=''):
        """COACH-03: the Coach's context when it is not the Base's (None: back to the Base's recordings)."""
        focus = None if not keys else {'keys': set(keys), 'label': label}
        if focus != self.focus:
            self.focus = focus
            self._table.clearSelection()
            self.render()

    def recording_model(self, path):
        """RACE-CONTEXT-03: (car id, source) of a catalogue recording by its setup space (survey), else None."""
        if self.surveyed is None or not path:
            return None
        key = Path(path).as_posix().casefold()
        s = next((x for x in self.sessions if Path(x.get('file_path') or '').as_posix().casefold() == key), None)
        m = self.surveyed['spaces'].get(((s or {}).get('car_setup') or {}).get('space'))
        return (m['car'], m['source']) if m else None

    def base_model(self):
        """(car id, source) of the Base: credited by its recordings (measured / declared / probable), else the model
        its own VehicleClassSetting names ('svm', DECLARED by the file); None when the file names no known model."""
        from stintoryx.core.race_identity import svm_car
        res = self.result
        if res and res.get('model') and res.get('model_source'):
            return res['model'], res['model_source']
        cid = svm_car(self.base.car) if self.base is not None else None
        return (cid, 'svm') if cid else None

    # -- view -----------------------------------------------------------------------------------------------------------
    def render(self):
        keep = self._selected_sha() or self._pending
        self.result, self.rows = None, []
        self._table.setRowCount(0)
        self._btn_setup.setVisible(self.base is None)
        self._scope.setEnabled(self.focus is None)
        if self.demo:
            self._head.setText(text('link.demo'))
        elif self.focus is not None and self.sessions:
            # COACH-03: another car or circuit chosen on purpose: its recordings, never associated to the Base here
            found = sr.focus_rows(self.sessions, self.focus['keys'], self.surveyed, self.base, self._kind.currentData())
            self.result = dict(found, scope='focus', kind=self._kind.currentData(), other_circuits={}, model=None,
                               model_source=None)
            self.rows = self.result['rows']
            self._head.setText(text('link.focus', label=self.focus['label'],
                                    base=self.base.name if self.base is not None else text('link.no_base_short')))
            self._fill()
        elif self.base is None:
            self._head.setText(text('link.no_base'))
        elif not self.sessions:
            self._head.setText(text('no_index'))
        elif self.surveyed is None:
            self._head.setText(text('link.base', **self._base_fields(None)))
        else:
            self.result = sr.link(self.base, self.sessions, self.surveyed, self._scope.currentData(),
                                  self._kind.currentData(), self.saved_at)
            self.rows = self.result['rows']
            self._head.setText(text('link.base', **self._base_fields(self.result)))
            self._fill()
        src = (self.result or {}).get('model_source')
        self._head.setToolTip(text(f'link.msrc.{src}') if self.result and src else
                              text('link.msrc.none') if self.result else '')
        lines = self._filter_text()
        # RACE-CONTEXT-03: the combo boxes already say which filters are on; the full sentence stays in the tooltip
        self._filters.setText('\n'.join(line for line in lines.split('\n') if line != self._active_line))
        self._filters.setToolTip(lines)
        self._fit_table()
        row = next((k for k, r in enumerate(self.rows) if r['sha'] == keep), None)
        if row is not None:
            self._table.selectRow(row)
            self._pending = None
        self._show_row()

    def _base_fields(self, result):
        b = self.base
        cid = (result or {}).get('model')
        model = sr.model_name(cid) or text('link.model_unknown')
        src = (result or {}).get('model_source')
        track, source = b.track_identity if b.track_identity else ('', 'unknown')
        return {'name': b.name, 'model': model, 'model_src': text(f'link.tag.{src}') if src else text('link.tag.none'),
                'track': track or text('link.no_track'), 'track_src': text(f'link.tsrc.{source}')}

    def _fit_table(self):
        """RACE-CONTEXT-03: as tall as its rows (no empty block under three recordings), within bounds; one circuit -> no
        repeated circuit column (the head and the filters already say it)."""
        circuits = {(r['circuit'], r['layout']) for r in self.rows}
        self._table.setColumnHidden(self._cols.index('circuit'), len(circuits) == 1)
        rows = self._table.verticalHeader()
        h = self._table.horizontalHeader().height() + sum(rows.sectionSize(r) for r in range(self._table.rowCount()))
        self._table.setFixedHeight(max(150, min(420, h + 2 * self._table.frameWidth() + 18)))

    def _fill(self):
        self._table.setRowCount(len(self.rows))
        for r, row in enumerate(self.rows):
            a = row['avail']
            cells = (row['date'][:16].replace('T', ' ').replace('_', ':'), text(f"type.{row['type']}")
                     if row['type'] in ('Practice', 'Qualify', 'Race') else (row['type'] or '—'),
                     row['circuit'] if row['layout'] in ('', row['circuit']) else f"{row['circuit']} · {row['layout']}",
                     f"{row['car_name']} [{row['car_class']}]", self._relation_cell(row),
                     '—' if row['n_diffs'] is None else str(row['n_diffs']),
                     text('link.laps', c=a['complete'], e=a['eligible'], p=a['partial']), self._avail_cell(a))
            for c, value in enumerate(cells):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                self._table.setItem(r, c, item)

    @staticmethod
    def _relation_cell(row):
        cell = text(f"link.rel.{row['relation']}")
        if row['relation'] == 'other':
            cell += f": {row['other']}"
        return cell + (' ⚑' if row['changed'] else '')

    @staticmethod
    def _avail_cell(a):
        parts = [text(f"link.a.coach.{a['coach']}"), text(f"link.a.diag.{a['diagnosis']}")]
        if a['telemetry'] != 'ok':
            parts.append(text('link.a.missing'))
        return ' · '.join(parts)

    def _filter_text(self):
        if self.result is None:
            return ''
        res, lines = self.result, []
        n = sr.counts(res)
        scope = res['scope']
        lines.append(text('link.counts', n=len(res['rows']), rows=', '.join(
            f"{v} {text('link.rel.' + k).lower()}" for k, v in n.most_common()) or '—'))
        kind = self._kind.currentData()
        self._active_line = text('link.active', scope=text(f'link.scope.{scope}'),
                                 kind=text(f'type.{kind}') if kind else text('link.kind.all'))
        lines.append(self._active_line)
        if self._scope.currentData() == 'circuit' and scope == 'car':
            lines.append(text('link.no_circuit_filter'))
        if res['other_circuits']:
            lines.append(text('link.other_circuits', rows=', '.join(f'{c} ({k})' for c, k in
                                                                     res['other_circuits'].most_common(4))))
        if res['excluded'].get('type'):
            lines.append(text('link.other_types', n=res['excluded']['type']))
        if res['excluded'].get('no_setup'):
            lines.append(text('link.no_setup', n=res['excluded']['no_setup']))
        if res['excluded'].get('model_unknown'):
            lines.append(text('link.model_unidentified', n=res['excluded']['model_unknown']))
        if not res['rows']:
            lines.append(text('link.empty'))
        if self.memory_error:
            lines.append(text('link.memory_error'))
        return '\n'.join(lines)

    def _selected_sha(self):
        row = self._row()
        return row['sha'] if row else None

    def _row(self, r=None):
        if r is None:
            rows = sorted({i.row() for i in self._table.selectedIndexes()})
            r = rows[0] if rows else None
        return self.rows[r] if r is not None and 0 <= r < len(self.rows) else None

    def _show_row(self):
        row = self._row()
        for b in self._buttons:
            b.setEnabled(False)
        if row is None:
            self._detail.setText(text('link.pick') if self.rows else '')
            return
        a = row['avail']
        self._btn_open.setEnabled(a['telemetry'] == 'ok')
        self._btn_diag.setEnabled(a['telemetry'] == 'ok' and a['diagnosis'] != 'none')
        self._btn_hist.setEnabled(a['coach'] != 'none')
        self._btn_catalog.setEnabled(bool(row.get('sha')))
        can_write = self.memory_path is not None and not self.memory_error
        self._btn_declare.setEnabled(can_write and row['diffs'] is not None and row['relation'] != 'declared')
        self._btn_auto.setEnabled(can_write and row['source'] == 'manual')
        self._detail.setText('\n'.join(self.detail_lines(row)))

    def detail_lines(self, row):
        a = row['avail']
        lines = [text('link.d.head', file=row['file'], car=row['car_name'], cls=row['car_class'],
                      circuit=row['circuit'], layout=row['layout'])]
        if row['model_source']:
            lines.append(text('link.d.model', model=sr.model_name(self.result['model']),
                              src=text(f"link.msrc.{row['model_source']}")))
        if row['unidentified']:
            lines.append(text('link.d.unidentified'))
        rel = row['relation']
        lines.append(text(f'link.d.{rel}', n=row['n_diffs'], other=row['other'], rivals=', '.join(row['rivals']) or '—',
                          name=self.base.name if self.base is not None else '—'))
        if row['diffs']:
            shown = '; '.join(f'{k}: {svm} → {rec}' for k, svm, rec in row['diffs'][:_SHOWN_DIFFS])
            more = row['n_diffs'] - min(len(row['diffs']), _SHOWN_DIFFS)
            lines.append(text('link.d.diffs', rows=shown) + (text('link.d.more', n=more) if more > 0 else ''))
        if row['n_stint']:
            lines.append(text('link.d.stint', n=row['n_stint']))
        if row['changed']:
            lines.append(text('link.d.changed', what=', '.join(text(f'link.ch.{c}') for c in row['changed'])))
        if row['saved_after']:
            lines.append(text('link.d.saved_after'))
        lines.append(text('link.d.laps', c=a['complete'], e=a['eligible'], p=a['partial']))
        lines.append(text(f"link.d.coach.{a['coach']}", min=3))
        lines.append(text(f"link.d.diag.{a['diagnosis']}"))
        if a['restart']:
            lines.append(text('link.d.restart'))
        lines.append(text('link.d.telemetry.' + a['telemetry']))
        return lines

    def _emit(self, signal, r=None, key='path'):
        row = self._row(r)
        if row and row.get(key):
            signal.emit(row[key])

    def declare(self, used):
        """The driver says this recording used the Base (True), or gives it back to the automatic match (False).
        The History memory is the only place this is written (race_setup_memory.save_correction)."""
        from stintoryx.setups.race_setup_memory import save_correction
        row = self._row()
        if row is None or self.memory_path is None or self.memory_error:
            return False
        try:
            save_correction(row['sha'], self.base if used else None, self.memory_path)
        except (OSError, ValueError):
            self._status.setText(text('link.not_saved'))
            return False
        self._pending, self._note = row['sha'], text('link.saved_declared' if used else 'link.saved_auto', file=row['file'])
        self.refresh()
        return True

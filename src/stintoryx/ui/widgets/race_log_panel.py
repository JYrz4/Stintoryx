"""RACE-LOG-01: Historial > Registros. Races saved during authorized live sessions, reviewed in a separate process."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPushButton, QSplitter,
                               QTableWidget, QTableWidgetItem, QTextBrowser, QVBoxLayout, QWidget)

from stintoryx.live import race_log
from stintoryx.ui.widgets.race_catalog_worker import CatalogReader
from stintoryx.ui.widgets.race_history_panel import text_label
from stintoryx.ui.widgets.race_live_texts import text
from stintoryx.ui.widgets.race_stint_texts import lap_time

_COLS = ('date', 'track', 'session', 'car', 'laps', 'place', 'stops', 'state')


class LogReader(CatalogReader):
    MODULE = 'stintoryx.live.race_log'
    BASE_TIMEOUT_MS = 60000
    PER_ITEM_TIMEOUT_MS = 0


def _n(value, fmt='{}'):
    return '—' if value is None else fmt.format(value)


def _state(log):
    if log['damaged']:
        return text('racelog.state.damaged')
    return text('racelog.state.gaps', n=log['gaps']) if log['gaps'] else text('racelog.state.ok')


def _check_lines(check):
    if check['status'] != 'checked':
        return [text('racelog.check.none', reason=text(f"racelog.reason.{check['reason']}"))]
    c = check['counts']
    head = 'racelog.check.ok' if check['all_match'] else 'racelog.check.diff'
    lines = [text(head, file=check['file'], cars=check['cars']),
             text('racelog.check.counts', place=f"{c['place'][0]}/{c['place'][1]}", time=f"{c['lap_time'][0]}/{c['lap_time'][1]}",
                  stops=f"{c['stops'][0]}/{c['stops'][1]}")]
    lines += [text('racelog.check.row', field=text(f"racelog.field.{m['field']}"), car=m['car'], lap=m['lap'], log=_n(m['log']),
                   lmu=_n(m['lmu'])) for m in check['mismatches']]
    return lines


def review_text(review):
    lines = [text('racelog.measured')]
    lines += [text('racelog.lap_row', lap=_n(l['lap']), time=lap_time(l['time_s']), p=_n(l['place']), cp=_n(l['class_place']),
                   cn=_n(l['class_cars']), stops=_n(l['stops']), ahead=_n(l['gap_ahead_s'], '{:+.1f}'),
                   behind=_n(l['gap_behind_s'], '{:+.1f}'), fuel=_n(l['fuel_l'], '{:.1f}'), ve=_n(l['ve_pct'], '{:.1f}'),
                   pit=text('racelog.pit') if l['pit'] else '') for l in review['laps']]
    lines += ['', text('racelog.recalculated')]
    lines += [text('racelog.strategy_row', lap=_n(l['lap']), fuel=_n(l['fuel_per_lap'], '{:.2f}'), ve=_n(l['ve_per_lap'], '{:.2f}'),
                   left=_n(l['laps_left']), limit=text(f"limit.{l['limit']}") if l['limit'] else '—',
                   flag=_n(l['laps_to_flag'])) for l in review['laps'] if l['fuel_per_lap'] or l['ve_per_lap']]
    lines += ['', text('racelog.events')]
    lines += [text(f"racelog.ev.{e['event']}", count=e.get('count', '—'), steps=e.get('steps', '—')) for e in review['events']
              if e['event'] != 'FLAG_CHANGE' or (e.get('yellow_state') or 0) > 0] or ['—']
    lines += ['', text('racelog.check')] + _check_lines(review['check'])
    wall = review.get('pitwall')
    if wall is not None:                     # PIT-WALL-02: the Pit Wall replayed over this log (partial: per lap)
        from stintoryx.ui.widgets.race_live_panel import wall_text
        from stintoryx.ui.widgets.race_live_texts import text as live_text
        lines += ['', live_text('wall_replay', n=len(wall['alerts']))]
        lines += [f"{a['level']} {wall_text({'code': a['code'], 'why': [{'data': a['data']}]})}"
                  for a in wall['alerts']] or ['—']
    if review['gaps'] or review['cut'] or review['damaged'] or review['dropped']:
        lines += ['', text('racelog.incomplete', gaps=review['gaps'], dropped=review['dropped'])]
    return '\n'.join(lines)


class RaceLogPanel(QWidget):
    def __init__(self, parent=None, folder=None):
        super().__init__(parent)
        self.lmu_folders, self.folder, self.logs, self.review = None, folder, [], None
        self._reader, self._detail_reader = LogReader(self), LogReader(self)
        self._reader.finished.connect(self._on_logs)
        self._reader.failed.connect(lambda _rid, reason: self._status.setText(text('racelog.failed', reason=reason)))
        self._detail_reader.finished.connect(self._on_review)
        self._detail_reader.failed.connect(lambda _rid, reason: self._detail.setPlainText(text('racelog.failed', reason=reason)))
        root = QVBoxLayout(self)
        title = QLabel(text('racelog.heading'))
        title.setObjectName('SectionHeading')
        root.addWidget(title)
        root.addWidget(text_label(text('racelog.hint')))
        row = QHBoxLayout()
        self._status = text_label('')
        self._btn_reload, self._btn_delete = QPushButton(text('racelog.reload')), QPushButton(text('racelog.delete'))
        self._btn_reload.clicked.connect(self.load)
        self._btn_delete.clicked.connect(lambda: self.delete_selected())
        self._btn_delete.setEnabled(False)
        row.addWidget(self._status, 1)
        row.addWidget(self._btn_reload)
        row.addWidget(self._btn_delete)
        root.addLayout(row)
        split = QSplitter(Qt.Vertical)
        self._table = QTableWidget(0, len(_COLS))
        self._table.setHorizontalHeaderLabels([text(f'racelog.col.{c}') for c in _COLS])
        self._table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SingleSelection)
        self._table.setAccessibleName(text('racelog.heading'))
        self._table.verticalHeader().hide()
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self._table.itemSelectionChanged.connect(self._selected)
        split.addWidget(self._table)
        self._detail = QTextBrowser()
        self._detail.setAccessibleName(text('racelog.detail'))
        split.addWidget(self._detail)
        root.addWidget(split, 1)
        self._loaded_once = False

    def showEvent(self, event):
        super().showEvent(event)
        if not self._loaded_once:                # read when first shown, never at application start
            self._loaded_once = True
            self.load()

    def stop(self):
        self._reader.cancel(silent=True)
        self._detail_reader.cancel(silent=True)

    def load(self):
        self._status.setText(text('racelog.running'))
        self._reader.start({'mode': 'list', 'folder': str(self.folder) if self.folder else None})

    def _on_logs(self, _rid, items):
        data = next((i.get('logs') for i in items if i.get('type') == 'logs'), None)
        if not isinstance(data, dict):
            self._status.setText(text('racelog.failed', reason='read_failed'))
            return
        self.logs = data['logs']
        self._status.setText(text('racelog.loaded', n=len(self.logs), skipped=data['skipped']))
        self._table.setRowCount(len(self.logs))
        for r, log in enumerate(self.logs):
            date = datetime.fromtimestamp(log['started']).strftime('%Y-%m-%d %H:%M') if log['started'] else '—'
            place = text('racelog.place', cp=_n(log['class_place']), cn=_n(log['class_cars']), p=_n(log['place']))
            cells = (date, log['track'] or '—', log['session_kind'] or '—', log['car'] or '—', str(log['laps']), place,
                     _n(log['stops']), _state(log))
            for c, value in enumerate(cells):
                self._table.setItem(r, c, QTableWidgetItem(value))
        self._detail.clear()
        self._btn_delete.setEnabled(False)

    def _results_dir(self):
        try:
            return str(self.lmu_folders.install().folder('results')) if self.lmu_folders is not None else None
        except Exception:
            return None

    def _current(self):
        rows = self._table.selectionModel().selectedRows()
        return self.logs[rows[0].row()] if rows and rows[0].row() < len(self.logs) else None

    def _selected(self):
        log = self._current()
        self._btn_delete.setEnabled(log is not None)
        if log is not None:
            self._detail.setPlainText(text('racelog.running'))
            self._detail_reader.start({'mode': 'review', 'path': log['path'], 'results_dir': self._results_dir()})

    def _on_review(self, _rid, items):
        self.review = next((i.get('review') for i in items if i.get('type') == 'review'), None)
        self._detail.setPlainText(review_text(self.review) if isinstance(self.review, dict) else text('racelog.failed', reason='read_failed'))

    def delete_selected(self, confirm=None):
        log = self._current()
        if log is None:
            return False
        ask = confirm or (lambda: QMessageBox.question(self, text('racelog.delete'), text('racelog.delete_ask', file=log['file']))
                          == QMessageBox.Yes)
        if not ask():
            return False
        try:
            race_log.delete(Path(log['path']), self.folder)
        except (OSError, ValueError):
            self._status.setText(text('racelog.failed', reason='delete_failed'))
            return False
        self.load()
        return True

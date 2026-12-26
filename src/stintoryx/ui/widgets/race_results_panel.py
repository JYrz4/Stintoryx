"""STINT-01: Historial > Resultados. LMU session results (XML) with per-car / track statistics.

stintoryx.sessions.race_results runs in a separate process (ResultsReader, the CatalogReader pattern): async, cancellable,
time-boxed. Files are only read; other drivers' names are shown from the file and never stored by Stintoryx.
"""
from __future__ import annotations

from itertools import islice
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
                               QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QTextBrowser, QVBoxLayout,
                               QWidget)

from stintoryx.sessions.race_results import MAX_FILES
from stintoryx.ui.widgets.race_catalog_worker import CatalogReader
from stintoryx.ui.widgets.race_history_panel import text_label
from stintoryx.ui.widgets.race_stint_texts import lap_time, text


class ResultsReader(CatalogReader):
    MODULE = 'stintoryx.sessions.race_results'
    BASE_TIMEOUT_MS = 60000
    PER_ITEM_TIMEOUT_MS = 30000


_ROW_COLS = ('date', 'track', 'session', 'car', 'class', 'pos', 'laps', 'best', 'median', 'pits', 'finish',
             'contacts')
_STAT_COLS = ('car', 'track', 'session', 'sessions', 'laps', 'best', 'median', 'finished', 'best_class', 'contacts')


def _table(columns):
    table = QTableWidget(0, len(columns))
    table.setHorizontalHeaderLabels([text(f'results.col.{c}') for c in columns])
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.verticalHeader().hide()
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
    table.setSortingEnabled(False)
    return table


def _kind(kind):
    return text(f'results.kind.{kind}') if kind else '—'


class RaceResultsPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.lmu_folders = None
        self.scan_result = None
        self._directory = None
        self._rows = []
        self._reader = ResultsReader(self)
        self._reader.finished.connect(self._on_finished)
        self._reader.failed.connect(lambda _rid, reason: self._status.setText(
            text('failed', reason=text('reason.other', code=reason))))
        self._detail_reader = ResultsReader(self)
        self._detail_reader.finished.connect(self._on_detail)
        self._detail_reader.failed.connect(lambda _rid, reason: self._detail.setPlainText(
            text('failed', reason=text('reason.other', code=reason))))
        root = QVBoxLayout(self)
        title = QLabel(text('results.heading'))
        title.setObjectName('SectionHeading')
        root.addWidget(title)
        root.addWidget(text_label(text('results.hint')))
        row = QHBoxLayout()
        self._status = text_label('')
        self._btn_folder = QPushButton(text('results.folder'))
        self._btn_folder.clicked.connect(self._choose_folder)
        self._btn_reload = QPushButton(text('results.reload'))
        self._btn_reload.clicked.connect(lambda: self.load(self._directory))
        row.addWidget(self._status, 1)
        row.addWidget(QLabel(text('results.filter')))
        self._filter = QComboBox()
        self._filter.addItem(text('results.filter_all'), None)
        for kind in ('Race', 'Qualify', 'Practice', 'Warmup'):
            self._filter.addItem(_kind(kind), kind)
        self._filter.setAccessibleName(text('results.filter'))
        self._filter.currentIndexChanged.connect(lambda *_: self._fill_rows())
        row.addWidget(self._filter)
        row.addWidget(self._btn_reload)
        row.addWidget(self._btn_folder)
        root.addLayout(row)
        split = QSplitter(Qt.Vertical)
        self._sessions = _table(_ROW_COLS)
        self._sessions.setAccessibleName(text('results.heading'))
        self._sessions.itemSelectionChanged.connect(self._selected)
        split.addWidget(self._sessions)
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(QLabel(text('results.stats')))
        self._stats = _table(_STAT_COLS)
        self._stats.setAccessibleName(text('results.stats'))
        lay.addWidget(self._stats)
        split.addWidget(box)
        self._detail = QTextBrowser()
        self._detail.setAccessibleName(text('results.detail'))
        split.addWidget(self._detail)
        root.addWidget(split, 1)
        self._loaded_once = False

    def showEvent(self, event):
        super().showEvent(event)
        if not self._loaded_once:            # read when first shown, never at application start
            self._loaded_once = True
            self.load(None)

    def _default_dir(self):
        folders = self.lmu_folders
        try:
            return folders.install().folder('results') if folders is not None else None
        except Exception:
            return None

    def load(self, directory):
        directory = Path(directory) if directory else self._default_dir()
        if directory is None or not Path(directory).is_dir():
            self._status.setText(text('results.none'))
            return
        self._directory = Path(directory)
        n = sum(1 for _ in islice(self._directory.glob('*.xml'), MAX_FILES))
        self._status.setText(text('results.running', n=n))
        self._reader.start({'mode': 'scan', 'directory': str(self._directory)}, item_count=max(1, n // 100))

    def _choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, text('results.folder'), str(self._directory or ''))
        if folder:
            self.load(folder)

    def stop(self):
        self._reader.cancel(silent=True)
        self._detail_reader.cancel(silent=True)

    def _on_finished(self, _rid, items):
        scan = next((i.get('scan') for i in items if i.get('type') == 'scan'), None)
        if not isinstance(scan, dict):
            self._status.setText(text('failed', reason=text('reason.other', code='read_failed')))
            return
        self.scan_result = scan
        line = text('results.loaded', rows=len(scan['rows']), files=scan['files'])
        if scan['skipped']:
            line += ' ' + text('results.skipped', items=', '.join(
                text(f'results.skip.{k}', n=v) if f'results.skip.{k}' in _known() else f'{v} {k}'
                for k, v in scan['skipped'].items()))
        self._status.setText(line)
        self._fill_rows()
        self._fill_stats()

    def _fill_rows(self):
        scan = self.scan_result
        if not scan:
            return
        kind = self._filter.currentData()
        self._rows = [r for r in scan['rows'] if kind is None or r['kind'] == kind]
        t = self._sessions
        t.setRowCount(len(self._rows))
        for i, r in enumerate(self._rows):
            pos = text('results.pos', pos=r['class_position'], size=r['class_size']) if r['class_position'] else '—'
            cells = (r['time'][:16], r['track'], _kind(r['kind']), r['car'], r['car_class'], pos,
                     str(r['laps_done'] if r['laps_done'] is not None else '—'), lap_time(r['best_lap_s']),
                     lap_time(r['median_lap_s']), str(r['pitstops'] if r['pitstops'] is not None else '—'),
                     r['finish'] or '—', str(r['contacts']))
            for c, v in enumerate(cells):
                t.setItem(i, c, QTableWidgetItem(v))
        self._detail.clear()

    def _fill_stats(self):
        stats = self.scan_result['stats']
        t = self._stats
        t.setRowCount(len(stats))
        for i, s in enumerate(stats):
            cells = (s['car'], s['track'], _kind(s['kind']), str(s['sessions']), str(s['laps']),
                     lap_time(s['best_lap_s']), lap_time(s['median_best_lap_s']),
                     f"{s['finished']} / {s['dnf']}" if s['kind'] == 'Race' else '—',
                     str(s['best_class_position'] or '—'), str(s['contacts']))
            for c, v in enumerate(cells):
                t.setItem(i, c, QTableWidgetItem(v))

    def _selected(self):
        rows = self._sessions.selectionModel().selectedRows() if self._sessions.selectionModel() else []
        if not rows or not self._directory:
            return
        r = self._rows[rows[0].row()]
        self._detail.setPlainText(text('results.running', n=1))
        self._detail_reader.start({'mode': 'detail', 'path': str(self._directory / r['file']),
                                   'session': r['session']})

    def _on_detail(self, _rid, items):
        detail = next((i.get('detail') for i in items if i.get('type') == 'detail'), None)
        if not isinstance(detail, dict) or not detail.get('player'):
            self._detail.setPlainText('—')
            return
        me = detail['player']
        f = lambda v: f'{v:.3f}' if v is not None else '—'
        lines = [text('results.detail')]
        lines += [text('results.lap_row', n=lap['num'], time=lap_time(lap['time_s']), s1=f(lap['s1']), s2=f(lap['s2']),
                       s3=f(lap['s3']), p=lap['position'] or '—') for lap in me['laps']]
        lines += ['', text('results.class')]
        lines += [f"{d['class_position'] or '—'}. {'► ' if d['player'] else ''}{d['name']} · {d['car']} #{d['number']}"
                  f" · {d['laps_done']} · {lap_time(d['best_lap_s'])} · {d['finish']}" for d in detail['class']]
        self._detail.setPlainText('\n'.join(lines))


def _known():
    from stintoryx.ui.widgets.race_stint_texts import TEXTS
    return TEXTS['es-ES']

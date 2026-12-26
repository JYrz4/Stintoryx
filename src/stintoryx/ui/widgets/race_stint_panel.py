"""STINT-01: Telemetría > Stint. Lap-by-lap, wheel-by-wheel evolution of one closed recording.

The data come from stintoryx.telemetry.race_stint, run in a separate read-only process (StintReader, the CatalogReader pattern:
async, cancellable, time-boxed); the Qt thread never opens DuckDB. Double-clicking a lap focuses that lap on the
existing Telemetry timeline (its shared cursor), so no second telemetry viewer is built here.
"""
from __future__ import annotations

from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QLabel, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from stintoryx.telemetry import race_reference_laps as refs
from stintoryx.telemetry import race_stint as rs

SAVED = '__saved_reference__'
from stintoryx.ui.widgets.race_catalog_worker import CatalogReader
from stintoryx.ui.widgets.race_history_panel import text_label
from stintoryx.ui.widgets.race_stint_texts import lap_time, text


class StintReader(CatalogReader):
    MODULE = 'stintoryx.telemetry.race_stint'
    BASE_TIMEOUT_MS = 30000
    PER_ITEM_TIMEOUT_MS = 90000


def _wheels(lap, channel, stat):
    return rs.wheel_value(lap, channel, stat)


def _scalar(lap, channel, stat='avg'):
    data = (lap['channels'].get(channel) or {}).get('values') or []
    return data[0].get(stat) if len(data) == 1 else None


def _spread(lap):
    left, right = rs.wheel_value(lap, 'TyresTempLeft'), rs.wheel_value(lap, 'TyresTempRight')
    if not left or not right:
        return {}
    return {w: round(left[w] - right[w], 2) if left[w] is not None and right[w] is not None else None
            for w in rs.WHEELS}


def _ride_zero(lap):
    data = (lap['channels'].get('RideHeights') or {}).get('values') or []
    return {w: data[k].get('at_or_below_zero') for k, w in enumerate(rs.WHEELS)} if len(data) == 4 else {}


# view key: (per-lap value(s), channels it needs, digits)
VIEWS = {
    'temp_centre': (lambda lap: _wheels(lap, 'TyresTempCentre', 'avg'), ('TyresTempCentre',), 1),
    'temp_left': (lambda lap: _wheels(lap, 'TyresTempLeft', 'avg'), ('TyresTempLeft',), 1),
    'temp_right': (lambda lap: _wheels(lap, 'TyresTempRight', 'avg'), ('TyresTempRight',), 1),
    'temp_spread': (_spread, ('TyresTempLeft', 'TyresTempRight'), 1),
    'carcass': (lambda lap: _wheels(lap, 'TyresCarcassTemp', 'avg'), ('TyresCarcassTemp',), 1),
    'pressure': (lambda lap: _wheels(lap, 'TyresPressure', 'avg'), ('TyresPressure',), 1),
    'wear_lap': (rs.wear_per_lap, ('Tyres Wear',), 3),
    'wear_left': (lambda lap: _wheels(lap, 'Tyres Wear', 'last'), ('Tyres Wear',), 2),
    'brakes': (lambda lap: _wheels(lap, 'Brakes Temp', 'max'), ('Brakes Temp',), 0),
    'brake_thickness': (lambda lap: _wheels(lap, 'Brake Thickness', 'last'), ('Brake Thickness',), 2),
    'ride_min': (lambda lap: _wheels(lap, 'RideHeights', 'min'), ('RideHeights',), 4),
    'ride_zero': (_ride_zero, ('RideHeights',), 0),
    'fuel': (lambda lap: rs.used(lap, 'Fuel Level'), ('Fuel Level',), 3),
    've': (lambda lap: rs.used(lap, 'Virtual Energy'), ('Virtual Energy',), 3),
    'regen': (lambda lap: _scalar(lap, 'Regen Rate', 'max'), ('Regen Rate',), 0),
    'track_temp': (lambda lap: _scalar(lap, 'Track Temperature'), ('Track Temperature',), 1),
}
_FIXED = ('col_lap', 'col_time', 'col_s1', 'col_s2', 'col_s3', 'col_delta', 'col_stint', 'col_pit', 'col_impacts')


class RaceStintPanel(QWidget):
    focus_lap = Signal(float, float)       # GPS start / end of a lap -> the Telemetry timeline
    loaded = Signal(object)                # the stint result (or None)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.result = None
        self._path = None
        # ARCH-FIX-03 (I4): results cached by the file's SHA-256 (computed by the reader), so the recording shown
        # here (Telemetría) and the one linked to the Engineer (Sesión guiada) can differ without losing either.
        self._cache = OrderedDict()            # sha -> result (most recent last)
        self._identity = {}                    # path -> ((size, mtime_ns), sha): a changed file is read again
        self._prefetcher, self._prefetch_path = StintReader(self), None   # own process: never replaces the view
        self._prefetcher.finished.connect(self._on_prefetched)
        self._prefetcher.failed.connect(lambda _rid, _reason: self.loaded.emit(None))
        self._reader = StintReader(self)
        self._reader.finished.connect(self._on_finished)
        self._reader.failed.connect(self._on_failed)
        self._reader.cancelled.connect(lambda _rid: self._status.setText(text('cancelled')))
        root = QVBoxLayout(self)
        title = QLabel(text('heading'))
        title.setObjectName('SectionHeading')
        root.addWidget(title)
        row = QHBoxLayout()
        self._status = text_label(text('none'))
        self._btn_cancel = QPushButton(text('cancel'))
        self._btn_cancel.clicked.connect(lambda: self._reader.cancel())
        self._btn_reload = QPushButton(text('reload'))
        self._btn_reload.clicked.connect(lambda: self.set_recording(self._path, force=True))
        row.addWidget(self._status, 1)
        row.addWidget(self._btn_reload)
        row.addWidget(self._btn_cancel)
        root.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(QLabel(text('show')))
        self._view = QComboBox()
        for key in VIEWS:
            self._view.addItem(text(f'view.{key}'), key)
        self._view.setAccessibleName(text('show'))
        self._view.currentIndexChanged.connect(lambda *_: self.render())
        row.addWidget(self._view, 2)
        row.addWidget(QLabel(text('reference')))
        self._ref = QComboBox()
        self._ref.setAccessibleName(text('reference'))
        self._ref.currentIndexChanged.connect(lambda *_: (self.render(), self._sync()))
        row.addWidget(self._ref, 1)
        # PRACTICE-COACH-01: the driver's own reference lap for this car / circuit / layout (saved only on request)
        self.reference_path = refs.REFERENCE_PATH
        self._saved = None
        self._btn_save_ref = QPushButton(text('ref_save'))
        self._btn_save_ref.setToolTip(text('ref_save_tip'))
        self._btn_save_ref.clicked.connect(self.save_reference)
        self._btn_clear_ref = QPushButton(text('ref_clear'))
        self._btn_clear_ref.clicked.connect(self.clear_reference)
        row.addWidget(self._btn_save_ref)
        row.addWidget(self._btn_clear_ref)
        root.addLayout(row)
        self._table = QTableWidget(0, len(_FIXED) + 4)
        self._table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self._table.verticalHeader().hide()
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self._table.cellDoubleClicked.connect(self._focus)
        self._table.setAccessibleName(text('heading'))
        root.addWidget(self._table, 1)
        hint = text_label(text('focus_hint'))
        root.addWidget(hint)
        self._summary = text_label('')
        root.addWidget(self._summary)
        self._sync()

    # -- loading -------------------------------------------------------------------------------------------
    def set_recording(self, path, force=False):
        """Follow the recording loaded in Telemetry (read once per file unless forced)."""
        if not path:
            return
        if str(path) == self._path and not force and (self.result or self._reader.running):
            return
        self._path = str(path)
        cached = None if force else self._cached(path)
        if cached is not None:                 # same file, unchanged: no second read
            self._reader.cancel(silent=True)
            self._show(cached)
            return
        self.result = None
        self._table.setRowCount(0)
        self._summary.setText('')
        self._status.setText(text('running', file=Path(path).name))
        self._reader.start({'path': self._path})
        self._sync()

    def stop(self):
        self._reader.cancel(silent=True)
        self._prefetcher.cancel(silent=True)

    @property
    def shown_path(self):
        """The recording this view shows (None for a live stint or nothing)."""
        return self._path

    def prefetch(self, path):
        """Read a recording's stint for result_for() WITHOUT changing what this view shows (Sesión guiada)."""
        if not path:
            return
        if self._cached(path) is not None:
            self.loaded.emit(self._cached(path))
            return
        self._prefetch_path = str(path)
        self._prefetcher.start({'path': str(path)})

    def _stamp(self, path):
        try:
            st = Path(path).stat()
            return st.st_size, st.st_mtime_ns
        except OSError:
            return None

    def _cached(self, path):
        stamp, sha = self._identity.get(str(path), (None, None))
        return self._cache.get(sha) if stamp is not None and stamp == self._stamp(path) else None

    def _remember(self, path, result):
        sha = result.get('file_sha256')
        if not sha:
            return
        self._cache[sha] = result
        self._cache.move_to_end(sha)
        while len(self._cache) > 8:
            self._cache.popitem(last=False)
        self._identity[str(path)] = (self._stamp(path), sha)

    def _on_prefetched(self, _rid, items):
        result = next((i.get('result') for i in items if i.get('type') == 'result'), None)
        if isinstance(result, dict):
            self._remember(self._prefetch_path, result)
        self.loaded.emit(result if isinstance(result, dict) else None)

    def _on_finished(self, _rid, items):
        result = next((i.get('result') for i in items if i.get('type') == 'result'), None)
        if not isinstance(result, dict):
            self._on_failed(_rid, 'read_failed')
            return
        if self._path:
            self._remember(self._path, result)
        self._show(result)

    def set_live(self, result):
        """LIVE-SOURCE-01: the completed laps of the running live session (same result shape, not a file)."""
        if isinstance(result, dict) and result.get('live'):
            self._reader.cancel(silent=True)
            self._path = None
            self._show(result)

    def _show(self, result):
        self.result = result
        idn = result.get('identity') or {}
        self._status.setText(text('file', file=result['file'], car=idn.get('car_id') or '—',
                                  cls=idn.get('car_class') or '—', track=idn.get('circuit_id') or '—',
                                  session=idn.get('session_type') or '—', laps=len(result['laps'])))
        chosen = self._ref.currentData()          # keep the chosen reference lap across live updates
        self._saved = self._load_saved(idn)
        self._ref.blockSignals(True)
        self._ref.clear()
        self._ref.addItem(text('ref_best'), None)
        if self._saved:
            self._ref.addItem(text('ref_saved', n=self._saved.get('lap_number') or '—',
                                   time=lap_time(self._saved['lap_time_s']), file=self._saved['file_name']), SAVED)
        for lap in result['laps']:
            self._ref.addItem(text('ref_lap', n=lap['lap_number']), lap['lap_uid'])
        if chosen is None and self._saved:
            chosen = SAVED                        # the saved reference is the default comparison
        self._ref.setCurrentIndex(max(0, self._ref.findData(chosen)) if chosen else 0)
        self._ref.blockSignals(False)
        self.render()
        self._sync()
        self.loaded.emit(result)

    def _on_failed(self, _rid, reason):
        key = f'reason.{reason}'
        from stintoryx.ui.widgets.race_stint_texts import TEXTS
        message = text(key) if key in TEXTS['es-ES'] else text('reason.other', code=reason)
        self._status.setText(text('failed', reason=message))
        self.result = None
        self._sync()
        self.loaded.emit(None)

    def _sync(self):
        self._btn_cancel.setEnabled(self._reader.running)
        self._btn_reload.setEnabled(bool(self._path) and not self._reader.running)
        if hasattr(self, '_btn_save_ref'):
            savable = bool(self.result and not self.result.get('live') and self._ref.currentData() != SAVED
                           and self.reference() is not None)
            self._btn_save_ref.setEnabled(savable)
            self._btn_clear_ref.setEnabled(bool(self._saved))

    # -- saved reference lap (PRACTICE-COACH-01) -------------------------------------------------------------
    def _load_saved(self, identity):
        if self.result and self.result.get('live'):
            return None                           # a live or synthetic stint never uses or writes the saved one
        try:
            return refs.get(identity, self.reference_path)
        except (OSError, ValueError):
            self._status.setText(self._status.text() + '\n' + text('ref_file_invalid'))
            return None

    def save_reference(self):
        """Save the lap chosen as reference (or the best lap) as this car / circuit / layout's reference."""
        lap, result = self.reference(), self.result
        if lap is None or not result or result.get('live') or self._ref.currentData() == SAVED:
            return
        from stintoryx.telemetry.race_segments import is_segment
        if is_segment(self.shown_path):     # SEGMENT-01: a temporary copy is deleted; never store it as a reference
            self._status.setText(self._status.text() + '\n' + text('ref_segment'))
            return
        try:
            refs.save(result.get('identity') or {}, lap, result['file_sha256'], result['file'], self.reference_path)
        except (OSError, ValueError):
            self._status.setText(text('ref_save_failed'))
            return
        self._show(result)
        self._ref.setCurrentIndex(max(0, self._ref.findData(SAVED)))
        self._status.setText(self._status.text() + '\n' + text('ref_saved_ok'))

    def clear_reference(self):
        if not self.result:
            return
        try:
            refs.clear(self.result.get('identity') or {}, self.reference_path)
        except (OSError, ValueError):
            self._status.setText(text('ref_save_failed'))
            return
        self._ref.setCurrentIndex(0)
        self._show(self.result)

    def result_for(self, sha):
        """The stint of exactly that recording (Ingeniero), shown here or cached, or None."""
        if self.result and self.result.get('file_sha256') == sha:
            return self.result
        return self._cache.get(sha) if sha else None

    # -- presentation --------------------------------------------------------------------------------------
    def reference(self):
        if not self.result:
            return None
        laps = [lap for lap in self.result['laps'] if not lap['pit'] and lap.get('lap_time_s')]
        uid = self._ref.currentData()
        if uid == SAVED and self._saved:          # the saved lap may belong to another recording: its own values
            s = self._saved
            return {'lap_uid': s['lap_uid'], 'lap_number': s.get('lap_number'), 'lap_time_s': s['lap_time_s'],
                    'sectors': s.get('sectors') or {}, 'pit': False, 'saved': True, 'file': s['file_name']}
        if uid:
            return next((lap for lap in self.result['laps'] if lap['lap_uid'] == uid), None)
        return min(laps, key=lambda lap: lap['lap_time_s']) if laps else None

    def render(self):
        result = self.result
        if not result:
            return
        key = self._view.currentData()
        compute, needs, digits = VIEWS[key]
        ref = self.reference()
        stint_of = {uid: s['index'] for s in result['stints'] for uid in s['laps']}
        laps = result['laps']
        values = [compute(lap) for lap in laps]
        per_wheel = any(isinstance(v, dict) and v for v in values)
        extra = list(rs.WHEELS) if per_wheel else [text('col_value')]
        headers = [text(k) for k in _FIXED] + extra
        self._table.setColumnCount(len(headers))
        self._table.setHorizontalHeaderLabels(headers)
        self._table.setRowCount(len(laps))
        flat = [x for v in values for x in ((v or {}).values() if isinstance(v, dict) else [v]) if x is not None]
        lo, hi = (min(flat), max(flat)) if flat else (0, 0)
        for r, (lap, value) in enumerate(zip(laps, values)):
            s = lap['sectors']
            delta = rs.sector_deltas(lap, ref) if ref is not None else None
            cells = [str(lap['lap_number']), lap_time(lap.get('lap_time_s')),
                     *(f"{s[k]:.3f}" if s.get(k) is not None else '—' for k in ('s1', 's2', 's3')),
                     f"{delta['lap']:+.3f}" if delta and delta.get('lap') is not None else '—',
                     str(stint_of.get(lap['lap_uid'], '—')), '●' if lap['pit'] else '', str(lap['impacts'] or '')]
            for c, v in enumerate(cells):
                self._table.setItem(r, c, QTableWidgetItem(v))
            shown = [(value or {}).get(w) for w in rs.WHEELS] if per_wheel else \
                [None if isinstance(value, dict) else value]
            for k, v in enumerate(shown):
                item = QTableWidgetItem('—' if v is None else f'{v:.{digits}f}')
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if v is not None and hi > lo:          # heat map over the column range of this view
                    t = (v - lo) / (hi - lo)
                    item.setBackground(QColor.fromHsvF(0.62 - 0.62 * t, 0.45, 0.55))
                self._table.setItem(r, len(cells) + k, item)
        self._summary.setText('\n'.join(self._summary_lines(ref, needs)))

    def _summary_lines(self, ref, needs):
        result = self.result
        lines = [result['file']] if result.get('synthetic') else []
        th = rs.theoretical(result['laps'])
        if th:
            lines.append(text('summary.theoretical', time=lap_time(th['time_s']), s1=th['from']['s1'],
                              s2=th['from']['s2'], s3=th['from']['s3'], n=th['laps_used']))
        else:
            lines.append(text('summary.theoretical_na'))
        if ref is not None:
            lines.append(text('summary.reference_saved', n=ref['lap_number'], time=lap_time(ref.get('lap_time_s')),
                              file=ref['file']) if ref.get('saved') else
                         text('summary.reference', n=ref['lap_number'], time=lap_time(ref.get('lap_time_s'))))
            if th and ref.get('lap_time_s'):
                lines.append(text('summary.gap_theoretical', gap=f"{ref['lap_time_s'] - th['time_s']:.3f}"))
        lines.append(text('summary.stints', items=', '.join(
            text('summary.stint_item', n=s['index'], laps=s['count']) for s in result['stints']) or '—'))
        lines.append(text('summary.pits', status=text(f"pits.{result.get('pit_events', 'absent')}")))
        bad, unverified = [], []
        for name, st in result['channel_status'].items():
            if st['status'] == 'not_alignable':
                bad.append(f"{name}: " + text('status.not_alignable', d=st.get('duration_s'), g=st.get('gps_duration_s')))
            elif st['status'] != 'ok':
                bad.append(f"{name}: " + text(f"status.{st['status']}"))
            if st['scale'] != 'verified' and (name in needs or st['scale'] == 'unverified') and st.get('note'):
                unverified.append(f"{name} ({text('note.' + st['note'])})")
        for name in needs:
            note = (result['channel_status'].get(name) or {}).get('note')
            if note == 'height_plane':
                unverified.append(f"{name} ({text('note.height_plane')})")
        lines.append(text('summary.channels_bad', items='; '.join(bad)) if bad else text('summary.channels_ok'))
        if unverified:
            lines.append(text('summary.unverified', items='; '.join(dict.fromkeys(unverified))))
        return lines

    def _focus(self, row, _col):
        if self.result and not self.result.get('live') and 0 <= row < len(self.result['laps']):
            lap = self.result['laps'][row]
            self.focus_lap.emit(float(lap['gps_start_s']), float(lap['gps_end_s']))

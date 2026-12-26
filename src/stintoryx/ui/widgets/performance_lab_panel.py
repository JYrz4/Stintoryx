"""PERFORMANCE-COACH-02: the driving lab inside the Entrenador page (no new tab, no new engine).

Reads D1 lap samples through the existing isolated reader (CatalogReader, mode 'lab'); the reasoning lives in
stintoryx.driving.performance_lab. Charts reuse the A/B comparison's LapCompareChart. From a segment the driver opens exactly that
stretch of the lap in Telemetry, or both laps in History > Compare A/B; the Entrenador keeps its state meanwhile."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
                               QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from stintoryx.driving import performance_coach as pc
from stintoryx.driving import performance_lab as pl
from stintoryx.ui.widgets.performance_lab_texts import TEXTS, text
from stintoryx.ui.widgets.race_catalog_worker import CatalogReader
from stintoryx.ui.widgets.race_compare_panel import LapCompareChart
from stintoryx.ui.widgets.race_history_panel import text_label

MARGIN_M = 60.0                                   # chart context around a segment


def _f(v, fmt='{:.3f}'):
    return '—' if v is None else fmt.format(v)


def _why(code):
    return text(f'err.{code}') if f'err.{code}' in TEXTS['es-ES'] else code


def local_uid(session, uid):
    """The catalogue's lap_uid carries the file's SHA-256 in front; the reader wants the segment id alone."""
    prefix = session['sha'] + ':'
    return uid[len(prefix):] if uid and uid.startswith(prefix) else uid


class DrivingLabPanel(QFrame):
    open_window = Signal(str, float, float, str)  # recording path, GPS start, GPS end, what is opened (note)
    open_ab = Signal(str, str)                    # catalogue lap_uid of the reference and of the lap
    analysed = Signal()
    changed = Signal()                            # the compared pair changed (CODEX-UI-REVIEW-01)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('StatusCard')
        self.session, self.detail, self.profiles, self.diag, self.cmp = None, None, [], None, None
        self.ref, self.cand, self.history_ref, self._history = None, None, None, []
        self._jobs, self._then, self._results = [], None, []
        self._reader = CatalogReader(self)
        self._reader.finished.connect(self._on_read)
        self._reader.failed.connect(self._on_failed)
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        title = QLabel(text('heading'))
        title.setObjectName('RaceCoachTitle')
        root.addWidget(title)
        root.addWidget(text_label(text('intro')))
        row = QHBoxLayout()
        self._btn = QPushButton(text('analyse'))
        self._btn.setObjectName('AccentButton')
        self._btn.clicked.connect(self.analyse)
        self._ref = QComboBox()
        self._ref.setAccessibleName(text('ref'))
        self._cand = QComboBox()
        self._cand.setAccessibleName(text('cand'))
        for c in (self._ref, self._cand):
            c.setMinimumContentsLength(22)
            c.currentIndexChanged.connect(self._pair_changed)
        self._btn_hist = QPushButton(text('hist_ref'))
        self._btn_hist.clicked.connect(self.use_history_reference)
        for wdg in (self._btn, self._btn_hist):    # two short rows: the lab never widens the Entrenador page
            row.addWidget(wdg)
        row.addStretch(1)
        root.addLayout(row)
        row = QHBoxLayout()
        for wdg in (QLabel(text('ref')), self._ref, QLabel(text('cand')), self._cand):
            row.addWidget(wdg)
        row.addStretch(1)
        root.addLayout(row)
        self._status = text_label(text('need_session'))
        root.addWidget(self._status)
        self._summary = text_label('')
        root.addWidget(self._summary)
        self._table = QTableWidget(0, 12)
        self._table.setHorizontalHeaderLabels([text(f'col.{c}') for c in (
            'seg', 'range', 'fast', 'median', 'best', 'spread', 'gap', 'ref', 'cand', 'delta', 'where', 'pedals')])
        self._table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SingleSelection)
        self._table.verticalHeader().hide()
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self._table.horizontalHeader().setStretchLastSection(True)
        self._table.setMinimumHeight(250)
        self._table.currentCellChanged.connect(lambda r, *_: self._show_segment(r))
        root.addWidget(self._table)
        self._diagnosis = text_label('')
        root.addWidget(self._diagnosis)
        self._compare = text_label('')
        root.addWidget(self._compare)
        grid = QGridLayout()
        grid.setSpacing(8)
        axis = text('axis.dist')
        self._charts = {'v': LapCompareChart(text('chart.speed'), axis, 'km/h'),
                        'delta': LapCompareChart(text('chart.delta'), axis, 's'),
                        'g': LapCompareChart(text('chart.gas'), axis, '0–1'),
                        'b': LapCompareChart(text('chart.brake'), axis, '0–1')}
        for k, (key, chart) in enumerate(self._charts.items()):
            chart.setMinimumHeight(190)
            grid.addWidget(chart, k // 2, k % 2)
        root.addLayout(grid)
        row = QHBoxLayout()
        self._btn_cand = QPushButton(text('open_cand'))
        self._btn_cand.clicked.connect(lambda: self._open(self.cand))
        self._btn_refopen = QPushButton(text('open_ref'))
        self._btn_refopen.clicked.connect(lambda: self._open(self.ref))
        self._btn_ab = QPushButton(text('open_ab'))
        self._btn_ab.clicked.connect(self._open_ab)
        for b in (self._btn_cand, self._btn_refopen):
            row.addWidget(b)
        row.addStretch(1)
        root.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(self._btn_ab)
        row.addStretch(1)
        root.addLayout(row)
        self._enable()

    # -- input from the Entrenador ---------------------------------------------------------------------------------
    def set_session(self, session, detail, history=()):
        """The session the Entrenador analysed: its catalogue row, its detail (laps without pits/impacts, zones) and
        the other sessions of the same identity and type (for a history reference). Clears previous results."""
        self._reader.cancel(silent=True)
        self._jobs, self._then = [], None
        self.generation = getattr(self, 'generation', 0) + 1   # late answers for an older session are dropped
        self.session, self.detail, self._history = session, detail, list(history)
        self.profiles, self.diag, self.cmp, self.ref, self.cand, self.history_ref = [], None, None, None, None, None
        self._table.setRowCount(0)
        for w in (self._summary, self._diagnosis, self._compare):
            w.setText('')
        for c in self._charts.values():
            c.set_series([])
        self._ref.blockSignals(True)
        self._cand.blockSignals(True)
        self._ref.clear()
        self._cand.clear()
        self._ref.blockSignals(False)
        self._cand.blockSignals(False)
        self._status.setText(text('need_session') if session is None else '')
        self._enable()

    def _enable(self):
        ready = bool(self.session and self.detail and self.detail.get('zones'))
        self._btn.setEnabled(ready)
        self._btn_hist.setEnabled(bool(self.profiles) and bool(self._history))
        for w in (self._btn_cand, self._btn_refopen, self._btn_ab):
            w.setEnabled(self.cmp is not None)

    @property
    def zone_at(self):
        return [z['at_m'] for z in (self.detail or {}).get('zones') or ()]

    # -- reading ------------------------------------------------------------------------------------------------------
    def read_profiles(self, jobs, then, starts=None, zone_at=None):
        """Read lab profiles: `jobs` = [(session row, [catalogue lap uids])]; then(results) with results =
        [(session, profiles or None, error)] in the same order. One file per reader request, one after another.
        False (and nothing started) while another read is running: it is never cancelled silently."""
        if self._then is not None:
            self._status.setText(text('busy'))
            return False
        self._reader.cancel(silent=True)
        self._jobs = [(s, uids) for s, uids in jobs]
        self._then, self._results = then, []
        self._job_args = {'starts': starts, 'zone_at': list(self.zone_at if zone_at is None else zone_at)}
        self._next()
        return True

    def _next(self):
        if len(self._results) >= len(self._jobs):
            then, self._then = self._then, None
            results, self._results, self._jobs = self._results, [], []
            if then:
                then(results)
            return
        s, uids = self._jobs[len(self._results)]
        self._status.setText(text('reading', file=s['file']))
        self._reader.start({'mode': 'lab', 'zone_at': self._job_args['zone_at'], 'starts': self._job_args['starts'],
                            'requests': [{'path': s['path'], 'sha256': s['sha'],
                                          'lap_uids': [local_uid(s, u) for u in uids]}]}, item_count=max(1, len(uids) // 10))

    def _on_read(self, _rid, items):
        if self._then is None or len(self._results) >= len(self._jobs):
            return
        s = self._jobs[len(self._results)][0]
        item = next((i for i in items if i.get('type') == 'lab'), None)
        if item is None or item.get('error'):
            why = (item or {}).get('error') or next((i.get('reason') for i in items if i.get('type') == 'error'), 'read_failed')
            self._results.append((s, None, why))
        elif item.get('file_sha256') != s['sha']:
            self._results.append((s, None, 'file_changed'))
        else:
            self._results.append((s, [p for p in item['profiles'] if 'error' not in p], None))
        self._status.setText('')
        self._next()

    def _on_failed(self, _rid, reason):
        if self._then is None or len(self._results) >= len(self._jobs):
            return
        self._results.append((self._jobs[len(self._results)][0], None, reason))
        self._next()

    # -- 1 · analyse the session ----------------------------------------------------------------------------------------
    def _usable_uids(self, session, detail):
        """Catalogue-eligible laps that the Entrenador's detail kept (no pits, impacts or detachments)."""
        keep = {l['n'] for l in (detail or {}).get('laps') or ()}
        return [l['uid'] for l in session['laps'] if l['n'] in keep and l.get('uid')]

    def analyse(self):
        if not self._btn.isEnabled():
            return False
        return self.read_profiles([(self.session, self._usable_uids(self.session, self.detail))], self._analysed)

    def _analysed(self, results):
        s, profiles, why = results[0]
        if profiles is None:
            self._status.setText(text('failed', file=s['file'], why=_why(why)))
            return
        lmu = {l['uid']: l['t'] for l in s['laps']}
        for p in profiles:                         # the catalogue's LMU lap time names each lap
            p['t_lmu'] = lmu.get(s['sha'] + ':' + p['uid'], p.get('t_lmu'))
        self.profiles = sorted(profiles, key=lambda p: p['n'])
        if len(self.profiles) < pl.MIN_LAPS:
            self._status.setText(text('failed', file=s['file'], why=text('err.few', min=pl.MIN_LAPS)))
            return
        temp = {l['n']: l.get('track_c') for l in self.detail['laps']}
        self.diag = pl.diagnose(self.profiles, temp)
        self._fill_pairs()
        self._show_diagnosis()
        self._pair_changed()
        self._enable()
        self.analysed.emit()

    def _fill_pairs(self):
        by_time = sorted(self.profiles, key=lambda p: p['t_lmu'] or 1e9)
        for combo in (self._ref, self._cand):
            combo.blockSignals(True)
            combo.clear()
            for p in by_time:
                combo.addItem(text('lap', n=p['n'], t=_f(p['t_lmu'])), f"s:{p['n']}")
            combo.blockSignals(False)
        self._ref.setCurrentIndex(0)
        self._cand.setCurrentIndex(max(0, self._cand.findData(f"s:{self.diag['median_lap']}")))

    def _show_diagnosis(self):
        d = self.diag
        best = min(p['t_lmu'] for p in self.profiles if p['t_lmu'])
        lines = [text('summary', n=len(self.profiles), a=_f(d['span'][0], '{:.0f}'), b=_f(d['span'][1], '{:.0f}'),
                      theo=_f(d['theoretical']), best=_f(best))]
        self._summary.setText(lines[0])
        out = [text('top', k=pl.FAST_N, floor=2 * pl.NOISE_S)]
        for t in d['top']:
            out.append(text('top.row', seg=t['seg'], a=f"{t['from_m']:.0f}", b=f"{t['to_m']:.0f}", median=_f(t['median']),
                            fast=_f(t['fast']), gap=_f(t['gap']), assoc=text(f"assoc.{t['assoc']}", r=t['r'])))
            for c in t['corr'][:2]:
                out.append(text('corr', state=text('corr.validated' if c['validated'] else 'corr.exploratory'),
                                metric=text(f"metric.{c['metric']}"), fast=c['fast'], slow=c['slow'], rho=c['rho'], n=c['n']))
        if not d['top']:
            out.append(text('top.none'))
        self._diagnosis.setText('\n'.join(out))

    # -- 2 · compare two laps ------------------------------------------------------------------------------------------
    def _profile(self, data):
        """Combo data 's:<lap n>' (this session) or 'h:<lap n>' (the history reference)."""
        if not isinstance(data, str) or ':' not in data:
            return None
        if data.startswith('h:'):
            return self.history_ref
        return next((p for p in self.profiles if str(p['n']) == data[2:]), None)

    def _pair_changed(self, *_):
        if not self.profiles:
            return
        self.ref, self.cand = self._profile(self._ref.currentData()), self._profile(self._cand.currentData())
        self.cmp = pl.compare(self.ref, self.cand) if self.ref and self.cand and self.ref is not self.cand else None
        if self.ref is not None and self.cand is not None and self.ref is not self.cand and self.cmp is None:
            self._status.setText(text('hist_mismatch'))
        self._fill_table()
        self._enable()
        self.changed.emit()

    def _fill_table(self):
        rows = self.diag['rows'] if self.diag else []
        cmp_rows = {r['seg']: r for r in (self.cmp or {}).get('rows') or ()}
        keep = self._table.currentRow()
        self._table.blockSignals(True)
        self._table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            c = cmp_rows.get(r['seg']) or {}
            rng = f"{r['from_m']:.0f}–{r['to_m']:.0f}"
            if c and (c['from_m'], c['to_m']) != (r['from_m'], r['to_m']):    # the pair covers another interval
                rng += ' ' + text('pair_range', a=f"{c['from_m']:.0f}", b=f"{c['to_m']:.0f}")
            cells = (r['seg'], rng, _f(r['fast']), _f(r['median']),
                     f"{_f(r['best'])} ({r['best_lap']})", _f(r['spread']), _f(r['gap'], '{:+.3f}'),
                     _f(c.get('ref')), _f(c.get('cand')), _f(c.get('delta'), '{:+.3f}'),
                     text(f"phase.{c['worst']}") if c.get('worst') else '—',
                     '—' if not c else text('pedals.equal' if c.get('pedals_equal') else 'pedals.diff'))
            for k, value in enumerate(cells):
                item = QTableWidgetItem(value)
                if k >= 2 and k != 10 and k != 11:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if k == 6 and r['opportunity']:
                    item.setToolTip(text('top'))
                self._table.setItem(i, k, item)
        self._table.blockSignals(False)
        if self.cmp:
            lmu = None if not (self.ref.get('t_lmu') and self.cand.get('t_lmu')) else self.cand['t_lmu'] - self.ref['t_lmu']
            self._compare.setText(text('cmp.head', ref=self._ref.currentText(), cand=self._cand.currentText(),
                                       total=_f(self.cmp['total'], '{:+.3f}'), lmu=_f(lmu, '{:+.3f}')))
        else:
            self._compare.setText('')
        self._table.setCurrentCell(max(0, min(keep, len(rows) - 1)), 0) if rows else None
        self._show_segment(self._table.currentRow())

    def focus(self, seg):
        """Select one segment (e.g. «Investigar» from an Entrenador opportunity on that zone)."""
        rows = self.diag['rows'] if self.diag else []
        for i, r in enumerate(rows):
            if r['seg'] == seg:
                self._table.setCurrentCell(i, 0)
                return True
        return False

    def segment(self):
        rows = self.diag['rows'] if self.diag else []
        r = self._table.currentRow()
        return rows[r] if 0 <= r < len(rows) else None

    def _show_segment(self, row):
        r = self.segment() if row is not None else None
        if r is None or self.ref is None or self.cand is None or self.cmp is None:
            for c in self._charts.values():
                c.set_series([])
            return
        c = next((x for x in self.cmp['rows'] if x['seg'] == r['seg']), None)
        lo, hi = (c['from_m'], c['to_m']) if c else (r['from_m'], r['to_m'])      # what the pair measured
        a, b = max(lo - MARGIN_M, self.cmp['span'][0]), min(hi + MARGIN_M, self.cmp['span'][1])
        la, lb = text('ref'), text('cand')
        for key in ('v', 'g', 'b'):                # one X domain for the four charts, the segment's bounds marked
            self._charts[key].set_series([(la, 'accent', pl.channel_series(self.ref, key, a, b)),
                                          (lb, 'warn', pl.channel_series(self.cand, key, a, b))],
                                         x_range=(a, b), marks=(lo, hi))
        self._charts['delta'].set_series([('Δ', 'accent', pl.delta_series(self.ref, self.cand, a, b, base_at=lo))],
                                         zero_line=True, x_range=(a, b), marks=(lo, hi))
        if c and c['delta'] is not None:
            line = text('cmp.row', seg=c['seg'], ref=_f(c['ref']), cand=_f(c['cand']), delta=_f(c['delta'], '{:+.3f}'),
                        where=text(f"phase.{c['worst']}") if c['worst'] else '—', ws=_f(c['worst_s'], '{:+.3f}'),
                        pedals=text('pedals.equal' if c['pedals_equal'] else 'pedals.diff'), dv=_f(c['speed_in'], '{:+.1f}'))
            head = self._compare.text().split('\n')[0]
            self._compare.setText('\n'.join([head, line] + ([text('cmp.equal_note')] if c['pedals_equal'] else [])))

    # -- navigation ----------------------------------------------------------------------------------------------------
    def _session_of(self, p):
        return self._history_session if p is self.history_ref else self.session

    def _open(self, p):
        r = self.segment()
        if r is None or p is None:
            self._status.setText(text('pick_seg'))
            return None
        c = next((x for x in (self.cmp or {}).get('rows') or () if x['seg'] == r['seg']), None)
        lo, hi = (c['from_m'], c['to_m']) if c else (r['from_m'], r['to_m'])   # what the comparison measured
        win = pl.gps_window(p, lo, hi)
        s = self._session_of(p)
        if win is None or s is None:
            return None
        self.open_window.emit(s['path'], win[0], win[1], f"{r['seg']} · {text('lap', n=p['n'], t=_f(p.get('t_lmu')))}")
        return win

    def _open_ab(self):
        if self.ref is None or self.cand is None:
            return None
        uids = [self._session_of(p)['sha'] + ':' + p['uid'] for p in (self.ref, self.cand)]
        self.open_ab.emit(*uids)
        return uids

    def ab_failed(self):
        self._status.setText(text('ab_failed'))

    # -- a reference from history ----------------------------------------------------------------------------------
    def use_history_reference(self, read_detail=None):
        """Your best lap among the OTHER sessions that are certifiable against this one (same identity, type, weather
        and setup known and equal). `read_detail(session, then)` lets the Entrenador apply its pit/impact exclusions
        first (the same filter as this session); without it, the catalogue's eligibility alone is used."""
        read_detail = read_detail or getattr(self, 'read_detail', None)
        others = [s for s in self._history if s['sha'] != self.session['sha'] and pc.certifiable(self.session, s) == 'ok']
        if not others or read_detail is None or not self.profiles:
            self._status.setText(text('hist_none'))
            return None
        gen, starts = self.generation, self.profiles[0]['starts']
        self._status.setText(text('hist_reading', file=', '.join(s['file'] for s in others)))

        def with_details(details):
            if gen != self.generation:
                return                            # another session was analysed meanwhile
            laps = [(l['t'], s, l) for s in others if details.get(s['sha'])
                    for l in s['laps'] if l['uid'] in self._usable_uids(s, details[s['sha']])]
            if not laps:
                self._status.setText(text('hist_none'))
                return
            _t, best, lap = min(laps, key=lambda x: x[0])
            self._history_session = best
            self.read_profiles([(best, [lap['uid']])], lambda res: gen == self.generation and self._history_read(res),
                               starts=starts)
        read_detail(others, with_details)
        return others

    def _history_read(self, results):
        s, profiles, why = results[0]
        if not profiles:
            self._status.setText(text('failed', file=s['file'], why=_why(why or 'read_failed')))
            return
        p = profiles[0]
        p['t_lmu'] = next((l['t'] for l in s['laps'] if l['uid'] == s['sha'] + ':' + p['uid']), p.get('t_lmu'))
        if not pl.same_track(self.profiles[0], p):
            self._status.setText(text('hist_mismatch'))
            return
        self.history_ref = p
        self._ref.addItem(text('hist_ref_label', date=s['date'][:10], n=p['n'], t=_f(p['t_lmu'])), f"h:{p['n']}")
        self._ref.setCurrentIndex(self._ref.count() - 1)

    def shutdown(self):
        self._jobs, self._then = [], None
        self._reader.cancel(silent=True)

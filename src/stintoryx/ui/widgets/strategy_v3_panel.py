"""STRATEGY-V3: Estrategia › «Alternativas con evidencia». Select verified history → prepare → compare alternatives →
choose → freeze in the Competition Center event. The XML reads and the grouping of resumed races run in the isolated
reader (stintoryx.strategy.strategy_v3); the alternatives are milliseconds of pure Python (measured, shown)."""
from __future__ import annotations

import time
from datetime import datetime, timezone

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFormLayout, QHBoxLayout, QHeaderView, QLineEdit,
                               QProgressBar, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from stintoryx.strategy import strategy_v3 as sv
from stintoryx.ui.widgets.race_history_panel import text_label
from stintoryx.ui.widgets.strategy_v3_texts import alt_name, text

AUTO_READ_MS = 150                             # a selection held this long is read (arrow keys through the list)
PARAM_KEYS = ('pace_s', 'fuel_pct', 've_pct', 'stop_loss_s', 'refill_fuel_pct', 'refill_ve_pct', 'trend_s_per_lap',
              'stint_laps', 'start_extra_fuel_pct', 'start_extra_ve_pct')


def _reader(parent):
    from stintoryx.ui.widgets.race_catalog_worker import CatalogReader

    class EvidenceReader(CatalogReader):
        MODULE = 'stintoryx.strategy.strategy_v3'
        BASE_TIMEOUT_MS = 60000
        PER_ITEM_TIMEOUT_MS = 2000
    return EvidenceReader(parent)


def _table(cols, stretch_last=True):
    t = QTableWidget(0, len(cols))
    t.setHorizontalHeaderLabels(cols)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.SingleSelection)
    t.verticalHeader().hide()
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
    t.horizontalHeader().setStretchLastSection(stretch_last)
    return t


def _hms(s):
    s = int(round(s))
    return f'{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}'


def _v(x, fmt='{:g}'):
    return '—' if x is None else fmt.format(x)


CACHE_SIZE = 16                                # identities kept in memory (this session only)


def _stats(races):
    """(path, session, size, mtime_ns) of every result file IN REQUEST ORDER (the reader's order can matter);
    None when one cannot be read (never cached)."""
    import os
    out = []
    for r in races:
        try:
            st = os.stat(r['path'])
        except OSError:
            return None
        out.append((r['path'], r['session'], st.st_size, st.st_mtime_ns))
    return tuple(out)


class StrategyV3Panel(QWidget):
    frozen = Signal(object)                    # the plan frozen in the event

    def __init__(self, parent=None):
        super().__init__(parent)
        self.races = None                      # callable -> Análisis de carrera's race list (LMU results)
        self.request_races = None              # callable: ask Análisis de carrera to read its list (once)
        self._cache = {}                       # PERF-STRATEGY-01: (identity, file stats) -> the reader's evidence item
        self.competition = None                # CompetitionBar (the event to freeze into)
        self.items, self.params, self.prep, self.metrics = [], None, None, {}
        self._identities, self._gen = [], 0
        self._reader = _reader(self)
        self._reader.finished.connect(self._on_reply)
        self._reader.failed.connect(self._on_failed)
        self._req = None                       # the one active read: {'ident', 'pairs', 'stats', 'gen', 'rid', 'mode', ...}
        root = QVBoxLayout(self)
        root.addWidget(text_label(text('intro')))
        row = QHBoxLayout()
        row.addWidget(text_label(text('identity')))
        self._identity = QComboBox()
        self._identity.currentIndexChanged.connect(self._identity_changed)
        self._identity.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._identity.setMinimumContentsLength(18)
        self._identity.setAccessibleName(text('identity'))
        row.addWidget(self._identity, 1)
        self._busy = QProgressBar()                # STRATEGY-UX-01: discreet indicator while the reader works
        self._busy.setRange(0, 0)
        self._busy.setTextVisible(False)
        self._busy.setFixedSize(64, 6)
        self._busy.setAccessibleName(text('busy'))
        self._busy.hide()
        row.addWidget(self._busy)
        self._btn_read = QPushButton(text('read'))  # manual re-read of the files (automatic on every selection)
        self._btn_read.clicked.connect(self.read)
        row.addWidget(self._btn_read)
        self._auto = QTimer(self)                  # coalesces fast car switching into one read of the last one
        self._auto.setSingleShot(True)
        self._auto.setInterval(AUTO_READ_MS)
        self._auto.timeout.connect(self._auto_read)
        root.addLayout(row)
        # RACE-CONTEXT-03: the evidence follows the Base setup (its car model and circuit) unless chosen otherwise
        self._base, self._manual = None, False
        self._identity.activated.connect(lambda _i: self._chosen())
        row = QHBoxLayout()
        self._ctx = text_label('')
        self._btn_follow = QPushButton(text('ctx.back'))
        self._btn_follow.clicked.connect(lambda: self.follow_base(force=True))
        self._btn_follow.hide()
        row.addWidget(self._ctx, 1)
        row.addWidget(self._btn_follow)
        root.addLayout(row)
        self._evidence = _table([text(f'ev.{c}') for c in ('use', 'final', 'files', 'laps', 'done', 'start', 'state')])
        self._evidence.setMaximumHeight(170)
        self._evidence.itemChanged.connect(self._selection_changed)
        root.addWidget(self._evidence)
        self._params = _table([text(f'p.{c}') for c in ('name', 'kind', 'base', 'range', 'n', 'races')])
        self._params.setMaximumHeight(300)
        root.addWidget(self._params)
        self._loads = text_label('')
        root.addWidget(self._loads)
        self._btn_load = QPushButton(text('use_load'))
        self._btn_load.clicked.connect(self.use_observed_load)
        root.addWidget(self._btn_load, 0, Qt.AlignLeft)
        root.addWidget(text_label(text('target')))
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.WrapAllRows)       # labels above their field: the page fits 900 px
        self._mode = QComboBox()
        self._mode.addItem(text('t.laps_mode'), 'laps')
        self._mode.addItem(text('t.minutes_mode'), 'minutes')
        form.addRow(text('t.mode'), self._mode)
        self._fields = {}
        for key in ('laps', 'minutes', 'formation', 'fuel_budget', 'fuel_reserve', 've_budget', 've_reserve',
                    'tyre_limit', 'saving', 'saving_cost'):
            e = QLineEdit('0' if key in ('formation', 'fuel_reserve', 've_reserve') else '')
            e.setAccessibleName(text(f't.{key}'))
            e.textChanged.connect(self._invalidate)
            form.addRow(text(f't.{key}'), e)
            self._fields[key] = e
        self._mode.currentIndexChanged.connect(self._invalidate)
        root.addLayout(form)
        self._hint = text_label('')
        root.addWidget(self._hint)
        self._btn_prepare = QPushButton(text('prepare'))
        self._btn_prepare.clicked.connect(self.prepare)
        root.addWidget(self._btn_prepare, 0, Qt.AlignLeft)
        self._alts = _table([text(f'a.{c}') for c in ('id', 'stops', 'stints', 'class', 'result', 'vs', 'note')])
        self._alts.setMinimumHeight(220)
        self._alts.itemSelectionChanged.connect(self._enable)
        root.addWidget(self._alts, 1)
        self._text = text_label('')
        self._text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        root.addWidget(self._text)
        self._btn_freeze = QPushButton(text('freeze'))
        self._btn_freeze.clicked.connect(self.freeze)
        root.addWidget(self._btn_freeze, 0, Qt.AlignLeft)
        self._status = text_label('')
        root.addWidget(self._status)
        self._enable()

    def _identity_changed(self, _index):
        """Nothing of the previous identity stays on screen; the new one is read on its own (read and show only)."""
        self._gen += 1                             # the reply of the previous identity is now an older read
        self._reader.cancel(silent=True)
        self._req = None
        self.items, self.params, self.prep = [], None, None
        self._show_evidence()
        self._recompute()
        self._status.setText('')
        self._enable()
        if self.isVisible() and self._identity.currentData() is not None:
            self._auto.start()                     # restarted by every change: only the last selection is read

    def _auto_read(self):
        if self._identity.currentData() is not None and self._req is None and not self.items:
            self.read()

    def showEvent(self, event):
        super().showEvent(event)
        if not self._lmu() and callable(self.request_races) and self.request_races():
            self._status.setText(text('listing'))  # the list arrives through races_loaded -> refresh_identities
        self.refresh_identities(select=self._identity.currentData())
        if self._identity.currentData() is not None and self._req is None and not self.items:
            self._auto.start()                     # first view of this identity (or after a failed read)

    # -- evidence ---------------------------------------------------------------------------------------------------
    def _lmu(self):
        return [r for r in (self.races() if callable(self.races) else []) or () if r.get('source') == 'lmu'
                and r.get('session')]

    def races_ready(self, ok=True):
        """Análisis de carrera read its list (ok) or failed: the selector follows; 'listing' never stays on screen."""
        listing = self._status.text() == text('listing')
        self.refresh_identities(select=self._identity.currentData())
        if listing:
            self._status.setText('' if self._identities else text('no_races') if ok else text('list_failed'))

    def refresh_identities(self, select=None):
        """(car model, circuit) pairs of the LMU results Análisis de carrera lists, most results first."""
        before = self._identity.currentData()
        count = {}
        for r in self._lmu():
            key = (r.get('car_type') or r.get('car'), r.get('track'))
            count[key] = count.get(key, 0) + 1
        self._identities = sorted(count, key=lambda k: (-count[k], str(k)))
        self._identity.blockSignals(True)
        self._identity.clear()
        for car, track in self._identities:
            self._identity.addItem(f'{car} · {track} ({count[(car, track)]})', (car, track))
        if select in self._identities:
            self._identity.setCurrentIndex(self._identities.index(select))
        self._identity.blockSignals(False)
        if self._identity.currentData() != before:
            self._identity_changed(None)           # another identity on screen: the previous one's work ends
        self.follow_base()
        self._enable()

    # -- RACE-CONTEXT-03: the Base setup's context ---------------------------------------------------------------------
    def set_base(self, base):
        """The Base .svm of Setup (or None): its declared model (VehicleClassSetting) and circuit."""
        from stintoryx.core.race_identity import svm_car
        ctx = None if base is None else (base.name, svm_car(base.car),
                                         base.track_identity[0] if base.track_identity else '', base.car)
        if ctx != self._base:
            self._base, self._manual = ctx, False   # a new Base is followed again
        self.follow_base()

    def _matches_base(self, ident):
        from stintoryx.core.race_identity import cars_mentioned, same_circuit
        from stintoryx.setups.setup_recordings import _here
        if not self._base or not ident or not self._base[1] or not self._base[2]:
            return False
        car, track = ident
        if self._base[1] not in cars_mentioned(str(car or '')):
            return False
        same = same_circuit(self._base[2], track or '')
        return same if same is not None else _here(self._base[2], {'circuit_id': track or ''})

    def follow_base(self, force=False):
        if force:
            self._manual = False
        pick = next((i for i in self._identities if self._matches_base(i)), None)
        if pick is not None and not self._manual and pick != self._identity.currentData():
            self._identity.setCurrentIndex(self._identities.index(pick))   # its own read starts (_identity_changed)
        self._show_ctx()

    def _chosen(self):
        self._manual = True
        self._show_ctx()

    def _show_ctx(self):
        if not self._base or not self._identities:   # nothing said before the race list arrives
            self._ctx.setText('')
            self._btn_follow.hide()
            return
        from stintoryx.setups.setup_recordings import model_name
        name, cid, track, car = self._base
        fields = {'name': name, 'model': model_name(cid) or car, 'track': track or '—'}
        here = self._matches_base(self._identity.currentData())
        known = any(self._matches_base(i) for i in self._identities)
        self._ctx.setText(text('ctx.follow' if here else 'ctx.other' if known else 'ctx.none', **fields))
        from stintoryx.ui.theme import COLORS
        self._ctx.setStyleSheet(f"color:{COLORS['text_dim'] if here else COLORS['warn']}; font-weight:600;")
        self._btn_follow.setVisible(known and not here)

    def read(self, identity=None, _retry=0):
        """Every LMU result of the identity, whole (copies, chains and the final result are decided in the reader)."""
        ident = identity or self._identity.currentData()
        if ident is None:
            self.refresh_identities()
            ident = self._identity.currentData()
        ident = tuple(ident or ())
        races = self._rows_of(ident)
        self._gen += 1
        self._reader.cancel(silent=True)           # any earlier request ends here (also on a cache hit)
        self._req = None
        self._auto.stop()
        self.items, self.params, self.prep = [], None, None
        self._show_evidence()
        self._recompute()
        if not races:
            self._status.setText(text('no_races'))
            return False
        self._read_gen, self._read_t = self._gen, time.perf_counter()
        req = {'ident': ident, 'pairs': tuple((r['path'], r['session']) for r in races), 'stats': _stats(races),
               'gen': self._gen, 'retries': _retry, 'mode': 'evidence'}
        payload = {'races': [{'path': p, 'session': s} for p, s in req['pairs']]}
        entry = self._cache.get((ident, req['pairs']))
        if entry is not None and req['stats'] is not None and entry['stats'] == req['stats']:
            req['mode'] = 'verify'                 # same files and stats: their CONTENT is checked before reuse
            payload['mode'] = 'hashes'
            self._status.setText(text('verifying', n=len(races)))
        else:
            self._status.setText(text('reading', n=len(races)))
        self._req = req
        req['rid'] = self._reader.start(payload, item_count=len(races))
        self._enable()
        return True

    def _rows_of(self, ident):
        return [r for r in self._lmu() if (r.get('car_type') or r.get('car'), r.get('track')) == tuple(ident)]

    def _current(self, req):
        """Are the catalogue rows and the file stats of the request still the same now?"""
        rows = self._rows_of(req['ident'])
        return tuple((r['path'], r['session']) for r in rows) == req['pairs'] and _stats(rows) == req['stats'] \
            and req['stats'] is not None

    def _active(self, rid):
        req = self._req
        return req if req is not None and rid == req.get('rid') and req['gen'] == self._gen else None

    def _on_failed(self, rid, why):
        if self._active(rid) is None:
            return None                            # a failure of an older request never replaces this one
        self._req = None
        self._status.setText(text('read_failed', why=why))
        self._enable()
        return None

    def _on_reply(self, rid, items):
        req = self._active(rid)
        if req is None:
            return None                            # an older request (other identity, request or generation)
        if req['mode'] == 'verify':
            got = next((i.get('hashes') for i in items if i.get('type') == 'hashes'), None)
            entry = self._cache.get((req['ident'], req['pairs']))
            if entry is not None and got == entry['hashes'] and None not in got.values() and self._current(req):
                return self._on_evidence(rid, [entry['item']], cached=True)
            self._cache.pop((req['ident'], req['pairs']), None)   # content or rows changed: read it whole again
            return None if self.read(req['ident']) is None else None
        item = next((i for i in items if i.get('type') == 'evidence'), None)
        if item is None:
            return None
        if not self._current(req):                 # a file or the catalogue changed while it was being read
            if req['stats'] is not None and req['retries'] < 2:
                self.read(req['ident'], _retry=req['retries'] + 1)
                return None
            self._req = None                       # still unstable: nothing of it is shown, prepared or frozen
            self.items, self.params, self.prep = [], None, None
            self._show_evidence()
            self._recompute()
            self._status.setText(text('changed_during_read'))
            return None
        digests = item.get('hashes') or {}
        if not item.get('incomplete') and digests and None not in digests.values():   # only a whole, stable read
            key = (req['ident'], req['pairs'])
            self._cache.pop(key, None)
            self._cache[key] = {'stats': req['stats'], 'hashes': digests, 'item': item}
            while len(self._cache) > CACHE_SIZE:
                self._cache.pop(next(iter(self._cache)))
        return self._on_evidence(rid, [item])

    def _on_evidence(self, _rid, items, cached=False):
        """Shows an evidence item (a reader reply checked by _on_reply, or a verified cache entry)."""
        item = next((i for i in items if i.get('type') == 'evidence'), None)
        if item is None or getattr(self, '_read_gen', None) != self._gen:
            return None                            # an older read
        self._req = None
        self.items = item['items']
        self.metrics['read_s'] = round(time.perf_counter() - self._read_t, 2)
        self.metrics['cached'] = cached
        usable = [i for i in self.items if 'evidence' in i]
        msg = text('read_done', races=len(usable), results=sum(len(i['files']) + len(i['copies']) for i in self.items),
                   s=self.metrics['read_s'])
        if item.get('incomplete'):
            files = ', '.join(e['file'] for e in item.get('errors') or () if e['reason'] != 'no_laps') or '—'
            msg = text(f"incomplete.{item['incomplete']}", files=files)
        if cached:
            msg = text('read_cached', races=len(usable), results=sum(len(i['files']) + len(i['copies']) for i in self.items))
        self._status.setText(msg)
        self._show_evidence()
        self._recompute()
        return self.items

    def _selected(self):
        out = set()
        for r in range(self._evidence.rowCount()):
            cell = self._evidence.item(r, 0)
            if cell and cell.checkState() == Qt.Checked:
                out.add(cell.data(Qt.UserRole))
        return out

    def _show_evidence(self):
        t = self._evidence
        t.blockSignals(True)
        t.setRowCount(len(self.items))
        for r, i in enumerate(self.items):
            use = QTableWidgetItem('')
            ok = 'evidence' in i
            use.setFlags((Qt.ItemIsUserCheckable | Qt.ItemIsEnabled) if ok else Qt.ItemIsEnabled)
            use.setCheckState(Qt.Checked if ok else Qt.Unchecked)
            use.setData(Qt.UserRole, i['final'])
            t.setItem(r, 0, use)
            ev = i.get('evidence') or {}
            start = i['first_start_utc']
            for c, v in enumerate((i['final'] or '—', f"{len(i['files'])} + {len(i['copies'])}", ev.get('laps', '—'),
                                   ('✓' if ev.get('finished') else '—') if ok else '—',
                                   datetime.fromtimestamp(start, timezone.utc).strftime('%Y-%m-%d %H:%M') if start else '—',
                                   text('ev.ok') if ok else text(f"ex.{i.get('excluded')}")), 1):
                t.setItem(r, c, QTableWidgetItem(str(v)))
        t.blockSignals(False)

    def _selection_changed(self, *_):
        self._recompute()

    def _recompute(self):
        self.params = sv.parameters(self.items, self._selected()) if self.items else None
        self.prep = None
        self._show_params()
        self._show_alts()

    def _show_params(self):
        p = self.params
        rows = []
        if p:
            for key in PARAM_KEYS:
                x = p[key]
                rng = f"{_v(x['low'])} – {_v(x['high'])}" if x.get('low') is not None else '—'
                rows.append((text(f'param.{key}'), text(f"kind.{x['kind']}"), f"{_v(x['base'])} {x['unit']}", rng,
                             text(f"sample.{x['sample']}", n=x['n']), x['races']))
        self._params.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, v in enumerate(row):
                self._params.setItem(r, c, QTableWidgetItem(str(v)))
        loads = (p or {}).get('loads') or []
        self._loads.setText(text('loads', items='; '.join(text('load.item', kind=text(f"load.{l['kind']}"),
                                                                fuel=_v(l['fuel_pct']), ve=_v(l['ve_pct']))
                                                      for l in loads[:8])) if loads else text('loads.none'))
        hint = [text('tyres', what=text(f"tyres.{(p or {}).get('tyre_wear', 'na')}"))]
        if p and p.get('minutes'):
            hint.append(text('minutes_hint', m=p['minutes']))
            if not self._fields['minutes'].text():
                self._fields['minutes'].setText(str(p['minutes']))
        self._hint.setText(' '.join(hint))
        self._enable()

    def use_observed_load(self):
        """The largest load observed AFTER a service, both resources of that same load (never mixed): a suggestion."""
        loads = [l for l in (self.params or {}).get('loads') or () if l['kind'] == 'service' and l['fuel_pct']]
        if not loads:
            return None
        best = max(loads, key=lambda l: l['fuel_pct'])
        self._fields['fuel_budget'].setText(f"{best['fuel_pct']:g}")
        self._fields['ve_budget'].setText(f"{best['ve_pct']:g}" if best.get('ve_pct') else '')
        return best

    # -- prepare and compare ----------------------------------------------------------------------------------------
    def target(self):
        """(target dict, None) or (None, why): every value DECLARED in the form."""
        def num(key, kind=float):
            raw = self._fields[key].text().strip().replace(',', '.')
            return kind(raw) if raw else None
        try:
            t = {'formation_laps': num('formation', int) or 0, 'fuel_budget_pct': num('fuel_budget'),
                 'fuel_reserve_pct': num('fuel_reserve') or 0.0, 've_budget_pct': num('ve_budget'),
                 've_reserve_pct': num('ve_reserve') or 0.0, 'tyre_limit_laps': num('tyre_limit', int),
                 'saving_cost_s_per_lap': num('saving_cost')}
            saving = num('saving')
            if self._mode.currentData() == 'laps':
                t['laps'] = num('laps', int)
            else:
                t['minutes'] = num('minutes')
        except ValueError:
            return None, 'number'
        if not t['fuel_budget_pct']:
            return None, 'budget'
        if not (t.get('laps') or t.get('minutes')):
            return None, 'length'
        for budget, reserve in (('fuel_budget_pct', 'fuel_reserve_pct'), ('ve_budget_pct', 've_reserve_pct')):
            b, r = t[budget], t[reserve]
            if b is not None and not (0 < b <= 100 and 0 <= r < b):
                return None, 'range'
        if saving is not None and not 0 < saving < 100 or (t.get('laps') or 1) < 1 or (t.get('minutes') or 1) <= 0 \
                or t['formation_laps'] < 0 or (t['tyre_limit_laps'] is not None and t['tyre_limit_laps'] < 1) \
                or (t['saving_cost_s_per_lap'] is not None and t['saving_cost_s_per_lap'] < 0):
            return None, 'range'
        t['savings'] = [saving] if saving else []
        return t, None

    def prepare(self):
        if not self.params:
            self._status.setText(text('bad_target', why=text('why.no_evidence')))
            return None
        t, why = self.target()
        if t is None:
            self._status.setText(text('bad_target', why=text(f'why.{why}')))
            return None
        savings = t.pop('savings')
        t0 = time.perf_counter()
        self.prep = sv.prepare(self.params, t, savings=savings, tyre_every=(1, 2) if t.get('tyre_limit_laps') else ())
        self.metrics['prepare_ms'] = round((time.perf_counter() - t0) * 1000, 2)
        self._prep_key = (self._gen, tuple(sorted(self._selected())), tuple(sorted(t.items())))
        if not self.prep['alternatives']:
            self._status.setText(text('bad_target', why=text('why.no_evidence')))
        else:
            self._status.setText(text('prep_ms', ms=self.metrics['prepare_ms']))
        self._show_alts()
        return self.prep

    def _invalidate(self, *_):
        if self.prep is not None:
            self.prep = None
            self._show_alts()

    def _show_alts(self):
        prep = self.prep
        alts = (prep or {}).get('alternatives') or []
        timed_race = bool(prep) and not prep['target'].get('laps')
        self._alts.setRowCount(len(alts))
        for r, a in enumerate(alts):
            rel = a.get('vs_best')
            if prep['best'] == a['id']:
                vs = text('rel.best')
            elif a['id'] in prep['ranked'] and rel:
                fmt = (lambda d: f'{d:+d} v') if timed_race else (lambda d: f'{d:+.1f} s')
                vs = text(f"rel.{rel['relation']}", lo=fmt(rel['diffs'][0]), hi=fmt(rel['diffs'][1]))
            else:
                vs = text('rel.unranked')
            res = '—' if not a.get('base') else (text('res.laps', n=a['base']['laps']) if timed_race
                                                 else text('res.time', t=_hms(a['base']['time_s'])))
            row = (alt_name(a), a['stops'], '/'.join(str(n) for n in a['stints']) if a.get('stints') else '—',
                   text(f"class.{a['feasible']}"), res, vs, '; '.join(text(f'note.{w}') for w in a['why']) or '—')
            for c, v in enumerate(row):
                cell = QTableWidgetItem(str(v))
                cell.setData(Qt.UserRole, a['id'])
                self._alts.setItem(r, c, cell)
        self._text.setText('\n'.join(self.lines()))
        self._enable()

    def lines(self):
        """The reasons, the sensitivity and the invalidating conditions (also what the Engineer reads once frozen)."""
        prep = self.prep
        if not prep:
            return []
        alts = {a['id']: a for a in prep['alternatives']}
        timed_race = not prep['target'].get('laps')
        fmt = (lambda d: f'{d:+d} v') if timed_race else (lambda d: f'{d:+.1f} s')
        out = []
        for code, v in prep['reasons']:
            if code == 'feasible':
                best = alts[prep['best']]
                out.append(text('r.best', name=alt_name(best), cls=text(f"class.{v['class']}"),
                                stints='/'.join(str(n) for n in v['stints'])))
            elif code in ('worse', 'tradeoff', 'indistinguishable'):
                out.append(text(f'r.{code}', name=alt_name(alts[v['id']]), cls=text(f"class.{v['class']}"),
                                lo=fmt(v['diffs'][0]), hi=fmt(v['diffs'][1])))
            elif code == 'untimed':
                out.append(text('r.untimed', n=v['n'], why='; '.join(text(f'note.{w}') for w in v['why'])))
            elif code == 'tight_warning':
                out.append(text('r.tight', items=', '.join(f'{x:g} % ({k})' for k, x in (v['thresholds'] or {}).items())))
        if not prep['best']:
            out.append(text('r.none'))
        sens = prep['sensitivity']
        show = (lambda c: f"{c['laps']} v") if timed_race else (lambda c: _hms(c['time_s']))
        if sens.get('by'):
            out.append(text('s.pace', a=show(sens['by']['pace_s'][0]), b=show(sens['by']['pace_s'][1])))
            out.append(text('s.loss', a=show(sens['by']['stop_loss_s'][0]), b=show(sens['by']['stop_loss_s'][1])))
        for c in sens.get('invalid_if') or ():
            inside = text('inv.inside') if c.get('inside_range') else ''
            if c['code'] in ('fuel_over', 've_over'):
                out.append(text(f"inv.{c['code']}", v=c['value'], o=_v(c['observed_high']), inside=inside))
            elif c['code'] == 'trend_over':
                out.append(text('inv.trend_over', v=c['value'], stops=c['stops'], o=_v(c['observed_high']), inside=inside))
            elif c['code'] == 'pace_band':
                out.append(text('inv.pace_band', laps=c['laps'], a=c['from_s'], b=_v(c['to_s'])))
            else:
                out.append(text('inv.not_modelled'))
        return out

    def chosen(self):
        rows = self._alts.selectionModel().selectedRows() if self._alts.selectionModel() else []
        if not rows or not self.prep:
            return None
        aid = self._alts.item(rows[0].row(), 0).data(Qt.UserRole)
        a = next((x for x in self.prep['alternatives'] if x['id'] == aid), None)
        return a if a and a['feasible'] in ('robust', 'tight') and a.get('stints') else None

    # -- freeze ------------------------------------------------------------------------------------------------------
    def freeze(self):
        """The chosen alternative, its evidence and reasons, frozen as a plan of the Competition Center's event."""
        from stintoryx.strategy import competition as comp
        alt = self.chosen()
        if alt is None:
            self._status.setText(text('freeze.none'))
            return None
        bar = self.competition
        if bar is None or bar.current is None or bar._fit() != 'ok':
            self._status.setText(text('freeze.no_event'))
            return None
        t, _why = self.target()
        if t is None or getattr(self, '_prep_key', None) != (self._gen, tuple(sorted(self._selected())),
                                                              tuple(sorted({k: v for k, v in t.items()
                                                                            if k != 'savings'}.items()))):
            self._status.setText(text('freeze.stale'))
            return None
        snap = sv.snapshot(self.params, self.prep, alt['id'])
        cond = {'weather': bar._weather.currentData(), 'rain': bar._rain.currentData(), 'track_c': bar._track_c.text(),
                'compound': bar._compound.text()}
        try:
            plan = comp.freeze_strategy(bar.current['id'], snap, sv.outputs(self.params, self.prep['target'], alt), cond,
                                        path=bar.path)
        except (OSError, ValueError) as exc:
            why = str(exc)
            self._status.setText(text('freeze.failed', why=text('freeze.identity') if why == 'identity' else why))
            return None
        bar._reload_current()
        bar.refresh()
        self._status.setText(text('freeze.done', at=plan['frozen_at'][:19].replace('T', ' ')))
        self.frozen.emit(plan)
        return plan

    def _enable(self):
        self._btn_read.setEnabled(self._identity.count() > 0)
        self._busy.setVisible(self._req is not None)
        self._btn_prepare.setEnabled(bool(self.params))
        self._btn_load.setEnabled(bool((self.params or {}).get('loads')))
        self._btn_freeze.setEnabled(self.chosen() is not None)

    def stop(self):
        self._auto.stop()
        self._gen += 1
        self._req = None
        self._reader.cancel(silent=True)
        self._enable()

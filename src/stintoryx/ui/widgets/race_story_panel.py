"""RACE-DATA-01: the «Reconstrucción» sub-tab of Historial > Análisis de carrera. It shows which catalogue recordings
are of this race (stintoryx.sessions.race_link, on evidence), the merged chronology (XML + confirmed recording laps), the labelled
analysis (stintoryx.sessions.race_story) and the way to the existing pages: Telemetry (from the lap tables), Compare A/B, the Lab,
the Engineer and the Competition Center. Reads stay in the existing isolated readers."""
from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from stintoryx.sessions import race_link as rl
from stintoryx.telemetry import race_multi as rm
from stintoryx.sessions import race_story as rs
from stintoryx.ui.widgets.race_history_panel import text_label
from stintoryx.ui.widgets.race_story_texts import text

MAX_DETAIL_H = 12.0          # the Stint reader reads a whole recording: longer ones are not read from here


def _multi_reader(parent):
    """RACE-DATA-02: reads the race's result files and recovers restarted recordings, in its own process."""
    from stintoryx.ui.widgets.race_catalog_worker import CatalogReader

    class MultiReader(CatalogReader):
        MODULE = 'stintoryx.telemetry.race_multi'
        BASE_TIMEOUT_MS = 60000
        PER_ITEM_TIMEOUT_MS = 60000            # per restarted recording recovered (real: 7 s for 102 MB)
    return MultiReader(parent)


def source_label(src):
    """«file · tramo k/n» for an epoch recovered by SEGMENT-01, the file name otherwise."""
    name = Path(src['file'] or src['path']).name
    return text('src.segment', file=name, k=src['segment'], n=src['of']) if src.get('segment') else name


def _n(v, fmt='{}'):
    return text('na') if v is None else fmt.format(v)


def _table(cols):
    t = QTableWidget(0, len(cols))
    t.setHorizontalHeaderLabels(cols)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.verticalHeader().hide()
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
    t.horizontalHeader().setStretchLastSection(True)
    return t


def _fill(t, rows):
    t.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, v in enumerate(row):
            t.setItem(r, c, QTableWidgetItem(str(v)))


class RaceStoryPanel(QWidget):
    ab_requested = Signal(str, str)           # catalogue lap_uid of the fast and of the slow lap
    lap_selected = Signal(int)                # an XML lap chosen in the chronology (Telemetry follows it)
    lab_requested = Signal(str)               # SHA-256 of the confirmed recording
    competition_requested = Signal()
    telemetry_selected = Signal(object)       # RACE-DATA-02: {'path', 'sha', 'segment', 'start', 'end', 'laps'}
    strategy_requested = Signal(object)       # STRATEGY-V3: (car model, circuit) of the race on screen

    def __init__(self, analysis_panel, parent=None):
        super().__init__(parent)
        from stintoryx.ui.widgets.race_stint_panel import StintReader
        self._panel = analysis_panel
        self.analysis, self.links, self.timeline, self.story, self.track_c, self.sittings = None, [], None, None, {}, None
        self.metrics = {}
        # RACE-DATA-02: the whole race (every result file and source), its final result and recovered epochs (cached
        # per recording SHA for this Stintoryx session; nothing is written to disk but the reader's private folder)
        self.multi, self._race, self._recovered, self._work, self._detail_queue = None, None, {}, None, []
        self._tel_by_key = {}
        self._stint, self._chain = StintReader(self), _multi_reader(self)
        self._stint.finished.connect(self._on_detail)
        self._stint.failed.connect(lambda _rid, why: self._status.setText(why))
        self._chain.finished.connect(self._on_multi)
        self._chain.failed.connect(self._on_multi_failed)
        self._gen = 0
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(text_label(text('intro')))
        self._links = _table([text(f'col.{c}') for c in ('file', 'status', 'laps', 'clock', 'time', 'why')])
        self._links.setMaximumHeight(130)
        root.addWidget(self._links)
        self._cover = text_label('')
        root.addWidget(self._cover)
        self._rows = _table([text(f'tl.{c}') for c in ('lap', 'stint', 'xml', 'p', 'pit', 'file', 'n', 'tel', 'gps', 'ok',
                                                        'temp')])
        self._rows.setMinimumHeight(200)
        self._rows.setSelectionMode(QAbstractItemView.ExtendedSelection)   # one lap or a run of laps
        self._rows.itemSelectionChanged.connect(self._row_selected)
        root.addWidget(self._rows, 1)
        self._text = text_label('')
        self._text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        root.addWidget(self._text)
        row = QHBoxLayout()
        self._btn_chain = QPushButton(text('chain_btn'))
        self._btn_chain.clicked.connect(self.rebuild_sittings)
        self._btn_open = QPushButton(text('open_btn'))
        self._btn_open.clicked.connect(self.open_selection)
        self._btn_detail = QPushButton(text('detail_btn'))
        self._btn_detail.clicked.connect(self.read_detail)
        self._btn_ab = QPushButton(text('ab_btn'))
        self._btn_ab.clicked.connect(self.compare_fast_slow)
        self._btn_lab = QPushButton(text('lab_btn'))
        self._btn_lab.clicked.connect(self.open_lab)
        self._btn_comp = QPushButton(text('comp_btn'))
        self._btn_comp.clicked.connect(self.competition_requested.emit)
        from stintoryx.ui.widgets.strategy_v3_texts import text as v3_text
        self._btn_strategy = QPushButton(v3_text('story_btn'))
        self._btn_strategy.clicked.connect(self.use_for_strategy)
        row2 = QHBoxLayout()                       # two rows: the buttons fit at 1440p
        for lay, buttons in ((row, (self._btn_chain, self._btn_open, self._btn_detail)),
                             (row2, (self._btn_ab, self._btn_lab, self._btn_comp, self._btn_strategy))):
            for btn in buttons:
                lay.addWidget(btn)
            lay.addStretch(1)
            root.addLayout(lay)
        self._status = text_label('')
        root.addWidget(self._status)
        self._enable()

    # -- input ------------------------------------------------------------------------------------------------------
    def set_analysis(self, analysis, sessions):
        """A new race on screen: its links against the catalogue `sessions` (RealSessionInfo), its chronology and
        analysis. Earlier reads (detail, sittings) are dropped."""
        self._gen += 1
        self._stint.cancel(silent=True)
        self._chain.cancel(silent=True)
        self._drop_work()
        self.analysis, self.track_c, self.sittings = analysis, {}, None
        self.multi, self._race, self._detail_queue = None, analysis, []
        t = time.perf_counter()
        self._sessions = list(sessions or [])
        self.links = rl.link_all(rl.race_facts(analysis), sessions or []) if analysis else []
        self.timeline = rl.timeline(analysis, self.links) if analysis else None
        self.story = rs.story(analysis) if analysis else None
        self.metrics = {'link_s': round(time.perf_counter() - t, 4), 'recordings': len(sessions or [])}
        self._status.setText('')
        self._show()
        return self.links

    def confirmed(self):
        return rl.confirmed(self.links)

    def _row_selected(self):
        rows = self._rows.selectionModel().selectedRows()
        tl = (self.timeline or {}).get('rows') or []
        # the analysis page numbers the laps of ITS file: only when that file is the race's final result
        if rows and rows[0].row() < len(tl) and self._race is self.analysis:
            self.lap_selected.emit(tl[rows[0].row()]['lap'])
        self._btn_open.setEnabled(self.selection()[0] is not None)

    def selection(self):
        """(selection, reason): the selected laps as ONE interval of ONE source - every lap with its verified
        recording lap, all from the same source, consecutive - or (None, why)."""
        tl = (self.timeline or {}).get('rows') or []
        idx = sorted(i.row() for i in self._rows.selectionModel().selectedRows() if i.row() < len(tl))
        if not idx:
            return None, 'sel_none'
        tels = [tl[i]['tel'] for i in idx]
        if any(t is None or not t.get('matched') or not t.get('verified') or None in t['gps'] for t in tels):
            return None, 'sel_no_tel'
        if len({(t.get('sha') or t['path'], t.get('segment')) for t in tels}) > 1:
            return None, 'sel_sources'
        if idx != list(range(idx[0], idx[-1] + 1)) or any(b['n'] != a['n'] + 1 for a, b in zip(tels, tels[1:])):
            return None, 'sel_gap'
        first, last = tels[0], tels[-1]
        return {'path': first['path'], 'sha': first.get('sha'), 'segment': first.get('segment'),
                'of': first.get('of'), 'file': first['file'], 'start': float(first['gps'][0]),
                'end': float(last['gps'][1]), 'laps': (tl[idx[0]]['lap'], tl[idx[-1]]['lap'])}, None

    def open_selection(self):
        sel, why = self.selection()
        if sel is None:
            self._status.setText(text(why))
            return None
        self.telemetry_selected.emit(sel)
        return sel

    def tel_of(self, lap):
        """The confirmed recording lap of XML lap `lap` (path, GPS interval, uid), or None."""
        if self.multi is not None and self.multi['final'] and self._race is not self.analysis:
            # RACE-DATA-02: the file on screen is an earlier sitting: its lap may be an attempt driven again later
            mine = next((l for l in (self.analysis or {}).get('laps') or () if l['lap'] == lap), None)
            return self._tel_by_key.get(rm.attempt(mine)) if mine else None
        row = next((r for r in (self.timeline or {}).get('rows') or () if r['lap'] == lap), None)
        tel = (row or {}).get('tel')
        return tel if tel and tel.get('matched') and tel.get('verified') else None

    def _enable(self):
        conf = self.confirmed() or self._final_sources()
        self._btn_detail.setEnabled(bool(conf))
        self._btn_lab.setEnabled(bool(conf))
        self._btn_open.setEnabled(self.selection()[0] is not None)
        self._btn_ab.setEnabled(self._fast_slow_uids() is not None)
        self._btn_chain.setEnabled(self.analysis is not None)
        self._btn_comp.setEnabled(self.analysis is not None)
        self._btn_strategy.setEnabled(self.analysis is not None)

    # -- display ----------------------------------------------------------------------------------------------------
    def _final_sources(self):
        return [s for s in (self.multi or {}).get('sources') or () if s.get('role') == 'final']

    def _tel(self, origin, t):
        s = {x['id']: x for x in self.multi['sources']}.get(origin['source']) if origin else None
        return None if s is None else {
            'file': source_label(s), 'path': s['path'], 'sha': s['sha'], 'segment': s['segment'], 'of': s['of'],
            'n': origin['n'], 't': t, 'gps': origin['gps'], 'verified': True, 'uid': origin['uid'], 'matched': True,
            'source': s['id']}

    def _multi_timeline(self):
        """The final result as RACE-DATA-01 chronology rows, each lap with the exact source of its telemetry."""
        m = self.multi
        self._tel_by_key = {a['key']: self._tel(a['origin'], a['t']) for a in m['replaced'] if a['origin']}
        rows = []
        for r in m['rows']:
            tel = self._tel(r['origin'], r['xml']['time_s'])
            if tel and r['key']:
                self._tel_by_key[r['key']] = tel
            rows.append({'lap': r['lap'], 'stint': r['stint'], 'xml': r['xml'], 'tel': tel,
                         'ambiguous': len(r['ambiguous'])})
        return {'rows': rows, 'extra': [], 'covered': m['covered'], 'laps': len(rows)}

    def _show(self):
        if self.multi is not None:
            return self._show_multi()
        rows = []
        for x in self.links:
            rec = x['recording']
            utc = datetime.fromtimestamp(rec['utc'], timezone.utc).strftime('%Y-%m-%d %H:%M:%S') if rec['utc'] else text('na')
            rows.append((rec['file'], text(f"st.{x['status']}"), f"{x['matched']}/{x['overlap']}",
                         _n(x['clock_s'], '{:+.3f}'), f"{utc} · {text('t.' + x['time'])}",
                         ', '.join(text(f'why.{w}') for w in x['reasons']) or '—'))
        _fill(self._links, rows)
        tl = self.timeline
        if tl is None:
            _fill(self._rows, [])
            self._cover.setText('')
            self._text.setText('')
            self._enable()
            return
        self._cover.setText(text('cover', laps=tl['laps'], covered=tl['covered'], extra=len(tl['extra']))
                            if self.confirmed() else text('none'))
        out = []
        for r in tl['rows']:
            x, t = r['xml'], r['tel'] or {}
            pit = text('in') if x['pit'] else text('out') if x['out'] else ''
            out.append((r['lap'], _n(r['stint']), _n(x['time_s'], '{:.3f}'), _n(x['p']), pit,
                        Path(t['file']).stem[-20:] if t else text('na'), _n(t.get('n')), _n(t.get('t'), '{:.3f}'),
                        f"{t['gps'][0]:.2f}–{t['gps'][1]:.2f}" if t and None not in t['gps'] else text('na'),
                        (text('yes') if t.get('matched') else text('no')) if t else text('na'),
                        _n(self.track_c.get(r['lap']), '{:.1f}')))
        _fill(self._rows, out)
        self._text.setText('\n'.join(self.lines()))
        self._enable()

    def lines(self):
        """The labelled analysis lines (also what the Engineer reads)."""
        s, out = self.story, []
        if s is None:
            return out
        out.append(text('pace', median=_n(s['median'], '{:.3f}'), green=s['green'], laps=s['laps'],
                        trend=_n(s['trend'], '{:+.4f}')))
        for st in s['stints']:
            state = '' if st['compatible'] else text('stint.incomplete') if not st['complete'] else text('stint.few')
            out.append(text('stint', n=st['n'], a=st['first'], b=st['last'], compound=st['compound'] or text('na'),
                            green=st['green'], median=_n(st['median'], '{:.3f}'), mad=_n(st['mad'], '{:.3f}'),
                            trend=_n(st['trend'], '{:+.4f}'),
                            change=text('stint.change', v=f"{st['change']:+.3f}") if st['change'] is not None else '',
                            state=state))
        for d in s['stint_deltas']:
            out.append(text('delta', n=d['n'], base=d['base'], d=f"{d['median_delta']:+.3f}", m=_n(d['mad_delta'], '{:+.3f}')))
        if s['slow']:
            out.append(text('slow', rows=', '.join(text('slow.row', lap=x['lap'], over=x['over_s'],
                                                        contact=text('slow.contact') if x['contact'] else '')
                                                   for x in s['slow'][:12])))
        if s['fast_slow']:
            out.append(text('fs', f=s['fast_slow']['fast_median'], s=s['fast_slow']['slow_median']))
        if s['stops']:
            out.append(text('stops', rows=', '.join(f"{x['lap']}: {_n(x['loss_s'], '{} s')}" for x in s['stops'])))
        c = s.get('conditions')
        if c and c['n'] >= 8:
            out.append(text('cond', n=c['n'], r=c['range_c'], t=_n(c['temp_rho']), o=_n(c['order_rho'])))
        else:
            out.append(text('cond.na'))
        weather = next((x['recording'].get('weather') for x in self.confirmed() if x['recording'].get('weather')), None)
        if weather:
            out.append(text('weather', w=weather))
        if self.sittings:
            out.append(self._sittings_line())
        out += self._multi_lines()
        out.append(text('hyp'))
        return out

    # -- the whole race (RACE-DATA-02) ------------------------------------------------------------------------------
    def _show_multi(self):
        m = self.multi
        rows = []
        for s in m['sources']:
            best = max(s['links'].values(), key=lambda v: (v['status'] == 'confirmed', v['matched']), default={})
            utc = datetime.fromtimestamp(s['utc'], timezone.utc).strftime('%Y-%m-%d %H:%M:%S') if s['utc'] else text('na')
            covers = sum(1 for r in m['rows'] if r['origin'] and r['origin']['source'] == s['id'])
            rows.append((source_label(s), text(f"role.{s['role']}"), f"{covers}/{s['verified']}",
                         _n(best.get('clock_s'), '{:+.3f}'), f"{utc} · {len(s['confirmed_in'])}/{len(m['files'])}",
                         ', '.join(text(f'why.{w}') for w in best.get('reasons') or ()) or '—'))
        for e in m['epochs']:
            if (e['sha'], e['segment']) not in {s['id'] for s in m['sources']}:
                rows.append((text('src.segment', file=Path(e['path']).name, k=e['segment'], n=e['of']),
                             text(f"role.{e['role']}"), f"0/{e['verified']}", text('na'),
                             f"{e['t_first']:.2f}–{e['t_last']:.2f} s", e['reason'] or '—'))
        _fill(self._links, rows)
        if m['final'] is None:
            self._cover.setText(text(f"multi.unresolved.{m['unresolved']}", n=len(m['files']),
                                     files=', '.join(getattr(self, '_unread', ()) or ()) or '—'))
            _fill(self._rows, [])
            self._text.setText('\n'.join(self._multi_lines()))
            self._enable()
            return
        self._cover.setText(text('multi.cover', file=m['final'], n=len(m['files']), laps=len(m['rows']),
                                 covered=m['covered'], sources=len(self._final_sources())))
        out = []
        for r in self.timeline['rows']:
            x, t = r['xml'], r['tel'] or {}
            pit = text('in') if x['pit'] else text('out') if x['out'] else ''
            out.append((r['lap'], _n(r['stint']), _n(x['time_s'], '{:.3f}'), _n(x['p']), pit,
                        t['file'] if t else (text('ambiguous') if r['ambiguous'] else text('na')), _n(t.get('n')),
                        _n(t.get('t'), '{:.3f}'),
                        f"{t['gps'][0]:.2f}–{t['gps'][1]:.2f}" if t and None not in t['gps'] else text('na'),
                        text('yes') if t else text('na'), _n(self.track_c.get(r['lap']), '{:.1f}')))
        _fill(self._rows, out)
        self._text.setText('\n'.join(self.lines()))
        self._enable()

    def _multi_lines(self):
        m = self.multi
        if not m:
            return []
        src = {s['id']: s for s in m['sources']}
        out = []
        if m['final'] and m['longer_abandoned']:
            out.append(text('multi.longer'))
        for c in m['coverage']:
            if c['covered']:
                out.append(text('multi.stint', n=c['n'], a=c['first'], b=c['last'], covered=c['covered'], laps=c['laps'],
                                src=', '.join(f"{source_label(src[x['source']])} ({x['laps']})" for x in c['sources'])))
            else:
                out.append(text('multi.stint_none', n=c['n'], a=c['first'], b=c['last']))
        if m['gaps']:
            out.append(text('multi.gaps', rows=', '.join(f'{a}–{b}' if a != b else str(a) for a, b in m['gaps'])))
        amb = sum(1 for r in m['rows'] if r['ambiguous'])
        if amb:
            out.append(text('multi.ambiguous', n=amb))
        for r in m['resumes']:
            if r['lap'] is None:
                continue
            out.append(text('multi.resume', file=r['key'], lap=r['lap'], t=_n(r['session_s'], '{:.1f}'),
                            back=text('multi.rewind', s=f"{r['rewind_s']:.0f}") if r['rewind_s'] else '',
                            h=_n(r['since_prev_start_h'], '{:.1f}')))
        for e in m['epochs']:
            if e['rewind_s']:
                out.append(text('multi.epoch_rewind', file=Path(e['path']).name, k=e['segment'], n=e['of'],
                                t=f"{e['t_last']:.1f}", s=f"{e['rewind_s']:.1f}"))
            if e['role'] in ('discarded', 'undetermined', 'unverified', 'rejected', 'not_offered'):
                out.append(text(f"multi.epoch.{e['role']}", k=e['segment'], n=e['of'], v=e['verified'],
                                laps=f"{min(e['laps'])}–{max(e['laps'])}" if e['laps'] else '—',
                                why=e['reason'] or '—'))
        dup = [o for o in m['overlaps'] if o['kind'] == 'duplicate']
        red = [o for o in m['overlaps'] if o['kind'] == 'redriven']
        if red:
            out.append(text('multi.redriven_pairs', n=len(red), rows='; '.join(
                f"{source_label(src[o['a']])} / {source_label(src[o['b']])} {o['from_s']:.0f}–{o['to_s']:.0f} s"
                for o in red[:6])))
        if dup:
            out.append(text('multi.duplicates', n=len(dup)))
        replaced = m['replaced']
        if replaced:
            out.append(text('multi.replaced', n=len(replaced), rec=sum(1 for a in replaced if a['origin'])))
        if m['redriven']:
            d = m['redriven']
            out.append(text('multi.redriven', n=d['laps'], a=d['from'], b=d['to'], first=f"{d['replaced_median_s']:.3f}",
                            final=f"{d['final_median_s']:.3f}", d=f"{d['delta_s']:+.3f}"))
        return out

    def engineer_coverage(self):
        """For the Engineer: per stint the verified telemetry and its sources (None without a resolved rebuild)."""
        if not self.multi or not self.multi['final']:
            return None
        return rm.engineer_coverage(self.multi, {s['id']: source_label(s) for s in self.multi['sources']})

    def final_paths(self):
        """Catalogue recordings (never a temporary epoch copy) that give telemetry to the final result."""
        return sorted({s['path'] for s in self._final_sources() if s['segment'] is None})

    def _sittings_line(self):
        rows = []
        for x in self.sittings:
            date = datetime.fromtimestamp(x['start_utc'], timezone.utc).strftime('%Y-%m-%d %H:%M') if x['start_utc'] else '—'
            rows.append(text('chain.row', date=date, laps=x['laps'], carried=x['carried'], new=x['new'],
                             replaced=text('chain.replaced', n=x['replaced']) if x['replaced'] else ''))
        return text('chain', rows='; '.join(rows)) if len(self.sittings) > 1 else text('chain.none')

    # -- telemetry detail (one confirmed recording, isolated Stint reader) --------------------------------------------
    def read_detail(self):
        if self.multi is not None and self.multi['final']:
            return self._read_multi_detail()
        conf = self.confirmed()
        if not conf:
            return False
        rec = max(conf, key=lambda x: x['matched'])['recording']
        hours = (rec.get('duration_s') or 0) / 3600
        if hours > MAX_DETAIL_H:
            self._status.setText(text('detail_long', h=f'{hours:.1f}', max=MAX_DETAIL_H))
            return False
        self._detail_rec, self._detail_t, self._detail_gen = rec, time.perf_counter(), self._gen
        self._status.setText(text('detail_reading', file=rec['file']))
        self._stint.start({'path': rec['path']})
        return True

    def _read_multi_detail(self):
        """Every source of the final result: epochs from the recovery pass (same copy, already read), then each
        catalogue recording in the Stint reader, one at a time, within MAX_DETAIL_H hours in total."""
        m, self.track_c, self._detail_missing = self.multi, {}, []
        rec_by_sha = {r['sha']: r for r in self._recovered.values()}
        for row in m['rows']:
            o = row['origin']
            if o and o['source'][1] is not None:        # an epoch: its laps' temperatures came with the recovery
                seg = next((s for s in (rec_by_sha.get(o['source'][0]) or {}).get('segments') or ()
                            if s['segment'] == o['source'][1]), None)
                v = ((seg or {}).get('track_c') or {}).get(str(o['n']))
                if v is not None:
                    self.track_c[row['lap']] = v
                elif seg and seg.get('track_status') not in (None, 'ok', 'verified'):
                    label = text('src.segment', file=Path(rec_by_sha[o['source'][0]]['path']).name, k=seg['segment'],
                                 n=seg['of'])
                    if (label, seg['track_status']) not in self._detail_missing:
                        self._detail_missing.append((label, seg['track_status']))
        queue, hours = [], 0.0
        for s in self._final_sources():
            if s['segment'] is None:
                session = next((x for x in self._sessions if str(x.file_path) == str(s['path'])), None)
                hours += (getattr(session, 'gps_duration_s', 0) or 0) / 3600
                queue.append(s)
        if hours > MAX_DETAIL_H:
            self._status.setText(text('detail_long', h=f'{hours:.1f}', max=MAX_DETAIL_H))
            queue = []
        self._detail_queue, self._detail_t, self._detail_gen = queue, time.perf_counter(), self._gen
        return self._next_detail()

    def _next_detail(self):
        if not self._detail_queue:
            self.story = rs.story(self._race, self.track_c)
            self.metrics['detail_s'] = round(time.perf_counter() - self._detail_t, 2)
            self.metrics['detail_laps'] = len(self.track_c)
            self._show()
            missing = '; '.join(text('detail_missing', file=f, why=w) for f, w in getattr(self, '_detail_missing', ()))
            self._status.setText(' '.join(x for x in (text('detail_done', n=len(self.track_c),
                                                               s=self.metrics['detail_s']), missing) if x))
            return True
        s = self._detail_queue.pop(0)
        self._detail_rec = {'sha': s['sha'], 'file': s['file'], 'path': s['path'], 'source': s['id']}
        self._status.setText(text('detail_reading', file=s['file']))
        self._stint.start({'path': s['path']})
        return True

    def _on_detail(self, _rid, items):
        if getattr(self, '_detail_gen', None) != self._gen:
            return None                           # another race is on screen now
        if self.multi is not None and self.multi['final']:
            return self._on_multi_detail(items)
        result = next((i.get('result') for i in items if i.get('type') == 'result'), None)
        if not isinstance(result, dict) or result.get('file_sha256') != self._detail_rec.get('sha'):
            self._status.setText(text('none'))
            return None
        by_uid = {}
        for lap in result.get('laps') or ():
            temp = ((lap.get('channels') or {}).get('Track Temperature') or {}).get('values') or [{}]
            if temp[0].get('avg') is not None and not lap.get('pit'):
                by_uid[lap.get('lap_uid')] = temp[0]['avg']
        prefix = (self._detail_rec.get('sha') or '') + ':'
        self.track_c = {}
        for r in self.timeline['rows']:
            t = r['tel']
            if t and t['file'] == self._detail_rec['file'] and t.get('matched'):
                uid = t['uid'][len(prefix):] if (t['uid'] or '').startswith(prefix) else t['uid']
                if uid in by_uid:
                    self.track_c[r['lap']] = round(by_uid[uid], 1)
        self.story = rs.story(self.analysis, self.track_c)
        self.metrics['detail_s'] = round(time.perf_counter() - self._detail_t, 2)
        self.metrics['detail_laps'] = len(self.track_c)
        self._show()
        self._status.setText(text('detail_done', n=len(self.track_c), s=self.metrics['detail_s']))
        return self.track_c

    def _on_multi_detail(self, items):
        result = next((i.get('result') for i in items if i.get('type') == 'result'), None)
        rec = self._detail_rec
        if isinstance(result, dict) and result.get('file_sha256') == rec.get('sha'):
            by_uid = {}
            for lap in result.get('laps') or ():
                temp = ((lap.get('channels') or {}).get('Track Temperature') or {}).get('values') or [{}]
                if temp[0].get('avg') is not None and not lap.get('pit'):
                    by_uid[lap.get('lap_uid')] = temp[0]['avg']
            prefix = (rec.get('sha') or '') + ':'
            for row in self.multi['rows']:
                o = row['origin']
                if o and o['source'] == rec['source']:
                    uid = o['uid'][len(prefix):] if (o['uid'] or '').startswith(prefix) else o['uid']
                    if uid in by_uid:
                        self.track_c[row['lap']] = round(by_uid[uid], 1)
        return self._next_detail()

    # -- the whole race: its result files, sittings and sources (RACE-DATA-02, isolated reader) ---------------------
    def rebuild_sittings(self):
        """Read every LMU result of this entry and circuit, keep the ones of THIS race (race_multi.same_race), recover
        the restarted recordings of its UTC span (SEGMENT-01 + D1, private folder) and rebuild the whole race."""
        a = self.analysis
        if a is None:
            return False
        races = [r for r in getattr(self._panel, 'races', None) or () if r.get('source') == 'lmu' and r.get('session')
                 and r.get('car') == a['race'].get('vehicle') and r.get('track') == a['race']['track']]
        me = next((r['path'] for r in races if Path(r['path']).name == a['race'].get('file')), None)
        if not races or me is None:
            self.sittings = []
            self._show()
            return False
        self._chain.cancel(silent=True)            # the previous reader is gone before its folder is removed
        self._drop_work()
        cands = [c for c in rm.recover_candidates(self._sessions, a['race'].get('track'))
                 if c['sha'] not in self._recovered]
        self._work = rm.new_work_dir() if cands else None
        rm.remove_work(keep=[self._work] if self._work else ())        # folders left by an interrupted Stintoryx
        self._chain_gen, self._chain_t = self._gen, time.perf_counter()
        self._status.setText(text('chain_reading'))
        # every result goes to the reader: it puts `me` first, applies MAX_RACES and reports what it left out
        self._chain.start({'races': [{'path': r['path'], 'session': r['session']} for r in races],
                           'me': me, 'recover': cands, 'work': str(self._work) if self._work else ''},
                          item_count=max(1, len(cands)))
        return True

    def _drop_work(self):
        if self._work is not None:
            rm.remove_work(self._work)
            self._work = None

    def _on_multi_failed(self, _rid, why):
        self._drop_work()
        if getattr(self, '_chain_gen', None) == self._gen:
            self._status.setText(text('chain_failed', why=why))

    def _on_multi(self, _rid, items):
        self._drop_work()                          # the reader has exited: its private copies go now
        chain = next((i for i in items if i.get('type') == 'chain'), None)
        if chain is None or getattr(self, '_chain_gen', None) != self._gen:
            return None
        for i in items:
            if i.get('type') == 'recovered' and i['result'].get('sha') and not i['result'].get('error'):
                self._recovered[i['result']['sha']] = i['result']
        analyses = chain['analyses']
        if not analyses:                           # the file on screen itself could not be read again
            self._status.setText(text('chain_failed', why='read_failed'))
            return None
        # a result with no laps of yours cannot be a sitting of this race (each one carries the laps already driven)
        blocking = [e for e in chain.get('errors') or () if e.get('reason') != 'no_laps']
        incomplete = 'unreadable' if blocking else 'truncated' if chain.get('truncated') else None
        recovered = [r for sha, r in self._recovered.items()
                     if any(getattr(s, 'file_sha256', None) == sha for s in self._sessions)]
        t = time.perf_counter()
        self.multi = rm.reconstruct(analyses, self._sessions, recovered, incomplete=incomplete)
        self._unread = [e['file'] for e in blocking]
        self.metrics.update(join_s=round(time.perf_counter() - t, 4),
                            chain_s=round(time.perf_counter() - self._chain_t, 2), files=len(analyses),
                            recovered=len(recovered))
        self.sittings = self.multi['sittings']
        if self.multi['final']:
            final = analyses[self.multi['final']]
            self._race = self.analysis if final['race'].get('file') == self.analysis['race'].get('file') else final
            self.timeline = self._multi_timeline()
            self.story, self.track_c = rs.story(self._race), {}
        else:                                      # no certified final: back to the file on screen and its own links
            self._race, self._tel_by_key, self.track_c = self.analysis, {}, {}
            self.timeline = rl.timeline(self.analysis, self.links)
            self.story = rs.story(self.analysis)
        self._status.setText(text('chain_done', n=len(analyses), s=self.metrics['chain_s']))
        self._show()
        return self.multi

    # -- navigation -------------------------------------------------------------------------------------------------
    def _fast_slow_uids(self):
        """The fastest and the slowest green lap that both have their confirmed, D1-verified recording lap."""
        if not self.story or not self.timeline:
            return None
        # catalogue recordings only: an epoch copy is temporary and Compare A/B reads the catalogue's laps
        ok = {r['lap']: r['tel'] for r in self.timeline['rows'] if r['tel'] and r['tel'].get('matched')
              and r['tel'].get('verified') and r['tel'].get('uid') and r['tel'].get('segment') is None}
        green = sorted((l for l in rs._green(self._race or self.analysis) if l['lap'] in ok), key=lambda l: l['time_s'])
        if len(green) < 2:
            return None
        return ok[green[0]['lap']]['uid'], ok[green[-1]['lap']]['uid']

    def compare_fast_slow(self):
        uids = self._fast_slow_uids()
        if uids is None:
            self._status.setText(text('ab_none'))
            return None
        self.ab_requested.emit(*uids)
        return uids

    def open_lab(self):
        if self.multi is not None and self.multi['final']:
            sel, _why = self.selection()
            files = [s for s in self._final_sources() if s['segment'] is None]
            if sel is not None and sel['segment'] is not None:
                files = []                                 # the selected laps are of a temporary epoch copy
            elif sel is not None:
                files = [s for s in files if s['path'] == sel['path']]
            if not files:
                self._status.setText(text('lab_segment'))
                return None
            sha = max(files, key=lambda s: sum(1 for r in self.multi['rows']
                                               if r['origin'] and r['origin']['source'] == s['id']))['sha']
            self.lab_requested.emit(sha)
            return sha
        conf = self.confirmed()
        if not conf:
            return None
        sha = max(conf, key=lambda x: x['matched'])['recording']['sha']
        self.lab_requested.emit(sha)
        return sha

    def use_for_strategy(self):
        """STRATEGY-V3: this race's car model and circuit as strategy evidence (all its results are read there)."""
        race = (self._race or self.analysis or {}).get('race') if (self._race or self.analysis) else None
        if not race:
            return None
        ident = (race.get('car'), race.get('track'))
        self.strategy_requested.emit(ident)
        return ident

    def stop(self):
        self._gen += 1
        self._stint.cancel(silent=True)
        self._chain.cancel(silent=True)
        self._drop_work()

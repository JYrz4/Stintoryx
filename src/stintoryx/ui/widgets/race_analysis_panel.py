"""RACE-LOG-02: Historial > Análisis de carrera. Races from LMU's result files and Stintoryx's race logs, analysed in a
separate read-only process (stintoryx.sessions.race_analysis); an event opens its lap in the telemetry when the catalogue holds a
recording of that very race."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QPushButton, QScrollArea, QSplitter,
                               QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from stintoryx.ui.widgets.race_analysis_texts import text
from stintoryx.ui.widgets.race_catalog_worker import CatalogReader
from stintoryx.ui.widgets.race_history_panel import text_label
from stintoryx.ui.widgets.race_stint_texts import lap_time

_RACE_COLS = ('date', 'track', 'car', 'source', 'result', 'laps', 'stops')


class AnalysisReader(CatalogReader):
    MODULE = 'stintoryx.sessions.race_analysis'
    BASE_TIMEOUT_MS = 60000
    PER_ITEM_TIMEOUT_MS = 0


def _n(value, fmt='{}'):
    return text('na') if value is None else fmt.format(value)


def _t(value):
    return text('na') if not value else lap_time(value)


def _table(columns, name):
    t = QTableWidget(0, len(columns))
    t.setHorizontalHeaderLabels(columns)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.SingleSelection)
    t.verticalHeader().hide()
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
    t.horizontalHeader().setStretchLastSection(True)
    t.setAccessibleName(name)
    return t


def _fill(table, rows):
    table.setRowCount(len(rows))
    for r, cells in enumerate(rows):
        for c, value in enumerate(cells):
            table.setItem(r, c, QTableWidgetItem(str(value)))


# --------------------------------------------------------------------------------------------- chart
class PositionChart(QWidget):
    """Overall position per lap (1 at the top) of the class cars near you; yours bold, your class position dashed."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(220)
        self.setAccessibleName(text('chart.name'))
        self.series, self.class_line, self.stops, self.marker = [], [], [], None

    def set_data(self, analysis):
        self.series = analysis['positions']['class'] or [
            {'name': '', 'player': True, 'points': [[l['lap'], l['p']] for l in analysis['laps'] if l['p']]}]
        self.class_line = [[l['lap'], l['cp']] for l in analysis['laps'] if l.get('cp')] \
            if analysis['positions']['class'] else []
        self.stops = [s['lap'] for s in analysis['stops']]
        self.marker = None
        self.update()

    def clear(self):
        self.series, self.class_line, self.stops, self.marker = [], [], [], None
        self.update()

    def set_marker(self, lap):
        self.marker = lap
        self.update()

    def paintEvent(self, _event):
        from stintoryx.ui.theme import COLORS
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        points = [pt for s in self.series for pt in s['points']] + self.class_line
        if not points:
            p.setPen(QColor(COLORS['text_dim']))
            p.drawText(self.rect(), Qt.AlignCenter, text('chart.empty'))
            return
        laps = max(pt[0] for pt in points)
        worst = max(pt[1] for pt in points)
        m = 36
        area = QRectF(m, 12, max(1.0, self.width() - 2 * m), max(1.0, self.height() - 40))
        x = lambda lap: area.left() + area.width() * (lap / max(1, laps))
        y = lambda pos: area.top() + area.height() * ((pos - 1) / max(1, worst - 1))
        p.setPen(QPen(QColor(COLORS['border']), 1))
        for pos in sorted({1, worst, (1 + worst) // 2}):
            p.drawLine(QPointF(area.left(), y(pos)), QPointF(area.right(), y(pos)))
            p.setPen(QColor(COLORS['text_dim']))
            p.drawText(QRectF(0, y(pos) - 8, m - 6, 16), Qt.AlignRight | Qt.AlignVCenter, f'P{pos}')
            p.setPen(QPen(QColor(COLORS['border']), 1))
        p.setPen(QColor(COLORS['text_dim']))
        for lap in sorted({1, laps, max(1, laps // 2)}):
            p.drawText(QRectF(x(lap) - 20, area.bottom() + 4, 40, 16), Qt.AlignCenter, f'{text("lap.lap")}{lap}')

        def line(pts, pen):
            if len(pts) < 2:
                return
            path = QPainterPath(QPointF(x(pts[0][0]), y(pts[0][1])))
            for lap, pos in pts[1:]:
                path.lineTo(QPointF(x(lap), y(pos)))
            p.setPen(pen)
            p.drawPath(path)
        for s in self.series:
            if not s['player']:
                line(s['points'], QPen(QColor(COLORS['text_dim']), 1))
        dashed = QPen(QColor(COLORS['accent']), 1.5, Qt.DashLine)
        line(self.class_line, dashed)
        me = next((s for s in self.series if s['player']), None)
        if me:
            line(me['points'], QPen(QColor(COLORS['accent']), 3))
            by_lap = dict((lap, pos) for lap, pos in me['points'])
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(COLORS['warn']))
            for lap in self.stops:
                if lap in by_lap:
                    cx, cy = x(lap), y(by_lap[lap])
                    tri = QPainterPath(QPointF(cx, cy - 7))
                    tri.lineTo(cx - 6, cy + 4)
                    tri.lineTo(cx + 6, cy + 4)
                    tri.closeSubpath()
                    p.drawPath(tri)
        if self.marker is not None:
            p.setPen(QPen(QColor(COLORS['ok']), 1.5))
            p.drawLine(QPointF(x(self.marker), area.top()), QPointF(x(self.marker), area.bottom()))


# --------------------------------------------------------------------------------------------- texts
def summary_text(a):
    race, s = a['race'], a['summary']
    minutes = (text('sum.minutes', n=race['minutes']) if race.get('minutes') else
               text('sum.laps_race', n=race['laps_setting']) if race.get('laps_setting') else text('sum.race'))
    lines = [text('sum.head', track=race['track'] or text('na'), minutes=minutes, time=race['time'] or text('na'))]
    if a['source'] == 'nexo':
        lines.append(text('sum.result_log', p=_n(s['position']), cp=_n(s['class_position']), cn=_n(race['class_size'])))
    else:
        gained = text('na') if s['gained'] is None else f"{s['gained']:+d}"
        lines.append(text('sum.result', grid=_n(s['grid']), cgrid=_n(s['class_grid']), p=_n(s['position']),
                          cp=_n(s['class_position']), cn=_n(race['class_size']), gained=gained,
                          finish=s['finish'] or text('na')))
    lines.append(text('sum.laps', laps=_n(s['laps']), best=_t(s['best_lap_s']), best_lap=_n(s['best_lap']),
                      median=_t(s['median_lap_s']), stops=_n(s['stops']), contacts=_n(s['contacts'])))
    cb = s.get('class_best')
    if cb:
        lines.append(text('sum.class_best_you') if cb['player'] else
                     text('sum.class_best', driver=cb['driver'], time=_t(cb['time_s']), lap=cb['lap']))
    check = (a.get('checks') or {}).get('class_position')
    if check:
        lines.append(text('sum.check_ok', cp=check['lmu']) if check['same'] else
                     text('sum.check_diff', calc=_n(check['calculated']), lmu=_n(check['lmu'])) if check['same'] is False
                     else text('sum.check_na'))
    lines.append(text('sum.source_nexo' if a['source'] == 'nexo' else 'sum.source_lmu', file=race['file']))
    log = a.get('log')
    if log and log['status'] == 'merged':
        lines.append(text('sum.log_merged', file=log['file'],
                          ok=text('sum.log_merged_ok' if log.get('all_match') else 'sum.log_merged_diff'))
                     + (text('sum.gaps', n=log['gaps']) if log.get('gaps') else ''))
    elif log and log['status'] in ('log_other_session', 'log_invalid'):
        lines.append(text('sum.log_other' if log['status'] == 'log_other_session' else 'sum.log_invalid', file=log['file']))
    elif log and log['status'] == 'only' and log.get('gaps'):
        lines.append(text('sum.gaps', n=log['gaps']).strip())
    return '\n'.join(lines)


def event_row(e):
    kind = e['kind']
    known = {'start', 'position', 'class_position', 'stop', 'contact', 'best_lap', 'class_best', 'penalty',
             'track_limits', 'flag_change', 'finish'}
    if kind not in known:
        return (_n(e.get('lap')), text('ev.other', kind=kind), '', text(f"source.{e['evidence']}"))
    if kind == 'start':
        detail = text('ev.start_d', grid=_n(e['grid']), cgrid=_n(e['class_grid']))
    elif kind in ('position', 'class_position'):
        detail = text(f'ev.{kind}_d', a=e['from'], b=e['to'])
    elif kind == 'stop':
        detail = text('ev.stop_d', inl=_t(e['in_s']), outl=_t(e['out_s']), loss=_n(e['loss_s']), a=_n(e['p_before']),
                      b=_n(e['p_after']))
    elif kind == 'contact':
        detail = text('ev.contact_d', other=e['other'] or text('na'),
                      mag=text('ev.contact_mag', m=e['magnitude']) if e.get('magnitude') is not None else '',
                      n=text('ev.contact_n', n=e['reports']) if e.get('reports', 1) > 1 else '') \
            + ('' if e.get('magnitude') is not None else text('ev.contact_them'))
    elif kind in ('best_lap', 'class_best'):
        detail = text(f'ev.{kind}_d', time=_t(e['time_s']), driver=e.get('driver', ''))
    elif kind in ('penalty', 'track_limits'):
        detail = text(f'ev.{kind}_d', n=_n(e.get('count', e.get('steps'))))
    elif kind == 'finish':
        detail = text('ev.finish_d', p=_n(e['position']), cp=_n(e['class_position']), finish=e['finish'] or text('na'))
    else:
        detail = ''
    return (_n(e.get('lap')) if e.get('lap') else ('—' if kind == 'start' else text('na')), text(f'ev.{kind}'), detail,
            text(f"source.{e['evidence']}"))


def strategy_text(a):
    st = a['strategy']
    if st['status'] != 'evaluated':
        return text(f"str.insufficient.{st['reason']}")
    lines = [text('str.head')]
    for l in st['lines']:
        if l['key'] == 'stops':
            lines.append(text('str.stops', n=_n(l['n']), stopped=l['stopped'], cars=l['cars'], median=_n(l['median'])))
        elif l['key'] == 'stop':
            lines.append(text('str.stop', lap=l['lap'], loss=_n(l['loss_s']), a=_n(l['p_before']), b=_n(l['p_after']),
                              class_loss=_n(l['class_loss_s'], '{} s')))
        elif l['key'] == 'pace':
            lines.append(text('str.pace', you=_t(l['you_s']), cls=_t(l['class_s']), rank=l['rank'], cars=l['cars']))
        elif l['key'] in ('ve_load', 'fuel_load'):
            lines.append(text(f"str.{l['key']}", start=l['start_pct'], laps=l['laps'], per_lap=l['per_lap_pct'],
                              need=l['need_pct'], cls=_n(l['class_start_pct']), end=_n(l['end_pct'])))
    return '\n\n'.join(lines)


# --------------------------------------------------------------------------------------------- panel
class RaceAnalysisPanel(QWidget):
    telemetry_requested = Signal(str, float, float)      # recording, session time from and to (its lap)
    engineer_requested = Signal(object, object)          # ENGINEER-CONTEXT-01: this analysis + recordings of the race
    analysed = Signal(object)                            # COMPETITION-CENTER-01: the analysis now on screen
    ab_requested = Signal(str, str)                      # RACE-DATA-01: two catalogue lap uids (Compare A/B)
    lab_requested = Signal(str)                          # RACE-DATA-01: the SHA-256 of a confirmed recording
    competition_requested = Signal()
    # RACE-DATA-02: one lap or a run of laps in its exact source: {'path', 'sha', 'segment', 'of', 'start', 'end', 'laps'}
    telemetry_selection_requested = Signal(object)
    strategy_requested = Signal(object)                  # STRATEGY-V3: (car model, circuit) as strategy evidence
    races_loaded = Signal(bool)                          # PERF-STRATEGY-01: the race list was read (True) or failed

    def __init__(self, parent=None, results_dir=None, log_folder=None):
        super().__init__(parent)
        self.lmu_folders, self.results_dir, self.log_folder = None, results_dir, log_folder
        self.recordings = None       # callable -> [{'path', 'file_name', 'circuit', 'session_type'}] (the catalogue)
        self.catalog_sessions = None  # RACE-DATA-01: callable -> [RealSessionInfo] (laps, metadata): links on evidence
        self.races, self.analysis, self._matches, self._event = [], None, [], None
        self._list_reader, self._reader = AnalysisReader(self), AnalysisReader(self)
        self._list_reader.finished.connect(self._on_races)
        self._list_reader.failed.connect(self._on_list_failed)
        self._reader.finished.connect(self._on_analysis)
        self._reader.failed.connect(lambda _rid, reason: self._show_failure(reason))
        root = QVBoxLayout(self)
        title = QLabel(text('heading'))
        title.setObjectName('SectionHeading')
        root.addWidget(title)
        root.addWidget(text_label(text('hint')))
        row = QHBoxLayout()
        self._status = text_label('')
        self._btn_reload = QPushButton(text('reload'))
        self._btn_reload.clicked.connect(self.load)
        row.addWidget(self._status, 1)
        row.addWidget(self._btn_reload)
        root.addLayout(row)
        split = QSplitter(Qt.Vertical)
        self._races = _table([text(f'col.{c}') for c in _RACE_COLS], text('heading'))
        self._races.itemSelectionChanged.connect(self._race_selected)
        split.addWidget(self._races)
        body = QWidget()
        detail = QVBoxLayout(body)
        detail.setContentsMargins(0, 6, 0, 0)
        self._summary = text_label(text('select'))
        self._summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        detail.addWidget(self._summary)
        self.chart = PositionChart()
        detail.addWidget(self.chart)
        self._legend = text_label('')
        detail.addWidget(self._legend)
        self._tabs = QTabWidget()
        self._timeline = _table([text(c) for c in ('tl.lap', 'tl.what', 'tl.detail', 'tl.source')], text('tab.timeline'))
        self._timeline.itemSelectionChanged.connect(self._event_selected)
        self._laps = _table([text(c) for c in ('lap.lap', 'lap.time', 'lap.p', 'lap.cp', 'lap.pit', 'lap.ve', 'lap.fuel',
                                               'lap.wear', 'lap.ahead', 'lap.behind')], text('tab.laps'))
        self._laps.itemSelectionChanged.connect(self._lap_selected)
        self._stints = _table([text(c) for c in ('st.n', 'st.span', 'st.laps', 'st.median', 'st.best', 'st.trend', 'st.ve',
                                                 'st.fuel', 'st.ve_end', 'st.wear', 'st.compound')], text('tab.stints'))
        self._stops = _table([text(c) for c in ('sp.lap', 'sp.in', 'sp.out', 'sp.loss', 'sp.pos')], text('tab.stops'))
        self._strategy = text_label('')
        self._strategy.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self._strategy.setTextInteractionFlags(Qt.TextSelectableByMouse)
        strategy = QScrollArea()
        strategy.setWidgetResizable(True)
        strategy.setWidget(self._strategy)
        from stintoryx.ui.widgets.race_story_panel import RaceStoryPanel
        from stintoryx.ui.widgets.race_story_texts import text as story_text
        self.story = RaceStoryPanel(self)        # RACE-DATA-01: links on evidence, chronology, analysis, navigation
        self.story.ab_requested.connect(self.ab_requested)
        self.story.lab_requested.connect(self.lab_requested)
        self.story.competition_requested.connect(self.competition_requested)
        self.story.lap_selected.connect(self._select_lap)
        self.story.telemetry_selected.connect(self.telemetry_selection_requested)
        self.story.strategy_requested.connect(self.strategy_requested)
        self.engineer_coverage = None
        for widget, key, note in ((self._timeline, 'tab.timeline', None), (self._laps, 'tab.laps', None),
                                  (self._stints, 'tab.stints', 'st.note'), (self._stops, 'tab.stops', 'sp.note'),
                                  (strategy, 'tab.strategy', None), (self.story, None, None)):
            page = QWidget()
            lay = QVBoxLayout(page)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.addWidget(widget, 1)
            if note:
                lay.addWidget(text_label(text(note)))
            self._tabs.addTab(page, text(key) if key else story_text('tab'))
        detail.addWidget(self._tabs, 1)
        row = QHBoxLayout()
        self._tel_status = text_label('')
        self._btn_tel = QPushButton(text('tel.open'))
        self._btn_tel.setEnabled(False)
        self._btn_tel.clicked.connect(self.open_telemetry)
        self._btn_engineer = QPushButton(text('ask_engineer'))
        self._btn_engineer.setEnabled(False)
        self._btn_engineer.clicked.connect(self.ask_engineer)
        row.addWidget(self._tel_status, 1)
        row.addWidget(self._btn_engineer)
        row.addWidget(self._btn_tel)
        detail.addLayout(row)
        split.addWidget(body)
        split.setStretchFactor(1, 3)
        root.addWidget(split, 1)
        self._loaded_once = False

    # -- reading -----------------------------------------------------------------------------------------
    def showEvent(self, event):
        super().showEvent(event)
        if not self._loaded_once:                # read when first shown, never at application start
            self._loaded_once = True
            self.load()

    def _on_list_failed(self, _rid, reason):
        self._status.setText(self._failed(reason))
        self._loaded_once = False                 # a later visit (or Strategy) may try again
        self.races_loaded.emit(False)

    def ensure_races(self):
        """PERF-STRATEGY-01: read the race list once if this page was never shown (Strategy opened first)."""
        if not self._loaded_once:
            self._loaded_once = True
            self.load()
            return True
        return False

    def stop(self):
        self._list_reader.cancel(silent=True)
        self.story.stop()
        self._reader.cancel(silent=True)

    def _results_dir(self):
        if self.results_dir:
            return str(self.results_dir)
        try:
            folder = self.lmu_folders.install().folder('results') if self.lmu_folders is not None else None
        except Exception:
            folder = None
        return str(folder) if folder else None

    @staticmethod
    def _failed(reason):
        key = f'reason.{reason}'
        return text('failed', reason=text(key) if key in _known() else reason)

    def load(self):
        self._status.setText(text('running'))
        self._list_reader.start({'mode': 'list', 'results_dir': self._results_dir(),
                                 'log_folder': str(self.log_folder) if self.log_folder else None})

    def _on_races(self, _rid, items):
        data = next((i.get('races') for i in items if i.get('type') == 'races'), None)
        if not isinstance(data, dict):
            self._status.setText(self._failed('read_failed'))
            self._loaded_once = False
            self.races_loaded.emit(False)
            return
        self.races = data['races']
        skipped = sum(data.get('skipped', {}).values())
        if not self.races:
            self._status.setText(text('none') if self._results_dir() else text('no_folder'))
        else:
            self._status.setText(text('loaded_skipped', n=len(self.races), skipped=skipped) if skipped
                                 else text('loaded', n=len(self.races)))
        rows = []
        for r in self.races:
            date = datetime.fromtimestamp(r['start_ts']).strftime('%Y-%m-%d %H:%M') if r['start_ts'] else '—'
            source = text('src.nexo') if r['source'] == 'nexo' else text('src.lmu_log') if r['log'] else text('src.lmu')
            result = text('result', p=_n(r['position']), cp=_n(r['class_position']), cn=_n(r['class_size']))
            if r.get('finish') and not str(r['finish']).startswith('Finished'):
                result += ' · ' + text('dnf')
            rows.append((date, r['track'] or '—', r['car'] or '—', source, result, _n(r['laps']), _n(r['stops'])))
        _fill(self._races, rows)
        self._clear_detail(text('select'))
        self.races_loaded.emit(True)

    def _clear_detail(self, message):
        self.analysis, self._matches, self._event = None, [], None
        self.story.set_analysis(None, [])         # RACE-DATA-01: no evidence of the previous race survives
        self._summary.setText(message)
        self._legend.setText('')
        self.chart.clear()
        for table in (self._timeline, self._laps, self._stints, self._stops):
            table.setRowCount(0)
        self._strategy.setText('')
        self._tel_status.setText('')
        self._btn_tel.setEnabled(False)
        self._btn_engineer.setEnabled(False)

    def _race_selected(self):
        rows = self._races.selectionModel().selectedRows()
        if not rows or rows[0].row() >= len(self.races):
            return
        r = self.races[rows[0].row()]
        self._clear_detail(text('running'))
        request = {'mode': 'analyze', 'path': r['path'], 'results_dir': self._results_dir()}
        if r['source'] == 'lmu':
            request.update(session=r['session'], log=r['log'])
        self._reader.start(request)

    def _show_failure(self, reason):
        self._clear_detail(self._failed(reason))

    def _on_analysis(self, _rid, items):
        a = next((i.get('analysis') for i in items if i.get('type') == 'analysis'), None)
        if not isinstance(a, dict):
            reason = next((i.get('reason') for i in items if i.get('type') == 'error'), 'read_failed')
            self._show_failure(reason)
            return
        self.show_analysis(a)

    # -- showing -------------------------------------------------------------------------------------------
    def show_analysis(self, a):
        self.analysis = a
        self._summary.setText(summary_text(a))
        self.chart.set_data(a)
        self._legend.setText(text('chart.legend' if a['positions']['class'] else 'chart.legend_log'))
        _fill(self._timeline, [event_row(e) for e in a['events']])
        pct = lambda v: _n(v, '{:.1f}')
        _fill(self._laps, [(l['lap'], _t(l['time_s']), _n(l['p']), _n(l.get('cp')),
                            text('lap.in') if l['pit'] else text('lap.out') if l['out'] else '', pct(l['ve_pct']),
                            pct(l['fuel_pct']), pct(l['wear_pct']), _n(l.get('gap_ahead_s'), '{:+.1f}'),
                            _n(l.get('gap_behind_s'), '{:+.1f}')) for l in a['laps']])
        _fill(self._stints, [(s['n'], f"{s['first']}–{s['last']}", s['laps'], _t(s['median_s']), _t(s['best_s']),
                              _n(s['trend_s_per_lap'], '{:+.3f}'), pct(s['ve_used_pct']), pct(s['fuel_used_pct']),
                              pct(s['ve_end_pct']), pct(s['wear_end_pct']), s['compound'] or text('na'))
                             for s in a['stints']])
        _fill(self._stops, [(s['lap'], _t(s['in_s']), _t(s['out_s']), _n(s['loss_s'], '{} s'),
                             f"P{_n(s['p_before'])} → P{_n(s['p_after'])}") for s in a['stops']] or [(text('sp.none'),)])
        self._strategy.setText(strategy_text(a))
        # RACE-DATA-01: a recording is of this race only when its link is CONFIRMED (identity, LMU UTC, lap times at the
        # same session moments): the time window alone never links. Telemetry opens on the recording's own GPS Time.
        sessions = self.catalog_sessions() if callable(self.catalog_sessions) else []
        links = self.story.set_analysis(a, sessions)
        self._matches = sorted({x['recording']['path'] for x in links if x['status'] == 'confirmed'})
        self._tel_status.setText(text('tel.none') if not self._matches else
                                 text('tel.one', file=Path(self._matches[0]).name) if len(self._matches) == 1 else
                                 text('tel.many', n=len(self._matches)))
        self._btn_tel.setEnabled(False)
        self._btn_engineer.setEnabled(True)
        self.analysed.emit(a)

    def relink(self, *_):
        """RACE-DATA-01: the catalogue changed (scan, import, removal): the race on screen is linked again."""
        if self.analysis is None:
            return None
        sessions = self.catalog_sessions() if callable(self.catalog_sessions) else []
        links = self.story.set_analysis(self.analysis, sessions)
        self._matches = sorted({x['recording']['path'] for x in links if x['status'] == 'confirmed'})
        self._tel_status.setText(text('tel.none') if not self._matches else
                                 text('tel.one', file=Path(self._matches[0]).name) if len(self._matches) == 1 else
                                 text('tel.many', n=len(self._matches)))
        self._btn_tel.setEnabled(False)
        if self._event:
            self._select_lap(self._event['lap'])
        return links

    def open_race(self, path, session=None):
        """COMPETITION-CENTER-01: analyse one race by its result file (an event's linked race), as a selection does."""
        self._clear_detail(text('running'))
        self._reader.start({'mode': 'analyze', 'path': str(path), 'results_dir': self._results_dir(),
                            'session': session or 'Race', 'log': None})

    def ask_engineer(self):
        if self.analysis is None:
            return False
        # RACE-DATA-02: a rebuilt race goes as its final result, its catalogue recordings and their per-stint coverage
        self.engineer_coverage = self.story.engineer_coverage()
        if self.engineer_coverage is not None:
            self.engineer_requested.emit(self.story._race, self.story.final_paths())
        else:
            self.engineer_requested.emit(self.analysis, list(self._matches))
        return True

    def _lap(self, number):
        return next((l for l in (self.analysis or {}).get('laps', ()) if l['lap'] == number), None)

    def _select_lap(self, number):
        lap = self._lap(number)
        self.chart.set_marker(number if lap else None)
        self._event = lap
        tel = self.story.tel_of(number) if lap is not None else None
        timed = tel is not None and None not in tel['gps']          # that lap in a CONFIRMED recording
        self._btn_tel.setEnabled(timed)
        if self._matches:
            self._tel_status.setText(text('tel.lap', lap=number, start=f"{tel['gps'][0]:.1f}", end=f"{tel['gps'][1]:.1f}")
                                     if timed else text('tel.no_lap'))

    def _event_selected(self):
        rows = self._timeline.selectionModel().selectedRows()
        if rows and self.analysis and rows[0].row() < len(self.analysis['events']):
            e = self.analysis['events'][rows[0].row()]
            self._select_lap(max(1, e.get('lap') or 1))

    def _lap_selected(self):
        rows = self._laps.selectionModel().selectedRows()
        if rows and self.analysis and rows[0].row() < len(self.analysis['laps']):
            self._select_lap(self.analysis['laps'][rows[0].row()]['lap'])

    def open_telemetry(self):
        lap = self._event
        tel = self.story.tel_of(lap['lap']) if lap is not None else None
        if tel is None or None in tel['gps']:
            return False
        if tel.get('segment'):                     # RACE-DATA-02: an epoch of a restarted recording: that epoch exactly
            self.telemetry_selection_requested.emit({
                'path': tel['path'], 'sha': tel.get('sha'), 'segment': tel['segment'], 'of': tel.get('of'),
                'file': tel['file'], 'start': float(tel['gps'][0]), 'end': float(tel['gps'][1]),
                'laps': (lap['lap'], lap['lap'])})
            return True
        self.telemetry_requested.emit(tel['path'], float(tel['gps'][0]), float(tel['gps'][1]))   # the recording's clock
        return True


def _known():
    from stintoryx.ui.widgets.race_analysis_texts import TEXTS
    return TEXTS['es-ES']

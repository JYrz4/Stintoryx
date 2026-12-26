"""LIVE-SOURCE-01 L4: Telemetría > En directo, and the same dashboard on another screen.

Reads only the live reader process (LiveClient); renders at most 30 times a second from the latest frame
(LiveHub), so a fast source never floods the Qt thread. While LIVE_BLOCKED holds, only the synthetic demo runs.
Completed laps feed the existing Stint view and the strategy's measured pace; events go to the existing radio
arbiter in text-only mode (VOICE_DISABLED).
"""
from __future__ import annotations

import time
import uuid

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
                               QCheckBox, QListWidget, QMessageBox, QPushButton, QScrollArea, QSplitter, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from stintoryx import live
from stintoryx.live import engineer
from stintoryx.live.hub import CriticalZone, LiveHub, radio_level
from stintoryx.radio.dispatcher import RadioDispatcher, RadioPolicy
from stintoryx.ui.i18n import current_language
from stintoryx.ui.theme import COLORS
from stintoryx.ui.widgets.live_client import LiveClient, SyntheticProducer
from stintoryx.ui.widgets.race_ai_worker import AiWorker
from stintoryx.ui.widgets.race_history_panel import text_label
from stintoryx.ui.widgets.race_live_texts import text
from stintoryx.ui.widgets.race_stint_texts import lap_time
from stintoryx.ui.widgets.race_vehicle_panel import _Gauge

_WHEELS = ('FL', 'FR', 'RL', 'RR')
_STANDING_COLS = ('place', 'class_place', 'driver', 'class', 'laps', 'gap', 'last', 'stops', 'pit')
_RACE_KEYS = ('race', 'ahead', 'behind', 'target')
_WALL_KEYS = ('wall', 'wall_alerts')             # PIT-WALL-02 (advanced strategy): the Pit Wall's call and alerts
_RADIO_KEYS = ('radio_urgent', 'radio_info')     # RADIO-TEXT-01: P0/P1 and P2/P3, shown for RADIO_SHOW_S
RADIO_SHOW_S = 6.0
_COMPACT_KEYS = _RADIO_KEYS + ('lap', 'fuel', 'strategy', 'window') + _RACE_KEYS + _WALL_KEYS    # PIT-WALL-02: second screen
# PIT-WALL-01: values are shown as valid only in these states; any other (CONFLICT, INCOMPATIBLE, MENU, PAUSED,
# DISCONNECTED, WAITING_GAME) clears them and the state says why. STALE is shown dimmed and named.
_SHOWN_STATES = ('LIVE', 'STALE')


def _n(value, fmt='{:.1f}'):
    return '—' if value is None else fmt.format(value)


class LiveDashboard(QWidget):
    """Gauges and per-wheel lines of the latest frame; used in the panel and in the second-screen window."""

    def __init__(self, parent=None, compact=False):
        super().__init__(parent)
        self.compact = compact
        root = QVBoxLayout(self)
        self.banner = _banner()
        root.addWidget(self.banner)
        row = QHBoxLayout()
        self._speed, self._rpm = _Gauge('arc'), _Gauge('arc')
        self._throttle, self._brake = _Gauge('bar'), _Gauge('bar')
        for g in (self._speed, self._rpm, self._throttle, self._brake):
            row.addWidget(g, 3 if g.kind == 'arc' else 1)
        if not compact:                     # the second screen keeps position, rivals, strategy and warnings
            root.addLayout(row, 1)
        else:
            for g in (self._speed, self._rpm, self._throttle, self._brake):
                g.hide()
        grid = QGridLayout()
        self._lines = {}
        keys = _RADIO_KEYS + ('gear', 'lap', 'delta', 'fuel', 'aids', 'weather', 'FL', 'FR', 'RL', 'RR',
                              'strategy', 'window', 'age') + _RACE_KEYS + _WALL_KEYS
        for k, key in enumerate(_COMPACT_KEYS if compact else keys):
            label = text_label('')
            self._lines[key] = label
            if key == 'radio_urgent':
                label.setStyleSheet(f"color: {COLORS['err']}; font-weight: bold;")
            elif key == 'radio_info':
                label.setStyleSheet(f"color: {COLORS['text_dim']};")
            if compact:
                font = label.font()
                font.setPointSizeF(font.pointSizeF() * 1.4)
                label.setFont(font)
            if compact or key in _RADIO_KEYS:          # the radio strip spans the width
                grid.addWidget(label, k if compact else k // 2, 0, 1, 1 if compact else 2)
            else:
                grid.addWidget(label, k // 2 + 1, k % 2)
        root.addLayout(grid)
        self._note = text_label(text('unverified'))
        root.addWidget(self._note)

    def set_synthetic(self, synthetic):
        self.banner.setVisible(bool(synthetic))

    def _show_strategy(self, strategy):
        head, window = _strategy_lines(strategy)
        self._lines['strategy'].setText(head)
        self._lines['window'].setText(window)

    def show_frame(self, hub, now_ns):
        item = hub.frame
        f = (item or {}).get('frame')
        state = (hub.status or {}).get('state')
        if state is not None and state not in _SHOWN_STATES:
            f = None
        if f is None:
            for g, title in ((self._speed, 'speed'), (self._rpm, 'rpm'), (self._throttle, 'throttle'), (self._brake, 'brake')):
                g.set_state(text(title), None, 0, 1, '')
            for key, label in self._lines.items():
                if key not in _RADIO_KEYS:              # a technical notice may stay visible
                    label.setText('')
            self._lines['lap'].setText(text('empty'))
            return
        self._show_race(hub.race_view())
        lines = self._lines
        stale = hub.is_stale(now_ns)
        colour = 'text_dim' if stale else 'accent'
        speed = None if f['speed_mps'] is None else f['speed_mps'] * 3.6
        self._speed.set_state(text('speed'), speed, 0, 350, 'km/h', colour)
        self._rpm.set_state(text('rpm'), f['rpm'], 0, f['max_rpm'] or 10000, 'rpm', colour)
        self._throttle.set_state(text('throttle'), None if f['throttle'] is None else f['throttle'] * 100, 0, 100, '%', colour)
        self._brake.set_state(text('brake'), None if f['brake'] is None else f['brake'] * 100, 0, 100, '%', colour)
        lines.get('gear', QLabel()).setText(text('gear', g={-1: 'R', 0: 'N'}.get(f['gear'], f['gear'])))
        self._lines['lap'].setText(text('lap', lap=(f['lap'] or 0) + 1, sector=f['sector'] or '—', place=f['place'] or '—'))
        lines.get('delta', QLabel()).setText(text('delta', d=_n(f['delta_best'], '{:+.3f}')))
        self._lines['fuel'].setText(text('fuel', fuel=_n(f['fuel_l']), ve=_n(_pct(f['ve'])), bat=_n(f['battery'], '{:.2f}')))
        lines.get('aids', QLabel()).setText(text('aids', tc=f['tc'], abs=f['abs'], map=f['motor_map']))
        w = f['weather']
        lines.get('weather', QLabel()).setText(text('weather', track=_n(w['track_c']), air=_n(w['air_c']),
                                            rain=_n(w['raining'], '{:.2f}'), wet=_n(w['wet_avg'], '{:.2f}')))
        for name, wheel in zip(_WHEELS, f['wheels'] if not self.compact else ()):
            # the inner layer is the tread temperature LMU's recordings store (G3b); the surface layer and the
            # MFD's figure (a HYPOTHESIS) are not shown as the tyre temperature
            self._lines[name].setText(text('wheel', w=name, t=_n(wheel.get('inner_c')), c=_n(wheel.get('carcass')),
                                           p=_n(wheel['pressure_kpa']), wear=_n(_pct(wheel['wear'])),
                                           b=_n(wheel['brake_c'], '{:.0f}')))
        self._show_strategy(hub.live_strategy())
        age = hub.age_ms(now_ns)
        lines.get('age', QLabel()).setText(text('age', ms=int(age)) if age is not None else text('age_none'))

    def show_wall(self, lines):
        """The Pit Wall's lines, computed once by the panel for both screens ('' outside LIVE)."""
        for key, line in zip(_WALL_KEYS, lines):
            self._lines[key].setText(line)

    def show_radio(self, urgent, info):
        self._lines['radio_urgent'].setText(urgent)
        self._lines['radio_info'].setText(info)

    def _show_race(self, r):
        for key, line in zip(_RACE_KEYS, _race_lines(r)):
            self._lines[key].setText(line)


def _strategy_lines(s):
    """LIVE-STRATEGY-01 texts: (strategy line, window line). CALCULATED; nothing without two counted laps."""
    if s['status'] != 'ready':
        return text('strategy_need', n=s['laps']), ''
    head = text('strategy', n=s['laps'], lap=lap_time(s['lap_s']), fuel=_n(s['fuel_per_lap'], '{:.2f}'),
                ve=_n(s['ve_per_lap'], '{:.2f}'))
    if s['laps_left'] is None:
        return head, text('window_none')
    stop = '' if s['stop_needed'] is None else text('stop_yes' if s['stop_needed'] else 'stop_no',
                                                    session=_n(s['session_laps']))
    return head, text('window_line', laps=_n(s['laps_left']), limit=text(f"limit.{s['limit']}"),
                      last=s['last_lap'] if s['last_lap'] is not None else '—', stop=stop)


def _rival_line(key, c):
    if c is None:
        return text(f'{key}_none')
    gap = text('gap_laps', n=abs(c['laps_diff'])) if c['gap_s'] is None else text('gap_s', s=f"{abs(c['gap_s']):.1f}")
    return text(key, cp=c['class_place'], driver=c['driver'] or '—', gap=gap,
                pace=lap_time(c['pace_s']) if c['pace_s'] else '—', stops=c['pitstops'] or 0,
                pit=text('in_pits') if c['in_pits'] else '')


def _race_lines(r):
    """PIT-WALL-02 texts: (race, ahead, behind, target). Standings are MEASURED by LMU; gaps are classification time
    gaps, not distances; target and window are CALCULATED estimates."""
    if r is None:
        return text('race_none'), '', '', ''
    history = ' '.join(f'{cp}' for _lap, _p, cp in r['positions'][-8:]) or '—'
    race = text('race', cp=r['class_place'], cn=r['class_cars'], cls=r['class'] or '—', p=r['place'], n=r['cars'],
                history=history, stops=r['pitstops'] or 0)
    t = r.get('target')
    if not t:
        target = text('target_none')
    else:
        need = ' · '.join(text(f'need.{k}', v=_n(v)) for k, v in t['need'].items())
        window = text('window_stop', a=t['window'][0], b=t['window'][1]) if t['window'] else ''
        loss = text('pit_loss', s=_n(t['pit_loss_s'])) if t['pit_loss_s'] is not None else text('pit_loss_none')
        target = text('target', laps=t['laps_to_go'], need=need, stops=t['stops'] if t['stops'] is not None else '—',
                      window=window, loss=loss)
    return race, _rival_line('ahead', r['ahead']), _rival_line('behind', r['behind']), target


def wall_lines(out, now_s=None):
    """(call, alerts) of a PitWall.update(): the first strategy recommendation with its observed spread, then the
    active alerts. A SYNTHETIC source is marked; nothing is shown outside LIVE."""
    if out.get('state') != 'live':
        return '', ''
    a = out['assessment']
    recs = [r for r in a['recommendations'] if not r['context']]
    call = text('wall_none') if not recs else wall_text(recs[0])
    if recs and recs[0].get('uncertainty'):
        u = recs[0]['uncertainty']
        call += ' ' + text('wall_spread', kind=text(f"wall_kind.{u['kind']}"), n=u['n'],
                           lo=u['stops']['low'] if u['stops']['low'] is not None else '—',
                           hi=u['stops']['high'] if u['stops']['high'] is not None else '—')
    active = [x for x in out['active'] if now_s is None or now_s < x['expires']]
    alerts = ' · '.join(f"{x['level']} {wall_text(x['rec'])}" for x in active[:3])
    return text('wall', call=call), text('wall_alerts', alerts=alerts) if alerts else ''


def wall_text(rec):
    d = dict(rec['why'][0]['data'])
    if 'limit' in d:
        d['limit'] = text(f"wall_limit.{d['limit']}")
    if 'unknown' in d:
        d['unknown'] = ', '.join(text(f'wall_limit.{k}') for k in d['unknown']) or '—'
    for k in ('plan', 'live'):
        if isinstance(d.get(k), list):
            d[k] = f'V{d[k][0]}-{d[k][1]}'
    return text(f"wall.{rec['code']}", **d)


def _pct(fraction):
    return None if fraction is None else fraction * 100


def _banner():
    label = QLabel(text('demo_banner'))
    label.setObjectName('RaceCompareBanner')
    label.setAlignment(Qt.AlignCenter)
    label.setWordWrap(True)
    label.setAccessibleName(text('demo_banner'))
    label.hide()
    return label


class LiveWindow(QWidget):
    """The dashboard on its own top-level window, placed on another screen when there is one (decision D3: a Qt
    window, no web server)."""

    def __init__(self):
        super().__init__(None, Qt.Window)
        self.setWindowTitle(text('window_title'))
        self.dashboard = LiveDashboard(compact=True)
        QVBoxLayout(self).addWidget(self.dashboard)
        self.resize(760, 420)
        screens = QGuiApplication.screens()
        if len(screens) > 1:
            primary = QGuiApplication.primaryScreen()
            other = next((s for s in screens if s is not primary), screens[-1])
            self.move(other.availableGeometry().topLeft())

    def set_synthetic(self, synthetic):
        self.setWindowTitle(text('window_title_demo') if synthetic else text('window_title'))
        self.dashboard.set_synthetic(synthetic)


class RaceLivePanel(QWidget):
    stint_changed = Signal(object)              # live STINT-01 result after each completed lap
    strategy_session_changed = Signal(object)   # duck-typed catalog session for pace_from_session

    def __init__(self, parent=None):
        super().__init__(parent)
        self.hub = LiveHub()
        from stintoryx.strategy.pit_wall import PitWall
        self.wall = PitWall(self.hub)           # PIT-WALL-02: on the same hub; no plan unless one is given
        self._wall_dirty, self._wall_at, self._wall_lines, self._wall_lap = False, None, ('', ''), False
        self._wall_out = None
        self.plan_event = lambda: None          # the Competition bar's current event (set by the Engineer view)
        self.source = None
        self.window = None
        self._dirty = self._standings_dirty = False
        self._dispatcher = RadioDispatcher(RadioPolicy(voice_enabled=False))
        self._zone, self._radio, self._was_live = CriticalZone(), [('', 0.0), ('', 0.0)], False
        self._client = LiveClient(self)
        self._client.item.connect(self._on_item)
        self._client.failed.connect(self._source_failed)
        self._producer = SyntheticProducer(self)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        scroll.setWidget(body)
        outer.addWidget(scroll)
        root = QVBoxLayout(body)
        title = QLabel(text('heading'))
        title.setObjectName('SectionHeading')
        root.addWidget(title)
        row = QHBoxLayout()
        self._status = text_label(text('idle'))
        row.addWidget(self._status, 1)
        self._btn_demo = QPushButton(text('demo'))
        self._btn_demo.setToolTip(text('demo_tip'))
        self._btn_demo.clicked.connect(self.start_demo)
        self._btn_game = QPushButton(text('connect'))
        allowed = not live.LIVE_BLOCKED or live.APP_SESSION_GRANTS
        self._btn_game.setEnabled(allowed)
        self._btn_game.setToolTip(text('connect_tip') if allowed else text('blocked_tip'))
        self._btn_game.clicked.connect(lambda: self.connect_game())
        self._btn_stop = QPushButton(text('stop'))
        self._btn_stop.clicked.connect(self.stop)
        self._btn_window = QPushButton(text('window'))
        self._btn_window.clicked.connect(self.open_window)
        self._my_class = QCheckBox(text('my_class'))
        self._my_class.toggled.connect(lambda _on: self._fill_standings())
        for b in (self._btn_demo, self._btn_game, self._btn_stop, self._btn_window, self._my_class):
            row.addWidget(b)
        root.addLayout(row)
        self._note = text_label(text('note'))
        root.addWidget(self._note)
        self._race_log = text_label('')
        root.addWidget(self._race_log)
        ask = QHBoxLayout()                     # LIVE-ENGINEER-01: answers only on request, never in the radio strip
        ask.addWidget(QLabel(text('eng.ask')))
        self._eng_buttons = {}
        for topic in engineer.TOPICS:
            button = QPushButton(text(f'eng.topic.{topic}'))
            button.clicked.connect(lambda _on=False, t=topic: self.ask_engineer(t))
            self._eng_buttons[topic] = button
            ask.addWidget(button)
        ask.addStretch(1)
        root.addLayout(ask)
        self._eng_answer = text_label('')
        self._eng_answer.setAccessibleName(text('eng.ask'))
        root.addWidget(self._eng_answer)
        self._eng_lap = self._eng_key = self._eng_next = None
        self._eng_worker = AiWorker(self)       # the existing off-thread runner of the offline engineer
        self._eng_worker.finished.connect(self._on_answer)
        self._eng_worker.failed.connect(self._answer_failed)
        split = QSplitter(Qt.Vertical)
        self.dashboard = LiveDashboard()
        split.addWidget(self.dashboard)
        bottom = QSplitter(Qt.Horizontal)
        self._table = QTableWidget(0, len(_STANDING_COLS))
        self._table.setHorizontalHeaderLabels([text(f'col.{c}') for c in _STANDING_COLS])
        self._table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._table.verticalHeader().hide()
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self._log = QListWidget()
        self._log.setAccessibleName(text('log'))
        bottom.addWidget(self._table)
        bottom.addWidget(self._log)
        split.addWidget(bottom)
        root.addWidget(split, 1)
        self._timer = QTimer(self)
        self._timer.setInterval(33)            # 30 Hz at most, whatever the source rate
        self._timer.timeout.connect(self._render)
        self._sync()

    # -- source -------------------------------------------------------------------------------------
    def start_demo(self):
        self.stop()
        name = live.TEST_MAPPING_PREFIX + uuid.uuid4().hex
        self._producer.start({'mapping': name, 'max_seconds': 3600, 'speed': 1.0})
        self._start_reader({'mapping': name, 'hz': 50, 'frame_hz': 30, 'standings_hz': 5}, 'demo')

    def connect_game(self, confirm=None):
        """Read LMU for this session only, after the owner confirms it here. The reader still refuses unless
        the code allows session grants (live.APP_SESSION_GRANTS): this confirmation alone opens nothing."""
        ask = confirm or (lambda: QMessageBox.question(self, text('confirm_title'), text('confirm_body'))
                          == QMessageBox.Yes)
        if not ask():
            return False
        self.stop()
        self._start_reader({'mapping': live.GAME_MAPPING, 'session_confirmed': True, 'race_log': True, 'hz': 50,
                            'frame_hz': 30, 'standings_hz': 5}, 'game')
        return True

    def _start_reader(self, request, source):
        self.hub.reset()
        self._dispatcher.reset()
        self._zone, self._radio, self._was_live = CriticalZone(), [('', 0.0), ('', 0.0)], False
        self._log.clear()
        self._race_log.setText('')
        self.source = source
        self._client.start(request)
        self._timer.start()
        self._sync()

    def stop(self):
        self._client.cancel(silent=True)
        self._producer.cancel(silent=True)
        self._timer.stop()
        self.source = None
        self._wall_out, self._wall_dirty, self._wall_lap = None, False, False
        self.wall.book.clear()
        self._wall_lines = ('', '')
        for dash in (self.dashboard, self.window.dashboard if self.window is not None else None):
            if dash is not None:
                dash.show_wall(self._wall_lines)       # a stopped source leaves no call on either screen
        self._sync()

    def _sync(self):
        self._btn_stop.setEnabled(self._client.running)

    # -- stream -------------------------------------------------------------------------------------
    def _on_item(self, item):
        if item.get('type') == 'race_log':      # RACE-LOG-01: the reader says whether this race is being saved
            self._race_log.setText(text(f"racelog.live.{item.get('state')}", file=item.get('file', '')))
            return
        kind = self.hub.ingest(item)
        if kind == 'standings':
            self._wall_dirty = True
        elif kind == 'event' and item.get('event') == 'LAP_COMPLETED':
            self._wall_lap = True               # decided at the next standings, once its frame has arrived
        if kind in ('frame', 'status'):
            self._dirty = True
        elif kind == 'standings':
            self._standings_dirty = True
            events, self.hub.rival_events = self.hub.rival_events, []
            for e in events:                    # PIT-WALL-02: rival pit entries / exits (MEASURED by LMU)
                self._add_log(text(f"ev.{e['event']}", driver=e.get('driver') or '—', cls=e.get('car_class') or '—',
                                   p=e.get('place') or '—'))
        elif kind == 'event':
            self._log_event(item)
            if item.get('event') == 'LAP_COMPLETED':
                result = self.hub.stint_result()
                if result is not None:
                    if self.synthetic:
                        result = dict(result, file=text('demo_file'), synthetic=True)
                    self.stint_changed.emit(result)
                session = self.hub.strategy_session()
                if self.synthetic:
                    session.file_name, session.session_date = text('demo_file'), text('demo_date')
                self.strategy_session_changed.emit(session)

    def _log_event(self, e):
        key = f"ev.{e.get('event')}"
        lap = e.get('lap') if isinstance(e.get('lap'), dict) else {}
        try:
            line = text(key, n=lap.get('lap_number'), time=lap_time(lap.get('lap_time_s')),
                        sector=e.get('sector'), count=e.get('count'), steps=e.get('steps'),
                        magnitude=e.get('magnitude')) if key in _known() else key
        except (KeyError, IndexError, ValueError):
            line = key
        if e.get('event') == 'SECTOR_COMPLETED':
            line = text(key, sector=e.get('sector'), time=_n(e.get('time_s'), '{:.3f}'))
        self._add_log(line)

    def _add_log(self, line):
        self._log.insertItem(0, line)
        while self._log.count() > 100:
            self._log.takeItem(self._log.count() - 1)

    # -- rendering ------------------------------------------------------------------------------------
    @property
    def synthetic(self):
        """True for the demo, decided by the data's evidence and by the source that was started."""
        return self.source == 'demo' or self.hub.evidence == 'synthetic'

    def ask_engineer(self, topic):
        """Worked out off the Qt thread on a copy of the facts; while one runs, only the latest request waits."""
        if self._eng_worker.busy:
            self._eng_next = topic
            return
        facts, now = engineer.snapshot(self.hub), time.monotonic_ns()
        self._eng_key = engineer.identity(facts)
        self._eng_answer.setText(text('eng.working'))
        self._eng_lap = ((facts.frame or {}).get('frame') or {}).get('lap')
        self._eng_worker.start(lambda _cancel, _timeout: engineer.answer(facts, topic, now), 5.0)

    def _answer_valid(self):
        return (self.hub.status or {}).get('state') == 'LIVE' and engineer.identity(self.hub) == self._eng_key

    def _on_answer(self, _job, result, _metrics):
        next_topic, self._eng_next = self._eng_next, None
        if not self._answer_valid():            # the session, car or connection changed meanwhile: discarded
            self._eng_answer.setText('')
        else:
            self._show_answer(result)
        if next_topic:
            self.ask_engineer(next_topic)

    def _answer_failed(self, _job, code, _metrics):
        self._eng_next = None
        self._eng_answer.setText('' if code == 'cancelled' else text('eng.failed'))

    def _show_answer(self, result):
        c = result['context']
        self._eng_lap = result['lap']
        lines = [text('eng.head', topic=text(f"eng.topic.{result['topic']}"), lap=_n(result['lap'], '{}'),
                      car=c['car'] or '—', track=c['track'] or '—', age=_n(c['age_ms'], '{}'),
                      source=text(f"eng.evidence.{c['evidence'] or 'game'}"))]
        for line in result['lines']:
            lines.append(text(f"eng.kind.{line['kind']}", label=text(f"eng.label.{line['label']}"),
                              text=text(f"eng.{line['key']}", **line['values'])))
        self._eng_answer.setText('\n'.join(lines))
        self._eng_answer.setToolTip('\n'.join(sorted({l['source'] for l in result['lines'] if l['source']})))

    def _expire_answer(self):
        """An answer belongs to the lap it was asked on and to a live source: it never stays as current."""
        f = (self.hub.frame or {}).get('frame') or {}
        if self._eng_worker.busy and not self._answer_valid():
            self._eng_next = None
            self._eng_worker.cancel()
        if self._eng_answer.text() and (not self._answer_valid() or f.get('lap') != self._eng_lap):
            self._eng_answer.setText('')

    def _source_failed(self, _rid, reason):
        self._status.setText(text('failed', reason=reason))
        self.hub.ingest({'type': 'status', 'state': 'DISCONNECTED', 'reason': reason, 'contract': live.CONTRACT})

    def _radio_tick(self, now_s):
        """RADIO-TEXT-01: one RadioDispatcher decision per tick at most; urgent and secondary strips; history in
        the event log. A lost source is a local technical notice, never attributed to the game."""
        f = (self.hub.frame or {}).get('frame')
        critical = self._zone.update(f, now_s) if f else True
        frame = self.hub.radio_frame(now_s, critical)
        if frame is not None:
            decision = self._dispatcher.process(frame)
            if decision is not None and decision.display:
                self.hub.radio_delivered(decision.event_id)       # shown now: only now is it spent
                msg = decision.message_es if current_language() == 'es-ES' else decision.message_en
                level = radio_level(decision.priority)
                self._radio[0 if level in ('P0', 'P1') else 1] = (f'{level} · {msg}', now_s)
                self._add_log(text('radio', text=f'{level} · {msg}'))
        state = (self.hub.status or {}).get('state')
        if state != 'LIVE':                     # paused, stale, menu, conflict...: nothing old stays as current
            self._radio = [('', 0.0), ('', 0.0)]
        tech = text('tech_lost') if self.source and state in ('DISCONNECTED', 'WAITING_GAME') and self._was_live else ''
        self._was_live = self._was_live or state == 'LIVE'
        shown = [m if m and now_s - t < RADIO_SHOW_S else '' for m, t in self._radio]
        urgent = tech or shown[0]
        for dash in (self.dashboard, self.window.dashboard if self.window is not None else None):
            if dash is not None:
                dash.show_radio(urgent, shown[1])

    def _wall_tick(self, now_s):
        """The Pit Wall once per lap or standings update, at most once a second; its lines go to both screens."""
        state = (self.hub.status or {}).get('state')
        if state != 'LIVE' or self.source is None or self.hub.is_stale(int(now_s * 1e9)):
            self._wall_dirty = self._wall_lap = False
            self._wall_out, self._wall_at, lines = None, None, ('', '')   # the next live data is decided at once
            self.wall.book.clear()
        elif self._wall_dirty and (self._wall_lap or self._wall_at is None or now_s - self._wall_at >= 1.0):
            self._wall_dirty = self._wall_lap = False
            self._wall_at = now_s
            f = (self.hub.frame or {}).get('frame') or {}
            # a plan only for a real game source and one fitting Competition event (never for the demo)
            from stintoryx.strategy.pit_wall import plan_for
            self.wall.plan = plan_for(self.plan_event(), f)[0] if self.source == 'game' else None
            self._wall_out = self.wall.update(now_s)
            lines = wall_lines(self._wall_out, now_s)
        elif self._wall_out is not None:
            lines = wall_lines(self._wall_out, now_s)          # alerts expire on time, without recalculating
        else:
            return
        if lines != self._wall_lines:
            self._wall_lines = lines
            for dash in (self.dashboard, self.window.dashboard if self.window is not None else None):
                if dash is not None:
                    dash.show_wall(lines)

    def _render(self):
        now = time.monotonic_ns()
        self._radio_tick(now / 1e9)
        self._wall_tick(now / 1e9)
        self._expire_answer()
        st = self.hub.status or {}
        self.dashboard.set_synthetic(self.synthetic)
        self._note.setText(text('note_demo' if self.synthetic else 'note'))
        if self.window is not None:
            self.window.set_synthetic(self.synthetic)
        if self._dirty or self.hub.frame is not None:
            reason = f" ({st['reason']})" if st.get('reason') else ''
            age = self.hub.age_ms(now)
            self._status.setText(text('status', source=text(f'source.{self.source or "demo"}'),
                                      state=text(f"state.{st.get('state', 'WAITING_GAME')}"), reason=reason,
                                      age=text('age', ms=int(age)) if age is not None else text('age_none')))
            self.dashboard.show_frame(self.hub, now)
            if self.window is not None and self.window.isVisible():
                self.window.dashboard.show_frame(self.hub, now)
            self._dirty = False
        if st.get('state') is not None and st['state'] not in _SHOWN_STATES and self._table.rowCount():
            self._table.setRowCount(0)          # an unconfirmed or incompatible source shows no standings
            self._standings_dirty = False
        if self._standings_dirty:
            self._fill_standings()
            self._standings_dirty = False

    def _fill_standings(self):
        if (self.hub.status or {}).get('state') not in _SHOWN_STATES:
            self._table.setRowCount(0)          # CONFLICT, MENU, PAUSED...: no row of an unconfirmed or old source
            return
        cars = self.hub.cars
        me = next((c for c in cars if c.get('is_player')), None)
        if self._my_class.isChecked() and me is not None:
            cars = [c for c in cars if c.get('car_class') == me.get('car_class')]
        by_class = {}
        for c in sorted(self.hub.cars, key=lambda c: c.get('place') or 999):
            by_class.setdefault(c.get('car_class'), []).append(id(c))
        t = self._table
        t.setRowCount(len(cars))
        for r, c in enumerate(cars):
            gap = (text('gap_laps', n=c['laps_behind_leader']) if c.get('laps_behind_leader')
                   else _n(c['gap_leader_s'], '{:.1f}'))
            cells = (str(c['place']), str(by_class[c.get('car_class')].index(id(c)) + 1), c['driver'], c['car_class'],
                     str(c['laps']), gap, lap_time(c['last_s']) if c['last_s'] and c['last_s'] > 0 else '—',
                     str(c.get('pitstops') or 0), '●' if c['in_pits'] else '')
            for k, value in enumerate(cells):
                item = QTableWidgetItem(value)
                if c['is_player']:
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                t.setItem(r, k, item)

    def open_window(self):
        if self.window is None:
            self.window = LiveWindow()
        self.window.set_synthetic(self.synthetic)
        self.window.show()
        self.window.raise_()
        self.window.dashboard.show_frame(self.hub, time.monotonic_ns())
        self.window.dashboard.show_wall(self._wall_lines)         # the current call, not an empty line

    def closeEvent(self, event):
        self._eng_worker.shutdown(1.0)
        self.stop()
        if self.window is not None:
            self.window.close()
        super().closeEvent(event)


def _known():
    from stintoryx.ui.widgets.race_live_texts import TEXTS
    return TEXTS['es-ES']

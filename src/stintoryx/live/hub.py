"""LIVE-SOURCE-01 L3: Qt-free collector of the reader's lines, and the adapters for existing consumers.

* latest frame / status / standings, bounded event log, completed laps of the current session;
* stint_result(): the stintoryx.telemetry.race_stint result shape, so the Stint view and engineer_facts work live;
* strategy_session(): what stintoryx.strategy.race_strategy_telemetry.pace_from_session reads from a catalog session;
* radio_frame(): candidates for stintoryx.radio.RadioDispatcher (the existing arbiter; no second arbiter).
"""
from __future__ import annotations

import math
import statistics
from collections import deque
from types import SimpleNamespace

from stintoryx import live

MAX_EVENTS, MAX_LAPS, STALE_MS = 200, 500, 500.0


class LiveHub:
    def __init__(self):
        self.reset()

    def reset(self):
        self.status, self.frame, self.frame_ns, self.cars, self.evidence = None, None, None, [], None
        self.events, self.laps, self.session_uid = deque(maxlen=MAX_EVENTS), [], None
        self.pending_radio = []
        self.positions, self._rival, self.rival_events = [], {}, []
        self._radio_queue, self._radio_said, self._radio_last, self._radio_owed = [], set(), {}, {}
        self._track_m = 0.0

    def _new_session(self, uid):
        if uid != self.session_uid:
            self.session_uid, self.laps, self.frame, self.cars = uid, [], None, []
            self.positions, self._rival, self.rival_events = [], {}, []
            self._radio_queue, self._radio_said, self._radio_last, self._radio_owed = [], set(), {}, {}
            self._track_m = 0.0
            self._pace_key = None
            self.events.clear()
            self.pending_radio = []

    def ingest(self, item):
        """One reader line -> its kind ('status', 'frame', 'standings', 'event') or None if refused."""
        if not isinstance(item, dict) or item.get('contract') != live.CONTRACT:
            return None
        kind = item.get('type')
        if item.get('evidence') in ('synthetic', 'game'):
            self.evidence = item['evidence']
        if kind == 'status':
            self.status = item
            if item.get('state') in ('DISCONNECTED', 'WAITING_GAME', 'INCOMPATIBLE'):
                self.frame = None
        elif kind == 'frame' and isinstance(item.get('frame'), dict):
            self._new_session(item.get('session_uid'))
            self.frame, self.frame_ns = item, item.get('capture_ns')
        elif kind == 'standings' and isinstance(item.get('cars'), list):
            self._track_rivals(item['cars'], item.get('capture_ns'))
            self.cars = item['cars']
        elif kind == 'event':
            if item.get('event') in ('SESSION_START', 'RESTART'):
                self._new_session(item.get('session_uid'))
            self.events.append(item)
            if item.get('event') == 'LAP_COMPLETED' and isinstance(item.get('lap'), dict):
                self.laps = (self.laps + [item['lap']])[-MAX_LAPS:]
                me = self._player_row()
                if me is not None:                  # PIT-WALL-02: positions at each of your completed laps
                    self.positions = (self.positions + [(item['lap'].get('lap_number'), me['place'],
                                                         self._class_place(me))])[-MAX_LAPS:]
            self.pending_radio.append(item)
        else:
            return None
        return kind

    def age_ms(self, now_ns):
        return None if self.frame_ns is None else max(0.0, (now_ns - self.frame_ns) / 1e6)

    def is_stale(self, now_ns):
        age = self.age_ms(now_ns)
        return age is None or age > STALE_MS or (self.frame or {}).get('state') == 'STALE'

    # -- consumers ---------------------------------------------------------------------------------
    def stint_result(self):
        """Completed, fully observed laps of this session in the STINT-01 result shape (or None)."""
        from stintoryx.telemetry import race_stint as rs
        from stintoryx.live.state import channel_status
        laps = [lap for lap in self.laps if lap.get('complete')]
        if not laps:
            return None
        f = (self.frame or {}).get('frame') or {}
        return {'file': 'LIVE', 'file_sha256': f'live:{self.session_uid}', 'live': True,
                'synthetic': self.evidence == 'synthetic',
                'identity': {'car_id': f.get('car'), 'car_class': f.get('car_class'), 'circuit_id': f.get('track'),
                             'track_layout': None, 'session_type': f.get('session_kind')},
                'gps_start_s': None, 'channel_status': channel_status(), 'pit_events': 'ok',
                'laps': laps, 'stints': rs.stints(laps)}

    def strategy_session(self):
        """Duck-typed RealSessionInfo for pace_from_session: LMU lap times of complete, counted laps."""
        from stintoryx.telemetry import race_stint as rs
        f = (self.frame or {}).get('frame') or {}
        laps = []
        for lap in self.laps:
            counted = lap.get('count_flag') == 2 and not lap.get('invalidated') and not lap.get('pit')
            fuel = rs.used(lap, 'Fuel Level') if lap.get('complete') else None
            energy = rs.used(lap, 'Virtual Energy') if lap.get('complete') else None     # % (G3)
            laps.append(SimpleNamespace(
                lap_uid=lap['lap_uid'], lap_number=lap['lap_number'], complete_lap_verified=bool(lap.get('complete')),
                verification_status='verified' if counted else 'not_verified', recorded_lap_time_s=lap['lap_time_s'],
                time_source='lmu_lap_time', fuel_used_l=fuel, fuel_status='ok' if fuel else 'unavailable',
                energy_used_pct=energy, energy_status='ok' if energy else 'unavailable'))
        return SimpleNamespace(circuit_id=f.get('track') or '', track_layout='', car_name=f.get('car') or '',
                               car_class=f.get('car_class') or '', session_type=f.get('session_kind') or '',
                               session_date='LIVE', file_name='LIVE', file_sha256=f'live:{self.session_uid}',
                               data_status='VERIFIED_READY', laps=laps)

    def live_strategy(self):
        """LIVE-STRATEGY-01: CALCULATED from the counted laps of this session (pace_from_session: medians of
        lap time, fuel and VE per lap) and the latest MEASURED fuel and VE. {'status': 'need_laps', 'laps': n}
        until two laps count; nothing is extrapolated without them."""
        # AUDIT-FIX-02: the newest lap too, since past MAX_LAPS the count stops changing
        key = (self.session_uid, len(self.laps), self.laps[-1].get('lap_uid') if self.laps else None)
        if getattr(self, '_pace_key', None) != key:
            from stintoryx.strategy.race_strategy_telemetry import pace_from_session
            self._pace, self._pace_key = pace_from_session(self.strategy_session()), key
        pace, f = self._pace, (self.frame or {}).get('frame') or {}
        if pace.status != 'ready':
            return {'status': 'need_laps', 'laps': len(pace.lap_times)}
        fuel_lap, ve_lap = pace.fuel.median, pace.energy.median
        left = {}
        if fuel_lap and f.get('fuel_l') is not None:
            left['fuel'] = f['fuel_l'] / fuel_lap
        if ve_lap and f.get('ve') is not None:
            left['ve'] = f['ve'] * 100 / ve_lap
        limit = min(left, key=left.get) if left else None
        max_laps, done = f.get('max_laps'), f.get('lap')
        # LIVE-STRATEGY-01 real test: LAP_COMPLETED arrives up to ~0.2 s before scoring's lap counter moves
        # (5 Hz); the lap just closed is already done, so the counter never lags it
        closed = self.laps[-1].get('lap_number') if self.laps else None
        if isinstance(closed, int) and (done is None or closed > done):
            done = closed
        ends = []                                   # a session ends at whichever limit comes first
        timed = self._timed_laps(f, pace.median_s)
        if timed is not None:
            ends.append(timed)
        if isinstance(max_laps, int) and 0 < max_laps < 10000 and done is not None:   # LMU: huge = no lap limit
            ends.append(max(0, max_laps - done - ((self._player_row() or {}).get('laps_behind_leader') or 0)))
        session_laps = min(ends) if ends else None
        laps_left = left.get(limit)
        return {'status': 'ready', 'laps': len(pace.lap_times), 'lap_s': pace.median_s, 'fuel_per_lap': fuel_lap,
                've_per_lap': ve_lap, 'laps_left': laps_left, 'limit': limit, 'session_laps': session_laps,
                'last_lap': None if laps_left is None or done is None else done + int(laps_left),
                'stop_needed': None if laps_left is None or session_laps is None else laps_left < session_laps}

    # -- PIT-WALL-02: the race around you (MEASURED standings; everything derived is CALCULATED) ------------------
    def _player_row(self):
        return next((c for c in self.cars if c.get('is_player')), None)

    def _class_place(self, car):
        same = [c for c in self.cars if c.get('car_class') == car.get('car_class')]
        return sorted(same, key=lambda c: c.get('place') or 999).index(car) + 1

    def _track_rivals(self, cars, now_ns):
        """Each rival's completed-lap times (to measure its pace) and its pit entries / exits as events."""
        for c in cars:
            self._track_m = max(self._track_m, c.get('lap_dist') or 0.0)
            if c.get('is_player'):
                continue
            slot, last = c.get('slot'), c.get('last_s')
            st = self._rival.setdefault(slot, {'laps': c.get('laps'), 'times': [], 'in_pits': c.get('in_pits'),
                                               'last': last, 'owed': False, 'early': None})
            # AUDIT-FIX-02: LMU may move the lap counter and the last lap time one standings apart, either first
            new_time = isinstance(last, (int, float)) and last > 0 and last != st['last']
            if new_time:
                st['last'] = last
            lap_done = c.get('laps') != st['laps']
            if lap_done:
                st['laps'] = c.get('laps')
            time = last if lap_done and new_time else st['early'] if lap_done else last if new_time and st['owed'] else None
            if time is not None:
                st['times'], st['owed'], st['early'] = (st['times'] + [time])[-10:], False, None
            elif lap_done:
                st['owed'] = True                       # its time comes on a later standings
            elif new_time:
                st['early'] = last                      # the counter comes on a later standings
            if c.get('in_pits') != st['in_pits']:
                st['in_pits'] = c.get('in_pits')
                event = {'type': 'event', 'event': 'RIVAL_PIT_ENTER' if c.get('in_pits') else 'RIVAL_PIT_EXIT',
                         'slot': slot, 'driver': c.get('driver'), 'car_class': c.get('car_class'),
                         'place': c.get('place'), 'capture_ns': now_ns, 'session_uid': self.session_uid}
                self.events.append(event)
                self.rival_events.append(event)
                me = self._player_row()
                self.pending_radio.append(dict(event, same_class=bool(me) and me.get('car_class') == c.get('car_class')))

    def _rival_pace(self, slot):
        times = (self._rival.get(slot) or {}).get('times') or []
        return statistics.median(times[-3:]) if len(times) >= 2 else None

    def race_view(self):
        """Your class, the class rivals ahead / behind, the race target and the stop window. None without a
        confirmed player in the standings. Gaps are differences of LMU's MEASURED time to the leader; a car on
        another lap is shown by its lap difference, never as seconds."""
        me = self._player_row()
        if me is None:
            return None
        cls = sorted([c for c in self.cars if c.get('car_class') == me.get('car_class')], key=lambda c: c.get('place') or 999)
        k = cls.index(me)

        def rival(c):
            if c is None:
                return None
            laps = (c.get('laps') or 0) - (me.get('laps') or 0)
            gap = None
            if c.get('laps_behind_leader') == me.get('laps_behind_leader') and None not in (c.get('gap_leader_s'), me.get('gap_leader_s')):
                gap = round(c['gap_leader_s'] - me['gap_leader_s'], 1)
            return {'driver': c.get('driver'), 'place': c.get('place'), 'class_place': cls.index(c) + 1, 'gap_s': gap,
                    'laps_diff': laps if gap is None else 0, 'pace_s': self._rival_pace(c.get('slot')),
                    'pitstops': c.get('pitstops'), 'in_pits': bool(c.get('in_pits'))}
        out = {'class': me.get('car_class'), 'class_place': k + 1, 'class_cars': len(cls), 'place': me.get('place'),
               'cars': len(self.cars), 'ahead': rival(cls[k - 1] if k else None),
               'behind': rival(cls[k + 1] if k + 1 < len(cls) else None), 'positions': list(self.positions[-10:]),
               'pitstops': me.get('pitstops')}
        out.update(self._race_target())
        return out

    def _timed_laps(self, f, pace):
        """Laps left in a timed race, the current one included (CALCULATED estimate). The overall leader takes the
        flag at its first crossing once time has expired and every other car at its next crossing after that
        (real 30 min race, 38 cars: exact in all 190 checks of the last 5 laps, about 77 % earlier on)."""
        remaining, me = f.get('remaining_s'), self._player_row()
        lead = next((c for c in self.cars if c.get('place') == 1), None)
        racing = f.get('phase') in (5, 6) and self.cars
        if remaining is None or (remaining <= 0 and not racing):
            return None
        if me is None or lead is None or self._track_m < 1000 or None in (me.get('lap_dist'), lead.get('lap_dist')):
            return max(1, math.ceil(remaining / pace))       # no track position: your own pace only
        if me.get('finish'):
            return 0
        lead_pace = pace if lead is me else self._rival_pace(lead.get('slot')) or pace
        to_lead_line = max(0.0, 1 - lead['lap_dist'] / self._track_m) * lead_pace
        to_my_line = max(0.0, 1 - me['lap_dist'] / self._track_m) * pace
        flag = 0.0 if lead.get('finish') else to_lead_line if remaining <= to_lead_line else (
            to_lead_line + math.ceil((remaining - to_lead_line) / lead_pace) * lead_pace)
        return 1 + (0 if flag <= to_my_line else math.ceil((flag - to_my_line) / pace))

    def _race_target(self):
        """Laps to the flag, resources needed, stops and the next-stop window (all CALCULATED estimates).
        Pit loss is MEASURED from your own stops only."""
        s = self.live_strategy()
        f = (self.frame or {}).get('frame') or {}
        if s.get('status') != 'ready' or s.get('session_laps') is None:
            return {'target': None}
        to_go = math.ceil(s['session_laps'])
        per = {'fuel': (s['fuel_per_lap'], f.get('fuel_capacity_l')), 've': (s['ve_per_lap'], 100.0)}
        full = [cap / use for use, cap in per.values() if use and cap]
        stint = min(full) if full else None
        left = s['laps_left']
        stops = 0 if left is not None and left >= to_go else (
            math.ceil((to_go - left) / stint) if stint and left is not None else None)
        done = s['last_lap'] - int(left) if s.get('last_lap') is not None and left is not None else None
        window = None                               # the NEXT stop: late enough that `stops` full stints reach the flag
        if stops and done is not None and stint:
            window = [done + max(1, math.ceil(to_go - stops * stint)), s['last_lap']]
        need = {k: round(to_go * use, 1) for k, (use, _cap) in per.items() if use}
        return {'target': {'laps_to_go': to_go, 'need': need, 'stops': stops, 'full_stint_laps': stint,
                           'window': window if window and window[0] <= window[1] else None,
                           'pit_loss_s': self._pit_loss(s['lap_s'])}}

    def _pit_loss(self, pace):
        """Time lost by your last stop: its in-lap and out-lap minus two laps at your pace (MEASURED laps)."""
        laps = [l for l in self.laps if l.get('complete') and l.get('lap_time_s')]
        pit = [i for i, l in enumerate(laps) if l.get('pit')]
        if not pit or not pace:
            return None
        i = pit[-1]
        pair = laps[max(0, i - 1):i + 1] if i and laps[i - 1].get('pit') else laps[i:i + 2]
        pair = [l for l in pair if l.get('pit')] or [laps[i]]
        return round(sum(l['lap_time_s'] for l in pair) - pace * len(pair), 1)

    def radio_frame(self, now_s, critical=False):
        """RADIO-TEXT-01: a RadioFrame for the existing RadioDispatcher (display only while VOICE_DISABLED).

        Candidates wait in a short queue until RadioDispatcher emits them (it never repeats an event_id) or their
        TTL passes; nothing old is replayed. While `critical` (braking or turning, see CriticalZone) P2/P3 stay
        out of the frame; heavy braking holds P1 too. Outside LIVE the queue is emptied: an event seen before a
        pause, a menu or a conflict is never shown as current."""
        from stintoryx.radio.dispatcher import RadioFrame
        state = (self.status or {}).get('state')
        f = (self.frame or {}).get('frame')
        if state != 'LIVE' or not self.session_uid or f is None:
            self.pending_radio, self._radio_queue = [], []
            return None
        events, self.pending_radio = self.pending_radio, []
        lap = f.get('lap')
        for e in events:
            issued = min(now_s, (e.get('capture_ns') or 0) / 1e9) if e.get('capture_ns') else now_s
            found = _messages(e) + self._lap_messages(e)
            if e.get('event') == 'FLAG_CHANGE':              # a flag that has cleared is no longer news
                self._withdraw({'yellow_flag', 'blue_flag'} - {m[0] for m in found})
            for code, level, es, en in found:
                self._queue(f"{self.session_uid}:{e.get('capture_ns')}:{e.get('slot', '')}:{code}", code, level, es, en,
                            issued)
        strategy = self._strategy_messages()
        self._withdraw({'last_lap_range', 'stop_window'} - {m[0] for m in strategy})
        stint = (self._player_row() or {}).get('pitstops') or 0
        for code, level, es, en in strategy:
            if (code, stint) not in self._radio_said:        # once per stint: real race said it on 13 laps of 20
                event_id = f'{self.session_uid}:{lap}:{code}'
                self._radio_owed[event_id[:128]] = (code, stint)   # spent only when shown (radio_delivered)
                self._queue(event_id, code, level, es, en, now_s)
        kept = []
        for q in self._radio_queue:
            if now_s - q[0].issued_at_s < q[0].ttl_s:
                kept.append(q)
            elif q[0].event_id in self._radio_owed:          # expired unseen (held back): may be raised again, fresh
                self._radio_last.pop((q[0].code, q[0].message_es), None)
        self._radio_queue = kept
        allowed = {'P0'} | (set() if critical == 'heavy' else {'P1'}) | (set() if critical else {'P2', 'P3'})
        ready = sorted((c for c, level in self._radio_queue if level in allowed), key=lambda c: -c.priority)
        messages = tuple(ready[:32])                         # RadioDispatcher's frame limit: the most urgent survive
        return RadioFrame(timestamp_s=now_s, session_id=self.session_uid, source_verified=True,
                          driving=(f.get('speed_mps') or 0) > 1, in_pit_lane=bool(f.get('in_pits')),
                          messages=messages)

    def radio_delivered(self, event_id):
        """The panel showed this notice: a strategy notice is now said for this stint and leaves the queue."""
        said = self._radio_owed.pop(event_id, None)
        if said is not None:
            self._radio_said.add(said)
        self._radio_queue = [q for q in self._radio_queue if q[0].event_id != event_id]

    def _withdraw(self, codes):
        self._radio_queue = [q for q in self._radio_queue if q[0].code not in codes]
        self._radio_last = {k: t for k, t in self._radio_last.items() if k[0] not in codes}

    def _queue(self, event_id, code, level, es, en, issued):
        from stintoryx.radio.dispatcher import RadioCandidate
        last = self._radio_last.get((code, es))
        if last is not None and issued - last < RADIO_REPEAT_S[level]:
            return                                           # the same words again: no message storm
        self._radio_last[(code, es)] = issued
        source, priority = RADIO_LEVELS[level]
        self._radio_queue.append((RadioCandidate(event_id=event_id[:128], code=code, source=source, priority=priority,
                                                 issued_at_s=issued, message_es=es, message_en=en, verified=True,
                                                 ttl_s=RADIO_TTL[level]), level))

    def _lap_messages(self, e):
        """P3 lap summary and P2 class position change, on your own completed lap."""
        if e.get('event') != 'LAP_COMPLETED' or not isinstance(e.get('lap'), dict) or not e['lap'].get('lap_time_s'):
            return []
        from stintoryx.telemetry import race_stint as rs
        lap_text = lambda s: f'{int(s // 60)}:{s % 60:04.1f}'
        lap = e['lap']
        fuel, ve = rs.used(lap, 'Fuel Level'), rs.used(lap, 'Virtual Energy')
        out = [('lap_summary', 'P3', f"V{lap.get('lap_number')}: {lap_text(lap['lap_time_s'])}"
                + (f' · {fuel:.2f} L' if fuel else '') + (f' · {ve:.2f} % VE' if ve else ''),
                f"L{lap.get('lap_number')}: {lap_text(lap['lap_time_s'])}"
                + (f' · {fuel:.2f} L' if fuel else '') + (f' · {ve:.2f} % VE' if ve else ''))]
        if len(self.positions) >= 2 and self.positions[-1][2] != self.positions[-2][2]:
            new, old = self.positions[-1][2], self.positions[-2][2]
            out.append(('class_position', 'P2', f'{"Subes" if new < old else "Bajas"} a P{new} en tu clase',
                        f'{"Up" if new < old else "Down"} to P{new} in your class'))
        return out

    def _strategy_messages(self):
        """P1, never orders: a calculated estimate with at least 3 counted laps (median of 3) behind it."""
        s = self.live_strategy()
        if s.get('status') != 'ready' or s.get('laps', 0) < 3 or s.get('laps_left') is None:
            return []
        out = []
        if s['laps_left'] < 1.5 and s.get('stop_needed') is True:
            lim_es, lim_en = ('combustible', 'fuel') if s['limit'] == 'fuel' else ('VE', 'VE')
            out.append(('last_lap_range', 'P1', f'Estimación: última vuelta con {lim_es}, valora parar',
                        f'Estimate: last lap on {lim_en}, consider stopping'))
        t = (self.race_view() or {}).get('target') or {}
        w, last = t.get('window'), s.get('last_lap')
        if w and last is not None and w[0] <= last - int(s['laps_left']) + 1 <= w[1]:
            out.append(('stop_window', 'P1', f'Estimación: ventana de parada abierta, V{w[0]}-{w[1]}',
                        f'Estimate: stop window open, L{w[0]}-{w[1]}'))
        return out


# RADIO-TEXT-01: level -> (RadioDispatcher source, priority) and TTL. P0 >= urgent_priority (90): immediate.
RADIO_LEVELS = {'P0': ('safety', 95), 'P1': ('strategy', 60), 'P2': ('multiclass', 40), 'P3': ('strategy', 20)}
RADIO_TTL = {'P0': 3.0, 'P1': 5.0, 'P2': 5.0, 'P3': 5.0}
RADIO_REPEAT_S = {'P0': 10.0, 'P1': 30.0, 'P2': 30.0, 'P3': 30.0}


class CriticalZone:
    """RADIO-TEXT-01: braking or turning, from MEASURED unfiltered pedal and steering, with hysteresis.
    Enter: brake > 20 % or |steering| > 25 % of lock; 'heavy' when brake > 60 %. Leave only after brake < 5 % and
    |steering| < 12 % for 0.8 s (no flicker between chained corners). A missing channel never counts as a
    straight: the zone stays critical. Thresholds are a HYPOTHESIS to tune with real laps."""
    ENTER_BRAKE, HEAVY_BRAKE, ENTER_STEER, EXIT_BRAKE, EXIT_STEER, EXIT_S = 0.20, 0.60, 0.25, 0.05, 0.12, 0.8

    def __init__(self):
        self.state, self._calm_since = False, None

    def update(self, frame, now_s):
        brake, steer = (frame or {}).get('brake'), (frame or {}).get('steering')
        if brake is None or steer is None:
            self.state, self._calm_since = True, None
            return self.state
        if brake > self.HEAVY_BRAKE:
            self.state, self._calm_since = 'heavy', None
        elif brake > self.ENTER_BRAKE or abs(steer) > self.ENTER_STEER:
            self.state, self._calm_since = True, None
        elif self.state:
            if self.state == 'heavy':
                self.state = True                              # still in the zone, no longer braking hard
            if brake < self.EXIT_BRAKE and abs(steer) < self.EXIT_STEER:
                self._calm_since = self._calm_since if self._calm_since is not None else now_s
                if now_s - self._calm_since >= self.EXIT_S:
                    self.state, self._calm_since = False, None
            else:
                self._calm_since = None                        # between the thresholds: not calm yet
        return self.state


def radio_level(priority):
    return 'P0' if priority >= 90 else 'P1' if priority >= 55 else 'P2' if priority >= 35 else 'P3'


def _messages(e):
    """(code, level, es, en) for one reader / hub event. Damage, punctures and impacts are NOT announced: their
    channels are not accredited against LMU (NOT AVAILABLE in the radio)."""
    kind, out = e.get('event'), []
    if kind == 'FLAG_CHANGE':
        # Real race 18/11: sector flags read 11, 3, 2 or 1 with no yellow, so they are NOT AVAILABLE as a warning.
        if (e.get('yellow_state') or 0) > 0 and e.get('phase') not in (7, 8):
            out.append(('yellow_flag', 'P0', 'Bandera amarilla.', 'Yellow flag.'))
        if e.get('blue'):
            out.append(('blue_flag', 'P1', 'Bandera azul: coche más rápido detrás.', 'Blue flag: faster car behind.'))
    elif kind == 'PENALTY' and e.get('count'):
        out.append(('penalty', 'P1', f"Penalizaciones pendientes: {e['count']}.", f"Outstanding penalties: {e['count']}."))
    elif kind == 'TRACK_LIMITS':
        out.append(('track_limits', 'P3', 'Límites de pista: aviso registrado.', 'Track limits: warning recorded.'))
    elif kind in ('RIVAL_PIT_ENTER', 'RIVAL_PIT_EXIT') and e.get('same_class'):
        enter = kind == 'RIVAL_PIT_ENTER'
        who = e.get('driver') or '—'
        out.append((kind.lower(), 'P2', f"{who} {'entra en' if enter else 'sale de'} boxes",
                    f"{who} {'enters' if enter else 'leaves'} the pits"))
    return out

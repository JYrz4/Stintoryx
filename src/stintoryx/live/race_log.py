"""RACE-LOG-01: the race as Stintoryx saw it, saved during an authorized LMU session and reviewed afterwards. No Qt.

A log is one append-only JSON-lines file in data/race_logs (personal data, kept until the driver deletes it):
* MEASURED rows only: each car's standing when it changes, the player's completed laps, a compact snapshot after
  each of those laps, and flags, penalties and pit events. Driver names are never written; strategy is recalculated
  by the review. Damage and impacts are left out (their channels are not accredited).
* Every row is flushed as it happens, so a crash loses at most the line being written; review ignores a cut last line.
* A session restart starts a new log. Reconnecting to the same running session continues its log and records the gap.
* The live read never waits for the disk (a bounded queue on its own thread); a write error only stops the logging.
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

from stintoryx.core.user_data import user_data_dir

LOG_FORMAT = 1
LOG_DIR = user_data_dir() / 'data' / 'race_logs'
MAX_LOG_BYTES = 128 * 1024 * 1024
MAX_LOGS = 2000
MAX_EARLY_ROWS = 5000          # rows held until the first complete lap: sessions without one leave no file
RESUME_S = 900.0
SNAP_DELAY_NS = 2_000_000_000  # scoring's lap counter moves up to ~0.2 s after the lap event
KEPT_EVENTS = {'FLAG_CHANGE', 'PENALTY', 'TRACK_LIMITS', 'PIT_ENTER', 'PIT_STOP', 'PIT_EXIT', 'SESSION_END',
               'LAP_COUNTER_JUMP'}
FRAME_KEYS = ('car', 'car_class', 'track', 'session_kind', 'phase', 'et', 'remaining_s', 'max_laps', 'lap', 'lap_dist',
              'fuel_l', 'fuel_capacity_l', 've', 'in_pits', 'place', 'speed_mps')
CAR_KEYS = ('slot', 'place', 'car', 'car_class', 'laps', 'lap_dist', 'gap_leader_s', 'gap_next_s', 'laps_behind_leader',
            'last_s', 'best_s', 'in_pits', 'pit_state', 'pitstops', 'penalties', 'finish', 'is_player')


class RaceLogger:
    """Fed with the reader's lines; `outbox_class` is stintoryx.live.__main__.Outbox, `notify` receives race_log states."""

    def __init__(self, outbox_class, notify=None, folder=None, clock=time.time):
        self.folder, self._notify, self._clock = Path(folder or LOG_DIR), notify, clock
        self.failed = False
        self.path = None
        self._handle, self._handle_path = None, None
        self._out = outbox_class(self._write, stall_s=5.0, max_events=MAX_EARLY_ROWS)
        self._reset(None)

    def _reset(self, uid):
        self._uid, self.path, self._early, self._seen, self._due, self._track_m = uid, None, [], {}, None, 0.0
        self._frame, self._cars, self._first_batch, self._session = None, None, True, None

    # -- reader side (never raises into the read loop) ----------------------------------------------------------
    def observe(self, item):
        if self.failed:
            return
        if self._out.error is not None:          # the writer thread hit a disk error: say so even with no new rows
            self._fail('write_failed')
            return
        try:
            self._observe(item)
        except Exception:
            self._fail('write_failed')

    def _observe(self, item):
        kind, uid = item.get('type'), item.get('session_uid')
        if kind == 'status':
            self._game = item.get('game_version') or getattr(self, '_game', None)
        elif kind == 'frame' and item.get('evidence') == 'game':
            if uid != self._uid:
                self._finish()
                self._reset(uid)
                self._frame = item['frame']
                self._session = {f: self._frame.get(f) for f in ('track', 'session_kind', 'car', 'car_class')}
                self._row('session', format=LOG_FORMAT, game_version=getattr(self, '_game', None), **self._session)
            self._frame = item['frame']
        elif uid is not None and uid == self._uid and kind == 'standings':
            self._standings(item)
        elif uid is not None and uid == self._uid and kind == 'event':
            self._event(item)

    def _standings(self, item):
        self._cars = item['cars']
        for c in self._cars:
            self._track_m = max(self._track_m, c.get('lap_dist') or 0.0)
            state = tuple(c.get(k) for k in ('laps', 'in_pits', 'pitstops', 'penalties', 'last_s', 'finish'))
            if self._seen.get(c.get('slot')) != state:
                self._seen[c.get('slot')] = state
                # the first sight of a car is not its crossing of the line: its position there proves nothing
                self._row('car', first=self._first_batch, **{k: c.get(k) for k in CAR_KEYS if k != 'lap_dist'})
        self._first_batch = False
        if self._due is not None and item['capture_ns'] >= self._due[0]:
            self._snapshot()

    def _event(self, item):
        name = item.get('event')
        if name == 'LAP_COMPLETED' and isinstance(item.get('lap'), dict):
            self._row('lap', lap=item['lap'])
            self._due = (item['capture_ns'] + SNAP_DELAY_NS, item['lap'].get('lap_number'))
            if item['lap'].get('complete') and self.path is None:
                self._open_log()
        elif name in KEPT_EVENTS:
            skip = {'type', 'contract', 'session_uid', 'capture_ns', 'evidence', 'driver'}
            self._row('event', **{k: v for k, v in item.items() if k not in skip})
            if name == 'SESSION_END' and self._due is not None:
                self._snapshot()

    def _snapshot(self):
        lap, self._due = self._due[1], None
        if self._frame is not None and self._cars is not None:
            self._row('snap', lap=lap, track_m=round(self._track_m, 1), frame={k: self._frame.get(k) for k in FRAME_KEYS},
                      cars=[{k: c.get(k) for k in CAR_KEYS} for c in self._cars])

    def _row(self, kind, **fields):
        row = dict(t=kind, w=round(self._clock(), 1), et=(self._frame or {}).get('et'), **fields)
        line = json.dumps(row, separators=(',', ':'), allow_nan=False)
        if self.path is None:
            self._early = (self._early + [line])[-MAX_EARLY_ROWS:]
        else:
            self._out.put({'path': str(self.path), 'line': line, 'sync': kind in ('lap', 'end')})

    def _open_log(self):
        resumed = self._resumable()
        stamp = datetime.fromtimestamp(self._clock()).strftime('%Y%m%d_%H%M%S')
        self.path = resumed or self.folder / f'{stamp}_{str(self._uid)[:8]}.jsonl'
        early, self._early = self._early, []
        if resumed:
            self._row('gap')
            early = early[1:]                                  # the file already starts with its session row
        for line in early:
            self._out.put({'path': str(self.path), 'line': line, 'sync': False})
        if self._notify is not None:
            self._notify({'type': 'race_log', 'state': 'recording', 'file': self.path.name, 'capture_ns': time.monotonic_ns()})

    def _resumable(self):
        """The newest log, if it is this same running session: same identity, recent, and its clock has not gone back."""
        files = sorted(self.folder.glob('*.jsonl'), key=lambda p: p.stat().st_mtime) if self.folder.is_dir() else []
        if not files:
            return None
        rows, _cut, damaged = _read_rows(files[-1])
        et = (self._frame or {}).get('et')
        last = next((r for r in reversed(rows) if r.get('et') is not None), None)
        same = rows and not damaged and all(rows[0].get(k) == v for k, v in self._session.items())
        if not same or last is None or et is None or last['et'] > et or self._clock() - rows[-1].get('w', 0) > RESUME_S:
            return None
        return files[-1]

    def _finish(self):
        if self._uid is None or self.failed:
            return
        if self._due is not None:
            self._snapshot()
        if self.path is not None:
            self._row('end', dropped=self._out.dropped_events)

    def close(self):
        try:
            self._finish()
        except Exception:
            self._fail('write_failed')
        self._out.close(3.0)
        if self._handle is not None:
            self._handle.close()
            self._handle = None

    def _fail(self, reason):
        self.failed = True
        if self._notify is not None:
            try:
                self._notify({'type': 'race_log', 'state': 'failed', 'reason': reason, 'capture_ns': time.monotonic_ns()})
            except OSError:
                pass

    # -- writer thread --------------------------------------------------------------------------------------------
    def _write(self, item):
        if item['path'] != self._handle_path:
            if self._handle is not None:
                self._handle.close()
            Path(item['path']).parent.mkdir(parents=True, exist_ok=True)
            self._handle = open(item['path'], 'a', encoding='utf-8', newline='\n')
            self._handle_path = item['path']
        self._handle.write(item['line'] + '\n')
        self._handle.flush()
        if item['sync']:
            os.fsync(self._handle.fileno())


# ------------------------------------------------------------------------------------------------- reading
def _read_rows(path):
    """(rows, last line was cut, a line before the last is damaged)."""
    path = Path(path)
    if path.suffix != '.jsonl' or not path.is_file() or path.stat().st_size > MAX_LOG_BYTES:
        raise ValueError('invalid_log')
    lines = path.read_bytes().split(b'\n')
    rows, bad = [], []
    for k, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError
            rows.append(row)
        except ValueError:
            bad.append(k)
    last = max((k for k, line in enumerate(lines) if line.strip()), default=-1)
    return rows, last in bad, any(k != last for k in bad)


def _load(path):
    rows, cut, damaged = _read_rows(path)
    if not rows or rows[0].get('t') != 'session' or rows[0].get('format') != LOG_FORMAT:
        raise ValueError('invalid_log')
    return rows, cut, damaged


def _class_place(cars, me):
    same = sorted((c for c in cars if c.get('car_class') == me.get('car_class')), key=lambda c: c.get('place') or 999)
    return same.index(me) + 1, len(same)


def summary(path):
    rows, cut, damaged = _load(path)
    first, snaps = rows[0], [r for r in rows if r['t'] == 'snap']
    me = next((c for c in snaps[-1]['cars'] if c.get('is_player')), None) if snaps else None
    class_place, class_cars = _class_place(snaps[-1]['cars'], me) if me else (None, None)
    return {'file': Path(path).name, 'path': str(path), 'started': first.get('w'), 'track': first.get('track'),
            'session_kind': first.get('session_kind'), 'car': first.get('car'), 'car_class': first.get('car_class'),
            'laps': sum(1 for r in rows if r['t'] == 'lap' and r['lap'].get('complete')), 'place': (me or {}).get('place'),
            'class_place': class_place, 'class_cars': class_cars, 'stops': (me or {}).get('pitstops'),
            'gaps': sum(1 for r in rows if r['t'] == 'gap'), 'cut': cut, 'damaged': damaged,
            'closed': rows[-1]['t'] == 'end', 'bytes': Path(path).stat().st_size}


def list_logs(folder=None):
    folder, out, skipped = Path(folder or LOG_DIR), [], 0
    for path in sorted(folder.glob('*.jsonl'), reverse=True)[:MAX_LOGS] if folder.is_dir() else ():
        try:
            out.append(summary(path))
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            skipped += 1
    return {'logs': out, 'skipped': skipped}


def delete(path, folder=None):
    """Remove one log of the race-log folder; anything else is refused."""
    path, folder = Path(path).resolve(), Path(folder or LOG_DIR).resolve()
    if path.parent != folder or path.suffix != '.jsonl' or not path.is_file():
        raise ValueError('invalid_log')
    path.unlink()


def review(path, results_dir=None):
    """Lap-by-lap review: MEASURED rows, strategy recalculated with the current Stintoryx, and the check against LMU."""
    from stintoryx import live
    from stintoryx.live.hub import LiveHub
    rows, cut, damaged = _load(path)
    base = {'contract': live.CONTRACT, 'session_uid': 'log', 'capture_ns': 1}
    hub = LiveHub()
    hub.ingest(dict(base, type='event', event='SESSION_START'))
    hub.ingest(dict(base, type='status', state='LIVE', reason=''))
    laps, by_lap = [], {}
    for row in rows:
        if row['t'] == 'lap':
            by_lap[row['lap'].get('lap_number')] = row['lap']
            hub.ingest(dict(base, type='event', event='LAP_COMPLETED', lap=row['lap']))
        elif row['t'] == 'snap':
            hub.ingest(dict(base, type='frame', state='LIVE', evidence='game', frame=row['frame']))
            hub.ingest(dict(base, type='standings', cars=row['cars']))
            hub._track_m = row.get('track_m') or 0.0
            laps.append(_lap_entry(row, by_lap.get(row.get('lap')) or {}, hub))
    events = [{k: r.get(k) for k in ('event', 'et', 'count', 'yellow_state', 'phase', 'steps') if r.get(k) is not None}
              for r in rows if r['t'] == 'event']
    from stintoryx.strategy import pit_wall               # PIT-WALL-02: the same Pit Wall, replayed over this log (per-lap rows only)
    wall = pit_wall.replay(pit_wall.log_lines(path))
    return {'summary': summary(path), 'laps': laps, 'events': events, 'cut': cut, 'damaged': damaged,
            'pitwall': {'coverage': wall['coverage'], 'alerts': wall['alerts'][:60], 'suppressed': wall['suppressed']},
            'gaps': sum(1 for r in rows if r['t'] == 'gap'), 'dropped': sum(r.get('dropped') or 0 for r in rows if r['t'] == 'end'),
            'check': check_results(rows, results_dir)}


def _lap_entry(row, lap, hub):
    me = next((c for c in row['cars'] if c.get('is_player')), None)
    strategy, view = hub.live_strategy(), hub.race_view() or {}
    ready = strategy.get('status') == 'ready'
    gap = lambda side: (view.get(side) or {}).get('gap_s')
    f = row['frame']
    return {'lap': row.get('lap'), 'time_s': lap.get('lap_time_s'), 'pit': bool(lap.get('pit')),
            'place': (me or {}).get('place'), 'class_place': view.get('class_place'), 'class_cars': view.get('class_cars'),
            'stops': (me or {}).get('pitstops'), 'gap_ahead_s': gap('ahead'), 'gap_behind_s': gap('behind'),
            'fuel_l': f.get('fuel_l'), 've_pct': None if f.get('ve') is None else round(f['ve'] * 100, 2),
            'fuel_per_lap': strategy.get('fuel_per_lap') if ready else None,
            've_per_lap': strategy.get('ve_per_lap') if ready else None,
            'laps_left': None if not ready or strategy.get('laps_left') is None else round(strategy['laps_left'], 1),
            'limit': strategy.get('limit') if ready else None, 'laps_to_flag': strategy.get('session_laps') if ready else None,
            'stop_needed': strategy.get('stop_needed') if ready else None}


def _results_session(rows, results_dir):
    """The single LMU result of this session, or (None, reason). Never picks between several candidates."""
    from stintoryx.sessions.race_results import parse
    if not results_dir or not Path(results_dir).is_dir():
        return None, 'no_results_folder'
    first, begin, end = rows[0], rows[0].get('w') or 0, rows[-1].get('w') or 0
    cars = {r['car'] for r in rows if r['t'] == 'car'}
    found = []
    for path in Path(results_dir).glob('*.xml'):
        if not end - 120 <= path.stat().st_mtime <= end + 7200:     # LMU writes it when the session closes
            continue
        try:
            result = parse(path)
        except (OSError, ValueError):
            continue
        for s in result['sessions']:
            me = next((d for d in s['drivers'] if d['player']), None)
            try:
                start = datetime.strptime(s['time'], '%Y/%m/%d %H:%M:%S').timestamp()
            except ValueError:
                continue
            if (me is not None and s['kind'] == first.get('session_kind') and me['vehicle'] == first.get('car')
                    and start - 120 <= begin and cars <= {d['vehicle'] for d in s['drivers']}):
                found.append((path.name, s))
    if len(found) != 1:
        return None, 'ambiguous_results' if found else 'no_matching_results'
    return found[0], None


def check_results(rows, results_dir):
    """Position, lap time and cumulative stops of every car at each lap the log saw, against LMU's own results."""
    match, reason = _results_session(rows, results_dir)
    if match is None:
        return {'status': 'not_checked', 'reason': reason}
    name, session = match
    seen = {}
    for r in (r for r in rows if r['t'] == 'car' and r.get('laps')):
        entry = seen.setdefault((r['car'], r['laps']), {'place': None if r.get('first') else r.get('place')})
        entry.update(last=r.get('last_s'), stops=r.get('pitstops'))
    drivers = {d['vehicle']: d for d in session['drivers']}
    counts = {k: [0, 0] for k in ('place', 'lap_time', 'stops')}
    mismatches = []

    def compare(field, car, lap, live, lmu, same):
        counts[field][1] += 1
        counts[field][0] += same
        if not same and len(mismatches) < 12:
            mismatches.append({'field': field, 'car': car, 'lap': lap, 'log': live, 'lmu': lmu})
    for (car, lap), entry in seen.items():
        laps = {x['num']: x for x in drivers[car]['laps']}
        if lap not in laps:
            continue
        if entry['place'] is not None and laps[lap]['position'] is not None:
            compare('place', car, lap, entry['place'], laps[lap]['position'], entry['place'] == laps[lap]['position'])
        if entry.get('last') and laps[lap]['time_s']:
            compare('lap_time', car, lap, entry['last'], laps[lap]['time_s'], abs(entry['last'] - laps[lap]['time_s']) <= 0.002)
        stops = sum(1 for x in drivers[car]['laps'] if x['pit'] and (x['num'] or 0) <= lap)
        compare('stops', car, lap, entry.get('stops'), stops, entry.get('stops') == stops)
    checked = sum(total for _same, total in counts.values())
    return {'status': 'checked' if checked else 'not_checked', 'reason': None if checked else 'nothing_comparable', 'file': name,
            'cars': len({car for car, _lap in seen}), 'counts': counts, 'mismatches': mismatches,
            'all_match': bool(checked) and all(same == total for same, total in counts.values())}


def main():
    out = sys.stdout
    try:
        request = json.loads(sys.stdin.readline(65536))
        if request.get('mode') == 'review':
            item = {'type': 'review', 'review': review(request['path'], request.get('results_dir'))}
        else:
            item = {'type': 'logs', 'logs': list_logs(request.get('folder'))}
        out.write(json.dumps(item, allow_nan=False) + '\n')
        out.write(json.dumps({'type': 'done'}) + '\n')
    except ValueError as exc:
        reason = str(exc) if str(exc).replace('_', '').isalnum() else 'read_failed'
        out.write(json.dumps({'type': 'error', 'reason': reason}) + '\n')
    except Exception:
        out.write(json.dumps({'type': 'error', 'reason': 'read_failed'}) + '\n')
    out.flush()


if __name__ == '__main__':
    main()

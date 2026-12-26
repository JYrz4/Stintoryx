"""LIVE-SOURCE-01 QA: replay a closed LMU DuckDB recording as LMU_Data snapshots (offline oracle).

The recording's verified laps (stintoryx.telemetry.race_stint.read_stint, STINT-01) give the lap boundaries, LMU's lap times
and sectors; its channels give the player's per-tick values. Snapshots go through the real layout, the real
decoder (read_snapshot) and the LiveTracker; the live laps are then compared with STINT-01's laps.
What this proves: decoding, lap segmentation and per-lap aggregation. It does NOT prove LMU's live semantics
(scoring timing, units): that needs the gated game check G3.
"""
from __future__ import annotations

import math

from stintoryx.telemetry import race_stint as rs
from stintoryx.live import layout as L
from stintoryx.live.state import LiveTracker, read_snapshot
from stintoryx.live.synthetic import Writer
from stintoryx.live.win32_view import BufferView

REPLAYED = {'TyresTempCentre': 4, 'TyresPressure': 4, 'Tyres Wear': 4, 'Brakes Temp': 4, 'RideHeights': 4,
            'Fuel Level': 1}


def _series(path, status):
    import duckdb
    out = {}
    with duckdb.connect(str(path), read_only=True) as c:
        for name, cols in REPLAYED.items():
            st = status.get(name) or {}
            if st.get('status') != 'ok':
                continue
            names = 'value' if cols == 1 else ', '.join(f'value{k}' for k in range(1, cols + 1))
            rows = c.execute(f'SELECT {names} FROM "{name}" ORDER BY rowid').fetchall()
            out[name] = (st['hz'], rows)
    return out


def replay(path, hz=50, stint=None):
    """-> (STINT-01 result, live LAP_COMPLETED laps, tracker, ticks)."""
    stint = stint or rs.read_stint(path)
    series = _series(path, stint['channel_status'])
    gps0, laps = stint['gps_start_s'], stint['laps']
    ends = {round(l['gps_end_s'], 3): l for l in laps}
    bounds = []
    for b in sorted({round(l['gps_start_s'], 3) for l in laps} | set(ends)):
        if bounds and b - bounds[-1] < 0.05:      # a lap end and the next start a sample apart: one line crossing
            if b in ends:
                bounds[-1] = b
            continue
        bounds.append(b)
    layout = L.SharedMemoryLayout()
    w, view, tracker = Writer(layout), BufferView(layout), LiveTracker()
    w.session(track='Replay', session=10, end_et=1e6)
    w.telemetry([7], 7)
    live, ticks = [], 0
    t, stop, step = laps[0]['gps_start_s'] - 0.5, laps[-1]['gps_end_s'] + 0.5, 1.0 / hz
    last = {'last': -1.0, 'last_s1': -1.0, 'last_s2': -1.0}
    done = 0
    while t <= stop:
        while done < len(bounds) and bounds[done] <= t + 1e-9:
            lap = ends.get(bounds[done])
            if lap is not None and lap['lap_time_s']:
                s = lap['sectors']
                last = {'last': lap['lap_time_s'], 'last_s1': s['s1'] or -1.0,
                        'last_s2': (s['s1'] + s['s2']) if s['status'] == 'ok' else -1.0}
            elif done:
                last = {'last': round(bounds[done] - bounds[done - 1], 3), 'last_s1': -1.0, 'last_s2': -1.0}
            done += 1
        w.clock(t)
        w.cars([dict(last, slot=7, is_player=True, laps=done, place=1)])

        def at(name, default):
            if name not in series:
                return default
            ch_hz, rows = series[name]
            row = rows[min(len(rows) - 1, max(0, int(round((t - gps0) * ch_hz))))]
            return tuple(x if isinstance(x, (int, float)) and math.isfinite(x) else 0.0 for x in row)
        wear = at('Tyres Wear', (100.0,) * 4)
        w.player(7, elapsed=t, tyre_c=at('TyresTempCentre', (80.0,) * 4), pressure=at('TyresPressure', (170.0,) * 4),
                 wear=tuple(x / 100 for x in wear), brake_c=at('Brakes Temp', (400.0,) * 4),
                 ride=at('RideHeights', (0.03,) * 4), fuel=at('Fuel Level', (50.0,))[0])
        out = tracker.update(read_snapshot(view), int(round(t * 1e9)))
        live += [e['lap'] for e in out['events'] if e['event'] == 'LAP_COMPLETED']
        ticks += 1
        t += step
    return stint, live, tracker, ticks


def match(stint, live, tolerance_s):
    """Pairs (STINT-01 lap, live lap) whose start times agree within tolerance_s; live laps must be complete."""
    pairs = []
    for lap in stint['laps']:
        other = next((x for x in live if x['complete'] and abs(x['gps_start_s'] - lap['gps_start_s']) <= tolerance_s), None)
        pairs.append((lap, other))
    return pairs

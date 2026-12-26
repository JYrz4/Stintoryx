"""STINT-01: stint telemetry from one closed LMU recording (read-only, no Qt, no LIVE).

Per verified lap (D1: stintoryx.telemetry.race_duckdb.read_preview), every channel below is aggregated INSIDE DuckDB over that
lap's own window at FULL resolution (no down-sampling, no row cap that drops a channel): mean / min / max and
the first and last value of the lap, per wheel for four-column channels. Nothing is interpolated or invented.

Every channel says what it is:
* status: ok | absent | metadata (unit/frequency not as declared) | not_alignable (its duration does not match
  the GPS clock, so a lap window cannot be placed on it) - never silently left out;
* label: MEASURED (the recorded value) / CALCULATED (derived here, the method is named);
* scale: verified | unverified (declared unit not confirmed by the data, e.g. 'Regen Rate' declared kW whose
  values look like W) | semantics_observed (meaning taken from observation, e.g. 'Tyres Wear' 100 = new).

Ride height: a value <= 0 m is reported as an OBSERVATION (samples, minimum). It is not called bottoming: the
reference plane of LMU's ride height is not documented, so no floor contact is inferred.
Sectors: LMU 'Current Sector1' is S1, 'Current Sector2' is S1+S2 (cumulative, observed); S2 and S3 are
CALCULATED from them and the lap time. The theoretical lap is CALCULATED (best sectors), never a driven lap.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

WHEELS = ('FL', 'FR', 'RL', 'RR')
MAX_LAPS = 1000          # LONG-READ-01: a 24 h race (~400 Hypercar laps at Le Mans) fits; D1 reads 1 000 laps
# name: (declared unit, columns, group, scale, note-key)
CHANNELS = {
    'TyresTempLeft': ('C', 4, 'tyres', 'semantics_observed', 'tread_side'),
    'TyresTempCentre': ('C', 4, 'tyres', 'verified', None),
    'TyresTempRight': ('C', 4, 'tyres', 'semantics_observed', 'tread_side'),
    'TyresCarcassTemp': ('C', 4, 'tyres', 'verified', None),
    'TyresRubberTemp': ('C', 4, 'tyres', 'verified', None),
    'TyresRimTemp': ('C', 4, 'tyres', 'verified', None),
    'TyresPressure': ('kPa', 4, 'tyres', 'verified', None),
    'Tyres Wear': ('%', 4, 'tyres', 'semantics_observed', 'wear_remaining'),
    'Brakes Temp': ('C', 4, 'brakes', 'verified', None),
    'Brake Thickness': ('%', 4, 'brakes', 'semantics_observed', 'thickness'),
    'RideHeights': ('m', 4, 'suspension', 'verified', 'height_plane'),
    'FrontRideHeight': ('m', 1, 'suspension', 'verified', 'height_plane'),
    'RearRideHeight': ('m', 1, 'suspension', 'verified', 'height_plane'),
    'Front3rdDeflection': ('m', 1, 'suspension', 'verified', None),
    'Rear3rdDeflection': ('m', 1, 'suspension', 'verified', None),
    'Susp Pos': ('m', 4, 'suspension', 'verified', None),
    'Fuel Level': ('L', 1, 'energy', 'verified', None),
    'Virtual Energy': ('%', 1, 'energy', 'verified', None),
    'Regen Rate': ('kW', 1, 'energy', 'unverified', 'regen_scale'),
    'Track Temperature': ('C', 1, 'conditions', 'verified', None),
    'Ambient Temperature': ('C', 1, 'conditions', 'verified', None),
    'Wind Speed': ('m/s', 1, 'conditions', 'verified', None),
    'Engine Water Temp': ('C', 1, 'engine', 'verified', None),
    'Engine Oil Temp': ('C', 1, 'engine', 'verified', None),
}
_HEIGHTS = ('RideHeights', 'FrontRideHeight', 'RearRideHeight')


def _sql_name(name):
    if not name or '"' in name:
        raise ValueError('invalid_channel')
    return '"' + name + '"'


# --------------------------------------------------------------------------- reading (DuckDB, read-only)
def _windows(laps, gps0, hz, rows):
    """[(lap index, first row, last row)] of each lap on a channel of `hz` with `rows` samples (clamped)."""
    out = []
    for i, lap in enumerate(laps):
        a = max(0, int(math.floor((lap['gps_start_s'] - gps0) * hz)))
        b = min(rows - 1, int(math.ceil((lap['gps_end_s'] - gps0) * hz)))
        if b >= a:
            out.append((i, a, b))
    return out


def _aggregate(conn, name, columns, windows):
    """Per lap window: [{'avg','min','max','first','last','n'} per column] - one full-resolution query."""
    if not windows:
        return {}
    cols = ['value'] if columns == 1 else [f'value{k}' for k in range(1, columns + 1)]
    values = ', '.join(f'({int(i)}, {int(a)}, {int(b)})' for i, a, b in windows)   # integers we computed
    parts = []
    for c in cols:
        parts += [f'avg(t.{c})', f'min(t.{c})', f'max(t.{c})', f'arg_min(t.{c}, t.r)', f'arg_max(t.{c}, t.r)']
    if name in _HEIGHTS:
        parts += [f'sum(CASE WHEN t.{c} <= 0 THEN 1 ELSE 0 END)' for c in cols]
    src = f'(SELECT rowid AS r, * FROM {_sql_name(name)})'
    ordered = all(x[1] <= y[1] for x, y in zip(windows, windows[1:])) and \
        all(x[2] < z[1] for x, z in zip(windows, windows[2:]))
    if ordered:
        # LONG-READ-01: a sample lies in at most two consecutive windows (laps share 1-2 boundary samples), so
        # an ASOF join on the window start plus its predecessor gives exactly the BETWEEN join's rows; the range
        # join took 4.6 min on 851 laps (23.9 h synthetic), this is linear in samples.
        values = ', '.join(f'({p}, {int(i)}, {int(a)}, {int(b)})' for p, (i, a, b) in enumerate(windows))
        sql = (f'WITH w(p, i, a, b) AS (VALUES {values}), '
               f'm AS (SELECT t.*, w.p AS wp FROM {src} t ASOF JOIN w ON t.r >= w.a) '
               f'SELECT t.li, count(*), {", ".join(parts)} FROM ('
               f'SELECT m.*, w.i AS li FROM m JOIN w ON w.p = m.wp AND m.r <= w.b UNION ALL '
               f'SELECT m.*, w.i AS li FROM m JOIN w ON w.p = m.wp - 1 AND m.r <= w.b) t GROUP BY t.li')
    else:
        sql = (f'SELECT w.i, count(*), {", ".join(parts)} FROM {src} t '
               f'JOIN (VALUES {values}) w(i, a, b) ON t.r BETWEEN w.a AND w.b GROUP BY w.i')
    out = {}
    for row in conn.execute(sql).fetchall():
        i, n, rest = row[0], row[1], row[2:]
        per = []
        for k in range(len(cols)):
            avg, lo, hi, first, last = rest[k * 5:k * 5 + 5]
            per.append({'avg': _num(avg), 'min': _num(lo), 'max': _num(hi), 'first': _num(first),
                        'last': _num(last)})
        if name in _HEIGHTS:
            for k, z in enumerate(rest[len(cols) * 5:]):
                per[k]['at_or_below_zero'] = int(z or 0)
        out[i] = {'n': int(n), 'values': per}
    return out


def _num(v):
    return round(float(v), 4) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def _events(conn, tables, name, columns=1):
    if name not in tables:
        return []
    cols = 'value' if columns == 1 else ', '.join(f'value{k}' for k in range(1, columns + 1))
    try:
        rows = conn.execute(f'SELECT ts, {cols} FROM {_sql_name(name)} ORDER BY ts, rowid LIMIT 50000').fetchall()
    except Exception:
        return []
    return [(float(r[0]), r[1] if columns == 1 else tuple(r[1:])) for r in rows
            if isinstance(r[0], (int, float)) and math.isfinite(r[0])]


def _in_lap(events, start, end):
    return [(t, v) for t, v in events if start - 1e-6 <= t <= end + 1e-6]


def read_stint(path) -> dict:
    """The stint of one closed recording; raises ValueError(reason) like the coach extractor."""
    from stintoryx.telemetry.race_duckdb import MAX_BYTES, _digest, read_preview
    path = Path(path)
    if path.with_name(path.name + '.wal').exists():
        raise ValueError('recording_in_progress')
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError('invalid_file')
    before = _digest(path)
    preview = read_preview(path, include_visual=False)
    da = preview['driving_analysis']
    if da.get('status') != 'ready':
        raise ValueError(da.get('reason_code') or 'unavailable')
    laps = [lap for lap in da['laps'] if lap.get('complete_lap_verified')
            and lap.get('verification_status', 'verified') == 'verified'
            and lap.get('gps_start_s') is not None and lap.get('gps_end_s') is not None]
    if not laps:
        raise ValueError('no_verified_lap')
    laps = laps[:MAX_LAPS]
    import duckdb
    conn = duckdb.connect(str(path), read_only=True, config={
        'enable_external_access': 'false', 'autoload_known_extensions': 'false',
        'autoinstall_known_extensions': 'false', 'threads': '1', 'memory_limit': '256MB', 'temp_directory': ''})
    try:
        conn.execute('SET enable_progress_bar = false')     # LONG-READ-01: long queries printed it to the console
        tables = {r[0] for r in conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema='main' AND table_type='BASE TABLE'")
            .fetchall()}
        meta = {r[0]: (r[1], (r[2] or '').strip()) for r in conn.execute(
            'SELECT channelName, frequency, unit FROM channelsList').fetchall()} if 'channelsList' in tables else {}
        if 'GPS Time' not in tables or 'GPS Time' not in meta:
            raise ValueError('time_reference_absent')
        gps_hz = meta['GPS Time'][0]
        gps_n, gps0 = conn.execute('SELECT count(*), first(value ORDER BY rowid) FROM "GPS Time"').fetchone()
        gps_span = (gps_n - 1) / gps_hz
        channels, status = {}, {}
        for name, (unit, columns, group, scale, note) in CHANNELS.items():
            info = {'unit': unit, 'group': group, 'scale': scale, 'note': note, 'columns': columns}
            if name not in tables or name not in meta:
                status[name] = dict(info, status='absent')
                continue
            hz, declared = meta[name]
            if type(hz) is not int or hz <= 0 or declared != unit:
                status[name] = dict(info, status='metadata', declared_unit=declared)
                continue
            rows = conn.execute(f'SELECT count(*) FROM {_sql_name(name)}').fetchone()[0]
            # the same rule as the D1 timeline: durations must agree within one own period
            if abs((rows - 1) / hz - gps_span) > max(1.0 / hz, 2.0 / gps_hz):
                status[name] = dict(info, status='not_alignable', hz=hz, rows=rows,
                                    duration_s=round((rows - 1) / hz, 1), gps_duration_s=round(gps_span, 1))
                continue
            channels[name] = _aggregate(conn, name, columns, _windows(laps, gps0, hz, rows))
            status[name] = dict(info, status='ok', hz=hz, rows=rows)
        events = {
            'sector1': _events(conn, tables, 'Current Sector1'),
            'sector2_cum': _events(conn, tables, 'Current Sector2'),
            'in_pits': _events(conn, tables, 'In Pits'),
            'impact': _events(conn, tables, 'LastImpactMagnitude'),
            'detached': _events(conn, tables, 'WheelsDetached', 4),
            'compound': _events(conn, tables, 'TyresCompound', 4),
            'wetness': _events(conn, tables, 'Minimum Path Wetness'),
        }
    finally:
        conn.close()
    if _digest(path) != before:
        raise ValueError('changed_file')
    out_laps = []
    pits = pit_intervals(events['in_pits'])
    for i, lap in enumerate(laps):
        start, end = lap['gps_start_s'], lap['gps_end_s']
        time = lap.get('recorded_lap_time_s')
        values = {name: ch[i] for name, ch in channels.items() if i in ch}
        out_laps.append({
            'lap_uid': lap['lap_uid'], 'lap_number': lap.get('lap_number'), 'lap_time_s': time,
            'time_source': lap.get('time_source'), 'gps_start_s': start, 'gps_end_s': end,
            'sectors': lap_sectors(_in_lap(events['sector1'], start, end), _in_lap(events['sector2_cum'], start, end),
                                   time),
            'pit': any(a < end and b > start for a, b in pits['intervals']),
            'impacts': sum(1 for _t, v in _in_lap(events['impact'], start, end) if v is True),
            'detached': any(any(bool(x) for x in v) for _t, v in _in_lap(events['detached'], start, end)
                            if isinstance(v, tuple)),
            'compound': _last_before(events['compound'], end),
            'channels': values,
            'driving': _driving(lap),            # PERFORMANCE-COACH-01: D1's own events of this lap, nothing new
        })
    meta_s = preview.get('session_metadata') or {}
    return {'file': path.name, 'file_sha256': before.hex() if isinstance(before, bytes) else str(before),
            'identity': {k: meta_s.get(k) for k in ('car_id', 'car_class', 'circuit_id', 'track_layout',
                                                    'session_type')},
            'gps_start_s': gps0, 'channel_status': status, 'pit_events': pits['status'],
            'laps': out_laps, 'stints': stints(out_laps)}


def _driving(lap):
    """D1's braking and acceleration events of one verified lap (Lap Dist MEASURED, speeds MEASURED, durations
    CALCULATED by D1), compacted for the performance coach; absent fields stay None."""
    def kmh(v):
        return round(v * 3.6, 1) if isinstance(v, (int, float)) else None
    return {'min_kmh': kmh(lap.get('minimum_speed_mps')), 'max_kmh': kmh(lap.get('maximum_speed_mps')),
            'coasting_s': lap.get('observed_coasting_s'), 'overlap_s': lap.get('observed_pedal_overlap_s'),
            'brake': [{'m': e.get('start_m'), 'end_m': e.get('end_m'), 'entry_kmh': kmh(e.get('start_speed_mps')),
                       'min_kmh': kmh(e.get('minimum_speed_mps')), 'peak': e.get('peak_brake'),
                       'release_s': e.get('release_after_peak_s'), 'gas_s': e.get('throttle_reapplication_delay_s'),
                       'overlap_s': e.get('pedal_overlap_s')} for e in lap.get('brake_events') or ()
                      if isinstance(e, dict)],
            'accel': [{'m': e.get('start_m'), 'start_kmh': kmh(e.get('start_speed_mps')),
                       'gain_kmh': kmh(e.get('speed_change_mps'))} for e in lap.get('acceleration_events') or ()
                      if isinstance(e, dict)]}


def _last_before(events, t):
    value = None
    for ts, v in events:
        if ts > t + 1e-6:
            break
        value = v
    if isinstance(value, tuple):
        return [str(x) if x is not None else None for x in value]
    return value


# --------------------------------------------------------------------------- pure analysis
def pit_intervals(events):
    """'In Pits' (sorted by time): [(enter, leave)] and a status. LMU writes repeated / interleaved rows; a
    contradictory sequence (two different values at the same instant) is reported, never guessed."""
    seen, status = {}, 'ok'
    for t, v in events:
        key = round(t, 3)
        if key in seen and bool(seen[key]) != bool(v):
            status = 'contradictory'
        seen[key] = v
    if not events:
        return {'intervals': [], 'status': 'absent'}
    out, on = [], None
    for t in sorted(seen):
        if seen[t] and on is None:
            on = t
        elif not seen[t] and on is not None:
            out.append((on, t))
            on = None
    if on is not None:
        out.append((on, math.inf))
    return {'intervals': out, 'status': status}


def lap_sectors(s1_events, s2cum_events, lap_time):
    """S1 MEASURED (LMU 'Current Sector1'), S2/S3 CALCULATED from the cumulative S1+S2 and the lap time.
    -> {'s1','s2','s3','status'}; status 'ok', 'missing' or 'inconsistent' (values that do not add up)."""
    s1 = next((v for _t, v in reversed(s1_events) if isinstance(v, (int, float)) and v > 0), None)
    s12 = next((v for _t, v in reversed(s2cum_events) if isinstance(v, (int, float)) and v > 0), None)
    if s1 is None or s12 is None or not lap_time:
        return {'s1': None, 's2': None, 's3': None, 'status': 'missing'}
    if not 0 < s1 < s12 < lap_time:
        return {'s1': None, 's2': None, 's3': None, 'status': 'inconsistent'}
    return {'s1': round(s1, 3), 's2': round(s12 - s1, 3), 's3': round(lap_time - s12, 3), 'status': 'ok'}


def stints(laps):
    """Consecutive non-pit laps form a stint; a pit lap closes it. -> [{'index','laps':[lap_uid], ...}]"""
    out, current = [], []
    for lap in laps:
        if lap['pit']:
            if current:
                out.append(current)
            current = []
            continue
        current.append(lap)
    if current:
        out.append(current)
    return [{'index': n, 'laps': [lap['lap_uid'] for lap in group], 'count': len(group)}
            for n, group in enumerate(out, 1)]


def theoretical(laps):
    """CALCULATED theoretical lap: the best S1, S2 and S3 over laps with consistent sectors (not driven)."""
    good = [lap for lap in laps if lap['sectors']['status'] == 'ok' and not lap['pit']]
    if not good:
        return None
    best = {k: min(good, key=lambda lap: lap['sectors'][k]) for k in ('s1', 's2', 's3')}
    return {'time_s': round(sum(best[k]['sectors'][k] for k in best), 3),
            'from': {k: best[k]['lap_number'] for k in best}, 'laps_used': len(good),
            'sectors': {k: best[k]['sectors'][k] for k in best}}


def sector_deltas(lap, reference):
    """Per-sector delta lap - reference (s; + = slower). None where either sector is not available."""
    if lap is None or reference is None:
        return None
    out = {}
    for k in ('s1', 's2', 's3'):
        a, b = lap['sectors'].get(k), reference['sectors'].get(k)
        out[k] = round(a - b, 3) if a is not None and b is not None else None
    t, r = lap.get('lap_time_s'), reference.get('lap_time_s')
    out['lap'] = round(t - r, 3) if t and r else None
    return out


def wheel_value(lap, channel, stat='avg'):
    """Per wheel {FL..RR: value} of one lap (four-column channel), or {} when not available."""
    data = (lap['channels'].get(channel) or {}).get('values') or []
    return {w: data[k].get(stat) for k, w in enumerate(WHEELS)} if len(data) == 4 else {}


def evolution(laps, channel, stat='avg'):
    """[(lap_number, {wheel: value})] over the laps, for the Stint view and the engineer."""
    return [(lap['lap_number'], wheel_value(lap, channel, stat)) for lap in laps]


def wear_per_lap(lap):
    """CALCULATED wear used during one lap per wheel (first - last of 'Tyres Wear', % points), or {}."""
    data = (lap['channels'].get('Tyres Wear') or {}).get('values') or []
    if len(data) != 4:
        return {}
    out = {}
    for k, w in enumerate(WHEELS):
        a, b = data[k].get('first'), data[k].get('last')
        out[w] = round(a - b, 3) if a is not None and b is not None else None
    return out


def used(lap, channel):
    """CALCULATED level used during one lap (first - last) of a one-column level ('Fuel Level',
    'Virtual Energy'); None when unavailable or when the level rises (refuel / recharge)."""
    data = (lap['channels'].get(channel) or {}).get('values') or []
    if len(data) != 1 or data[0].get('first') is None or data[0].get('last') is None:
        return None
    d = data[0]['first'] - data[0]['last']
    return round(d, 3) if d >= 0 else None


def axle_summary(laps, channel, stat='avg'):
    """Median of front and rear axles over the laps (CALCULATED) for one four-column channel."""
    from statistics import median
    front, rear = [], []
    for lap in laps:
        v = wheel_value(lap, channel, stat)
        if v and None not in v.values():
            front.append((v['FL'] + v['FR']) / 2)
            rear.append((v['RL'] + v['RR']) / 2)
    if not front:
        return None
    return {'front': round(median(front), 2), 'rear': round(median(rear), 2), 'laps': len(front)}


def engineer_facts(stint):
    """Descriptive facts for the Engineer (MEASURED / CALCULATED, never a cause): one dict per topic."""
    laps = [lap for lap in stint['laps'] if not lap['pit']]
    facts = []
    for channel, key in (('TyresTempCentre', 'tyre_temp'), ('TyresPressure', 'tyre_pressure'),
                         ('Brakes Temp', 'brake_temp')):
        s = axle_summary(laps, channel)
        if s:
            facts.append(dict(s, topic=key, label='calculated', unit=CHANNELS[channel][0]))
    wear = [wear_per_lap(lap) for lap in laps]
    wear = [w for w in wear if w and None not in w.values()]
    if wear:
        from statistics import median
        facts.append({'topic': 'tyre_wear_per_lap', 'label': 'calculated', 'unit': '%',
                      'front': round(median((w['FL'] + w['FR']) / 2 for w in wear), 3),
                      'rear': round(median((w['RL'] + w['RR']) / 2 for w in wear), 3), 'laps': len(wear)})
    heights = [lap['channels'].get('RideHeights') for lap in laps]
    heights = [h for h in heights if h and len(h['values']) == 4]
    lows = [v['min'] for h in heights for v in h['values'] if v['min'] is not None]
    if lows:
        zero = sum(sum(v.get('at_or_below_zero', 0) for v in h['values']) for h in heights)
        facts.append({'topic': 'ride_height_min', 'label': 'measured', 'unit': 'm', 'min': round(min(lows), 4),
                      'samples_at_or_below_zero': zero, 'laps': len(heights)})
    impacts = sum(lap['impacts'] for lap in laps)
    facts.append({'topic': 'impacts', 'label': 'measured', 'count': impacts, 'laps': len(laps)})
    return facts


def main():
    import sys
    try:
        payload = json.loads(sys.stdin.readline(65536))
        result = read_stint(payload['path'])
        sys.stdout.write(json.dumps({'type': 'result', 'result': result}, allow_nan=False,
                                    default=lambda o: None if o == math.inf else str(o)) + '\n')
        sys.stdout.write(json.dumps({'type': 'done'}) + '\n')
    except ImportError:
        sys.stdout.write(json.dumps({'type': 'error', 'reason': 'missing_dependency'}) + '\n')
    except ValueError as exc:
        reason = str(exc) if str(exc).replace('_', '').isalnum() else 'read_failed'
        sys.stdout.write(json.dumps({'type': 'error', 'reason': reason}) + '\n')
    except Exception:
        sys.stdout.write(json.dumps({'type': 'error', 'reason': 'read_failed'}) + '\n')
    sys.stdout.flush()


if __name__ == '__main__':
    main()

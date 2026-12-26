"""RACE-ENGINEER-ADAPT-01: offline race engineer over D1 verified laps (read-only, no LIVE, no voice).

Pipeline: ``extract(path)`` reuses stintoryx.telemetry.race_duckdb.read_preview (D1: verified laps, lap uid, GPS
limits, distance origin) and adds a few LMU channels on the same GPS Time ticks; ``analyze()`` is
pure and turns them into corner/phase metrics, findings and recommendations (codes + numbers;
the UI words them). ``compare()`` checks a later run against a baseline for the learning loop.

Evidence labels: MEASURED (straight from channels), ESTIMATED (derived with a stated model),
HYPOTHESIS (a possible cause; never asserted as causal). Findings structure, the three cause
families and the baseline->candidate->baseline protocol follow Codex SETUP-ENGINEER-RESEARCH-01.

Channel facts verified on real recordings (Fuji Hypercar, Sarthe GT3, Algarve LMP2):
- LMU labels the G channels swapped: "G Force Long" follows GPS-derived lateral acceleration
  (r 0.81-0.86, slope ~0.98) and "G Force Lat" follows -dv/dt (r -0.99). It is re-checked on every
  recording before use (``lateral_g_check``); balance is unavailable if the check fails.
- "Wheel Speed" equals ground speed on all four wheels even under full braking/throttle: it does
  not measure wheel rotation, so lock-ups and wheelspin are NOT measurable. ABS event codes
  remain available for inspection while their physical meaning is unverified.
"""
from __future__ import annotations

from stintoryx.core.paths import USER_DIR
from stintoryx.telemetry.race_duckdb import CONDITION_EVENTS as _EVENTS, read_condition_events
import json
import math
from bisect import bisect_right
from collections import deque
from decimal import Decimal
from pathlib import Path
from statistics import median

from stintoryx.driving.race_driving_review import review as review_driving, segments as driving_segments


class NoVerifiedLap(ValueError):
    """OFFLINE-TRAMOS-01: no complete verified lap; `segments` = what D1's synchronized partial segments offer."""

    def __init__(self, segments=None):
        super().__init__('no_verified_lap')
        self.segments = segments

LIVE_BLOCKED = True
VOICE_DISABLED = True

MIN_REPEAT_LAPS = 3          # Codex Preferences.minimum_repeat_laps: patterns need >= 3 verified laps
MAX_LAPS = 40
G = 9.81
PROFILE_PATH = USER_DIR / 'config' / 'race_driver_profile.json'

DEFAULT_PROFILE = {
    'entry_style': 'aggressive',        # aggressive | neutral | smooth
    'understeer_tolerance': 'low',      # low | medium | high
    'oversteer_tolerance': 'slight',    # none | slight | moderate
    'priorities': ['braking_confidence', 'traction'],
    'objective': 'race',                # race | qualifying
}
_CHOICES = {'entry_style': ('aggressive', 'neutral', 'smooth'),
            'understeer_tolerance': ('low', 'medium', 'high'),
            'oversteer_tolerance': ('none', 'slight', 'moderate'),
            'objective': ('race', 'qualifying')}
PRIORITIES = ('braking_confidence', 'traction', 'rotation', 'top_speed', 'tyre_life', 'steering_response',
              'mid_stability', 'corner_pace', 'corner_exit')
# ENGINEER-V5: DECLARED preferences, never physics: a priority may hold only in fast or slow corners, and a general
# suspension preference may have circuits where it does not apply ("softer, except at Sebring").
SPEEDS = ('high', 'low')
STIFFNESS = ('soft', 'balanced', 'stiff')
MAX_EXCEPT = 12
PREFERENCE_SCOPES = {'car_class': ('car_class',), 'car': ('car',), 'circuit': ('circuit',),
                     'car_circuit': ('car', 'circuit')}


def preference_key(rule):
    from stintoryx.core.race_identity import circuit_key, plain
    scope = rule.get('scope')
    return (scope, *((circuit_key if k == 'circuit' else plain)(rule[k]) for k in PREFERENCE_SCOPES[scope]))


def validate_scoped_preferences(rows):
    if not isinstance(rows, list):
        return []
    out = {}
    for row in rows[:40]:
        if not isinstance(row, dict) or not isinstance(row.get('scope'), str):
            continue
        scope = row['scope']
        fields = PREFERENCE_SCOPES.get(scope)
        if not fields or not all(isinstance(row.get(k), str) and row[k].strip() for k in fields):
            continue
        rule = dict(scope=scope, **{k: row[k].strip()[:120] for k in fields})
        if isinstance(row.get('priorities'), list):
            rule['priorities'] = [k for k in PRIORITIES if k in row['priorities']]
            focus = row.get('focus') if isinstance(row.get('focus'), dict) else {}
            rule['focus'] = {k: focus[k] for k in rule['priorities'] if focus.get(k) in SPEEDS}
        if row.get('stiffness') in (*STIFFNESS, 'excepted'):
            rule['stiffness'] = row['stiffness']
        if 'priorities' in rule or 'stiffness' in rule:
            out[preference_key(rule)] = rule
    return list(out.values())


def validate_profile(data) -> dict:
    """A complete profile from untrusted JSON; unknown or invalid values fall back to defaults."""
    out = dict(DEFAULT_PROFILE, focus={}, stiffness=None, stiffness_except=[])
    if isinstance(data, dict):
        for key, allowed in _CHOICES.items():
            if data.get(key) in allowed:
                out[key] = data[key]
        if isinstance(data.get('priorities'), list):
            out['priorities'] = list(dict.fromkeys(p for p in data['priorities'] if p in PRIORITIES))
        if isinstance(data.get('focus'), dict):
            out['focus'] = {p: s for p, s in data['focus'].items() if p in out['priorities'] and s in SPEEDS}
        if data.get('stiffness') in STIFFNESS:
            out['stiffness'] = data['stiffness']
        if out['stiffness'] and isinstance(data.get('stiffness_except'), list):
            out['stiffness_except'] = list(dict.fromkeys(c.strip()[:60] for c in data['stiffness_except']
                                                       if isinstance(c, str) and c.strip()))[:MAX_EXCEPT]
        scoped = validate_scoped_preferences(data.get('scoped_preferences'))
        if scoped:
            out['scoped_preferences'] = scoped
    return out


def load_profile(path=PROFILE_PATH) -> dict:
    try:
        return validate_profile(json.loads(Path(path).read_text(encoding='utf-8')))
    except (OSError, ValueError):
        return validate_profile({})


def save_profile(profile, path=PROFILE_PATH) -> dict:
    from stintoryx.core.json_store import write_json
    clean = validate_profile(profile)
    write_json(Path(path), clean)
    return clean


# --------------------------------------------------------------------------- extraction (DuckDB)
_EXTRA = {   # name: (unit, columns, kind)
    'Steering Pos': ('%', 1, 'signed'),
    'G Force Lat': ('G', 1, 'signed'),      # longitudinal in practice (see module doc)
    'G Force Long': ('G', 1, 'signed'),     # lateral in practice (see module doc)
    'TC': ('', 1, 'flag'),
    'Track Temperature': ('C', 1, 'signed'),
    'Ambient Temperature': ('C', 1, 'signed'),
    'Fuel Level': ('L', 1, 'signed'),
    'Tyres Wear': ('%', 4, 'signed'),
    'TyresTempCentre': ('C', 4, 'signed'),
    'GPS Latitude': ('deg', 1, 'signed'),
    'GPS Longitude': ('deg', 1, 'signed'),
}
# Catalogued on the research copy. Coordinate frames, wheel order or calibration
# still need validation on real recordings before these channels can explain handling.
_UNCREDITED = ('FrontRideHeight', 'RearRideHeight', 'RideHeights', 'Susp Pos', 'Front3rdDeflection',
               'Rear3rdDeflection', 'TyresPressure', 'TyresTempLeft', 'TyresTempRight', 'TyresCarcassTemp',
               'Wind Speed', 'Wind Heading', 'Path Lateral', 'SurfaceTypes', 'Wheel Speed')


def _channel_contract(metadata, status, channels):
    out = {}
    for name in (*_EXTRA, *_UNCREDITED):
        declared = metadata.get(name)
        validated = status.get(name) == 'ok' and name not in ('G Force Lat', 'G Force Long')
        channel = channels.get(name)
        row = dict(declared or {}, source='DuckDB/channelsList',
                   identity='unverified' if name in _UNCREDITED or _EXTRA.get(name, ('', 1))[1] == 4 else None,
                   alignment='reconstructed' if validated else 'unknown',
                   state='validated' if validated else 'unaccredited' if declared else 'unavailable',
                   reason=status.get(name) if not validated and status.get(name) != 'ok' else None,
                   clock='GPS Time' if validated else None)
        if declared and not validated and not row['reason']:
            row['reason'] = 'semantics_unverified'
        if channel:
            row['columns'] = _EXTRA[name][1]
            row['samples'] = len(channel[1])
            row['coverage_s'] = (row['samples'] - 1) / channel[0]
            row['invalid_values'] = 0
        out[name] = row
    return out



def _read_channel(conn, tables, name, unit, columns, gps_count, gps_hz):
    if name not in tables:
        return None, 'absent'
    meta = conn.execute('SELECT frequency, unit FROM channelsList WHERE channelName=? LIMIT 2', [name]).fetchall()
    if len(meta) != 1 or (meta[0][1] or '').strip() != unit or type(meta[0][0]) is not int:
        return None, 'metadata'
    hz = meta[0][0]
    if not 1 <= hz <= gps_hz or gps_hz % hz:
        return None, 'not_alignable'
    cols = 'value' if columns == 1 else ', '.join(f'value{i}' for i in range(1, columns + 1))
    try:
        rows = conn.execute(f'SELECT {cols} FROM "{name}" ORDER BY rowid LIMIT 400001').fetchall()
    except Exception:  # an optional channel must not prevent reading the verified core channels
        return None, 'metadata'
    if not rows or len(rows) > 400000:
        return None, 'limit'
    # Same rule as the D1 timeline: durations must agree within one own period.
    if abs((len(rows) - 1) / hz - (gps_count - 1) / gps_hz) > max(1.0 / hz, 2.0 / gps_hz):
        return None, 'not_alignable'
    values = []
    for row in rows:
        vals = tuple(float(v) if isinstance(v, (int, float, Decimal)) and math.isfinite(v) else None for v in row)
        values.append(vals[0] if columns == 1 else vals)
    if any(v is None or isinstance(v, tuple) and None in v for v in values):
        return None, 'incomplete_samples'
    if name == 'TC' and any(v not in (0, 1) for v in values):
        return None, 'invalid_domain'
    if name == 'Fuel Level' and min(values) < 0:
        return None, 'invalid_domain'
    return (hz, values), 'ok'


def _read_events(conn, tables, name):
    return read_condition_events(conn, tables, name)


def extract(path) -> dict:
    """Verified laps (D1) + aligned extra channels; raises ValueError with a reason code."""
    from stintoryx.telemetry.race_duckdb import MAX_BYTES, _digest, clock_quality, read_preview
    path = Path(path)
    if path.with_name(path.name + '.wal').exists():
        raise ValueError('recording_in_progress')   # LMU is still writing it: never read a moving file
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError('invalid_file')
    before = _digest(path)
    preview = read_preview(path, include_visual=False)   # D1 contract: verified laps, ids, GPS limits, digest check
    da = preview['driving_analysis']
    if da.get('status') != 'ready':
        raise ValueError(da.get('reason_code') or 'unavailable')
    laps = [lap for lap in da['laps'] if lap.get('complete_lap_verified')
            and lap.get('verification_status', 'verified') == 'verified' and lap.get('gps_start_s') is not None]
    short = not laps
    if short:
        summary = driving_segments(da)
        if not summary:
            raise NoVerifiedLap()
        laps = [s for s in da['laps'] if s.get('gps_start_s') is not None and s.get('samples')
                and (s.get('verification_status') in ('not_eligible', 'plausible')
                     or s.get('lap_uid', '').startswith('partial_monotonic_window:'))]
        if not laps:
            raise NoVerifiedLap(summary)
    laps = laps[:MAX_LAPS]
    import duckdb
    if path.stat().st_size > MAX_BYTES:
        raise ValueError('invalid_file')
    conn = duckdb.connect(str(path), read_only=True, config={
        'enable_external_access': 'false', 'autoload_known_extensions': 'false',
        'autoinstall_known_extensions': 'false', 'threads': '1', 'memory_limit': '256MB', 'temp_directory': ''})
    try:
        tables = {r[0] for r in conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema='main' AND table_type='BASE TABLE'").fetchall()}
        gps_meta = conn.execute("SELECT frequency FROM channelsList WHERE channelName='GPS Time' LIMIT 2").fetchall()
        if len(gps_meta) != 1 or 'GPS Time' not in tables:
            raise ValueError('time_reference_absent')
        gps_hz = gps_meta[0][0]
        gps = [r[0] for r in conn.execute('SELECT value FROM "GPS Time" ORDER BY rowid LIMIT 400001').fetchall()]
        channels, status = {}, {}
        for name, (unit, columns, _kind) in _EXTRA.items():
            channels[name], status[name] = _read_channel(conn, tables, name, unit, columns, len(gps), gps_hz)
        if short:
            from stintoryx.setups.race_setup_memory import read_car_setup
            setup = {}
            if 'metadata' in tables:
                for row in conn.execute('SELECT * FROM metadata LIMIT 128').fetchall():
                    if len(row) == 2 and row[0] == 'CarSetup':
                        setup = read_car_setup(row[1], conn, tables)
                        break
        events = {name: _read_events(conn, tables, name) for name in _EVENTS}
        lap_events = _read_events(conn, tables, 'Lap')
    finally:
        conn.close()
    if _digest(path) != before or path.with_name(path.name + '.wal').exists():
        raise ValueError('changed_file')
    tick = 1.0 / gps_hz
    # Event tables share the GPS clock only if the first Lap event sits on the first GPS tick.
    clock = clock_quality(gps, gps_hz)
    continuous = clock['state'] == 'regular'
    if not continuous:
        channels = dict.fromkeys(channels)
        status = dict.fromkeys(status, 'clock_discontinuity')
    events_ok = clock['state'] in ('regular', 'irregular') and lap_events['status'] == 'valid' and (
        abs(lap_events['rows'][0][0] - gps[0]) <= tick)
    for event in events.values():
        rows = event['rows']
        if events_ok and rows and gps[0] - tick <= rows[0][0] <= rows[-1][0] <= gps[-1] + tick:
            event['alignment'] = 'lap_origin_checked'
    event_contract = {key: {k: v for k, v in event.items() if k != 'rows'} for key, event in events.items()}
    meta = preview['session_metadata']
    inventory = _channel_contract({r['name']: r for r in meta.get('channel_catalog', ())}, status, channels)
    out_laps = []
    for lap in laps:
        start = lap['gps_start_s']
        rows = []
        for t, d, v, b, a in lap['samples']:
            i = round((start + t - gps[0]) * gps_hz) if continuous else -1
            if not continuous or not 0 <= i < len(gps) or abs(gps[i] - (start + t)) > 1.5 * tick:
                i = None
            extra = {}
            for name, ch in channels.items():
                if ch is None or i is None:
                    extra[name] = None
                    continue
                hz, values = ch
                j = i * hz // gps_hz
                extra[name] = values[j] if j < len(values) else None
            rows.append([t, d, v, b, a,
                         extra['Steering Pos'], extra['G Force Long'], extra['G Force Lat'],
                         extra['TC'], extra['GPS Latitude'], extra['GPS Longitude']])
        cond = {}
        for key, name in (('track_temp_c', 'Track Temperature'), ('ambient_c', 'Ambient Temperature')):
            vals = [r for r in _lap_values(channels.get(name), start, lap['gps_end_s'], gps[0], gps_hz) if r is not None]
            cond[key] = round(median(vals), 2) if vals else None
        fuel = [r for r in _lap_values(channels.get('Fuel Level'), start, lap['gps_end_s'], gps[0], gps_hz) if r is not None]
        cond['fuel_start_l'] = round(fuel[0], 2) if fuel else None
        for key, name in (('tyre_wear_pct', 'Tyres Wear'), ('tyre_temp_c', 'TyresTempCentre')):
            vals = [r for r in _lap_values(channels.get(name), start, lap['gps_end_s'], gps[0], gps_hz)
                    if r is not None and None not in r]
            cond[key] = round(median(sum(r) / 4 for r in vals), 2) if vals else None
        if events_ok:
            for key, name in (('brake_bias_rear', 'Brake Bias Rear'), ('tc_level', 'TCLevel'),
                              ('abs_level', 'ABSLevel'), ('wetness', 'Minimum Path Wetness'),
                              ('compound', 'TyresCompound')):
                cond[key] = _event_at(_aligned_events(events[name]), start)
        # Event codes from LMU are available for inspection. The research has yet
        # to establish activation semantics for the existing diagnostic ABS flag.
        for row in rows:
            row.append(None)
        out_laps.append({'lap_uid': lap['lap_uid'], 'lap_number': lap['lap_number'],
                         'lap_time_s': lap.get('recorded_lap_time_s'), 'time_source': lap.get('time_source'),
                         'samples': rows, 'conditions': cond})
    digest = before.hex() if isinstance(before, bytes) else str(before)
    identity = {k: meta.get(k) for k in ('car_id', 'car_class', 'circuit_id', 'track_layout', 'session_type')}
    if short:
        from stintoryx.driving import short_maneuvers
        if not (lateral_g_check(out_laps) or {}).get('ok'):
            for lap in out_laps:
                for row in lap['samples']:
                    row[AY] = None
        maneuvers = short_maneuvers.extract(lap['samples'] for lap in out_laps)
        for m in (*maneuvers['maneuvers'], *maneuvers['candidates']):
            lap = laps[m['segment_index'] - 1]
            start, end = (lap['gps_start_s'] + t for t in m['window_s'])
            m['gps_window_s'] = (start, end)
            m['lap_uid'] = lap['lap_uid']
            m['context'] = _maneuver_context(channels, events if events_ok else {}, start, end, gps[0], gps_hz)
        # Keep only summaries across the worker boundary, never raw channel samples.
        summary['maneuver_analysis'] = dict(maneuvers, identity=identity, sha=digest, setup=setup,
                                            game_version=meta.get('game_version'), channel_contract=inventory,
                                            event_contract=event_contract, clock_quality=clock,
                                            conditions=out_laps[0]['conditions'] if len(out_laps) == 1 else {},
                                            aligned=True, discontinuous=len(out_laps) > 1 or any(
                                                lap.get('verification_status') == 'ambiguous' for lap in laps))
        raise NoVerifiedLap(summary)
    return {'file': path.name, 'file_sha256': digest,
            'identity': identity, 'game_version': meta.get('game_version'),
            'channel_status': status, 'channel_contract': inventory, 'event_contract': event_contract,
            'clock_quality': clock, 'events_on_gps_clock': events_ok, 'laps': out_laps,
            # PRACTICE-COACH-01: driving before setup, from D1's own per-lap overview and braking consistency
            'driving_review': review_driving(da.get('consistency'), laps)}


IDENTITY_KEYS = ('car_id', 'car_class', 'circuit_id', 'track_layout')


def merge(runs) -> dict:
    """One stint from several recordings of the same car/circuit/layout (laps keep their own ids)."""
    if not runs:
        raise ValueError('no_recording')
    first = runs[0]['identity']
    for run in runs[1:]:
        if any((run['identity'].get(k) or '') != (first.get(k) or '') for k in IDENTITY_KEYS):
            raise ValueError('different_identity')
    if len({run['file_sha256'] for run in runs}) != len(runs):
        raise ValueError('duplicate_recording')
    if len(runs) == 1:
        return runs[0]
    laps = [dict(lap, lap_uid=f"{run['file_sha256'][:8]}:{lap['lap_uid']}") for run in runs for lap in run['laps']]
    return {'file': ' + '.join(run['file'] for run in runs),
            'file_sha256': '+'.join(run['file_sha256'] for run in runs),
            'files': [run['file'] for run in runs], 'identity': first,
            'channel_status': {k: v for run in runs for k, v in run['channel_status'].items() if v != 'ok'}
            or runs[0]['channel_status'],
            'events_on_gps_clock': all(run['events_on_gps_clock'] for run in runs), 'laps': laps[:MAX_LAPS]}


def _lap_values(channel, start, end, gps0, gps_hz):
    if channel is None or end is None:
        return []
    hz, values = channel
    a, b = int((start - gps0) * hz), int((end - gps0) * hz) + 1
    return values[max(0, a):max(0, b)]


def _maneuver_context(channels, events, start, end, gps0, gps_hz):
    result = {'source': 'DuckDB', 'coverage_s': round(end - start, 3)}
    for name in ('Fuel Level', 'Track Temperature', 'TyresTempCentre', 'Tyres Wear'):
        rows = _lap_values(channels[name], start, end, gps0, gps_hz)
        if not rows:
            continue
        envelope = lambda values: {'first': values[0], 'last': values[-1],
                                   'min': min(values), 'max': max(values)}
        # Retain the four recorded columns without assuming wheel order.
        result[name] = {'unit': _EXTRA[name][0], 'samples': len(rows),
                        'values': [envelope(col) for col in zip(*rows)] if isinstance(rows[0], tuple)
                        else envelope(rows)}
    for name in ('Minimum Path Wetness', 'TyresCompound', 'ABS'):
        series = events.get(name)
        if not series:
            continue
        rows = _aligned_events(series)
        initial = previous = _event_at(rows, start)
        changes = []
        for t, value in rows:
            if start < t <= end and value != previous:
                changes.append({'ts': t, 'value': value})
                previous = value
        result[name] = {'first': initial, 'last': previous, 'changes': len(changes),
                        'transitions': changes[:32], 'columns': series['columns'], 'source': series['source'],
                        'alignment': series['alignment'], 'status': series['status']}
    return result


def _aligned_events(series):
    return series['rows'] if series['alignment'] == 'lap_origin_checked' else ()


def _event_at(events, t):
    index = bisect_right(events, t + 1e-6, key=lambda row: row[0])
    value = events[index - 1][1] if index else None
    if isinstance(value, float):
        return round(value, 4)
    return value


# --------------------------------------------------------------------------- analysis (pure)
T, D, V, B, A, S, AY, AX, TC, LAT, LON, ABS = range(12)


def _interp_time(samples, dist):
    ds = [s[D] for s in samples]
    k = bisect_right(ds, dist)
    if k <= 0:
        return samples[0][T]
    if k >= len(samples):
        return samples[-1][T]
    (t0, d0), (t1, d1) = (samples[k - 1][T], ds[k - 1]), (samples[k][T], ds[k])
    return t0 if d1 == d0 else t0 + (t1 - t0) * (dist - d0) / (d1 - d0)


def _smooth(values, n=5):
    h = n // 2
    return [sum(values[max(0, i - h):i + h + 1]) / len(values[max(0, i - h):i + h + 1]) for i in range(len(values))]


def _speed_windows(d, v):
    """For each sample: the lowest speed within 120 m and the highest in the 600 m before it (None: no sample there).
    Both windows are sets of distances, whatever the order the samples came in, so they slide over the samples
    sorted by distance: O(n log n) even when a distance steps back (AUDIT-FIX-02)."""
    n = len(d)
    order = sorted(range(n), key=d.__getitem__)
    sd, sv = [d[k] for k in order], [v[k] for k in order]
    lows, highs, near, back = [None] * n, [None] * n, deque(), deque()
    ahead = behind = 0
    for r in range(n):
        x = sd[r]
        while ahead < n and abs(sd[ahead] - x) <= 120:
            while near and sv[near[-1]] >= sv[ahead]:
                near.pop()
            near.append(ahead)
            ahead += 1
        while abs(sd[near[0]] - x) > 120:
            near.popleft()
        lows[order[r]] = sv[near[0]]
        while sd[behind] < x:
            while back and sv[back[-1]] <= sv[behind]:
                back.pop()
            back.append(behind)
            behind += 1
        while back and not x - 600 <= sd[back[0]]:
            back.popleft()
        highs[order[r]] = sv[back[0]] if back else None
    return lows, highs


def find_corners(samples):
    """Corners on the reference lap: speed minima >= 15 km/h below the preceding peak.

    Returns [{'start_m','apex_m','end_m'}]; start = brake (or lift) point - 30 m, end = sustained
    full throttle (>= 95 % for 1 s) after the apex, capped by the next corner.
    """
    d = [s[D] for s in samples]
    v = _smooth([s[V] for s in samples])
    apexes = []
    lows, highs = _speed_windows(d, v)
    for i in range(1, len(v) - 1):
        if v[i] > lows[i]:
            continue
        if highs[i] is None or highs[i] - v[i] < 15 / 3.6:
            continue
        if apexes and d[i] - d[apexes[-1]] < 150:
            if v[i] < v[apexes[-1]]:
                apexes[-1] = i
            continue
        apexes.append(i)
    corners = []
    for n, i in enumerate(apexes):
        lo = corners[-1]['end_i'] if corners else 0
        start = None
        j = i
        while j > lo and d[i] - d[j] <= 600:            # walk back through the braking zone
            if samples[j][B] >= 0.15:
                start = j
            elif start is not None and samples[j][B] < 0.05:
                break
            j -= 1
        if start is None:                                  # lift corner: the preceding speed peak
            cands = [j for j in range(lo, i) if d[i] - d[j] <= 600]
            start = max(cands, key=lambda j: v[j]) if cands else lo
        start_m = max(d[lo], d[start] - 30.0)
        nxt = apexes[n + 1] if n + 1 < len(apexes) else len(samples) - 1
        end = None
        for j in range(i, nxt):
            if all(samples[k][A] >= 0.95 for k in range(j, min(j + 10, len(samples)))) and j + 10 <= len(samples):
                end = j
                break
        if end is None:
            end = min(nxt, max(k for k in range(i, len(samples)) if d[k] - d[i] <= 400))
        corners.append({'start_m': round(start_m, 1), 'apex_m': round(d[i], 1),
                        'end_m': round(max(d[end], d[i] + 20.0), 1), 'end_i': end})
    for c in corners:
        c.pop('end_i')
    return corners


def fit_balance(laps):
    """Steady-state steering model S = a*(ay/v^2) + b*ay over cornering samples (ESTIMATED).

    a ~ geometric steer, b ~ the car's average understeer for this run; the per-sample residual
    shows where more (understeer) or less (oversteer) steering than that average was needed.
    RACE-ENGINEER-02 (real data, 16 stints): R2 0.88-0.96, but per-corner residuals carry
    corner-specific effects (camber, elevation, line) the model cannot separate from balance: they
    reach +0.3 in some sustained corners and are unrelated to speed itself (an added speed term
    neither removed them nor gave a stable trend). Corner balance is therefore MODEL-DEPENDENT:
    valid to compare the same corner across laps/stints, not as absolute car balance.
    """
    rows = [(s[S], s[AY] * G, s[V]) for lap in laps for s in lap['samples']
            if s[S] is not None and s[AY] is not None and s[V] > 15 and abs(s[AY]) >= 0.5 and abs(s[S]) <= 90]
    if len(rows) < 200:
        return None
    x1 = [ay / v ** 2 for _, ay, v in rows]
    x2 = [ay for _, ay, _ in rows]
    y = [s for s, _, _ in rows]
    s11, s22 = sum(a * a for a in x1), sum(b * b for b in x2)
    s12 = sum(a * b for a, b in zip(x1, x2))
    s1y, s2y = sum(a * c for a, c in zip(x1, y)), sum(b * c for b, c in zip(x2, y))
    det = s11 * s22 - s12 * s12
    if abs(det) < 1e-12:
        return None
    a = (s1y * s22 - s2y * s12) / det
    b = (s2y * s11 - s1y * s12) / det
    mean = sum(y) / len(y)
    ss_tot = sum((c - mean) ** 2 for c in y)
    ss_res = sum((c - a * p - b * q) ** 2 for c, p, q in zip(y, x1, x2))
    r2 = 1 - ss_res / ss_tot if ss_tot else 0.0
    return {'a': a, 'b': b, 'r2': round(r2, 3), 'samples': len(rows)}


def lateral_g_check(laps):
    """Which LMU G channel is lateral, re-checked per recording (see module doc).

    Returns {'lateral_corr','longitudinal_corr','ok'}: the channel used as lateral must follow the
    GPS-derived lateral acceleration and the other one must follow -dv/dt.
    """
    lat_x, lat_y, lon_x, lon_y = [], [], [], []
    for lap in laps:
        sm = lap['samples']
        for k in range(2, len(sm) - 2):
            p0, p, c, n, n0 = sm[k - 2], sm[k - 1], sm[k], sm[k + 1], sm[k + 2]
            if c[V] < 15 or None in (c[AY], c[AX]):
                continue
            dt = n[T] - p[T]
            if dt > 0:
                lon_x.append(c[AX])
                lon_y.append((n[V] - p[V]) / dt / G)
            if None in (p0[LAT], p0[LON], c[LAT], c[LON], n0[LAT], n0[LON]):
                continue
            h0, h1 = _heading(p0, c), _heading(c, n0)
            dt2 = (n0[T] - p0[T]) / 2
            if h0 is None or h1 is None or dt2 <= 0:
                continue
            dh = (h1 - h0 + math.pi) % (2 * math.pi) - math.pi
            lat_x.append(c[AY])
            lat_y.append(c[V] * dh / dt2 / G)
    if len(lat_x) < 200 or len(lon_x) < 200:
        return None
    lat, lon = round(_corr(lat_x, lat_y), 3), round(_corr(lon_x, lon_y), 3)
    return {'lateral_corr': lat, 'longitudinal_corr': lon, 'ok': lat >= 0.4 and lon <= -0.8}


def _heading(p, q):
    dy = (q[LAT] - p[LAT]) * math.pi / 180 * 6371000
    dx = (q[LON] - p[LON]) * math.pi / 180 * 6371000 * math.cos(p[LAT] * math.pi / 180)
    return math.atan2(dy, dx) if dx or dy else None


def _corr(a, b):
    n = len(a)
    ma, mb = sum(a) / n, sum(b) / n
    sa = math.sqrt(sum((x - ma) ** 2 for x in a))
    sb = math.sqrt(sum((y - mb) ** 2 for y in b))
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (sa * sb) if sa and sb else 0.0


def _phase(s):
    if s[B] >= 0.10:
        return 'entry'
    if s[A] >= 0.30:
        return 'exit'
    return 'mid'


def corner_metrics(samples, corner, model):
    s0, ap, e0 = corner['start_m'], corner['apex_m'], corner['end_m']
    t_s, t_a, t_e = (_interp_time(samples, x) for x in (s0, ap, e0))
    zone = [s for s in samples if s0 - 100 <= s[D] <= e0]
    inside = [s for s in zone if s[D] >= s0]
    if len(inside) < 3:
        return None
    apex = min(inside, key=lambda s: s[V])
    brake = next((s for s in zone if s[D] <= apex[D] and s[B] >= 0.15), None)
    after = [s for s in inside if s[D] >= apex[D]]
    thr_on = next((s for s in after if s[A] >= 0.20), None)
    full = next((s for s in after if s[A] >= 0.95), None)
    dt = lambda a, b: b[T] - a[T]
    pairs = list(zip(inside, inside[1:]))
    coast = sum(dt(a, b) for a, b in pairs if max(a[B], a[A]) <= 0.05)
    tc_exit = sum(dt(a, b) for a, b in pairs if a[D] >= apex[D] and a[TC])
    abs_entry = sum(dt(a, b) for a, b in pairs if a[D] <= apex[D] and a[ABS])
    balance = {}
    counter = {'entry': 0.0, 'mid': 0.0, 'exit': 0.0}
    if model:
        per = {'entry': [], 'mid': [], 'exit': []}
        for a, b in pairs:
            if a[S] is None or a[AY] is None or a[V] <= 15 or abs(a[AY]) < 0.3:
                continue
            ay = a[AY] * G
            expect = model['a'] * ay / a[V] ** 2 + model['b'] * ay
            if abs(expect) < 2.0:
                continue
            ph = _phase(a)
            if a[S] * expect < 0 and abs(a[S]) >= 2.0:
                counter[ph] += dt(a, b)                       # steering against the turn: countersteer
            elif abs(a[AY]) >= 0.5:
                per[ph].append((abs(a[S]) - abs(expect)) / abs(expect))
        balance = {ph: round(median(v), 3) for ph, v in per.items() if len(v) >= 3}
    return {
        'entry_s': round(t_a - t_s, 3), 'exit_s': round(t_e - t_a, 3),
        'brake_m': round(brake[D], 1) if brake else None,
        'peak_brake': round(max(s[B] for s in zone if s[D] <= apex[D]), 3),
        'vmin_kmh': round(apex[V] * 3.6, 1), 'apex_m': round(apex[D], 1),
        'entry_kmh': round(inside[0][V] * 3.6, 1), 'exit_kmh': round(inside[-1][V] * 3.6, 1),
        'throttle_m': round(thr_on[D], 1) if thr_on else None,
        'full_throttle_m': round(full[D], 1) if full else None,
        'coast_s': round(coast, 2), 'tc_exit_s': round(tc_exit, 2), 'abs_entry_s': round(abs_entry, 2),
        'balance': balance, 'countersteer_s': {k: round(v, 2) for k, v in counter.items()},
    }


def _segments(laps, corners):
    """Lap time split at every corner boundary; the ideal lap = sum of each segment's best."""
    cuts = sorted({0.0} | {c[k] for c in corners for k in ('start_m', 'apex_m', 'end_m')})
    end = min(lap['samples'][-1][D] for lap in laps)
    cuts = [c for c in cuts if c < end] + [end]
    per_lap = []
    for lap in laps:
        ts = [_interp_time(lap['samples'], c) for c in cuts]
        per_lap.append([b - a for a, b in zip(ts, ts[1:])])
    return [min(col) for col in zip(*per_lap)]


def _thresholds(profile):
    us = {'low': 0.15, 'medium': 0.25, 'high': 0.40}[profile['understeer_tolerance']]
    os_ = {'none': 0.15, 'slight': 0.35, 'moderate': 0.55}[profile['oversteer_tolerance']]
    return us, os_


def analyze(data, profile=None) -> dict:
    profile = validate_profile(profile or {})
    laps = data['laps']
    timed = [lap for lap in laps if lap.get('lap_time_s')]
    ref = min(timed or laps, key=lambda lap: lap.get('lap_time_s') or lap['samples'][-1][T])
    corners = find_corners(ref['samples'])
    g_corr = lateral_g_check(laps)
    model = fit_balance(laps) if g_corr and g_corr['ok'] else None
    balance_ok = bool(model and model['r2'] >= 0.5)
    for n, c in enumerate(corners, 1):
        c['id'] = f'C{n}'
        c['laps'] = []
        for lap in laps:
            m = corner_metrics(lap['samples'], c, model if balance_ok else None)
            if m:
                m['lap_uid'] = lap['lap_uid']
                c['laps'].append(m)
    times = [lap['lap_time_s'] for lap in timed]
    ideal = sum(_segments(laps, corners)) if len(laps) >= 2 else None
    summary = {
        'verified_laps': len(laps), 'reference_lap': ref['lap_uid'], 'reference_lap_number': ref['lap_number'],
        'best_s': min(times) if times else None, 'median_s': round(median(times), 3) if times else None,
        'spread_s': round(max(times) - min(times), 3) if len(times) > 1 else None,
        'ideal_s': round(ideal, 3) if ideal else None,
        'corners': len(corners), 'g_channel_check': g_corr,
        'balance_model': model, 'balance_available': balance_ok,
        'conditions': _conditions(laps),
    }
    findings = []
    if len(laps) >= MIN_REPEAT_LAPS:
        findings += _driving_findings(corners, profile)
        findings += _vehicle_findings(corners, laps, profile, balance_ok, summary['conditions'])
    for f in findings:
        _score(f, corners, model if balance_ok else None, profile, len(laps))
    findings.sort(key=lambda f: -f['priority'])
    return {'identity': data['identity'], 'file': data['file'], 'file_sha256': data['file_sha256'],
            'game_version': data.get('game_version'),
            'profile': profile, 'summary': summary, 'corners': corners, 'findings': findings,
            'channel_status': data['channel_status'], 'channel_contract': data.get('channel_contract', {}),
            'events_on_gps_clock': data['events_on_gps_clock'],
            'abs_available': any(len(row) > ABS and row[ABS] is not None for lap in laps for row in lap['samples']),
            'driving_review': data.get('driving_review'),      # one recording only; None for a combined analysis
            'event_contract': data.get('event_contract', {}), 'clock_quality': data.get('clock_quality'),
            'lap_conditions': [dict(lap['conditions'], lap_uid=lap['lap_uid'], lap_number=lap['lap_number'],
                                    lap_time_s=lap.get('lap_time_s')) for lap in laps]}


def _conditions(laps):
    out = {}
    for key in ('track_temp_c', 'ambient_c', 'tyre_temp_c', 'tyre_wear_pct', 'fuel_start_l'):
        vals = [lap['conditions'].get(key) for lap in laps if lap['conditions'].get(key) is not None]
        out[key] = {'min': min(vals), 'max': max(vals)} if vals else None
    for key in ('wetness', 'compound', 'brake_bias_rear', 'tc_level', 'abs_level'):
        # Distinct values in lap order: the first one is what the stint started with.
        out[key] = [json.loads(v) for v in dict.fromkeys(json.dumps(lap['conditions'].get(key)) for lap in laps)]
    track = out['track_temp_c']
    out['stable'] = (not track or track['max'] - track['min'] <= 4.0) and len(out['wetness']) <= 1 \
        and len(out['compound']) <= 1
    return out


def _med(values):
    vals = [v for v in values if v is not None]
    return median(vals) if vals else None


def _finding(code, kind, priority, evidence, corners=(), laps=(), causes=(), cause_primary=None,
             label='measured', action=None, verify=None):
    return {'code': code, 'kind': kind, 'priority': round(priority, 3), 'evidence': evidence,
            'corners': list(corners), 'lap_uids': list(laps), 'label': label,
            'possible_causes': list(causes or ('driver_input', 'setup_or_vehicle', 'external_conditions')),
            'cause_primary': cause_primary, 'causal_confidence': 'undetermined',
            'action': action or {}, 'verify': verify or {}}


def _driving_findings(corners, profile):
    out, inconsistent = [], []
    objective_race = profile['objective'] == 'race'
    for c in corners:
        rows = c['laps']
        if len(rows) < MIN_REPEAT_LAPS:
            continue
        total = [r['entry_s'] + r['exit_s'] for r in rows]
        best = min(total)
        loss = median(total) - best
        entry_loss = median(r['entry_s'] for r in rows) - min(r['entry_s'] for r in rows)
        exit_loss = median(r['exit_s'] for r in rows) - min(r['exit_s'] for r in rows)
        c['median_loss_s'] = round(loss, 3)
        c['entry_loss_s'], c['exit_loss_s'] = round(entry_loss, 3), round(exit_loss, 3)
        order = sorted(range(len(rows)), key=lambda i: total[i])
        k = max(1, len(rows) // 3)
        fast, slow = [rows[i] for i in order[:k]], [rows[i] for i in order[-k:]]
        diff = {}
        for key in ('brake_m', 'vmin_kmh', 'throttle_m', 'full_throttle_m', 'coast_s', 'exit_kmh', 'entry_kmh', 'peak_brake'):
            f, s = _med(r[key] for r in fast), _med(r[key] for r in slow)
            if f is not None and s is not None:
                diff[key] = {'fast': round(f, 2), 'slow': round(s, 2), 'delta': round(s - f, 2)}
        habits = []
        if 'brake_m' in diff and diff['brake_m']['delta'] <= -8:
            habits.append('brakes_earlier')
        if 'brake_m' in diff and diff['brake_m']['delta'] >= 8 and diff.get('vmin_kmh', {}).get('delta', 0) <= -2:
            habits.append('overshoots_entry')
        if diff.get('vmin_kmh', {}).get('delta', 0) <= -3:
            habits.append('lower_minimum_speed')
        if diff.get('throttle_m', {}).get('delta', 0) >= 10:
            habits.append('later_throttle')
        if diff.get('coast_s', {}).get('delta', 0) >= 0.15:
            habits.append('more_coasting')
        if loss >= 0.05 and habits:
            phase = 'entry' if entry_loss >= exit_loss else 'exit'
            out.append(_finding(
                'corner_time_loss', 'driving', loss * (1.2 if not objective_race else 1.0),
                {'median_loss_s': round(loss, 3), 'entry_loss_s': round(entry_loss, 3),
                 'exit_loss_s': round(exit_loss, 3), 'phase': phase, 'habits': habits, 'fast_vs_slow': diff,
                 'laps': len(rows)},
                corners=[c['id']], laps=[r['lap_uid'] for r in slow], causes=('driver_input',),
                cause_primary='driver_input',
                action={'habits': habits, 'targets': {k2: v['fast'] for k2, v in diff.items()}},
                verify={'metric': f'{phase}_s', 'corner': c['id'], 'target_s': round(median(r[f'{phase}_s'] for r in fast), 3)}))
        # Robust spread (interquartile range): one lap in traffic must not make a corner "inconsistent".
        c['brake_iqr_m'] = round(_iqr([r['brake_m'] for r in rows]), 1)
        c['vmin_iqr_kmh'] = round(_iqr([r['vmin_kmh'] for r in rows]), 1)
        if c['brake_iqr_m'] >= 10 or c['vmin_iqr_kmh'] >= 4:
            inconsistent.append((c, _med(r['brake_m'] for r in fast)))
    if inconsistent:
        inconsistent.sort(key=lambda item: -(item[0]['brake_iqr_m'] / 10 + item[0]['vmin_iqr_kmh'] / 4))
        top = inconsistent[:3]
        out.append(_finding(
            'inconsistent_corners', 'driving', (0.12 if objective_race else 0.05) * len(top),
            {'corners': {c['id']: {'brake_iqr_m': c['brake_iqr_m'], 'vmin_iqr_kmh': c['vmin_iqr_kmh'],
                                   'reference_brake_m': ref} for c, ref in top},
             'laps': len(top[0][0]['laps'])},
            corners=[c['id'] for c, _ in top], causes=('driver_input', 'external_conditions'),
            cause_primary='driver_input',
            verify={'metric': 'brake_spread_m', 'corner': top[0][0]['id']}))
    return out


def _spread(values):
    vals = [v for v in values if v is not None]
    return round(max(vals) - min(vals), 1) if len(vals) >= 2 else None


SYMPTOMS = ('understeer_entry', 'understeer_mid', 'understeer_exit',
            'oversteer_entry', 'oversteer_mid', 'oversteer_exit', 'traction_exit', 'abs_entry')


def _symptom_hits(row, us, os_):
    hits = set()
    for ph in ('entry', 'mid', 'exit'):
        u = row['balance'].get(ph)
        if (u is not None and u <= -os_) or row['countersteer_s'].get(ph, 0) >= 0.2:
            hits.add(f'oversteer_{ph}')
        elif u is not None and u >= us:
            hits.add(f'understeer_{ph}')
    if row['tc_exit_s'] >= 0.3:
        hits.add('traction_exit')
    if row['abs_entry_s'] >= 0.3:
        hits.add('abs_entry')
    return hits


def _vehicle_findings(corners, laps, profile, balance_ok, conditions):
    us, os_ = _thresholds(profile)
    weights = {s: 1.0 for s in SYMPTOMS}
    for s in ('understeer_entry', 'understeer_mid', 'understeer_exit'):
        weights[s] = {'low': 1.6, 'medium': 1.2, 'high': 0.8}[profile['understeer_tolerance']]
    if 'braking_confidence' in profile['priorities']:
        weights['oversteer_entry'] *= 1.5
        weights['abs_entry'] *= 1.4
    if 'traction' in profile['priorities']:
        weights['traction_exit'] *= 1.5
        weights['oversteer_exit'] *= 1.4
    cold = _cold_laps(laps)
    out = []
    for symptom in SYMPTOMS:
        if not balance_ok and symptom.startswith(('understeer', 'oversteer')):
            continue
        per_corner, lap_hits = {}, {}
        for c in corners:
            rows = c['laps']
            if len(rows) < MIN_REPEAT_LAPS:
                continue
            hit = [r['lap_uid'] for r in rows if symptom in _symptom_hits(r, us, os_)]
            if hit:
                per_corner[c['id']] = (len(hit) / len(rows), hit, rows)
                for uid in hit:
                    lap_hits[uid] = lap_hits.get(uid, 0) + 1
        repeated = {cid: v for cid, v in per_corner.items() if v[0] >= 0.6}
        # Sporadic hits (no corner in at least half of the laps) are noise, not a pattern.
        if len(lap_hits) < MIN_REPEAT_LAPS or not any(v[0] >= 0.5 for v in per_corner.values()):
            continue
        hit_laps = set(lap_hits)
        if repeated and len(repeated) >= 2 and conditions['stable'] and not (hit_laps and hit_laps <= cold):
            primary, label = 'setup_or_vehicle', 'hypothesis'
        elif hit_laps and hit_laps <= cold or not conditions['stable']:
            primary, label = 'external_conditions', 'hypothesis'
        else:
            primary, label = 'driver_input', 'hypothesis'
        corners_hit = sorted(repeated or per_corner, key=lambda cid: -per_corner[cid][0])
        loss = sum(next(c.get('median_loss_s', 0) for c in corners if c['id'] == cid) for cid in repeated)
        priority = weights[symptom] * (0.10 * len(repeated) + 0.01 * len(per_corner) + loss)
        balance_based = symptom.startswith(('understeer', 'oversteer'))
        vmins = [r['vmin_kmh'] for cid in corners_hit for c in corners if c['id'] == cid for r in c['laps']]
        evidence = {'corners_repeated': len(repeated), 'corners_seen': len(per_corner),
                    'corner_speed_kmh': round(median(vmins), 1) if vmins else None,
                    'time_at_stake_s': round(loss, 3),   # median loss in the repeated corners; not causal
                    'laps_with_symptom': len(lap_hits), 'laps': len(laps),
                    'share_by_corner': {cid: round(v[0], 2) for cid, v in per_corner.items()},
                    'cold_tyre_laps': sorted(cold), 'conditions_stable': conditions['stable']}
        if symptom.startswith('oversteer'):
            ph = symptom.split('_')[1]
            counter = [r for cid in corners_hit for c in corners if c['id'] == cid for r in c['laps']
                       if r['countersteer_s'].get(ph, 0) >= 0.2]
            evidence['countersteer_laps'] = len({r['lap_uid'] for r in counter})
        direct = not balance_based or evidence.get('countersteer_laps', 0) * 2 >= len(lap_hits)
        out.append(_finding(symptom, 'vehicle', priority, evidence, corners=corners_hit, laps=sorted(lap_hits),
                            cause_primary=primary, label='measured' if direct else 'estimated',
                            verify={'metric': symptom, 'corners': corners_hit}))
        out[-1]['attribution_label'] = label
        # Steering-model balance cannot tell car balance from corner geometry: needs the driver's feel.
        out[-1]['model_dependent'] = not direct
    return out


_STYLE = {'understeer': {'low': 1.6, 'medium': 1.2, 'high': 0.8}}


def _style_weight(code, profile):
    w = 1.0
    if code.startswith('understeer'):
        w *= _STYLE['understeer'][profile['understeer_tolerance']]
    if code.startswith('oversteer'):
        w *= {'none': 1.4, 'slight': 1.0, 'moderate': 0.7}[profile['oversteer_tolerance']]
    if code in ('oversteer_entry', 'abs_entry') and 'braking_confidence' in profile['priorities']:
        w *= 1.4
    if code in ('traction_exit', 'oversteer_exit') and 'traction' in profile['priorities']:
        w *= 1.4
    if code == 'inconsistent_corners':
        w *= 1.3 if profile['objective'] == 'race' else 0.7
    if code == 'corner_time_loss' and profile['objective'] == 'qualifying':
        w *= 1.2
    return round(w, 2)


def _halves_share(rows, symptom, us, os_):
    odd, even = rows[0::2], rows[1::2]
    share = lambda rr: sum(symptom in _symptom_hits(r, us, os_) for r in rr) / len(rr) if rr else 0.0
    return share(odd), share(even)


def _score(f, corners, model, profile, n_laps):
    """Confidence (0-1) and priority with their parts; the measurement itself is untouched."""
    us, os_ = _thresholds(profile)
    by_id = {c['id']: c for c in corners}
    laps_f = 1.0 if n_laps >= 8 else 0.75 if n_laps >= 5 else 0.5
    model_f = 1.0
    if f['label'] == 'estimated' and model:
        model_f = 0.9 if model['r2'] >= 0.9 else 0.7
    if f.get('model_dependent'):
        model_f *= 0.6
    stab, repetition = 1.0, 1.0
    if f['code'] in SYMPTOMS:
        checks = []
        for cid in f['corners']:
            rows = by_id[cid]['laps']
            if len(rows) >= 4:
                a, b = _halves_share(rows, f['code'], us, os_)
                checks.append(a >= 0.5 and b >= 0.5)
        stab = (sum(checks) / len(checks)) if checks else 0.5
        repetition = max(f['evidence']['share_by_corner'].values() or [0])
    elif f['code'] == 'corner_time_loss':
        rows = by_id[f['corners'][0]]['laps']
        tot = [r['entry_s'] + r['exit_s'] for r in rows]
        best = min(tot)
        halves = [t for t in (tot[0::2], tot[1::2]) if t]
        stab = 1.0 if all(median(h) - best >= 0.5 * f['evidence']['median_loss_s'] for h in halves) else 0.5
        repetition = sum(t - best >= 0.05 for t in tot) / len(tot)
    confidence = round(laps_f * model_f * (0.5 + 0.5 * stab), 2)
    impact = {'corner_time_loss': lambda: f['evidence']['median_loss_s'],
              'inconsistent_corners': lambda: sum(by_id[cid].get('median_loss_s', 0) for cid in f['corners'])}.get(
        f['code'], lambda: max(f['evidence'].get('time_at_stake_s') or 0, 0.02 * f['evidence'].get('corners_repeated', 0)))()
    impact = max(impact, 0.02)
    style = _style_weight(f['code'], profile)
    f['confidence'] = confidence
    f['confidence_level'] = 'high' if confidence >= 0.6 else 'medium' if confidence >= 0.35 else 'low'
    f['priority'] = round(impact * repetition * confidence * style, 4)
    f['priority_parts'] = {'impact_s': round(impact, 3), 'repetition': round(repetition, 2),
                           'confidence': confidence, 'style': style, 'halves_stable': round(stab, 2),
                           'laps_factor': laps_f, 'model_factor': round(model_f, 2)}


def _cold_laps(laps):
    temps = [lap['conditions'].get('tyre_temp_c') for lap in laps]
    vals = [t for t in temps if t is not None]
    if len(vals) < 3:
        return set()
    ref = median(vals)
    return {lap['lap_uid'] for lap, t in zip(laps, temps) if t is not None and t < ref - 8}


# --------------------------------------------------------------------------- setup (read-only SVM)
NOT_ADJUSTABLE = ('non-adjustable', 'n/a', 'n/d', 'fixed', 'desacoplada', 'detached')

# symptom -> [(key, direction code, risk code)]; directions are physical intents, never indices.
SETUP_OPTIONS = {
    'understeer_entry': [('RearBrakeSetting', 'bias_rearward', 'entry_stability'),
                         ('FrontAntiSwaySetting', 'softer', 'slower_response'),
                         ('BrakeMigrationSetting', 'more_migration', 'entry_stability')],
    'understeer_mid': [('FrontAntiSwaySetting', 'softer', 'slower_response'),
                       ('RearAntiSwaySetting', 'stiffer', 'exit_traction'),
                       ('FWSetting', 'more_front_wing', 'high_speed_oversteer')],
    'understeer_exit': [('DiffPreloadSetting', 'less_preload', 'straight_line_stability'),
                        ('RearAntiSwaySetting', 'stiffer', 'exit_traction')],
    'oversteer_entry': [('RearBrakeSetting', 'bias_forward', 'entry_understeer'),
                        ('EngineBrakingMapSetting', 'less_engine_braking', 'entry_understeer'),
                        ('BrakeMigrationSetting', 'less_migration', 'entry_understeer'),
                        ('RearAntiSwaySetting', 'softer', 'mid_understeer')],
    'oversteer_mid': [('RearAntiSwaySetting', 'softer', 'mid_understeer'),
                      ('RWSetting', 'more_rear_wing', 'top_speed')],
    'oversteer_exit': [('TractionControlMapSetting', 'more_tc', 'power_cut'),
                       ('RearAntiSwaySetting', 'softer', 'mid_understeer'),
                       ('RWSetting', 'more_rear_wing', 'top_speed')],
    'traction_exit': [('TractionControlMapSetting', 'less_tc_dependency', 'power_cut'),
                      ('RearAntiSwaySetting', 'softer', 'mid_understeer'),
                      ('RWSetting', 'more_rear_wing', 'top_speed')],
    'abs_entry': [('BrakePressureSetting', 'less_pressure', 'longer_braking'),
                  ('AntilockBrakeSystemMapSetting', 'review_abs_map', 'longer_braking')],
}
# A change that works against a stated priority is ranked last and flagged.
_CONFLICTS = {'braking_confidence': {'bias_rearward', 'more_migration'},
              'traction': {'stiffer'}, 'top_speed': {'more_rear_wing', 'more_front_wing'}}
# ...and so does a change whose stated risk takes that priority away (RACE-ENGINEER-05).
_RISK_CONFLICTS = {'rotation': {'entry_understeer', 'mid_understeer'}, 'steering_response': {'slower_response'},
                   'mid_stability': {'high_speed_oversteer'}, 'braking_confidence': {'entry_stability'},
                   'traction': {'exit_traction'}}


def conflicts(profile, direction, risk):
    return [p for p in profile['priorities'] if direction in _CONFLICTS.get(p, ()) or risk in _RISK_CONFLICTS.get(p, ())]


HIGH_SPEED_KMH = 150   # above this, aero balance dominates mid-corner behaviour
_AERO = {'FWSetting', 'RWSetting'}


def setup_options(symptom, setup, profile, corner_speed_kmh=None):
    """Adjustable parameters of the linked SVM for a symptom (current raw value + annotation)."""
    if setup is None:
        return []
    by_key = {}
    for p in setup.parameters:
        by_key.setdefault(p.key.casefold(), []).append(p)
    out = []
    for key, direction, risk in SETUP_OPTIONS.get(symptom, ()):
        params = by_key.get(key.casefold(), [])
        params = [p for p in params if not any(w in p.annotation.casefold() for w in NOT_ADJUSTABLE)]
        if not params:
            continue
        conflict = conflicts(profile, direction, risk)
        out.append({'key': params[0].key, 'section': params[0].section, 'raw': params[0].raw,
                    'annotation': params[0].annotation, 'direction': direction, 'risk': risk,
                    'conflicts_with': conflict, 'paired': len(params) > 1})
    fast = corner_speed_kmh is not None and corner_speed_kmh >= HIGH_SPEED_KMH
    out.sort(key=lambda o: (bool(o['conflicts_with']), (o['key'] in _AERO) != fast))
    return out


import re as _re

_RATIO = _re.compile(r'^\s*(\d+(?:\.\d+)?)\s*:\s*(\d+(?:\.\d+)?)\s*$')
_QTY = _re.compile(r'^\s*(-?\d+(?:[.,]\d+)?)\s*(%\s*F|%|kPa|cm|mm|N/mm|Nm|kgf|grados|deg|°|lbf/in)\s*(\(.*\))?\s*$')
_ORD = _re.compile(r'^\s*(?:[A-Z]-)?P(\d+)(?:\s.*)?$')


def parse_annotation(text):
    """('ratio', front, rear) | ('quantity', value, unit) | ('ordinal', n) | ('text',): never guesses."""
    t = (text or '').strip()
    m = _RATIO.match(t)
    if m:
        return ('ratio', float(m.group(1)), float(m.group(2)))
    m = _QTY.match(t)
    if m:
        return ('quantity', float(m.group(1).replace(',', '.')), m.group(2).replace(' ', ''))
    m = _ORD.match(t)
    if m:
        return ('ordinal', int(m.group(1)))
    return ('text',)


def svm_evidence(setups):
    """{car: {(section, key): {raw_int: annotation}}} from the user's own SVM files (read-only)."""
    out = {}
    for st in setups:
        for p in st.parameters:
            try:
                raw = int(p.raw)
            except ValueError:
                continue
            out.setdefault(st.car, {}).setdefault((p.section, p.key), {})[raw] = p.annotation
    return out


# direction -> (annotation kind, component, wanted sign of change); None = no verifiable quantity
_WANTED = {'bias_forward': ('ratio', 1, +1), 'bias_rearward': ('ratio', 1, -1),
           'less_preload': ('quantity', 1, -1), 'less_pressure': ('quantity', 1, -1),
           'more_migration': ('quantity', 1, +1), 'less_migration': ('quantity', 1, -1),
           'more_front_wing': ('quantity', 1, +1), 'more_rear_wing': ('quantity', 1, +1),
           'higher': ('quantity', 1, +1), 'lower': ('quantity', 1, -1),
           }


def parameter_mapping(option, car, evidence):
    """How raw index steps map to the real LMU setting for THIS car, from observed SVM pairs.

    verified_quantity: >= 2 observed raw values with a physical annotation, strictly monotonic ->
    a concrete raw step and (when observed or interpolated inside the range) the expected value.
    ordinal_only / unverified: direction may be stated, never a number.
    """
    pts = dict((evidence.get(car) or {}).get((option['section'], option['key'])) or {})
    try:
        pts[int(option['raw'])] = option['annotation']
    except ValueError:
        return {'status': 'unverified', 'points': 0}
    parsed = {r: parse_annotation(a) for r, a in pts.items()}
    kinds = {v[0] for v in parsed.values()}
    want = _WANTED.get(option['direction'])
    base = {'points': len(pts), 'observed': sorted(pts.items())[:6]}
    if len(kinds) != 1 or kinds == {'text'}:
        return dict(base, status='unverified')
    kind = kinds.pop()
    if kind == 'ordinal' or want is None or want[0] != kind or len(pts) < 2:
        return dict(base, status='ordinal_only' if kind == 'ordinal' else 'unverified')
    val = {r: v[want[1]] for r, v in parsed.items()}
    raws = sorted(val)
    diffs = [val[b] - val[a] for a, b in zip(raws, raws[1:])]
    if not diffs or not (all(d > 0 for d in diffs) or all(d < 0 for d in diffs)):
        return dict(base, status='unverified')
    increasing = diffs[0] > 0
    step = want[2] if increasing else -want[2]
    cur = int(option['raw'])
    target = cur + step
    if target < 0:
        return dict(base, status='at_limit', increasing=increasing)       # no lower index exists
    expected = pts.get(target)
    if expected is None and raws[0] < target < raws[-1]:
        lo = max(r for r in raws if r < target)
        hi = min(r for r in raws if r > target)
        guess = val[lo] + (val[hi] - val[lo]) * (target - lo) / (hi - lo)
        expected = f'~{guess:.1f}'
    return dict(base, status='verified_quantity', increasing=increasing, raw_step=step, target_raw=target,
                expected=expected, inside_observed=raws[0] <= target <= raws[-1],
                unit='% front' if kind == 'ratio' else parsed[cur][2])


def setup_fingerprint(result, setup):
    """Driver-adjustable values recorded by LMU at session start vs the SVM (association evidence)."""
    if setup is None:
        return None
    cond = result['summary']['conditions']
    params = {p.key.casefold(): p for p in setup.parameters}
    checks = []
    bias = cond.get('brake_bias_rear') or []
    p = params.get('rearbrakesetting')
    if p and bias and isinstance(bias[0], (int, float)):
        parts = p.annotation.split(':')
        try:
            svm_rear = float(parts[1].split()[0]) / 100 if len(parts) == 2 else None
        except ValueError:
            svm_rear = None
        if svm_rear is not None:
            checks.append(('brake_bias', round(bias[0] * 100, 1), round(svm_rear * 100, 1),
                           abs(bias[0] - svm_rear) <= 0.006))
    changed = [k for k in ('brake_bias_rear', 'tc_level', 'abs_level') if len(cond.get(k) or []) > 1]
    for key, cond_key in (('tractioncontrolmapsetting', 'tc_level'), ('antilockbrakesystemmapsetting', 'abs_level')):
        p, vals = params.get(key), cond.get(cond_key) or []
        if p and vals and isinstance(vals[0], (int, float)):
            try:
                checks.append((cond_key, vals[0], int(p.raw), int(p.raw) == int(vals[0])))
            except ValueError:
                pass
    status = 'not_checkable' if not checks else ('consistent' if all(c[3] for c in checks) else 'conflict')
    return {'status': status, 'checks': [list(c) for c in checks], 'changed_in_session': changed}


_DRIVER_ADVICE = {

    'understeer_entry': 'trail_brake_longer', 'understeer_mid': 'patience_mid',
    'understeer_exit': 'unwind_before_throttle', 'oversteer_entry': 'smoother_release',
    'oversteer_mid': 'smoother_mid', 'oversteer_exit': 'progressive_throttle',
    'traction_exit': 'progressive_throttle', 'abs_entry': 'reduce_peak_pressure',
}
_HABIT_ADVICE = {'brakes_earlier': 'brake_at_reference', 'overshoots_entry': 'release_before_apex',
                 'lower_minimum_speed': 'carry_minimum_speed', 'later_throttle': 'throttle_at_reference',
                 'more_coasting': 'reduce_coasting'}
TEST_LAPS = 5


def setup_eligible(finding) -> str | None:
    """None when a setup change may be proposed, else the reason it may not (evidence gate)."""
    if finding['kind'] != 'vehicle':
        return 'driving_finding'
    if finding.get('feedback') == 'contradicts':
        return 'feedback_contradicts'
    if finding.get('model_dependent') and finding.get('feedback') != 'agrees':
        return 'model_dependent'
    if finding['cause_primary'] != 'setup_or_vehicle':
        return f"cause_{finding['cause_primary']}"
    ev = finding['evidence']
    # Driver confirmation is independent evidence: one repeated corner is then enough.
    needed = 1 if finding.get('feedback') == 'agrees' else 2
    if ev['corners_repeated'] < needed or ev['laps_with_symptom'] < MIN_REPEAT_LAPS:
        return 'not_repeated'
    if not ev['conditions_stable']:
        return 'conditions_unstable'
    return None


# --------------------------------------------------------------------------- driver feedback (per stint)
FEEDBACK_SYMPTOMS = ('understeer', 'oversteer', 'braking_instability', 'traction', 'low_confidence')
FEEDBACK_PHASES = ('any', 'entry', 'mid', 'exit')
FEEDBACK_PATH = USER_DIR / 'config' / 'race_driver_feedback.json'
_OPPOSITE = {f'understeer_{p}': f'oversteer_{p}' for p in ('entry', 'mid', 'exit')}
_OPPOSITE.update({v: k for k, v in _OPPOSITE.items()})
MAX_FEEDBACK = 20


def feedback_codes(entry):
    """Measured symptom codes a driver remark maps to (low confidence maps to inconsistency)."""
    sym, phase = entry['symptom'], entry.get('phase', 'any')
    if sym in ('understeer', 'oversteer'):
        return [f'{sym}_{p}' for p in (('entry', 'mid', 'exit') if phase == 'any' else (phase,))]
    return {'braking_instability': ['oversteer_entry', 'abs_entry'],
            'traction': ['traction_exit', 'oversteer_exit'],
            'low_confidence': ['inconsistent']}[sym]


def validate_feedback(entries) -> list:
    out = []
    for e in entries if isinstance(entries, list) else []:
        if not isinstance(e, dict) or e.get('symptom') not in FEEDBACK_SYMPTOMS:
            continue
        phase = e.get('phase') if e.get('phase') in FEEDBACK_PHASES else 'any'
        if e['symptom'] not in ('understeer', 'oversteer'):
            phase = 'any'
        corners = sorted({c.upper() for c in e.get('corners') or [] if isinstance(c, str)
                          and c.upper()[:1] == 'C' and c[1:].isdigit()}, key=lambda c: int(c[1:]))
        item = {'symptom': e['symptom'], 'phase': phase, 'corners': corners[:12]}
        if item not in out:
            out.append(item)
    return out[:MAX_FEEDBACK]


def load_feedback(key, path=FEEDBACK_PATH) -> list:
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        return validate_feedback(data['stints'][key]['entries'])
    except (OSError, ValueError, KeyError, TypeError):
        return []


def save_feedback(key, entries, file_label='', path=FEEDBACK_PATH) -> list:
    """Persist the remarks of one stint (key = its file SHA-256 set); other stints are kept."""
    from datetime import datetime, timezone
    from stintoryx.core.json_store import update_json
    clean = validate_feedback(entries)

    def change(data):
        if data and (data.get('version') != 1 or not isinstance(data.get('stints'), dict)):
            raise ValueError('Invalid feedback store')
        data.setdefault('version', 1)
        stints = data.setdefault('stints', {})
        if clean:
            stints[key] = {'entries': clean, 'file': str(file_label)[:300],
                           'updated': datetime.now(timezone.utc).isoformat()}
        else:
            stints.pop(key, None)
        if len(stints) > 500:
            for old in sorted(stints, key=lambda k: stints[k].get('updated', ''))[:len(stints) - 500]:
                stints.pop(old)
    update_json(Path(path), change)
    return clean


def _measured_share(result, code, cid):
    """Share of laps showing `code` at corner `cid`; None when it cannot be measured there."""
    corner = next((c for c in result['corners'] if c['id'] == cid), None)
    rows = corner['laps'] if corner else []
    if len(rows) < MIN_REPEAT_LAPS:
        return None
    if code == 'inconsistent':
        return 1.0 if corner.get('brake_iqr_m', 0) >= 10 or corner.get('vmin_iqr_kmh', 0) >= 4 else 0.0
    if code.startswith(('understeer', 'oversteer')) and not result['summary']['balance_available']:
        return None
    if code == 'abs_entry' and not result.get('events_on_gps_clock'):
        return None
    if code == 'traction_exit' and result['channel_status'].get('TC') not in (None, 'ok'):
        return None
    us, os_ = _thresholds(result['profile'])
    return sum(code in _symptom_hits(r, us, os_) for r in rows) / len(rows)


def _adjust_confidence(f, delta):
    if f.get('confidence') is None:
        return
    f['confidence'] = round(min(1.0, max(0.0, f['confidence'] + delta)), 2)
    f['confidence_level'] = 'high' if f['confidence'] >= 0.6 else 'medium' if f['confidence'] >= 0.35 else 'low'


def relate_feedback(result, entries):
    """Each remark vs the telemetry: agrees | contradicts | not_seen | no_data (per corner too).

    Returns (relations, findings): findings is a copy with `feedback` marks; agreement raises the
    priority, contradiction blocks setup proposals. The measurement itself never changes.
    """
    import copy
    findings = copy.deepcopy(result['findings'])
    relations = []
    all_corners = [c['id'] for c in result['corners']]
    for entry in validate_feedback(entries):
        codes = feedback_codes(entry)
        corners = entry['corners'] or all_corners
        seen, opposite, missing = {}, {}, []
        for cid in corners:
            shares = [v for v in (_measured_share(result, code, cid) for code in codes) if v is not None]
            if not shares:
                missing.append(cid)
                continue
            if max(shares) >= 0.5:
                seen[cid] = round(max(shares), 2)
            opp = [v for v in (_measured_share(result, _OPPOSITE[c], cid) for c in codes if c in _OPPOSITE)
                   if v is not None]
            if opp and max(opp) >= 0.5:
                opposite[cid] = round(max(opp), 2)
        if seen:
            status = 'agrees'
        elif opposite:
            status = 'contradicts'
        elif len(missing) == len(corners):
            status = 'no_data'
        else:
            status = 'not_seen'
        relations.append({'entry': entry, 'codes': codes, 'status': status, 'seen': seen,
                          'opposite': opposite, 'missing': missing})
        target = 'inconsistent_corners' if codes == ['inconsistent'] else None
        for f in findings:
            if (f['code'] in codes or f['code'] == target) and set(f['corners']) & set(seen):
                if f.get('feedback') != 'agrees':
                    f['feedback'] = 'agrees'
                    f['priority'] = round(f['priority'] * 1.5, 4)
                    _adjust_confidence(f, +0.15)
                if (f['kind'] == 'vehicle' and f['cause_primary'] == 'driver_input'
                        and f['evidence']['corners_repeated'] >= 1 and f['evidence']['conditions_stable']
                        and not f['evidence']['cold_tyre_laps']):
                    f['cause_primary'] = 'setup_or_vehicle'      # measured repeat + driver remark
            elif (f['code'] in {_OPPOSITE.get(c) for c in codes} and set(f['corners']) & set(opposite)
                  and f.get('feedback') not in ('agrees', 'contradicts')):
                f['feedback'] = 'contradicts'
                _adjust_confidence(f, -0.3)
    findings.sort(key=lambda f: -f['priority'])
    return relations, findings


WORTH_MIN_S = 0.08      # below this per lap, a setup trial costs more track time than it can return


def worth_testing(rec, finding, setup_linked, associated):
    """When a setup trial is worth the track time: every check must pass (shown to the driver)."""
    checks = [('evidence_gate', rec['setup_block'] in (None, 'no_setup_linked', 'setup_not_associated',
                                                       'no_adjustable_parameter', 'one_change_at_a_time')),
              ('confidence', finding.get('confidence_level') in ('high', 'medium')),
              ('time_at_stake', (rec['benefit_s'] or 0) >= WORTH_MIN_S),
              ('setup_linked', setup_linked),
              ('setup_associated', associated)]
    return {'worth': all(ok for _, ok in checks), 'checks': checks}


def recommendations(result, setup=None, limit=6, findings=None, evidence=None) -> list:
    """Driving advice first; at most ONE setup change (single-variable test), only past the gate.

    A linked SVM whose session fingerprint conflicts (other car/bias/TC/ABS) is never used.
    """
    out, setup_used = [], False
    linked = setup is not None
    not_associated = linked and setup_fingerprint(result, setup)['status'] == 'conflict'
    if not_associated:
        setup = None
    for f in (result['findings'] if findings is None else findings)[:limit]:
        rec = {'finding': f['code'], 'kind': f['kind'], 'corners': f['corners'], 'label': f['label'],
               'feedback': f.get('feedback'), 'confidence': f.get('confidence'),
               'confidence_level': f.get('confidence_level'), 'priority': f['priority'],
               'priority_parts': f.get('priority_parts'),
               'cause_primary': f['cause_primary'], 'possible_causes': f['possible_causes'],
               'benefit_s': None, 'driving': [], 'setup': None, 'setup_block': None, 'test': None}
        if f['code'] == 'corner_time_loss':
            ev = f['evidence']
            rec['benefit_s'] = ev['median_loss_s']
            for habit in ev['habits']:
                key = {'brakes_earlier': 'brake_m', 'overshoots_entry': 'brake_m', 'lower_minimum_speed': 'vmin_kmh',
                       'later_throttle': 'throttle_m', 'more_coasting': 'coast_s'}[habit]
                diff = ev['fast_vs_slow'].get(key, {})
                rec['driving'].append({'advice': _HABIT_ADVICE[habit], 'target': diff.get('fast'),
                                       'current': diff.get('slow'), 'delta': diff.get('delta')})
            rec['test'] = {'kind': 'driving', 'laps': TEST_LAPS, 'corner': f['corners'][0],
                           'metric': f['verify']['metric'], 'target': f['verify'].get('target_s')}
        elif f['code'] == 'inconsistent_corners':
            for cid, ev in f['evidence']['corners'].items():
                rec['driving'].append({'advice': 'fixed_reference', 'corner': cid, 'target': ev['reference_brake_m'],
                                       'current': ev['brake_iqr_m'], 'delta': ev['vmin_iqr_kmh']})
            rec['test'] = {'kind': 'driving', 'laps': TEST_LAPS, 'corner': f['corners'][0], 'metric': 'brake_spread_m'}
        else:
            rec['driving'].append({'advice': _DRIVER_ADVICE[f['code']]})
            rec['benefit_s'] = f['evidence'].get('time_at_stake_s') or None
            block = setup_eligible(f)
            if block is None and setup_used:
                block = 'one_change_at_a_time'
            if block is None:
                options = setup_options(f['code'], setup, result['profile'], f['evidence'].get('corner_speed_kmh'))
                if setup is None:
                    block = 'setup_not_associated' if not_associated else 'no_setup_linked'
                elif not options:
                    block = 'no_adjustable_parameter'
                else:
                    rec['setup'] = options[0]
                    rec['setup']['mapping'] = parameter_mapping(options[0], setup.car, evidence or {})
                    rec['setup_alternatives'] = options[1:3]
                    setup_used = True
            rec['setup_block'] = block
            if f['kind'] == 'vehicle':
                rec['worth_testing'] = worth_testing(rec, f, linked, linked and not not_associated)
            rec['test'] = {'kind': 'setup' if rec['setup'] else 'driving', 'laps': TEST_LAPS,
                           'corner': f['corners'][0] if f['corners'] else None, 'metric': f['code'],
                           'protocol': 'baseline_candidate_baseline' if rec['setup'] else 'same_setup'}
        out.append(rec)
    return out


# --------------------------------------------------------------------------- learning (compare runs)
def compare(base, cand, target=None) -> dict:
    """Baseline vs candidate run of the same car/track; descriptive, never causal."""
    reasons = []
    ib, ic = base['identity'], cand['identity']
    for key in ('car_id', 'car_class', 'circuit_id', 'track_layout'):
        if (ib.get(key) or '') != (ic.get(key) or ''):
            reasons.append(f'different_{key}')
    if base['file_sha256'] == cand['file_sha256']:
        reasons.append('same_recording')
    for run in (base, cand):
        if run['summary']['verified_laps'] < MIN_REPEAT_LAPS:
            reasons.append('too_few_laps')
            break
    cb, cc = base['summary']['conditions'], cand['summary']['conditions']
    tb, tc = cb.get('track_temp_c'), cc.get('track_temp_c')
    if tb and tc and abs((tb['min'] + tb['max']) / 2 - (tc['min'] + tc['max']) / 2) > 4.0:
        reasons.append('track_temperature')
    if cb.get('wetness') != cc.get('wetness'):
        reasons.append('wetness')
    if cb.get('compound') != cc.get('compound'):
        reasons.append('compound')
    sb, sc = base['summary'], cand['summary']
    out = {'comparable': not reasons, 'reasons': reasons,
           'race': {'median_delta_s': _delta(sc['median_s'], sb['median_s']),
                    'spread_delta_s': _delta(sc['spread_s'], sb['spread_s'])},
           'qualifying': {'best_delta_s': _delta(sc['best_s'], sb['best_s'])},
           'causal': False}
    if target:
        out['target'] = _target_delta(base, cand, target)
    out['verdict'] = _verdict(out) if not reasons else 'not_comparable'
    return out


def _delta(a, b):
    return round(a - b, 3) if a is not None and b is not None else None


def _match(corners, apex_m):
    best = min(corners, key=lambda c: abs(c['apex_m'] - apex_m), default=None)
    return best if best and abs(best['apex_m'] - apex_m) <= 60 else None


def _target_delta(base, cand, target):
    """Target = {'corner': 'C3', 'metric': 'exit_s' | symptom code}."""
    cb = next((c for c in base['corners'] if c['id'] == target.get('corner')), None)
    if cb is None:
        return {'status': 'corner_not_found'}
    cc = _match(cand['corners'], cb['apex_m'])
    if cc is None:
        return {'status': 'corner_not_matched'}
    metric = target.get('metric')
    if metric in ('entry_s', 'exit_s'):
        b, c = _med(r[metric] for r in cb['laps']), _med(r[metric] for r in cc['laps'])
        noise = max(0.02, _iqr([r[metric] for r in cb['laps']]) / 2)
        return {'status': 'ok', 'metric': metric, 'base': b, 'candidate': c, 'delta': _delta(c, b),
                'noise': round(noise, 3), 'lower_is_better': True}
    if metric in SYMPTOMS:
        us, os_ = _thresholds(base['profile'])
        share = lambda rows: round(sum(metric in _symptom_hits(r, us, os_) for r in rows) / len(rows), 2) if rows else None
        b, c = share(cb['laps']), share(cc['laps'])
        return {'status': 'ok', 'metric': metric, 'base': b, 'candidate': c, 'delta': _delta(c, b),
                'noise': 0.2, 'lower_is_better': True}
    if metric == 'brake_spread_m':
        b, c = round(_iqr([r['brake_m'] for r in cb['laps']]), 1), round(_iqr([r['brake_m'] for r in cc['laps']]), 1)
        return {'status': 'ok', 'metric': metric, 'base': b, 'candidate': c, 'delta': _delta(c, b),
                'noise': 3.0, 'lower_is_better': True}
    return {'status': 'unknown_metric'}


def _iqr(values):
    vals = sorted(v for v in values if v is not None)
    if len(vals) < 4:
        return (vals[-1] - vals[0]) if len(vals) >= 2 else 0.0
    return vals[(3 * len(vals)) // 4] - vals[len(vals) // 4]


def _verdict(out):
    tgt = out.get('target')
    lap = out['race']['median_delta_s']
    if tgt and tgt.get('status') == 'ok' and tgt['delta'] is not None:
        if tgt['delta'] <= -tgt['noise'] and (lap is None or lap <= 0.10):
            return 'improved'
        if tgt['delta'] >= tgt['noise']:
            return 'worse'
        return 'no_clear_change'
    if lap is None:
        return 'no_clear_change'
    return 'improved' if lap <= -0.10 else 'worse' if lap >= 0.10 else 'no_clear_change'


# --------------------------------------------------------------------------- subprocess entry
def main():
    import sys
    try:
        payload = json.loads(sys.stdin.readline(65536))
        paths = payload.get('paths') or [payload['path']]
        if not isinstance(paths, list) or not 1 <= len(paths) <= 8:
            raise ValueError('invalid_request')
        runs = []
        for p in paths:
            try:
                runs.append(extract(p))
            except ValueError as exc:   # in a multi-file stint, a recording without verified laps is skipped
                if len(paths) == 1 or str(exc) != 'no_verified_lap':
                    raise
        if not runs:
            raise ValueError('no_verified_lap')
        result = analyze(merge(runs), payload.get('profile'))
        sys.stdout.write(json.dumps({'type': 'result', 'result': result}, allow_nan=False) + '\n')
        sys.stdout.write(json.dumps({'type': 'done'}) + '\n')
    except NoVerifiedLap as exc:
        # still a failed Diagnosis (no lap to analyse); what the partial segments offer is sent first
        if exc.segments:
            sys.stdout.write(json.dumps({'type': 'segments', 'segments': exc.segments}, allow_nan=False) + '\n')
        sys.stdout.write(json.dumps({'type': 'error', 'reason': 'no_verified_lap'}) + '\n')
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

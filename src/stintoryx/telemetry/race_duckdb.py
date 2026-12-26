"""Bounded, read-only LMU channel preview. No common clock or lap inference.

The optional subprocess entry point receives a path through stdin, never argv.
Only allowlisted base tables are queried; private metadata is not read/exported.
"""
import hashlib
import json
import math
from decimal import Decimal
from array import array
from pathlib import Path
from itertools import pairwise

from stintoryx.telemetry.race_telemetry import LapTrace, Sample, analyze_lap, compare_laps, validate_trace
from stintoryx.driving.consistency import ConsistencyPolicy, analyze_lap_consistency
from stintoryx.driving.engine import analyze_driving
from stintoryx.driving.overview import summarize_braking_consistency, summarize_driving

CHANNELS = (('Ground Speed', 'km/h'), ('Brake Pos', '%'), ('Throttle Pos', '%'))
DISTANCE_CANDIDATES = ('Lap Dist', 'Lap Distance', 'Track Dist', 'Distance', 'Total Dist')
TIME_CANDIDATES = ('GPS Time', 'Session Time', 'Elapsed Time', 'Time')
# LONG-READ-01: up to 24 h in one recording (a real 57 min race is 95 MB, ~1.5 GB for 24 h). Channels are read
# in blocks into compact float arrays (8 bytes a sample instead of ~32 in a list), so the D1 analysis keeps every
# sample of a long race; only the timeline sent to the window is thinned above 2 h (see MAX_TIMELINE_SAMPLES).
MAX_BYTES = 2 * 1024 ** 3
MAX_RECORDING_S = 24 * 3600
MAX_SAMPLES = 100 * MAX_RECORDING_S
_FETCH_BLOCK = 65_536
VIEW_BUDGET_BYTES = 64 * 1024 * 1024   # LONG-READ-UI: the Telemetry window reads at most 80 MB of this payload
_FLOAT_EPS = 1e-3
_MAX_SERIALIZED_LAPS = 12
_CAR_NAME_KEYS = frozenset({'car', 'carname', 'vehicle', 'vehiclename', 'car_id'})
_CAR_CLASS_KEYS = frozenset({'carclass', 'vehicleclass', 'class'})
_CAR_META_KEYS = _CAR_NAME_KEYS | _CAR_CLASS_KEYS
_TRACK_META_KEYS = frozenset({'track', 'trackname', 'circuit', 'venue', 'track_id'})
_SESSION_META_KEYS = frozenset({'session', 'sessiontype', 'session_type'})
_LAYOUT_META_KEYS = frozenset({'tracklayout', 'track_layout', 'layout'})  # RE-VIS-03: declared layout only
_GAME_VERSION_KEYS = frozenset({'gameversion', 'game_version', 'lmu_version', 'lmuversion', 'buildversion'})
_ALL_META_KEYS = _CAR_META_KEYS | _TRACK_META_KEYS | _SESSION_META_KEYS | _LAYOUT_META_KEYS | _GAME_VERSION_KEYS


def _digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.digest()


def clock_quality(ticks, hz):
    """Inspect recorded intervals independently from nominal channel durations."""
    result = dict(state='unknown', samples=len(ticks), declared_hz=hz, duration_s=None,
                  duplicates=0, regressions=0, irregular_intervals=0, possible_gaps=0)
    if type(hz) is not int or hz <= 0 or len(ticks) < 2:
        return result
    if any(not isinstance(t, (int, float, Decimal)) or not math.isfinite(t) for t in ticks):
        return dict(result, state='invalid')
    step = 1 / hz
    low, high = math.inf, -math.inf
    result['duration_s'] = float(ticks[-1]) - float(ticks[0])
    for previous, current in pairwise(ticks):
        delta = float(current) - float(previous)
        low, high = min(low, delta), max(high, delta)
        result['duplicates'] += delta == 0
        result['regressions'] += delta < 0
        result['possible_gaps'] += delta > 1.5 * step
        result['irregular_intervals'] += abs(delta - step) > max(1e-7, step * 0.02)
    counters = ('duplicates', 'regressions', 'possible_gaps')
    state = ('discontinuous' if any(result[k] for k in counters)
             else 'irregular' if result['irregular_intervals'] else 'regular')
    return dict(result, state=state, min_interval_s=low, max_interval_s=high)


def sql_name(name):
    """A name that comes from a recording, as ONE SQL identifier (never as SQL)."""
    return '"' + name.replace('"', '""') + '"'


def _fetch_values(conn, name, limit):
    """LONG-READ-01: the value column of one channel, in rowid order and in blocks, as array('d').
    (values, None) or (None, 'limit' | 'empty' | 'invalid_values'); the count is checked before any read."""
    count = conn.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
    if count > limit:
        return None, 'limit'
    if not count:
        return None, 'empty'
    cur = conn.execute(f'SELECT value FROM "{name}" ORDER BY rowid')
    out = array('d')
    while rows := cur.fetchmany(_FETCH_BLOCK):
        for (v,) in rows:
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                return None, 'invalid_values'
        out.extend(v for (v,) in rows)
    return out, None


def _points(values):
    # Min/max envelope per bucket, in original index order. Retain spikes and
    # endpoints; the UI labels this reduction, not a fully sampled waveform.
    step = max(1, math.ceil(len(values) / 800))
    indices = {0, len(values) - 1}
    for start in range(0, len(values), step):
        bucket = range(start, min(len(values), start + step))
        indices.add(min(bucket, key=values.__getitem__))
        indices.add(max(bucket, key=values.__getitem__))
    return [[i, values[i]] for i in sorted(indices)]


def _clean_domain_values(raw_values, unit):
    """Validate channel domain, clamping only sub-millipoint float32 sensor noise."""
    cleaned = array('d')
    for v in raw_values:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            return None
        val = float(v)
        if -_FLOAT_EPS <= val < 0.0:
            val = 0.0
        elif unit == '%' and 100.0 < val <= 100.0 + _FLOAT_EPS:
            val = 100.0
        if val < 0.0 or (unit == '%' and val > 100.0):
            return None
        cleaned.append(val)
    return cleaned


def _safe_meta_value(val):
    if not isinstance(val, str):
        return None
    text = val.strip()
    if not 1 <= len(text) <= 80:
        return None
    # Never allow paths, drive roots, directory traversal, or control chars in metadata.
    if any(ch in text for ch in ('/', '\\', '\n', '\r', '\0')) or '..' in text:
        return None
    if len(text) >= 2 and text[1] == ':' and text[0].isalpha():
        return None
    if not all(32 <= ord(c) <= 126 or ord(c) >= 160 for c in text):
        return None
    return text


def _extract_session_metadata(conn, tables, table_columns):
    meta = {
        'car_id': None,
        'car_name': None,
        'car_class': None,
        'car_origin': 'NOT_AVAILABLE',
        'circuit_id': None,
        'circuit_origin': 'NOT_AVAILABLE',
        'session_type': None,
        'session_origin': 'NOT_AVAILABLE',
        'track_layout': None,
        'layout_origin': 'NOT_AVAILABLE',
    }
    for table_name in ('metadata', 'session', 'SessionInfo'):
        if table_name not in tables or table_name not in table_columns:
            continue
        cols = table_columns[table_name]
        col_names = [c['name'] for c in cols]
        try:
            if len(col_names) == 2:
                c0, c1 = col_names[0], col_names[1]
                rows = conn.execute(
                    f'SELECT {sql_name(c0)}, {sql_name(c1)} FROM "{table_name}" LIMIT 64'
                ).fetchall()
                for k, v in rows:
                    if not isinstance(k, str):
                        continue
                    key_low = k.strip().lower()
                    safe_v = _safe_meta_value(v)
                    if not safe_v:
                        continue
                    if key_low in _CAR_NAME_KEYS and meta['car_name'] is None:
                        meta['car_name'] = safe_v
                        if meta['car_id'] is None:
                            meta['car_id'] = safe_v
                        meta['car_origin'] = 'VERIFIED'
                    elif key_low in _CAR_CLASS_KEYS and meta['car_class'] is None:
                        meta['car_class'] = safe_v
                    elif key_low in _TRACK_META_KEYS and meta['circuit_id'] is None:
                        meta['circuit_id'] = safe_v
                        meta['circuit_origin'] = 'VERIFIED'
                    elif key_low in _SESSION_META_KEYS and meta['session_type'] is None:
                        meta['session_type'] = safe_v
                        meta['session_origin'] = 'VERIFIED'
                    elif key_low in _LAYOUT_META_KEYS and meta['track_layout'] is None:
                        meta['track_layout'] = safe_v
                        meta['layout_origin'] = 'VERIFIED'
                    elif key_low in _GAME_VERSION_KEYS:
                        meta.setdefault('game_version', safe_v)
            else:
                allowed = [
                    c for c in col_names
                    if c.strip().lower() in _ALL_META_KEYS
                ]
                if allowed:
                    proj = ', '.join(sql_name(c) for c in allowed)
                    row = conn.execute(f'SELECT {proj} FROM "{table_name}" LIMIT 1').fetchone()
                    if row:
                        for c, v in zip(allowed, row):
                            key_low = c.strip().lower()
                            safe_v = _safe_meta_value(v)
                            if not safe_v:
                                continue
                            if key_low in _CAR_NAME_KEYS and meta['car_name'] is None:
                                meta['car_name'] = safe_v
                                if meta['car_id'] is None:
                                    meta['car_id'] = safe_v
                                meta['car_origin'] = 'VERIFIED'
                            elif key_low in _CAR_CLASS_KEYS and meta['car_class'] is None:
                                meta['car_class'] = safe_v
                            elif key_low in _TRACK_META_KEYS and meta['circuit_id'] is None:
                                meta['circuit_id'] = safe_v
                                meta['circuit_origin'] = 'VERIFIED'
                            elif key_low in _SESSION_META_KEYS and meta['session_type'] is None:
                                meta['session_type'] = safe_v
                                meta['session_origin'] = 'VERIFIED'
                            elif key_low in _LAYOUT_META_KEYS and meta['track_layout'] is None:
                                meta['track_layout'] = safe_v
                                meta['layout_origin'] = 'VERIFIED'
                            elif key_low in _GAME_VERSION_KEYS:
                                meta.setdefault('game_version', safe_v)
        except Exception:
            continue
    # Ensure car_id and car_name remain synchronized
    if meta['car_id'] and not meta['car_name']:
        meta['car_name'] = meta['car_id']
    elif meta['car_name'] and not meta['car_id']:
        meta['car_id'] = meta['car_name']
    return meta


def _metadata_columns(conn, tables, names=('metadata', 'session', 'SessionInfo')):
    """Column map for the named tables (HOST replacement of the LAB schema inspector)."""
    columns = {}
    for name in names:
        if name in tables:
            columns[name] = [{'name': r[0]} for r in conn.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema='main' AND table_name=? ORDER BY ordinal_position", [name]).fetchall()]
    return columns


def _valid_hz(hz):
    if isinstance(hz, bool) or not isinstance(hz, (int, float)) or not math.isfinite(hz):
        return None
    if int(hz) != hz or not 1 <= int(hz) <= 10000:
        return None
    return int(hz)


def _read_single_channel(conn, tables, candidates, expected_units):
    for name in candidates:
        if name not in tables:
            continue
        meta = conn.execute(
            'SELECT frequency, unit FROM channelsList WHERE channelName=? LIMIT 2', [name]
        ).fetchall()
        if len(meta) != 1:
            return name, 'metadata', None, None, None
        hz = _valid_hz(meta[0][0])
        unit = meta[0][1].strip() if isinstance(meta[0][1], str) else None
        if hz is None or unit not in expected_units:
            return name, 'metadata', None, None, None
        values, problem = _fetch_values(conn, name, MAX_SAMPLES)
        if problem:
            return name, problem, hz, unit, None
        return name, 'ok', hz, unit, values
    return None, 'absent', None, None, None


def _read_lap_events_and_times(conn, tables, table_columns):
    lap_events = []
    lap_times = []
    if 'Lap' in tables and 'Lap' in table_columns:
        cols = [c['name'] for c in table_columns['Lap']]
        try:
            if len(cols) >= 2:
                c_ts, c_val = cols[0], cols[1]
                rows = conn.execute(
                    f'SELECT {sql_name(c_ts)}, {sql_name(c_val)} FROM "Lap" ORDER BY rowid LIMIT 1000'
                ).fetchall()
                for ts, val in rows:
                    if (not isinstance(ts, bool) and isinstance(ts, (int, float)) and math.isfinite(ts)
                            and not isinstance(val, bool) and isinstance(val, (int, float)) and math.isfinite(val)
                            and val >= 0 and float(val).is_integer()):
                        lap_events.append((float(ts), int(round(val))))
        except Exception:
            lap_events = []

    if 'Lap Time' in tables and 'Lap Time' in table_columns:
        cols = [c['name'] for c in table_columns['Lap Time']]
        try:
            if len(cols) >= 2:
                rows = conn.execute(
                    f'SELECT {sql_name(cols[0])}, {sql_name(cols[1])} FROM "Lap Time" ORDER BY rowid LIMIT 1000'
                ).fetchall()
                for ts, val in rows:
                    if all(not isinstance(v, bool) and isinstance(v, (int, float))
                           and math.isfinite(v) for v in (ts, val)) and val > 0:
                        lap_times.append((float(ts), float(val)))
        except Exception:
            lap_times = []
    return lap_events, lap_times


def _longest_monotonic_distance_window(pts):
    """Return the longest contiguous slice where time strictly increases and distance never decreases."""
    if len(pts) < 2:
        return []
    best = []
    cur = [pts[0]]
    for p in pts[1:]:
        prev = cur[-1]
        if p[0] > prev[0] and p[2] >= prev[2]:
            cur.append(p)
        else:
            if len(cur) > len(best) and (cur[-1][2] - cur[0][2]) > (best[-1][2] - best[0][2] if len(best) >= 2 else -1.0):
                best = cur
            cur = [p]
    if len(cur) > len(best) and (cur[-1][2] - cur[0][2]) > (best[-1][2] - best[0][2] if len(best) >= 2 else -1.0):
        best = cur
    return best


def _speed_at_sample_time(trace, time_s):
    """Speed of the real sample at exactly this time; None if absent (never interpolated)."""
    for s in trace.samples:
        if abs(s.time_s - time_s) <= 1e-6:
            return round(s.speed_mps, 3)
    return None


def _classify_brake_event(trace, ev):
    """Classify detected brake event into dynamic, standstill, or undetermined without dropping events."""
    start_v = _speed_at_sample_time(trace, ev.start_s)
    min_v = getattr(ev, 'minimum_speed_mps', None)
    start_m = getattr(ev, 'start_m', None)
    end_m = getattr(ev, 'end_m', None)
    if start_m is None or end_m is None or min_v is None:
        return 'undetermined'
    delta_m = end_m - start_m
    # Standstill: negligible movement (<= 1.0 m) and low speed (< 1.5 m/s)
    if (start_v is None or start_v < 1.5) and min_v < 1.5 and delta_m <= 1.0:
        return 'standstill'
    # Dynamic: verified displacement (> 1.0 m) or noticeable speed (>= 1.5 m/s)
    if delta_m > 1.0 or min_v >= 1.5 or (start_v is not None and start_v >= 1.5):
        return 'dynamic'
    return 'undetermined'


def _serialize_trace_analysis(trace, lap_number, label_kind, recorded_lap_time_s=None, extra_warnings=()):
    overview = summarize_driving(trace, contract_verified=True)
    report = analyze_driving(trace, contract_verified=True)
    lap_sum = analyze_lap(trace)
    warning_codes = list(dict.fromkeys([*overview.warning_codes, *extra_warnings]))
    avg_speed_mps = (
        sum(s.speed_mps for s in trace.samples) / len(trace.samples)
        if trace.samples else 0.0
    )
    overview_dict = {
        'status': 'ready',
        'sample_count': overview.sample_count,
        'covered_duration_s': round(overview.covered_duration_s, 4),
        'brake_events': overview.brake_events,
        'acceleration_events': overview.acceleration_events,
        'observed_coasting_s': round(overview.observed_coasting_s, 4),
        'observed_coasting_share': (
            round(overview.observed_coasting_share, 4)
            if overview.observed_coasting_share is not None else None
        ),
        'observed_overlap_s': round(overview.observed_pedal_overlap_s, 4),
        'observed_pedal_overlap_s': round(overview.observed_pedal_overlap_s, 4),
        'complete_lap_verified': trace.complete_lap_verified,
        'warning_codes': warning_codes,
    }
    return {
        'lap_number': lap_number,
        'segment_kind': label_kind,
        'boundary_source': label_kind,
        'complete_lap_verified': trace.complete_lap_verified,
        'recorded_lap_time_s': recorded_lap_time_s,
        'sample_count': overview.sample_count,
        'covered_duration_s': round(overview.covered_duration_s, 4),
        'sampled_span_s': round(report.sampled_span_s, 4),
        'distance_span_m': round(report.distance_span_m, 2),
        'start_distance_m': round(trace.samples[0].distance_m, 2),
        'end_distance_m': round(trace.samples[-1].distance_m, 2),
        'minimum_speed_mps': round(lap_sum.minimum_speed_mps, 3),
        'maximum_speed_mps': round(lap_sum.maximum_speed_mps, 3),
        'average_speed_mps': round(avg_speed_mps, 3),
        'braking_time_share_0_1': round(lap_sum.braking_time_share_0_1, 4),
        'brake_events_count': overview.brake_events,
        'acceleration_events_count': overview.acceleration_events,
        'observed_coasting_s': round(overview.observed_coasting_s, 4),
        'observed_coasting_share': round(overview.observed_coasting_share, 4) if overview.observed_coasting_share is not None else None,
        'observed_pedal_overlap_s': round(overview.observed_pedal_overlap_s, 4),
        'warning_codes': warning_codes,
        'overview': overview_dict,
        'brake_events': [
            {
                'start_s': round(ev.start_s, 3),
                'end_s': round(ev.end_s, 3),
                'start_m': round(ev.start_m, 1),
                'end_m': round(ev.end_m, 1),
                'peak_brake': round(ev.peak_brake_0_1, 4),
                'peak_brake_0_1': round(ev.peak_brake_0_1, 4),
                'minimum_speed_mps': round(ev.minimum_speed_mps, 3),
                'start_speed_mps': _speed_at_sample_time(trace, ev.start_s),
                'end_speed_mps': _speed_at_sample_time(trace, ev.end_s),
                'event_class': _classify_brake_event(trace, ev),
                'release_after_peak_s': round(ev.release_after_peak_s, 3) if ev.release_after_peak_s is not None else None,
                'pedal_overlap_s': round(ev.pedal_overlap_s, 3),
                'throttle_reapplication_delay_s': round(ev.throttle_reapplication_delay_s, 3) if ev.throttle_reapplication_delay_s is not None else None,
            }
            for ev in report.brake_events
        ],
        'acceleration_events': [
            {
                'start_s': round(ev.start_s, 3),
                'end_s': round(ev.end_s, 3),
                'start_m': round(ev.start_m, 1),
                'end_m': round(ev.end_m, 1),
                'peak_throttle': round(ev.peak_throttle_0_1, 4),
                'peak_throttle_0_1': round(ev.peak_throttle_0_1, 4),
                'start_speed_mps': _speed_at_sample_time(trace, ev.start_s),
                'end_speed_mps': _speed_at_sample_time(trace, ev.end_s),
                'speed_change_mps': round(ev.speed_change_mps, 3),
            }
            for ev in report.acceleration_events
        ],
        'samples': [
            [
                round(s.time_s, 5),
                round(s.distance_m, 3),
                round(s.speed_mps, 4),
                round(s.brake_0_1, 4),
                round(s.throttle_0_1, 4),
            ]
            for s in trace.samples
        ],
    }


LEVEL_INCREASE_TOLERANCE = 0.05   # L or %: any larger rise inside a lap is a refuel/recharge


def _lap_resource_use(resource, ticks, tick_index, gps_span, period):
    """Level at the lap start minus level at its end, only over one continuous verified lap.

    Returns (value, 'ok') or (None, reason): the channel reason, 'not_alignable',
    'gap' (missing ticks), 'level_increase' (refuel or recharge) or 'no_decrease'.
    """
    values, status = resource
    if values is None:
        return None, status
    a, b = (tick_index.get(t) for t in gps_span) if gps_span else (None, None)
    if a is None or b is None or b <= a:
        return None, 'not_alignable'
    if any(t1 - t0 > 1.5 * period for t0, t1 in zip(ticks[a:b], ticks[a + 1:b + 1])):
        return None, 'gap'
    lap = values[a:b + 1]
    if any(after - before > LEVEL_INCREASE_TOLERANCE for before, after in zip(lap, lap[1:])):
        return None, 'level_increase'
    used = lap[0] - lap[-1]
    return (round(used, 4), 'ok') if used > 0 else (None, 'no_decrease')


def _build_driving_analysis(conn, tables, raw_core_values, core_too_long=False):
    # HOST: column map straight from information_schema (LAB used telemetry_readiness_v06).
    table_columns = _metadata_columns(conn, tables, ('metadata', 'session', 'SessionInfo', 'Lap', 'Lap Time'))

    catalog_rows = conn.execute(
        'SELECT channelName, frequency, unit FROM channelsList ORDER BY rowid LIMIT 256'
    ).fetchall()
    available_channels = []
    for ch_name, ch_hz, ch_unit in catalog_rows:
        hz_val = _valid_hz(ch_hz)
        if isinstance(ch_name, str) and ch_name in tables and hz_val is not None and isinstance(ch_unit, str):
            available_channels.append({'name': ch_name, 'hz': hz_val, 'unit': ch_unit.strip()})

    schema_summary = {
        'table_count': len(tables),
        'channel_count': len(available_channels),
    }
    session_meta = _extract_session_metadata(conn, tables, table_columns)
    # RE-VIS-03: native channel catalogue already read above (name/rate/unit only, no values).
    session_meta['channel_catalog'] = [dict(ch) for ch in available_channels]

    def _unavailable(reason_code, detail_code, **extra):
        out = {
            'status': 'unavailable',
            'reason_code': reason_code,
            'detail_code': detail_code,
            'contract_verified': False,
            'boundaries_verified': False,
            'distance_origin_verified': False,
            'schema_summary': schema_summary,
            'session_metadata': session_meta,
            'laps': [],
            'rejected_segments': [],
            'complete_lap_count': 0,
            'partial_segment_count': 0,
            'consistency': {'status': 'unavailable', 'reason_code': 'clock_or_units_unverified'},
        }
        out.update(extra)
        return out

    if any(name not in raw_core_values for name, _ in CHANNELS):
        return _unavailable('clock_or_units_unverified',
                            'recording_too_long' if core_too_long else 'core_channel_missing_or_invalid')

    dist_name, dist_status, dist_hz, dist_unit, dist_raw = _read_single_channel(
        conn, tables, DISTANCE_CANDIDATES, ('m',)
    )
    if dist_status != 'ok' or dist_raw is None:
        detail = 'distance_channel_absent' if dist_status == 'absent' else f'distance_{dist_status}'
        return _unavailable('clock_or_units_unverified', detail)

    dist_values = []
    for v in dist_raw:
        if -_FLOAT_EPS <= v < 0.0:
            v = 0.0
        if v < 0.0:
            return _unavailable('clock_or_units_unverified', 'distance_invalid_values')
        dist_values.append(v)

    time_name, time_status, time_hz, time_unit, time_raw = _read_single_channel(
        conn, tables, TIME_CANDIDATES, ('s', 'sec')
    )
    if time_status != 'ok' or time_raw is None or len(time_raw) < 2:
        detail = 'time_reference_absent' if time_status == 'absent' else f'time_{time_status}'
        return _unavailable('clock_or_units_unverified', detail)

    if any(b < a - 1e-6 for a, b in zip(time_raw, time_raw[1:])) or time_raw[-1] <= time_raw[0]:
        return _unavailable('clock_or_units_unverified', 'time_nonmonotonic')

    speed_hz, _, speed_values = raw_core_values['Ground Speed']
    brake_hz, _, brake_values = raw_core_values['Brake Pos']
    throttle_hz, _, throttle_values = raw_core_values['Throttle Pos']

    all_rates = (speed_hz, brake_hz, throttle_hz, dist_hz, time_hz)
    all_counts = (len(speed_values), len(brake_values), len(throttle_values), len(dist_values), len(time_raw))
    durations = [(cnt - 1) / hz for cnt, hz in zip(all_counts, all_rates)]
    max_dur_tolerance = max(2.0 / min(all_rates), 0.25)
    if max(durations) - min(durations) > max_dur_tolerance:
        return _unavailable('clock_or_units_unverified', 'channel_duration_mismatch')

    gps_span_s = time_raw[-1] - time_raw[0]
    expected_time_span_s = (len(time_raw) - 1) / time_hz
    if abs(gps_span_s - expected_time_span_s) > max(2.0 / time_hz, 0.25, 0.03 * expected_time_span_s):
        return _unavailable('clock_or_units_unverified', 'clock_rate_inconsistent')

    grid_hz = math.gcd(speed_hz, math.gcd(brake_hz, math.gcd(throttle_hz, math.gcd(dist_hz, time_hz))))
    if grid_hz < 5:
        return _unavailable('clock_or_units_unverified', 'non_harmonic_frequencies')

    s_v = speed_hz // grid_hz
    s_b = brake_hz // grid_hz
    s_a = throttle_hz // grid_hz
    s_d = dist_hz // grid_hz
    s_t = time_hz // grid_hz

    common_count = min(
        1 + (len(speed_values) - 1) // s_v,
        1 + (len(brake_values) - 1) // s_b,
        1 + (len(throttle_values) - 1) // s_a,
        1 + (len(dist_values) - 1) // s_d,
        1 + (len(time_raw) - 1) // s_t,
    )
    if common_count < 2:
        return _unavailable('clock_or_units_unverified', 'insufficient_aligned_samples')

    t0 = time_raw[0]
    aligned = []
    for m in range(common_count):
        raw_t = time_raw[m * s_t]
        rel_t = round(raw_t - t0, 6)
        if aligned and rel_t <= aligned[-1][1]:
            return _unavailable('clock_or_units_unverified', 'time_nonmonotonic')
        d_m = dist_values[m * s_d]
        v_mps = speed_values[m * s_v] / 3.6
        b_01 = brake_values[m * s_b] / 100.0
        a_01 = throttle_values[m * s_a] / 100.0
        aligned.append((raw_t, rel_t, d_m, v_mps, b_01, a_01))

    def aligned_resource(name, unit, high):
        """STRATEGY-RELIABILITY-02: a level channel on the same aligned ticks, or (None, reason)."""
        _, status, hz, _, raw = _read_single_channel(conn, tables, (name,), (unit,))
        if status != 'ok':
            return None, status      # absent | metadata (unit/rate not declared as expected) | ...
        step = hz // grid_hz if hz % grid_hz == 0 else 0
        if (not step or 1 + (len(raw) - 1) // step < common_count
                or abs((len(raw) - 1) / hz - (len(time_raw) - 1) / time_hz) > max_dur_tolerance):
            return None, 'not_alignable'
        values = [raw[m * step] for m in range(common_count)]
        if any(v < 0.0 or v > high for v in values):
            return None, 'invalid_values'
        return values, 'ok'

    resources = {'fuel': aligned_resource('Fuel Level', 'L', 1000.0),
                 'energy': aligned_resource('Virtual Energy', '%', 100.0)}

    lap_events, lap_times = _read_lap_events_and_times(conn, tables, table_columns)

    # D1: resolve ONE event clock for the recording. The first Lap entry is a
    # state snapshot at recording start, not evidence of a start/finish crossing.
    from bisect import bisect_left
    period = 1.0 / grid_hz
    tick = 1.0 / time_hz
    origins = []
    for offset in dict.fromkeys((0.0, t0)):
        stamps = [ts + offset for ts, _ in lap_events]
        if stamps and all(time_raw[0] - tick <= t <= time_raw[-1] + tick for t in stamps):
            origins.append(offset)
    anchored = [offset for offset in origins if abs(lap_events[0][0] + offset - t0) <= tick]
    if len(anchored) == 1:
        origins = anchored
    clock_verified = len(origins) == 1 and all(b[0] > a[0] for a, b in zip(lap_events, lap_events[1:]))
    event_offset = origins[0] if clock_verified else None
    raw_ticks = [p[0] for p in aligned]
    event_indices = []
    boundary_events = {}
    duplicate_numbers = {n for _, n in lap_events if sum(v == n for _, v in lap_events) > 1}
    wrap_indices = [m for m in range(1, len(aligned)) if aligned[m][2] < aligned[m-1][2]]
    if clock_verified:
        for ts, number in lap_events:
            stamp = ts + event_offset
            k = bisect_left(raw_ticks, stamp)
            choices = {max(0, k-1), min(len(aligned)-1, k)}
            best = min(choices, key=lambda i: abs(raw_ticks[i] - stamp))
            # A distance reset can refine an event only within its sampling uncertainty.
            nearby = [w for w in choices if w in wrap_indices and abs(raw_ticks[w]-stamp) <= period]
            if len(nearby) == 1:
                best = nearby[0]
            if abs(raw_ticks[best] - stamp) <= period:
                if best in boundary_events:
                    clock_verified = False
                boundary_events[best] = (stamp, number)
                event_indices.append((best, number))
    if not clock_verified:
        boundary_events.clear()
        event_indices.clear()
    cut_map = {0: None, len(aligned): None}
    for idx, number in event_indices:
        cut_map[idx] = number
    cuts = sorted(cut_map)
    verified_crossings = {idx for idx, _ in event_indices if idx > 0}
    event_boundary_indices = set(verified_crossings)

    def recorded_time(end_event):
        if end_event is None or event_offset is None:
            return None
        matches = [value for ts, value in lap_times
                   if abs(ts + event_offset - end_event[0]) <= tick]
        return matches[0] if len(matches) == 1 else None

    car_label = session_meta['car_id'] or 'LMU_VEHICLE_UNSPECIFIED'
    circuit_label = session_meta['circuit_id'] or 'LMU_CIRCUIT_UNSPECIFIED'

    candidate_laps = []
    rejected_segments = []

    for seg_idx, (start_i, end_i) in enumerate(zip(cuts[:-1], cuts[1:])):
        seg = aligned[start_i:end_i]
        if len(seg) < 2:
            continue
        lap_no = cut_map.get(start_i)
        if lap_no is None:
            lap_no = seg_idx

        reversals = sum(1 for a, b in zip(seg, seg[1:]) if b[2] < a[2])
        start_event = boundary_events.get(start_i)
        end_event = boundary_events.get(end_i)
        # At the last sample a closing event can verify the preceding interval;
        # the final singleton is not itself a new complete lap.
        has_verified_start = start_i in verified_crossings
        has_verified_end = end_i in verified_crossings
        dist_span = seg[-1][2] - seg[0][2]
        has_time_gap = any(abs((b[1] - a[1]) - period) > 2 * tick for a, b in zip(seg, seg[1:]))
        consecutive = (start_event is not None and end_event is not None
                       and end_event[1] == start_event[1] + 1
                       and start_event[1] not in duplicate_numbers
                       and end_event[1] not in duplicate_numbers)
        rec_time = recorded_time(end_event)
        duration_agrees = (rec_time is None or (consecutive and
                           abs(rec_time - (end_event[0]-start_event[0])) <= period))
        # D1: VERIFIED needs both crossings from consecutive LMU Lap events, uninterrupted
        # distance and time, AND the official Lap Time of that lap agreeing with the GPS
        # interval. A Lap Dist drop alone is only a plausible boundary, never a verified one.
        is_complete = (has_verified_start and has_verified_end and consecutive
                       and rec_time is not None and duration_agrees
                       and reversals == 0 and not has_time_gap and dist_span > 0)
        contradictory = ((bool(lap_events) and not clock_verified) or reversals > 0 or has_time_gap
                         or not duration_agrees
                         or any(e is not None and e[1] in duplicate_numbers for e in (start_event, end_event)))
        if is_complete:
            status = 'verified'
        elif contradictory:
            status = 'ambiguous'
        elif has_verified_start and has_verified_end and consecutive:
            status = 'plausible'      # bounded by crossings, but no official lap time
        else:
            status = 'not_eligible'   # partial segment: a crossing is missing

        if reversals == 0 and dist_span > 0.0:
            t_base = seg[0][0]
            samples = tuple(
                Sample(
                    time_s=round(p[0] - t_base, 6),
                    distance_m=p[2],
                    speed_mps=p[3],
                    brake_0_1=p[4],
                    throttle_0_1=p[5],
                )
                for p in seg
            )
            try:
                trace = LapTrace(car_label, circuit_label, samples, is_complete)
                validate_trace(trace)
                candidate_laps.append({
                    'trace': trace,
                    'lap_number': lap_no,
                    'segment_kind': 'complete_lap' if is_complete else 'partial_lap',
                    'extra_warnings': (),
                    'gps_span': (seg[0][0], seg[-1][0]),
                    'verification_status': status,
                    'recorded_time': rec_time if is_complete else None,
                    'boundary_times': (start_event[0], end_event[0]) if consecutive else None,
                })
            except ValueError:
                rejected_segments.append({'segment_index': seg_idx, 'reason_code': 'trace_validation_failed'})
        else:
            # Partial or non-monotonic segment: never promote to complete lap.
            if reversals > 0:
                window = _longest_monotonic_distance_window(seg)
                win_span = (window[-1][2] - window[0][2]) if len(window) >= 2 else 0.0
                win_dur = (window[-1][0] - window[0][0]) if len(window) >= 2 else 0.0
                if len(window) >= 2 and win_span > 0.0 and win_dur > 0.0:
                    t_base = window[0][0]
                    samples = tuple(
                        Sample(
                            time_s=round(p[0] - t_base, 6),
                            distance_m=p[2],
                            speed_mps=p[3],
                            brake_0_1=p[4],
                            throttle_0_1=p[5],
                        )
                        for p in window
                    )
                    try:
                        trace = LapTrace(car_label, circuit_label, samples, False)
                        validate_trace(trace)
                        candidate_laps.append({
                            'trace': trace,
                            'lap_number': lap_no,
                            'segment_kind': 'partial_monotonic_window',
                            'extra_warnings': ('distance_reversals_excluded',),
                            'gps_span': (window[0][0], window[-1][0]),
                            'verification_status': 'ambiguous',
                        })
                        continue
                    except ValueError:
                        pass
                rejected_segments.append({
                    'segment_index': seg_idx,
                    'reason_code': 'distance_nonmonotonic',
                    'reversals': reversals,
                })
            else:
                rejected_segments.append({
                    'segment_index': seg_idx,
                    'reason_code': 'no_distance_progress',
                    'distance_span_m': round(max(0.0, dist_span), 2),
                })

    if not candidate_laps:
        primary_reason = (
            rejected_segments[0]['reason_code']
            if rejected_segments else 'no_distance_progress'
        )
        return _unavailable(
            'clock_or_units_unverified',
            primary_reason,
            contract_verified=True,
            rejected_segments=rejected_segments,
            lap_event_count=len(lap_events),
            recorded_lap_times_count=len(lap_times),
        )

    serialized_laps = []
    complete_traces = []
    tick_index = {t: m for m, t in enumerate(raw_ticks)}   # aligned tick -> sample index
    other_kept = 0
    for item in candidate_laps:
        tr_obj = item['trace']
        # D1: every verified lap is kept; only non-verified segments are capped
        # (total samples are already bounded by MAX_SAMPLES).
        if not tr_obj.complete_lap_verified:
            if other_kept >= _MAX_SERIALIZED_LAPS:
                continue
            other_kept += 1
        rec_time = item.get('recorded_time')
        if tr_obj.complete_lap_verified:
            complete_traces.append(tr_obj)
        serialized_laps.append(
            _serialize_trace_analysis(
                tr_obj,
                item['lap_number'],
                item['segment_kind'],
                recorded_lap_time_s=rec_time,
                extra_warnings=item['extra_warnings'],
            )
        )
        serialized_laps[-1]['verification_status'] = item.get('verification_status', 'not_eligible')
        serialized_laps[-1]['boundary_times'] = item.get('boundary_times')
        gps_span = item.get('gps_span')
        # D1: deterministic id from the measured GPS Time of the segment (integer ms), its kind
        # and its number; the catalog prefixes the file SHA-256, so it is unique across files.
        span_ms = ('-'.join(str(int(round(t * 1000))) for t in gps_span) if gps_span else 'nogps')
        serialized_laps[-1]['lap_uid'] = f"{item['segment_kind']}:{item['lap_number']}:{span_ms}"
        # Provenance of the lap duration shown: official LMU Lap Time, or measured GPS span only.
        serialized_laps[-1]['time_source'] = 'lmu_lap_time' if rec_time is not None else 'gps_time'
        if gps_span:
            # Measured GPS Time of the first/last aligned sample of the segment.
            serialized_laps[-1]['gps_start_s'] = round(gps_span[0], 6)
            serialized_laps[-1]['gps_end_s'] = round(gps_span[1], 6)
        verified = tr_obj.complete_lap_verified and item.get('verification_status') == 'verified'
        for key, unit in (('fuel', 'l'), ('energy', 'pct')):
            used, status = (_lap_resource_use(resources[key], raw_ticks, tick_index, gps_span, period)
                            if verified else (None, 'lap_not_verified'))
            serialized_laps[-1][f'{key}_used_{unit}'] = used
            serialized_laps[-1][f'{key}_status'] = status

    # Multi-lap consistency analysis when >= 2 complete verified laps exist
    if len(complete_traces) >= 2:
        # PRACTICE-COACH-01: the engine compares at most 12 laps (the most recent are used, and said so), and lap
        # starts can only agree to within one aligned sample: at race speed one 10 Hz step is ~6-8 m, so the
        # synthetic 3 m / 10 m tolerances refused every real recording. The tolerance is that measured step.
        used = complete_traces[-12:]
        step_m = max(t.samples[1].distance_m - t.samples[0].distance_m for t in used)
        policy = ConsistencyPolicy(max_start_offset_difference_m=max(3.0, step_m + 1.0),
                                   max_lap_span_difference_m=max(10.0, 2 * step_m + 2.0))
        try:
            cons_overview = summarize_braking_consistency(
                used,
                contract_verified=True,
                boundaries_verified=True,
                distance_origin_verified=True,
                consistency_policy=policy,
            )
            cons_report = analyze_lap_consistency(
                used,
                contract_verified=True,
                boundaries_verified=True,
                distance_origin_verified=True,
                consistency_policy=policy,
            )
            lap_cmp = compare_laps(used[0], used[1])
            consistency_payload = {
                'status': 'ready',
                'lap_count': cons_overview.lap_count,
                'laps_available': len(complete_traces), 'laps_used': len(used), 'laps_selection': 'most_recent',
                'distance_resolution_m': round(step_m, 2),     # CALCULATED: one aligned sample at the line
                'observed_span_min_s': round(cons_report.observed_span_min_s, 4),
                'observed_span_max_s': round(cons_report.observed_span_max_s, 4),
                'observed_span_spread_s': round(cons_overview.observed_span_spread_s, 4),
                'distance_span_spread_m': round(cons_report.distance_span_spread_m, 2),
                'comparable_braking_zones': cons_overview.comparable_braking_zones,
                'unmatched_reference_braking_zones': cons_overview.unmatched_reference_braking_zones,
                'greatest_brake_start_spread_m': (
                    round(cons_overview.greatest_brake_start_spread_m, 3)
                    if cons_overview.greatest_brake_start_spread_m is not None else None
                ),
                'candidate_minus_reference_s': round(lap_cmp.candidate_minus_reference_s, 4),
                'lap_delta': {
                    'candidate_minus_reference_s': round(lap_cmp.candidate_minus_reference_s, 4),
                },
                'warning_codes': list(cons_overview.warning_codes),
                'matched_zones': [
                    {
                        'reference_event_index': z.reference_event_index,
                        'reference_start_m': round(z.reference_start_m, 1),
                        'start_distance_spread_m': round(z.start_distance_spread_m, 2),
                        'peak_brake_spread_0_1': round(z.peak_brake_spread_0_1, 4),
                        'minimum_speed_spread_mps': round(z.minimum_speed_spread_mps, 3),
                        'release_duration_spread_s': (
                            round(z.release_duration_spread_s, 3)
                            if z.release_duration_spread_s is not None else None
                        ),
                        'throttle_delay_spread_s': (
                            round(z.throttle_delay_spread_s, 3)
                            if z.throttle_delay_spread_s is not None else None
                        ),
                    }
                    for z in cons_report.matched_braking_zones
                ],
            }
            boundaries_verified = True
            distance_origin_verified = True
        except ValueError:
            consistency_payload = {
                'status': 'unavailable',
                'reason_code': 'lap_boundaries_unverified',
                'detail_code': 'laps_not_comparable',
            }
            boundaries_verified = False
            distance_origin_verified = False
    else:
        consistency_payload = {
            'status': 'unavailable',
            'reason_code': 'lap_boundaries_unverified',
            'detail_code': 'single_or_partial_lap_only',
        }
        boundaries_verified = len(complete_traces) == 1
        distance_origin_verified = len(complete_traces) == 1

    return {
        'status': 'ready',
        'reason_code': 'verified_trace_ready',
        'detail_code': 'complete_laps_verified' if complete_traces else 'partial_trace_only',
        'contract_verified': True,
        'boundaries_verified': boundaries_verified,
        'distance_origin_verified': distance_origin_verified,
        'alignment_grid_hz': grid_hz,
        'event_clock': ('gps' if event_offset == 0 else 'relative') if clock_verified else 'ambiguous',
        'distance_negative_steps': len(wrap_indices),
        'distance_channel': dist_name,
        'time_channel': time_name,
        'lap_event_count': len(lap_events),
        'recorded_lap_times_count': len(lap_times),
        'schema_summary': schema_summary,
        'session_metadata': session_meta,
        'complete_lap_count': len(complete_traces),
        'partial_segment_count': len(serialized_laps) - len(complete_traces),
        'omitted_segment_count': len(candidate_laps) - len(serialized_laps),   # non-verified only
        'laps': serialized_laps,
        'rejected_segments': rejected_segments,
        'consistency': consistency_payload,
    }


# ---------------------------------------------------------------------------
# DATA-02D: temporal contract for the synchronized viewer.
#
# Three time bases are distinguished and never mixed silently:
#   * 'measured'      -> the value carries its own timestamp (GPS Time itself,
#                        event tables with a ``ts`` column on the same clock).
#   * 'reconstructed' -> continuous channel without per-sample timestamps. Its
#                        sample k is assigned the MEASURED reference tick
#                        k * (ref_hz / hz). Valid only if the rate divides the
#                        reference rate and durations agree within one own
#                        sample period. Phase inside that period is unproven,
#                        so ``phase_uncertainty_s = 1 / hz`` is exported.
#   * 'not_alignable' -> anything else; the viewer must not place it on the
#                        common axis (fallback index plots remain available).
# No value is interpolated, resampled or extrapolated here.
# ---------------------------------------------------------------------------
TIMELINE_REFERENCE = 'GPS Time'
TIMELINE_CHANNELS = (
    # (channel, declared unit, domain kind, plotted)
    ('Ground Speed', 'km/h', 'non_negative', True),
    ('Throttle Pos', '%', 'pedal', True),
    ('Brake Pos', '%', 'pedal', True),
    ('Engine RPM', 'RPM', 'non_negative', True),
    ('Steering Pos', '%', 'signed_percent', True),
    ('Lap Dist', 'm', 'non_negative', False),
)
TIMELINE_EVENTS = (('Gear', 'gear'),)
# PERF-03: 2 h at 100 Hz. 120 000 (20 min) cut every long run (a 38 min Portimão stint: 226 480 ticks) to the
# unsynced view and left positions without time (no 3D cursor, playback or ghost). Longer: 'reference_limit'.
MAX_TIMELINE_SAMPLES = 720_000
_REF_STEP_TOLERANCE = 0.05  # fraction of one reference period
_TIMELINE_DECIMALS = {'km/h': 3, '%': 3, 'RPM': 1, 'm': 2}


def _timeline_domain_ok(values, kind):
    out = array('d')
    for v in values:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            return None
        val = float(v)
        if kind in ('non_negative', 'pedal') and -_FLOAT_EPS <= val < 0.0:
            val = 0.0
        if kind == 'pedal' and 100.0 < val <= 100.0 + _FLOAT_EPS:
            val = 100.0
        if kind in ('non_negative', 'pedal') and val < 0.0:
            return None
        if kind == 'pedal' and val > 100.0:
            return None
        if kind == 'signed_percent' and not -100.0 - _FLOAT_EPS <= val <= 100.0 + _FLOAT_EPS:
            return None
        out.append(val)
    return out


def _catalog_entry(conn, name):
    rows = conn.execute(
        'SELECT frequency, unit FROM channelsList WHERE channelName=? LIMIT 2', [name]
    ).fetchall()
    if len(rows) != 1:
        return None, None
    unit = rows[0][1].strip() if isinstance(rows[0][1], str) else None
    return _valid_hz(rows[0][0]), unit


def _build_timeline(conn, tables, min_thin=1):
    """Return the temporal contract payload. Never raises for data problems."""
    out = {
        'status': 'unavailable',
        'reason_code': None,
        'reference': None,
        'channels': [],
        'events': [],
    }
    ref = TIMELINE_REFERENCE
    if ref not in tables:
        out['reason_code'] = 'reference_absent'
        return out
    ref_hz, ref_unit = _catalog_entry(conn, ref)
    if ref_hz is None or ref_unit not in ('s', 'sec'):
        out['reason_code'] = 'reference_metadata'
        return out
    ref_t, problem = _fetch_values(conn, ref, MAX_SAMPLES)
    if problem == 'limit':
        out['reason_code'] = 'reference_limit'
        return out
    if problem or len(ref_t) < 2:
        out['reason_code'] = 'reference_invalid_values'
        return out
    # LONG-READ-01: above MAX_TIMELINE_SAMPLES every `thin`-th MEASURED sample is kept with its MEASURED tick
    # (no interpolation); the window gets at most 2 h worth of samples and is told the factor.
    thin = max(min_thin, math.ceil(len(ref_t) / MAX_TIMELINE_SAMPLES))
    step = 1.0 / ref_hz
    tol = step * _REF_STEP_TOLERANCE
    irregular = [i for i, (a, b) in enumerate(zip(ref_t, ref_t[1:])) if abs((b - a) - step) > tol]
    max_dev = max(abs((b - a) - step) for a, b in zip(ref_t, ref_t[1:]))
    reference = {
        'name': ref,
        'unit': 's',
        'hz': ref_hz,
        'count': len(ref_t),
        't0': ref_t[0],
        't_end': ref_t[-1],
        'duration_s': round(ref_t[-1] - ref_t[0], 6),
        'max_step_deviation_s': max_dev,
        'quality': clock_quality(ref_t, ref_hz),
        'irregular_steps': len(irregular),
        'first_irregular_index': irregular[0] if irregular else None,
        'time_basis': 'measured',
        'continuity': 'continuous' if not irregular else 'discontinuous',
    }
    if thin > 1:
        reference['decimated_by'] = thin
    out['reference'] = reference
    if irregular:
        # A uniform-rate reconstruction would place samples at wrong instants.
        out['reason_code'] = 'reference_discontinuous'
        for name, unit, _kind, plotted in TIMELINE_CHANNELS:
            out['channels'].append({
                'name': name, 'unit': unit, 'plotted': plotted,
                'status': 'not_alignable', 'reason_code': 'reference_discontinuous',
            })
        out['events'] = _timeline_events(conn, tables, ref_t, step)
        return out

    ref_duration = (len(ref_t) - 1) / ref_hz
    for name, unit, kind, plotted in TIMELINE_CHANNELS:
        entry = {'name': name, 'unit': unit, 'plotted': plotted}
        out['channels'].append(entry)
        if name not in tables:
            entry.update(status='not_alignable', reason_code='absent')
            continue
        hz, declared_unit = _catalog_entry(conn, name)
        if hz is None or declared_unit != unit:
            entry.update(status='not_alignable', reason_code='metadata')
            continue
        entry['hz'] = hz
        if ref_hz % hz != 0:
            entry.update(status='not_alignable', reason_code='non_harmonic_rate')
            continue
        vals, problem = _fetch_values(conn, name, MAX_SAMPLES)
        if problem in ('limit', 'empty'):
            entry.update(status='not_alignable', reason_code=problem)
            continue
        values = None if problem else _timeline_domain_ok(vals, kind)
        if values is None:
            entry.update(status='not_alignable', reason_code='invalid_values')
            continue
        duration = (len(values) - 1) / hz
        entry['duration_s'] = round(duration, 6)
        if abs(duration - ref_duration) > 1.0 / hz + 1e-9:
            entry.update(status='not_alignable', reason_code='duration_mismatch')
            continue
        stride = ref_hz // hz
        usable = min(len(values), 1 + (len(ref_t) - 1) // stride)
        kept = range(0, usable, thin)
        decimals = _TIMELINE_DECIMALS.get(unit, 3)
        entry.update(
            status='reconstructed',
            reason_code=None,
            time_basis='reference_tick_by_rate',
            phase_uncertainty_s=round(1.0 / hz, 6),
            stride=stride,
            count=len(kept),
            dropped_tail_samples=len(values) - usable,
            # Measured reference tick for each sample: no invented timestamps.
            times=[round(ref_t[k * stride], 6) for k in kept],
            values=[round(values[k], decimals) for k in kept],
        )
        if thin > 1:
            entry['decimated_by'] = thin
    out['events'] = _timeline_events(conn, tables, ref_t, step)
    if any(c['status'] == 'reconstructed' for c in out['channels']):
        out['status'] = 'ready'
        out['reason_code'] = 'reference_continuous'
    else:
        out['reason_code'] = 'no_alignable_channels'
    return out


CONDITION_EVENTS = ('ABS', 'Brake Bias Rear', 'TCLevel', 'ABSLevel', 'Minimum Path Wetness', 'TyresCompound')
_EVENT_LIMIT = 20_000
_VALUE_COLUMNS = ('value1', 'value2', 'value3', 'value4')


def read_condition_events(conn, tables, name):
    """Read a fixed LMU event schema. Timestamps remain in the recorded event clock."""
    if name not in (*CONDITION_EVENTS, 'Lap'):
        raise ValueError('unsupported_event')
    result = {'name': name, 'source': 'DuckDB/event', 'status': 'absent', 'rows': [],
              'columns': (), 'clock': 'recorded_event', 'alignment': 'unknown'}
    if name not in tables:
        return result
    try:
        fields = {row[0] for row in conn.execute(f'DESCRIBE "{name}"').fetchall()}
        values = fields & {'value', *_VALUE_COLUMNS}
        if 'ts' not in fields or (values != {'value'} and
                                 not (name == 'TyresCompound' and values == set(_VALUE_COLUMNS))):
            return dict(result, status='incompatible')
        columns = ('value',) if 'value' in values else _VALUE_COLUMNS
        cols = ', '.join(columns)
        records = conn.execute(f'SELECT ts, {cols} FROM "{name}" ORDER BY rowid LIMIT ?',
                               [_EVENT_LIMIT + 1]).fetchall()
    except Exception:
        return dict(result, status='incompatible')
    result['columns'] = columns
    result['samples'] = len(records)
    if len(records) > _EVENT_LIMIT:
        return dict(result, status='incompatible', reason='limit')
    if not records:
        return dict(result, status='empty')

    def normalize(value):
        if isinstance(value, str):
            value = value.strip()
            return value[:60] if name == 'TyresCompound' and value else None
        if isinstance(value, (int, float, Decimal)) and math.isfinite(value):
            return int(value) if value == int(value) else float(value)
        return None

    for ts, *raw in records:
        if not isinstance(ts, (int, float, Decimal)) or not math.isfinite(ts):
            return dict(result, status='incompatible', rows=[], reason='invalid_timestamp')
        if result['rows'] and ts <= result['rows'][-1][0]:
            return dict(result, status='incompatible', rows=[], reason='non_increasing_timestamp')
        values = tuple(map(normalize, raw))
        result['rows'].append((float(ts), values[0] if len(values) == 1 else values))
    invalid = sum(sum(v is None for v in value) if isinstance(value, tuple) else value is None
                  for _, value in result['rows'])
    unknown_codes = sum(value is not None and value not in (0, 1) for _, value in result['rows']) if name == 'ABS' else 0
    return dict(result, status='unknown' if invalid or unknown_codes else 'valid',
                invalid_values=invalid, unknown_codes=unknown_codes)


def _timeline_events(conn, tables, ref_t, step):
    events = []
    for name, kind in TIMELINE_EVENTS:
        entry = {'name': name, 'kind': kind}
        events.append(entry)
        if name not in tables:
            entry.update(status='not_alignable', reason_code='absent')
            continue
        cols = [r[0] for r in conn.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema='main' AND table_name=? ORDER BY ordinal_position", [name]
        ).fetchall()]
        if cols[:2] != ['ts', 'value']:
            entry.update(status='not_alignable', reason_code='no_own_timestamp')
            continue
        rows = conn.execute(f'SELECT ts, value FROM "{name}" ORDER BY rowid LIMIT 100001').fetchall()
        if not rows or len(rows) > 100000:
            entry.update(status='not_alignable', reason_code='limit' if rows else 'empty')
            continue
        ok = all(
            not isinstance(ts, bool) and isinstance(ts, (int, float)) and math.isfinite(ts)
            and not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v)
            for ts, v in rows
        )
        if not ok:
            entry.update(status='not_alignable', reason_code='invalid_values')
            continue
        ts_list = [float(ts) for ts, _ in rows]
        if any(b < a for a, b in zip(ts_list, ts_list[1:])):
            entry.update(status='not_alignable', reason_code='time_nonmonotonic')
            continue
        # Same-clock evidence: every event lies inside the measured reference span.
        if ts_list[0] < ref_t[0] - step or ts_list[-1] > ref_t[-1] + step:
            entry.update(status='not_alignable', reason_code='clock_unverified')
            continue
        entry.update(
            status='measured', reason_code=None, time_basis='own_timestamp',
            times=[round(t, 6) for t in ts_list],
            values=[int(v) if float(v).is_integer() else float(v) for _, v in rows],
        )
    return events



# ---------------------------------------------------------------------------
# RE-TRACK-01: recorded car positions (offline, read-only).
#
# LMU declares 'GPS Latitude' / 'GPS Longitude' in channelsList. Evidence on the real
# Sarthe recording (docs/RE_TRACK01_EVIDENCE.md): a consistent planar frame, NOT real-world
# geography. Values are passed as recorded (non-finite -> None, never filled); the geometry
# checks live in stintoryx.tracks.race_spatial_track. Sample times are only attached when the timeline
# reference was verified continuous, using the same rule as the timeline channels: the
# MEASURED GPS Time tick k * (ref_hz / hz), with a phase uncertainty of one own period.
# ---------------------------------------------------------------------------
SPATIAL_CHANNELS = (('latitude', 'GPS Latitude'), ('longitude', 'GPS Longitude'))
SPATIAL_UNIT = 'deg'


def _spatial_value(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return float(v)


def _build_spatial(conn, tables, timeline):
    """Recorded positions and, when accredited, their reference ticks. Never raises for data."""
    out = {'status': 'unavailable', 'reason_code': None, 'source': 'lmu_channels',
           'channels': {}, 'latitude': [], 'longitude': [], 'hz': None,
           'times': None, 'time_basis': None, 'phase_uncertainty_s': None, 'time_reason': None}
    values = {}
    for key, name in SPATIAL_CHANNELS:
        if name not in tables:
            out['reason_code'] = 'absent'
            return out
        hz, unit = _catalog_entry(conn, name)
        out['channels'][key] = {'name': name, 'hz': hz, 'unit': unit}
        if hz is None or unit != SPATIAL_UNIT:
            out['reason_code'] = 'metadata'
            return out
        if conn.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0] > MAX_SAMPLES:
            out['reason_code'] = 'limit'
            return out
        values[key] = [_spatial_value(r[0]) for r in conn.execute(f'SELECT value FROM "{name}" ORDER BY rowid').fetchall()]
    lat_hz, lon_hz = out['channels']['latitude']['hz'], out['channels']['longitude']['hz']
    if lat_hz != lon_hz:
        out['reason_code'] = 'rate_mismatch'
        return out
    if len(values['latitude']) != len(values['longitude']):
        out['reason_code'] = 'count_mismatch'
        return out
    if len(values['latitude']) < 2:
        out['reason_code'] = 'empty'
        return out
    count = len(values['latitude'])
    # LONG-READ-UI: above MAX_TIMELINE_SAMPLES (20 h at 10 Hz) every `thin`-th RECORDED position is kept and the
    # effective rate is declared, so the path's jump check (max step = speed / hz) stays physically right.
    thin = math.ceil(count / MAX_TIMELINE_SAMPLES)
    out.update(status='ready', hz=lat_hz if thin == 1 else lat_hz / thin,
               latitude=values['latitude'][::thin], longitude=values['longitude'][::thin])
    if thin > 1:
        out['decimated_by'] = thin
    out['time_reason'] = _spatial_times(conn, timeline, lat_hz, count, out, thin)
    return out


def _spatial_times(conn, timeline, hz, count, out, thin=1):
    """Attach measured reference ticks (same rule as timeline channels); return a reason if not."""
    ref = (timeline or {}).get('reference')
    if not isinstance(ref, dict) or ref.get('continuity') != 'continuous':
        return 'reference_unavailable'
    ref_hz = ref.get('hz')
    if not ref_hz or ref_hz % hz != 0:
        return 'non_harmonic_rate'
    ref_t, _problem = _fetch_values(conn, TIMELINE_REFERENCE, MAX_SAMPLES)
    ref_t = ref_t or ()
    # Same rows the timeline already verified as continuous: re-check identity, never assume it.
    if len(ref_t) != ref.get('count') or not ref_t or float(ref_t[0]) != ref.get('t0') \
            or float(ref_t[-1]) != ref.get('t_end'):
        return 'reference_changed'
    if abs((count - 1) / hz - (len(ref_t) - 1) / ref_hz) > 1.0 / hz + 1e-9:
        return 'duration_mismatch'
    stride = ref_hz // hz
    usable = min(count, 1 + (len(ref_t) - 1) // stride)
    out.update(times=[round(float(ref_t[k * stride]), 6) for k in range(0, usable, thin)],
               time_basis='reference_tick_by_rate', phase_uncertainty_s=round(1.0 / hz, 6))
    return None

def read_preview(path, *, include_visual=True):
    # PERFORMANCE-BUG-HUNT-01: include_visual=False skips timeline/spatial (catalog, lap loads);
    # the default keeps the full payload for Telemetry, the 3D viewer and track tools.
    if type(include_visual) is not bool:
        raise ValueError('invalid_visual_mode')
    path = Path(path)
    if path.suffix.lower() != '.duckdb' or not path.is_file() or not 0 < path.stat().st_size <= MAX_BYTES:
        raise ValueError('invalid_file')
    import duckdb  # Optional; no dependency for SVM or normalized mathematics.
    before = _digest(path)
    conn = duckdb.connect(str(path), read_only=True, config={
        'enable_external_access': 'false', 'autoload_known_extensions': 'false',
        'autoinstall_known_extensions': 'false', 'threads': '1', 'memory_limit': '128MB', 'temp_directory': '',
    })
    try:
        conn.execute('SET enable_progress_bar = false')     # LONG-READ-01: long queries printed it to the console
        tables = {r[0] for r in conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema='main' AND table_type='BASE TABLE'"
        ).fetchall()}
        if 'channelsList' not in tables:
            raise ValueError('invalid_file')
        result = []
        raw_core_values = {}
        for name, unit in CHANNELS:
            entry = dict(name=name, status='absent')
            result.append(entry)
            if name not in tables:
                continue
            metadata = conn.execute(
                'SELECT frequency, unit FROM channelsList WHERE channelName=? LIMIT 2', [name]
            ).fetchall()
            if len(metadata) != 1 or metadata[0][1] != unit:
                entry['status'] = 'metadata'
                continue
            hz = metadata[0][0]
            if type(hz) is not int or not 1 <= hz <= 10000:
                entry['status'] = 'metadata'
                continue
            # Fixed identifiers only. Physical order is explicitly NOT a clock.
            rows, problem = _fetch_values(conn, name, MAX_SAMPLES)
            if problem in ('limit', 'empty'):
                entry['status'] = problem
                continue
            values = None if problem else _clean_domain_values(rows, unit)
            if values is None:
                entry['status'] = 'invalid_values'
                continue
            raw_core_values[name] = (hz, unit, values)
            entry.update(status='ok', hz=hz, unit=unit, count=len(values),
                         minimum=min(values), maximum=max(values), points=_points(values))
        driving_analysis = _build_driving_analysis(
            conn, tables, raw_core_values, core_too_long=any(e.get('status') == 'limit' for e in result))
        timeline = None
        if include_visual:
            timeline = _build_timeline(conn, tables)
            timeline['spatial'] = _build_spatial(conn, tables, timeline)
            thin = (timeline.get('reference') or {}).get('decimated_by')
            if thin:     # only recordings longer than 2 h: shorter ones are never measured or changed here
                # LONG-READ-UI: the window accepts VIEW_BUDGET_BYTES. Laps (D1) are never reduced; the timeline is
                # thinned further, once, in proportion to its share of what is too much.
                other = len(json.dumps(driving_analysis)) + len(json.dumps(timeline['spatial']))
                plot = len(json.dumps({k: v for k, v in timeline.items() if k != 'spatial'}))
                if other + plot > VIEW_BUDGET_BYTES and VIEW_BUDGET_BYTES > other:
                    spatial = timeline['spatial']
                    timeline = _build_timeline(conn, tables, math.ceil(thin * plot / (VIEW_BUDGET_BYTES - other)))
                    timeline['spatial'] = spatial
    finally:
        conn.close()
    if _digest(path) != before:
        raise ValueError('changed_file')
    return {
        'channels': result,
        'file_sha256': before.hex() if isinstance(before, bytes) else str(before),
        'schema_summary': driving_analysis['schema_summary'],
        'session_metadata': driving_analysis['session_metadata'],
        'driving_analysis': driving_analysis,
        'timeline': timeline,
    }


# LOAD-UX-01: one JSON document of 60 MB holds Python's GIL for the whole parse, freezing the window even when parsed
# on another thread. The same result can travel as short JSON lines that the window parses one at a time.
_STREAM_SAMPLES, _STREAM_LAPS = 16_384, 4


def _stream_fields(result):
    """(path, items per line) of every long list of a read_preview result."""
    timeline = result.get('timeline') or {}
    for group in ('channels', 'events'):
        for k, entry in enumerate(timeline.get(group) or ()):
            for key in ('times', 'values'):
                if isinstance(entry.get(key), list):
                    yield ('timeline', group, k, key), _STREAM_SAMPLES
    for key in ('latitude', 'longitude', 'times'):
        if isinstance((timeline.get('spatial') or {}).get(key), list):
            yield ('timeline', 'spatial', key), _STREAM_SAMPLES
    if isinstance((result.get('driving_analysis') or {}).get('laps'), list):
        yield ('driving_analysis', 'laps'), _STREAM_LAPS


def _parent(result, path):
    for key in path[:-1]:
        result = result[key]
    return result


def stream_lines(result):
    """The result as JSON lines: a skeleton with those lists empty, their items in order, and a final 'done'.
    The lists are detached from `result`, which is not usable afterwards."""
    fields = [(path, step, _parent(result, path)[path[-1]]) for path, step in _stream_fields(result)]
    for path, _step, _items in fields:
        _parent(result, path)[path[-1]] = []
    yield json.dumps({'type': 'skeleton', 'result': result}, allow_nan=False)
    for path, step, items in fields:
        for start in range(0, len(items), step):
            yield json.dumps({'type': 'part', 'path': path, 'items': items[start:start + step]}, allow_nan=False)
    yield json.dumps({'type': 'done'})


def assemble(data, should_stop=None, pause=None):
    """The result from the reader's output, streamed or as one document. Raises ValueError if it is incomplete and
    InterruptedError when should_stop() turns true; pause() runs between lines so the window can work."""
    if not data.startswith(b'{"type": "skeleton"'):
        return json.loads(bytes(data))
    result, complete, start = None, False, 0
    while start < len(data):
        if should_stop is not None and should_stop():
            raise InterruptedError('load_cancelled')
        end = data.find(b'\n', start)
        end = len(data) if end < 0 else end
        item = json.loads(bytes(data[start:end]))
        start = end + 1
        if item['type'] == 'skeleton':
            result = item['result']
        elif item['type'] == 'part':
            _parent(result, item['path'])[item['path'][-1]].extend(item['items'])
        elif item['type'] == 'done':
            complete = True
        if pause is not None:
            pause()
    if not complete:
        raise ValueError('incomplete_output')
    return result


# The research accredits descriptive readings by column, with an independent sample index.
EXPLORATION_CHANNELS = {
    'platform': {'FrontRideHeight': 'm', 'RearRideHeight': 'm', 'RideHeights': 'm'},
    'suspension': {'Susp Pos': 'm', 'Front3rdDeflection': 'm', 'Rear3rdDeflection': 'm'},
    'tyres': {'TyresPressure': 'kPa', 'TyresTempLeft': 'C', 'TyresTempCentre': 'C',
              'TyresTempRight': 'C', 'TyresRubberTemp': 'C', 'TyresCarcassTemp': 'C', 'Tyres Wear': '%',
              'TyresCompound': None},
    'traction': {'Wheel Speed': 'm/s', 'Ground Speed': 'km/h', 'TC': '', 'ABS': None},
    'conditions': {'Path Lateral': 'm', 'SurfaceTypes': '', 'Wind Speed': 'm/s', 'Wind Heading': 'deg'},
}


def _exploration_channel(conn, tables, name, expected_unit, column):
    hz, unit = _catalog_entry(conn, name)
    meta = dict(name=name, unit=unit, declared_hz=hz, source='DuckDB/channelsList',
                state='unaccredited', alignment='unknown', clock='sample_index', identity='unverified',
                limitations=('phase_unknown', 'physical_mapping_unknown'))
    if name not in tables:
        return dict(meta, status='absent')
    columns = {row[0] for row in conn.execute(f'DESCRIBE "{name}"').fetchall()}
    schema = columns & {'value', *_VALUE_COLUMNS}
    value_columns = ('value',) if schema == {'value'} else _VALUE_COLUMNS if schema == set(_VALUE_COLUMNS) else ()
    count = conn.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
    meta.update(columns=value_columns, samples=count, coverage_s=(count - 1) / hz if hz and count else None,
                continuity='unknown')
    if not value_columns or hz is None or unit != expected_unit:
        return dict(meta, status='incompatible')
    if count > MAX_SAMPLES:
        return dict(meta, status='limit')
    if not count:
        return dict(meta, status='empty')
    if not 1 <= column <= len(value_columns):
        return dict(meta, status='incompatible')
    field = value_columns[column - 1]
    cursor = conn.execute(f'SELECT TRY_CAST({field} AS DOUBLE) FROM "{name}" ORDER BY rowid')
    values = array('d')
    invalid = 0
    while rows := cursor.fetchmany(_FETCH_BLOCK):
        for (value,) in rows:
            if value is None or not math.isfinite(value):
                invalid += 1
            else:
                values.append(value)
    meta.update(column=column, invalid_values=invalid)
    if invalid:
        return dict(meta, status='invalid_values')
    first, last = values[0], values[-1]
    low, high = min(values), max(values)
    return dict(meta, status='ok', state='descriptive', minimum=low, maximum=high,
                first=first, last=last, change=last-first, variation=high-low, points=_points(values))


def read_exploration(path, name, column, expected_sha):
    """Read one allowlisted channel or event without loading the preview or other channels."""
    channels = {key: unit for family in EXPLORATION_CHANNELS.values() for key, unit in family.items()}
    if name not in channels or type(column) is not int or not 1 <= column <= 4:
        raise ValueError('unsupported_channel')
    path = Path(path)
    if (path.suffix.lower() != '.duckdb' or not path.is_file() or not 0 < path.stat().st_size <= MAX_BYTES
            or path.with_name(path.name + '.wal').exists()):
        raise ValueError('invalid_file')
    before = _digest(path)
    if expected_sha is not None and expected_sha != before.hex():
        raise ValueError('changed_file')
    import duckdb
    with duckdb.connect(str(path), read_only=True, config={
            'enable_external_access': 'false', 'autoload_known_extensions': 'false',
            'autoinstall_known_extensions': 'false', 'threads': '1', 'memory_limit': '128MB', 'temp_directory': ''}) as conn:
        tables = {r[0] for r in conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema='main' AND table_type='BASE TABLE'"
        ).fetchall()}
        if channels[name] is None:
            series = read_condition_events(conn, tables, name)
            rows = series.pop('rows')
            series['events'] = rows[:32]
            series['event_count'] = len(rows)
            series['coverage_s'] = rows[-1][0] - rows[0][0] if rows else None
            result = series
        else:
            result = _exploration_channel(conn, tables, name, channels[name], column)
        meta = _extract_session_metadata(conn, tables, _metadata_columns(conn, tables))
        context = {key: meta[key] for key, origin in (('car_id', 'car_origin'),
                   ('circuit_id', 'circuit_origin'), ('track_layout', 'layout_origin'))
                   if meta[origin] == 'VERIFIED'}
    if _digest(path) != before or path.with_name(path.name + '.wal').exists():
        raise ValueError('changed_file')
    return dict(result, recording_sha=before.hex(), recording_context=context)


def main():
    import sys
    stream = False
    try:
        payload = json.loads(sys.stdin.readline(16384))
        stream = payload.get('stream') is True
        if 'explore' in payload:
            try:
                observed = read_exploration(payload['path'], payload['explore'], payload.get('column', 1),
                                            payload.get('sha'))
                print(json.dumps({'type': 'result', 'observation': observed}, allow_nan=False))
                print(json.dumps({'type': 'done'}))
            except (ValueError, OSError, ImportError):
                print(json.dumps({'type': 'error', 'reason': 'read_failed'}))
            return
        result = read_preview(payload['path'])
    except ImportError:
        result = {'error': 'missing_dependency'}
    except Exception:
        # Neither SDK/SQL errors nor input data cross the public boundary.
        result = {'error': 'read_failed'}
    if stream and 'error' not in result:
        for line in stream_lines(result):
            sys.stdout.write(line + '\n')
    else:
        sys.stdout.write(json.dumps(result, allow_nan=False))
    sys.stdout.flush()


if __name__ == '__main__':
    main()

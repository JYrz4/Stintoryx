"""RE-TRACK-01: the path the car actually recorded, from LMU 'GPS Latitude/Longitude'.

Contract (docs/RE_TRACK01_EVIDENCE.md):
  * the channels are a consistent planar frame of the game, NOT real-world geography, so the
    result is a LOCAL planar path in metres relative to the recording's mean position;
  * samples keep their recorded order; invalid pairs and physically impossible jumps split the
    path into segments, and gaps are never filled or bridged;
  * the path is never closed and is never presented as the circuit layout;
  * a sample time exists only when the reader attached the measured reference tick
    (reconstructed by rate, phase uncertainty one own period); otherwise there is no time link.
"""
from bisect import bisect_right
import math

EARTH_RADIUS_M = 6_371_008.8      # mean radius: local equirectangular scale only
MAX_PLAUSIBLE_SPEED_MPS = 150.0   # 540 km/h; a faster step between two samples is a discontinuity
MAX_EXTENT_M = 50_000.0           # larger than any circuit: the frame is not a car path


def _valid(lat, lon):
    return (isinstance(lat, (int, float)) and not isinstance(lat, bool) and math.isfinite(lat)
            and isinstance(lon, (int, float)) and not isinstance(lon, bool) and math.isfinite(lon)
            and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0)


def cached_track(spatial):
    """build_track() once per loaded recording: the views reload several times for each one (LOAD-UX-01)."""
    if not isinstance(spatial, dict):
        return build_track(spatial)
    if '_track' not in spatial:
        spatial['_track'] = build_track(spatial)
    return spatial['_track']


def build_track(spatial):
    """Validated planar path. Returns {'status', 'reason_code', ...}; never raises for data."""
    base = {'status': 'unavailable', 'reason_code': None, 'segments': [], 'valid_count': 0,
            'invalid_count': 0, 'jump_count': 0, 'length_m': 0.0, 'bounds': None,
            'timed': False, 'time_reason': None, 'phase_uncertainty_s': None, 'hz': None}
    if not isinstance(spatial, dict):
        return dict(base, reason_code='no_data')
    if spatial.get('status') != 'ready':
        return dict(base, reason_code=spatial.get('reason_code') or 'no_data')
    lats, lons, hz = spatial.get('latitude') or [], spatial.get('longitude') or [], spatial.get('hz')
    if len(lats) != len(lons) or not hz or hz <= 0:
        return dict(base, reason_code='invalid_payload')
    valid = [i for i in range(len(lats)) if _valid(lats[i], lons[i])]
    base.update(valid_count=len(valid), invalid_count=len(lats) - len(valid), hz=hz)
    if len(valid) < 2:
        return dict(base, reason_code='insufficient_samples')
    lat0 = sum(lats[i] for i in valid) / len(valid)
    lon0 = sum(lons[i] for i in valid) / len(valid)
    scale_x = EARTH_RADIUS_M * math.cos(math.radians(lat0))

    def xy(i):
        return (scale_x * math.radians(lons[i] - lon0), EARTH_RADIUS_M * math.radians(lats[i] - lat0))

    max_step = MAX_PLAUSIBLE_SPEED_MPS / hz
    segments, current, previous = [], None, None
    jumps, length = 0, 0.0
    for i in valid:
        point = xy(i)
        contiguous = previous is not None and i == previous[0] + 1
        if contiguous:
            step = math.hypot(point[0] - previous[1][0], point[1] - previous[1][1])
            if step > max_step:
                jumps += 1
                contiguous = False
            else:
                length += step
                current['length_m'] += step
        if not contiguous:
            current = {'indices': [], 'points': [], 'length_m': 0.0}
            segments.append(current)
        current['indices'].append(i)
        current['points'].append(point)
        previous = (i, point)
    xs = [p[0] for s in segments for p in s['points']]
    ys = [p[1] for s in segments for p in s['points']]
    bounds = (min(xs), min(ys), max(xs), max(ys))
    if max(bounds[2] - bounds[0], bounds[3] - bounds[1]) > MAX_EXTENT_M:
        return dict(base, reason_code='implausible_extent', jump_count=jumps)
    if length <= 0.0:
        return dict(base, reason_code='stationary', jump_count=jumps)
    times = spatial.get('times')
    timed = isinstance(times, list) and len(times) >= 2 and spatial.get('time_basis') == 'reference_tick_by_rate'
    track = dict(base, status='ready', segments=segments, jump_count=jumps, length_m=length,
                 bounds=bounds, timed=timed, time_reason=None if timed else (spatial.get('time_reason') or 'no_times'),
                 phase_uncertainty_s=spatial.get('phase_uncertainty_s') if timed else None)
    if timed:
        # index -> measured reference tick; samples beyond the reconstructed times have no time.
        track['times'] = times
        track['timed_index'] = [i for s in segments for i in s['indices'] if i < len(times)]
        track['timed_index'].sort()
        track['timed_times'] = [times[i] for i in track['timed_index']]
        track['xy_by_index'] = {i: p for s in segments for i, p in zip(s['indices'], s['points'])}
    return track


def position_at(track, t):
    """Last REAL position at or before t, if it is at most one own period old (no interpolation)."""
    if not track or not track.get('timed') or t is None:
        return None
    k = bisect_right(track['timed_times'], t + 1e-9) - 1
    if k < 0:
        return None
    index, sample_t = track['timed_index'][k], track['timed_times'][k]
    if t - sample_t > 1.0 / track['hz'] + 1e-9:
        return None
    x, y = track['xy_by_index'][index]
    return {'index': index, 'x': x, 'y': y, 'sample_time': sample_t, 'age_s': t - sample_t}


def nearest_sample(track, x, y):
    """Closest recorded sample to a planar point, with its time when one exists."""
    if not track or track.get('status') != 'ready':
        return None
    best = min(((p[0] - x) ** 2 + (p[1] - y) ** 2, i, p)
               for s in track['segments'] for i, p in zip(s['indices'], s['points']))
    _, index, point = best
    times = track.get('times') if track.get('timed') else None
    time = times[index] if times is not None and index < len(times) else None
    return {'index': index, 'x': point[0], 'y': point[1], 'time': time}

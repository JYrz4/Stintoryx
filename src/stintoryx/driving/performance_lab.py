"""PERFORMANCE-COACH-02: the driving lab over D1's own lap samples (no Qt, no DuckDB).

Input: D1 laps (stintoryx.telemetry.race_duckdb driving_analysis: samples [t, Lap Dist, speed m/s, brake 0-1, throttle 0-1] on its
alignment grid, t relative to the lap's first retained sample), read by the isolated reader (stintoryx.sessions.race_catalog_async,
mode 'lab'). Everything here is CALCULATED from those MEASURED channels:

* segment ("tramo") time = t(end) - t(start), each lap's time linearly interpolated at the same Lap Dist, ONLY between
  two samples that enclose it. A lap's first and last samples sit at different Lap Dist (0-3 m and +-4 m on the real
  Fuji race), so the lab's segmentation starts and ends at the first and last grid point that every lap covers.
* phase points per braking zone (brake onset, release, minimum speed, throttle pickup, flat out), each crossing held for
  two samples (D1's 0.2 s minimum event at 10 Hz). Positions and speeds, never causes, never time on their own.
* a cumulative delta against a reference lap on a 5 m grid, split into the distance windows of the REFERENCE's phases:
  where along the segment the time goes, not why.

Noise floor NOISE_S = 0.05 s: calibrated on the real Fuji race (37 laps), the GPS-span vs LMU-lap-time residual has a
MAD of 0.032 s with sample-quantised ends; the lab's crossings are interpolated, so 0.05 s is conservative.

Zones come from stintoryx.driving.performance_coach.zones (repeated D1 braking events by MEASURED Lap Dist); no corner name or
physical position beyond Lap Dist is claimed. No steering or yaw channel is accredited: there is no rotation metric.
"""
from __future__ import annotations

import math
import statistics as st
from bisect import bisect_left

BRAKE_ON, GAS_ON, FULL_GAS, HOLD = 0.15, 0.20, 0.95, 2   # D1's brake threshold; pickup; flat out; samples held
LEAD_M, GRID_M, EXIT_AFTER_M = 150.0, 5.0, 100.0
SEARCH_AFTER_M = 150.0                           # a lap's braking onset is looked for up to here past the zone
LENGTH_TOL = 0.01                                # two laps are the same track length within 1 %
NOISE_S = 0.05
MIN_LAPS, MIN_FAST, FAST_N = 3, 5, 3            # the fast reference = median of your FAST_N fastest, from MIN_FAST laps
PHASES = ('approach', 'braking', 'corner', 'acceleration', 'exit')
METRICS = ('brake_m', 'entry_kmh', 'release_m', 'min_kmh', 'corner_s', 'gas_m', 'full_m', 'exit_kmh')


# -- one lap (runs in the reader process) -------------------------------------------------------------------------------
def bounds(zone_at, lead=LEAD_M):
    """Segment starts (Lap Dist): 0, then each zone's MEASURED braking start minus `lead` (at most half the gap to
    the previous zone). The first and last bounds are replaced by the session's common coverage (see common())."""
    out, prev = [0.0], 0.0
    for at in sorted(float(a) for a in zone_at):
        start = max(prev, at - min(lead, (at - prev) / 2))
        if start > out[-1] + 1.0:
            out.append(round(start, 1))
        prev = at
    return out


def _columns(samples):
    cols = list(zip(*((float(x) for x in row[:5]) for row in samples)))
    return [list(c) for c in cols]


def interp(xs, ys, x):
    """Linear interpolation of ys at x between the two samples that enclose it; None outside [xs[0], xs[-1]]."""
    if x < xs[0] or x > xs[-1]:
        return None
    i = bisect_left(xs, x)
    if xs[i] == x:
        return ys[i]
    x0, x1 = xs[i - 1], xs[i]
    return ys[i - 1] + (ys[i] - ys[i - 1]) * (x - x0) / (x1 - x0)


def _held(seq, start, stop, test):
    """First index in [start, stop) where test holds for HOLD consecutive samples, else None."""
    for k in range(start, max(start, stop - HOLD + 1)):
        if all(test(seq[j]) for j in range(k, k + HOLD)):
            return k
    return None


def _phase(t, d, v, b, g, at, start, end):
    """Phase points of one braking zone inside [start, end) of one lap; None when the lap does not brake there or the
    sequence cannot be read (still braking at the end). `rebrake` marks a second braking before the pickup: its phase
    metrics are then ambiguous and left out of correlations."""
    lo, last = bisect_left(d, start), bisect_left(d, end)
    i = _held(b, lo, bisect_left(d, min(end, at + SEARCH_AFTER_M)), lambda x: x >= BRAKE_ON)
    if i is None:
        return None
    rel = _held(b, i, last, lambda x: x < BRAKE_ON)
    if rel is None:
        return None
    gas = _held(g, rel, last, lambda x: x >= GAS_ON)
    full = _held(g, gas, last, lambda x: x >= FULL_GAS) if gas is not None else None
    # braking again that STARTS before flat out (its confirming samples may overlap the flat-out crossing)
    again = _held(b, rel, min(last, full + HOLD) if full is not None else last, lambda x: x >= BRAKE_ON)
    if again is not None and full is not None and again >= full:
        again = None
    stop = gas if gas is not None else last
    k_min = min(range(i, max(stop, i + 1)), key=lambda k: v[k])
    return {'brake_m': round(d[i], 1), 'entry_kmh': round(v[i] * 3.6, 1), 'peak': round(max(b[i:rel]), 3),
            'braking_s': round(t[rel] - t[i], 2), 'release_m': round(d[rel], 1), 'min_kmh': round(v[k_min] * 3.6, 1),
            'min_m': round(d[k_min], 1), 'gas_m': None if gas is None else round(d[gas], 1),
            'corner_s': None if gas is None else round(t[gas] - t[rel], 2),
            'full_m': None if full is None else round(d[full], 1), 'rebrake': again is not None}


def lap_profile(lap, starts, zone_at, grid=GRID_M):
    """A compact lab profile of one D1 lap, or {'error': why}: not a verified complete lap, too few samples, or Lap
    Dist not strictly increasing. `starts` = bounds(); `zone_at` = the zones' MEASURED braking starts."""
    if lap.get('complete_lap_verified') is not True or lap.get('verification_status') != 'verified':
        return {'error': 'not_complete'}
    samples = lap.get('samples') or ()
    if len(samples) < 20:
        return {'error': 'no_samples'}
    t, d, v, b, g = _columns(samples)
    if any(d2 <= d1 for d1, d2 in zip(d, d[1:])):
        return {'error': 'distance_not_increasing'}
    zones = sorted(float(a) for a in zone_at)
    ends = list(starts[1:]) + [d[-1]]
    phases = []
    for at in zones:                              # a zone's segment is the one whose start precedes it
        k = max(j for j, s in enumerate(starts) if s <= at)
        phases.append(_phase(t, d, v, b, g, at, starts[k], ends[k]))
    xs = [round(k * grid, 1) for k in range(int(d[-1] // grid) + 1)]

    def col(ys, f, digits):
        out = []
        for x in xs:
            y = interp(d, ys, x)
            out.append(None if y is None else round(y * f, digits))
        return out
    return {'uid': lap.get('lap_uid'), 'n': lap.get('lap_number'), 't_lmu': lap.get('recorded_lap_time_s'),
            'gps': (lap.get('gps_start_s'), lap.get('gps_end_s')), 'd0': round(d[0], 2), 'length_m': round(d[-1], 2),
            'starts': list(starts), 'tb': [None if interp(d, t, x) is None else round(interp(d, t, x), 4) for x in starts],
            'zone_at': zones, 'phases': phases,
            'grid': {'step': grid, 't': col(t, 1, 4), 'v': col(v, 3.6, 1), 'b': col(b, 1, 2), 'g': col(g, 1, 2)}}


# -- one session (Qt process; a few hundred numbers per lap) -------------------------------------------------------------
def _at(p, channel, x):
    """A grid channel at Lap Dist x (linear between two covered grid points), None outside the lap's coverage."""
    gr = p['grid']
    i = x / gr['step']
    lo = int(math.floor(i + 1e-9))
    vals = gr[channel]
    if lo < 0 or lo >= len(vals) or vals[lo] is None:
        return None
    if abs(i - lo) < 1e-9:
        return vals[lo]
    if lo + 1 >= len(vals) or vals[lo + 1] is None:
        return None
    return vals[lo] + (vals[lo + 1] - vals[lo]) * (i - lo)


def same_track(a, b):
    """Two profiles share the segmentation and a track length within LENGTH_TOL."""
    return a['starts'] == b['starts'] and a['zone_at'] == b['zone_at'] \
        and abs(a['length_m'] - b['length_m']) <= LENGTH_TOL * max(a['length_m'], 1)


def common(profiles):
    """(start, end) Lap Dist that every profile covers, on grid points: the session's segmentation runs inside it."""
    step = profiles[0]['grid']['step']
    # the first and last grid points each lap really has (its stored origin and length are rounded; the grid is not)
    start = max(min(k for k, v in enumerate(p['grid']['t']) if v is not None) for p in profiles) * step
    end = min(max(k for k, v in enumerate(p['grid']['t']) if v is not None) for p in profiles) * step
    return round(start, 1), round(end, 1)


def segments(profiles, span=None):
    """[(segment id, from m, to m)] inside the common coverage: 'S0' before the first zone's segment, Z1..Zn after."""
    p = profiles[0]
    s0, end = span or common(profiles)
    starts = [max(s0, s) for s in p['starts']] + [end]
    zids = iter(f'Z{k}' for k in range(1, len(p['zone_at']) + 1))
    first = p['zone_at'][0] if p['zone_at'] else None
    out = []
    for k, (a, b) in enumerate(zip(starts, starts[1:])):
        zid = 'S0' if k == 0 and (first is None or first >= b) else next(zids, f'T{k}')
        if b > a:
            out.append((zid, round(a, 1), round(b, 1)))
    return out


def time_at(p, x):
    """Time of the lap at Lap Dist x: the reader's exact interpolation at a segment start, else the grid."""
    if x in p['starts'] and p['tb'][p['starts'].index(x)] is not None:
        return p['tb'][p['starts'].index(x)]
    return _at(p, 't', x)


def seg_times(p, segs):
    """Per segment, this lap's time (s), None when the lap does not cover both ends."""
    out = []
    for _zid, a, b in segs:
        ta, tb = time_at(p, a), time_at(p, b)
        out.append(None if ta is None or tb is None else round(tb - ta, 4))
    return out


def mad(values):
    if len(values) < 2:
        return None
    m = st.median(values)
    return st.median(abs(x - m) for x in values)


def table(profiles, span=None):
    """Per segment over a session's usable laps: best (and its lap), fast reference (median of your FAST_N fastest,
    from MIN_FAST laps: a reproduced pace, not one lap), median, spread (MAD), gap = median - fast reference, and
    'opportunity' when the gap exceeds both 2 x NOISE_S and the spread."""
    if not profiles:
        return []
    segs = segments(profiles, span)
    times = {p['n']: seg_times(p, segs) for p in profiles}
    rows = []
    for k, (zid, a, b) in enumerate(segs):
        vals = {n: ts[k] for n, ts in times.items() if ts[k] is not None}
        if not vals:
            continue
        order = sorted(vals, key=vals.get)
        med = st.median(vals.values())
        fast = st.median(vals[n] for n in order[:FAST_N]) if len(vals) >= MIN_FAST else None
        spread = mad(list(vals.values()))
        gap = None if fast is None else round(med - fast, 3)
        rows.append({'seg': zid, 'k': k, 'from_m': a, 'to_m': b, 'best': round(vals[order[0]], 3), 'best_lap': order[0],
                     'fast': None if fast is None else round(fast, 3), 'fast_laps': order[:FAST_N],
                     'median': round(med, 3), 'spread': None if spread is None else round(spread, 3), 'gap': gap,
                     'n': len(vals), 'values': vals,
                     'opportunity': gap is not None and gap > 2 * NOISE_S and gap > (spread or 0)})
    return rows


def theoretical_best(rows):
    """Sum of your best segments over the common coverage (CALCULATED; not a lap you drove)."""
    return round(sum(r['best'] for r in rows), 3) if rows else None


def _zone_index(profiles, zid):
    return int(zid[1:]) - 1 if zid.startswith('Z') and int(zid[1:]) <= len(profiles[0]['zone_at']) else None


def exit_at(profiles, zid, to_m):
    """One Lap Dist for every lap's exit speed in a zone's segment: median flat-out point + EXIT_AFTER_M, inside the
    segment; None when fewer than MIN_LAPS laps reach flat out there."""
    z = _zone_index(profiles, zid)
    if z is None:
        return None
    pts = [p['phases'][z]['full_m'] for p in profiles if p['phases'][z] and p['phases'][z]['full_m'] is not None]
    if len(pts) < MIN_LAPS:
        return None
    x = round(min(st.median(pts) + EXIT_AFTER_M, to_m - GRID_M), 1)
    return x if x > st.median(pts) else None


def metric_values(profiles, zid, metric, to_m=None):
    """{lap n: value} of one phase metric in a zone's segment. Laps that brake again before the pickup are left out
    (ambiguous sequence); exit speed is read at the session's common exit point."""
    z = _zone_index(profiles, zid)
    if z is None:
        return {}
    ok = [p for p in profiles if p['phases'][z] and not p['phases'][z]['rebrake']]
    if metric == 'exit_kmh':
        x = exit_at(profiles, zid, to_m) if to_m is not None else None
        return {} if x is None else {p['n']: v for p in ok if (v := _at(p, 'v', x)) is not None}
    return {p['n']: p['phases'][z][metric] for p in ok if isinstance(p['phases'][z].get(metric), (int, float))}


def _ranks(v):
    """Average ranks (ties share the mean of their positions)."""
    order = sorted(range(len(v)), key=lambda i: v[i])
    r = [0.0] * len(v)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
            j += 1
        for q in range(i, j + 1):
            r[order[q]] = (i + j) / 2
        i = j + 1
    return r


def spearman(xs, ys):
    """Spearman's rho with average ranks; None under 5 pairs or without variation."""
    if len(xs) < 5 or len(set(xs)) < 2 or len(set(ys)) < 2:
        return None
    a, b = _ranks(xs), _ranks(ys)
    ma, mb = st.mean(a), st.mean(b)
    num = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    den = (sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b)) ** 0.5
    return None if den == 0 else num / den


# -- comparing two laps ----------------------------------------------------------------------------------------------------
def phase_windows(ph, s, e):
    """[(phase, from m, to m)] of a segment from one lap's phase points; one 'segment' window without them."""
    if not ph:
        return [('segment', s, e)]
    ends = [ph['brake_m'], ph['release_m'], ph['gas_m'], ph['full_m'], e]   # an unknown end closes the segment
    out, prev = [], s
    for name, x in zip(PHASES, ends):
        x = e if x is None else min(x, e)
        if x > prev:
            out.append((name, prev, x))
            prev = x
        if prev >= e:
            break
    return out


def delta_at(ref, cand, x):
    """Cumulative time difference cand - ref at Lap Dist x (s), None outside either lap's coverage."""
    a, b = time_at(cand, x), time_at(ref, x)
    return None if a is None or b is None else a - b


def pedals_equal(ref, cand, x0, x1):
    """True when both laps are flat out (throttle >= FULL_GAS) and off the brake over the whole window: a time
    difference there does not come from the pedals IN that window (it may come from the speed carried into it)."""
    step = ref['grid']['step']
    xs = [x0 + k * step for k in range(int((x1 - x0) // step) + 1)]
    vals = [(_at(p, 'g', x), _at(p, 'b', x)) for p in (ref, cand) for x in xs]
    return bool(xs) and all(gv is not None and bv is not None and gv >= FULL_GAS and bv < 0.05 for gv, bv in vals)


def compare(ref, cand, span=None):
    """Two profiles of the same track: per segment ref/cand time, delta (cand - ref, s), the REFERENCE's phase window
    where the delta grows most, whether that window has equal pedals (both flat out) with the speed difference at its
    start, and both laps' phase points. None when they do not share the segmentation."""
    if not same_track(ref, cand):
        return None
    segs = segments([ref, cand], span)
    tr, tc = seg_times(ref, segs), seg_times(cand, segs)
    rows = []
    for k, (zid, s, e) in enumerate(segs):
        z = _zone_index([ref], zid)
        pr = ref['phases'][z] if z is not None else None
        pc_ = cand['phases'][z] if z is not None else None
        grow = []
        for name, w0, w1 in phase_windows(pr, s, e):
            d0, d1 = delta_at(ref, cand, w0), delta_at(ref, cand, w1)
            if d0 is not None and d1 is not None:
                grow.append((name, round(d1 - d0, 3), w0, w1))
        worst = max(grow, key=lambda x: x[1]) if grow else None
        flat = worst is not None and pedals_equal(ref, cand, worst[2], worst[3])
        v0 = (_at(cand, 'v', worst[2]), _at(ref, 'v', worst[2])) if worst else (None, None)
        delta = None if tr[k] is None or tc[k] is None else round(tc[k] - tr[k], 3)
        rows.append({'seg': zid, 'k': k, 'from_m': s, 'to_m': e, 'ref': tr[k], 'cand': tc[k], 'delta': delta,
                     'windows': grow, 'worst': worst[0] if worst and worst[1] > NOISE_S / 2 else None,
                     'worst_s': worst[1] if worst else None, 'pedals_equal': flat,
                     'speed_in': None if None in v0 else round(v0[0] - v0[1], 1), 'ref_phase': pr, 'cand_phase': pc_})
    known = [r['delta'] for r in rows if r['delta'] is not None]
    whole = bool(rows) and len(known) == len(rows)       # a total over SOME segments would read as the lap's
    return {'rows': rows, 'total': round(sum(known), 3) if whole else None, 'span': segs[0][1:2] + segs[-1][2:3]}


def delta_series(ref, cand, s, e, base_at=None):
    """[(Lap Dist, cand - ref s)] on the grid between s and e, relative to `base_at` (default s), for the chart."""
    step = ref['grid']['step']
    base = delta_at(ref, cand, s if base_at is None else base_at)
    out, x = [], s
    while x <= e + 1e-9 and base is not None:
        d = delta_at(ref, cand, x)
        if d is not None:
            out.append((round(x, 1), round(d - base, 3)))
        x += step
    return out


def channel_series(p, channel, s, e):
    step = p['grid']['step']
    out = []
    for i in range(int(math.ceil(s / step)), int(e // step) + 1):
        if i < len(p['grid'][channel]) and p['grid'][channel][i] is not None:
            out.append((round(i * step, 1), p['grid'][channel][i]))
    return out


def gps_window(p, s, e):
    """The GPS Time interval of Lap Dist [s, e] in this lap (for Telemetry's timeline), None without coverage."""
    g0 = (p.get('gps') or (None,))[0]
    t0, t1 = time_at(p, s), time_at(p, e)
    if g0 is None or t0 is None or t1 is None:
        return None
    # D1's t starts at the lap's first retained sample, whose GPS Time is the lap's gps_start_s
    return round(g0 + t0, 3), round(g0 + t1, 3)


# -- diagnosis ---------------------------------------------------------------------------------------------------------
TOP = 3
MIN_CORR_N, MIN_RHO, MIN_Z, HALF_RHO = 8, 0.5, 3.1, 0.3   # Fisher z >= 3.1: Bonferroni over TOP x 8 metrics at 0.05
CATEGORY = {'brake_m': 'braking', 'entry_kmh': 'braking', 'release_m': 'entry', 'min_kmh': 'apex',
            'corner_s': 'apex', 'gas_m': 'traction', 'full_m': 'traction', 'exit_kmh': 'exit'}


def correlations(profiles, row):
    """Phase metrics whose value follows the segment time across laps: Spearman with average ranks, n >= MIN_CORR_N,
    |rho| >= MIN_RHO and Fisher z >= MIN_Z. 'validated' when both halves of the session (by lap order) keep the sign
    with |rho| >= HALF_RHO; only validated ones orient a drill. fast/slow = the metric's median in the fastest and
    slowest third by this segment's time. CORRELATION: never a cause, never time on its own."""
    times = row['values']
    out = []
    for metric in METRICS:
        vals = metric_values(profiles, row['seg'], metric, row['to_m'])
        ns = sorted(n for n in vals if n in times)
        if len(ns) < MIN_CORR_N:
            continue
        rho = spearman([times[n] for n in ns], [vals[n] for n in ns])
        if rho is None or abs(rho) < MIN_RHO:
            continue
        if abs(rho) < 1 and math.atanh(abs(rho)) * math.sqrt(len(ns) - 3) < MIN_Z:
            continue                              # |rho| = 1 (a perfect rank order) passes: its z is infinite
        halves = [spearman([times[n] for n in h], [vals[n] for n in h]) for h in (ns[:len(ns) // 2], ns[len(ns) // 2:])]
        ok = all(h is not None and abs(h) >= HALF_RHO and (h > 0) == (rho > 0) for h in halves)
        order = sorted(ns, key=times.get)
        third = max(2, len(order) // 3)
        out.append({'metric': metric, 'rho': round(rho, 2), 'n': len(ns), 'validated': ok,
                    'halves': [None if h is None else round(h, 2) for h in halves],
                    'fast': round(st.median(vals[n] for n in order[:third]), 2),
                    'slow': round(st.median(vals[n] for n in order[-third:]), 2)})
    return sorted(out, key=lambda c: (not c['validated'], -abs(c['rho'])))


def association(values, laps):
    """What the segment time is associated with across the session: ('lap_order' | 'track_temp', rho) when it follows
    the lap order or the track temperature (Spearman >= 0.6, as PERFORMANCE-COACH-01), else ('undetermined', None):
    no association found, which is NOT a demonstrated driving cause."""
    from stintoryx.driving import performance_coach as pc
    cls, why, rho = pc._why(values, laps)
    return (why, rho) if cls == 'conditions' else ('undetermined', None)


def diagnose(profiles, track_c=None):
    """Where a session's time goes, ranked: up to TOP opportunity segments by gap, each with what it is associated
    with and its correlated phase metrics. `track_c`: {lap n: track temperature}."""
    rows = table(profiles) if len(profiles) >= MIN_LAPS else []
    laps = [{'n': p['n'], 'track_c': (track_c or {}).get(p['n'])} for p in profiles]
    top = []
    for r in sorted((r for r in rows if r['opportunity']), key=lambda r: -r['gap'])[:TOP]:
        assoc, rho = association(r['values'], laps)
        top.append(dict(r, assoc=assoc, r=rho, corr=correlations(profiles, r)))
    spans = sorted(profiles, key=lambda p: p['t_lmu'] or 1e9)
    return {'rows': rows, 'top': top, 'theoretical': theoretical_best(rows),
            'span': common(profiles) if profiles else None,
            'best_lap': spans[0]['n'] if spans else None, 'median_lap': spans[len(spans) // 2]['n'] if spans else None}


# -- training ------------------------------------------------------------------------------------------------------------
BLOCK, NEED = 5, 3


def levels(fast, median):
    """Progressive targets of a segment drill (s): a third, then two thirds of the way from your median to your
    reproduced fast pace, then that pace itself. Never below it; strictly tighter at each level (gap > 0)."""
    gap = median - fast
    return [round(fast + gap * 2 / 3, 3), round(fast + gap / 3, 3), round(fast, 3)]


def drills(diagnosis, profiles, session, limit=2):
    """Segment drills for the TOP opportunity segments not associated with lap order or track temperature. Objective:
    the segment's time (measured), with the validated correlated phase as the focus when there is one. Reference: your
    fast pace there (median of your FAST_N fastest laps, named). Success: NEED of the first BLOCK usable laps of a
    session at or under the level's time. Levels 1-3."""
    out = []
    span = diagnosis['span']
    for t in diagnosis['top']:
        if t['assoc'] != 'undetermined':
            continue
        lv = levels(t['fast'], t['median'])
        focus = next((c for c in t['corr'] if c['validated']), None)
        z = _zone_index(profiles, t['seg'])
        out.append({'category': CATEGORY[focus['metric']] if focus else 'consistency', 'metric': 'zone_time',
                    'zone': t['seg'], 'at_m': profiles[0]['zone_at'][z] if z is not None else t['from_m'],
                    'sector': None, 'laps': BLOCK, 'reference': t['fast'], 'baseline': t['median'], 'target': lv[0],
                    'levels': lv, 'level': 1, 'success': {'laps': BLOCK, 'need': NEED},
                    'focus': None if focus is None else {k: focus[k] for k in ('metric', 'fast', 'slow', 'rho', 'n')},
                    'ref_lap': {'laps': t['fast_laps'], 'sha': session['sha'], 'date': session['date']},
                    'lab': {'starts': list(profiles[0]['starts']), 'zone_at': list(profiles[0]['zone_at']),
                            'from_m': t['from_m'], 'to_m': t['to_m'], 'span': list(span),
                            'length_m': profiles[0]['length_m']},
                    'from': {'kind': 'segment', 'size': t['gap'], 'effect': None}})
        if len(out) >= limit:
            break
    return out


def goal_block(goal, profiles):
    """A zone_time goal measured on one session: its first BLOCK usable laps (lap order) that cover the goal's exact
    segment. {'value' (median, descriptive), 'success' (laps at or under the target), 'n', 'complete', 'met'}."""
    lab = goal['lab']
    ok = []
    for p in sorted(profiles, key=lambda p: p['n']):
        if p['starts'] != lab['starts'] or abs(p['length_m'] - lab['length_m']) > LENGTH_TOL * lab['length_m']:
            continue
        a, b = time_at(p, lab['from_m']), time_at(p, lab['to_m'])
        if a is not None and b is not None:
            ok.append(round(b - a, 4))
    block = ok[:BLOCK]
    hits = sum(1 for v in block if v <= goal['target'] + 1e-9)
    return {'value': round(st.median(block), 3) if block else None, 'success': hits, 'n': len(block),
            'complete': len(block) == BLOCK, 'met': len(block) == BLOCK and hits >= NEED}


def evaluate(goal, rows):
    """`rows`: [{'date', 'sha', 'comparable', **goal_block()}] of later sessions, oldest first. Only complete blocks of
    comparable sessions (same identity, type, known weather and setup) certify: reached = met in the last two; improved
    = met once; not_improved = complete blocks, none met; worse = the last two medians above the baseline by more than
    NOISE_S; insufficient otherwise. Medians and the trend only describe."""
    cert, seen = [], set()
    for r in rows:                                # one recording certifies once, whatever its path
        if r.get('comparable') and r['complete'] and r.get('sha') not in seen:
            seen.add(r.get('sha'))
            cert.append(r)
    if goal.get('baseline') is None:
        return {'status': 'insufficient', 'rows': rows, 'why': 'no_baseline', 'trend': None}
    tr = trend([r['value'] for r in rows if r['value'] is not None])
    if not cert:
        why = 'no_session' if not rows else 'not_comparable' if any(r['complete'] for r in rows) else 'too_few_laps'
        return {'status': 'insufficient', 'rows': rows, 'why': why, 'trend': tr}
    last = cert[-2:]
    if len(last) == 2 and all(r['met'] for r in last):
        return {'status': 'reached', 'rows': rows, 'why': None, 'trend': tr}
    if len(last) == 2 and all(r['value'] - goal['baseline'] > NOISE_S for r in last):
        return {'status': 'worse', 'rows': rows, 'why': None, 'trend': tr}
    if any(r['met'] for r in cert):
        return {'status': 'improved', 'rows': rows, 'why': 'one_session' if len(cert) == 1 else 'not_repeated',
                'trend': tr}
    return {'status': 'not_improved', 'rows': rows, 'why': None, 'trend': tr}


def trend(values):
    """Theil-Sen slope per session (lower is better for segment time): 'improving' | 'worsening' | 'flat' when it
    moves less than NOISE_S over the series; None under 3 values. Descriptive only."""
    if len(values) < 3:
        return None
    slope = st.median((values[j] - values[i]) / (j - i) for i in range(len(values)) for j in range(i + 1, len(values)))
    move = slope * (len(values) - 1)
    return {'slope': round(slope, 4), 'label': 'flat' if abs(move) < NOISE_S else 'improving' if move < 0 else 'worsening'}

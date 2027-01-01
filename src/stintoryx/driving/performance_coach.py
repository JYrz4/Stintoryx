"""PERFORMANCE-COACH-01: the driver's performance coach over the recordings Stintoryx already reads (no Qt).

History: the catalogue index (stintoryx.sessions.race_catalog_index; verified laps, LMU lap time, session type, weather, setup
fingerprint). Detail of one session: stintoryx.telemetry.race_stint (isolated reader; sectors from LMU sector events, track
temperature, pit/impacts) with D1's own braking and acceleration events per lap (Lap Dist MEASURED). Nothing here
reads DuckDB, a game file or a corner catalogue: braking zones are named by their MEASURED Lap Dist, never by a
corner name, and no cause is attributed.

Comparability: one identity = LMU car entry + car class + circuit layout (LMU gives no car model, so another entry
is another identity); one session type at a time; a lap counts only when D1 verified it complete with LMU's own lap
time, outside the pits, without impacts, and within 107 % of the session's best (a slower lap is traffic, an error
or an incident: it is excluded, never explained).

Personal data: config/race_training.json (stintoryx.core.user_data.PERSONAL): goals, their evaluations and conclusions,
written only by the driver's clicks. A damaged file is never overwritten.
"""
from __future__ import annotations

from stintoryx.core.paths import USER_DIR
import statistics as st
import uuid
from datetime import datetime, timezone
from pathlib import Path

from stintoryx.core.json_store import update_json

TRAINING_PATH = USER_DIR / 'config' / 'race_training.json'
KIND, VERSION = 'nexo.race_training', 2
READS = (1, 2)          # COACH-02 writes version 2 (zone_time goals): an older Stintoryx refuses it untouched
SLOW, MIN_LAPS, ZONE_TOL_M, ZONE_SHARE = 1.07, 3, 35.0, 0.6
TYPES = ('Practice', 'Qualify', 'Race')


# -- history: the catalogue -----------------------------------------------------------------------------------------
def _session(entry):
    s = (entry or {}).get('session') or {}
    return s if s.get('file_sha256') and s.get('track_layout') and s.get('car_name') else None


def identity_of(s):
    return {'car': s['car_name'], 'car_class': s.get('car_class') or '', 'layout': s['track_layout'],
            'circuit': s.get('circuit_id') or s['track_layout']}


def ident_key(i):
    """CODEX-UI-REVIEW-01: circuit AND layout (two circuits may declare the same layout name, e.g. «GP»). An identity
    without its circuit (a goal saved before this) gets an empty circuit: it matches no session until recovered."""
    return f"{i['car']}|{i['car_class']}|{i.get('circuit') or ''}|{i['layout']}"


def goal_identity(goal, index):
    """The goal's full identity: as saved, or (goals saved without the circuit) recovered from the catalogue entry of
    its base session's SHA-256 when car, class and layout agree. None when it cannot be verified: the goal then stays
    descriptive (never evaluated against sessions of an unknown circuit)."""
    ident = goal.get('identity') or {}
    if ident.get('circuit'):
        return dict(ident)
    sha = (goal.get('base_session') or {}).get('sha')
    for entry in (index or {}).get('files', {}).values():
        s = _session(entry)
        if s is not None and s['file_sha256'] == sha:
            full = identity_of(s)
            same = all(full[k] == ident.get(k) for k in ('car', 'car_class', 'layout'))
            return full if same else None
    return None


def _laps(s):
    """(eligible, excluded): eligible = D1 verified complete laps with LMU's lap time; excluded = (lap, why)."""
    ok, out = [], []
    for lap in s.get('laps') or ():
        if not lap.get('complete_lap_verified') or lap.get('verification_status') != 'verified':
            out.append((lap.get('lap_number'), 'partial'))
        elif lap.get('time_source') != 'lmu_lap_time' or not isinstance(lap.get('recorded_lap_time_s'), (int, float)):
            out.append((lap.get('lap_number'), 'no_lap_time'))
        else:
            ok.append({'n': lap.get('lap_number'), 't': float(lap['recorded_lap_time_s']), 'uid': lap.get('lap_uid'),
                       'gps': (lap.get('gps_start_s'), lap.get('gps_end_s')), 'fuel_l': lap.get('fuel_used_l')})
    if ok:
        best = min(l['t'] for l in ok)
        out += [(l['n'], 'slow') for l in ok if l['t'] > best * SLOW]
        ok = [l for l in ok if l['t'] <= best * SLOW]
    return ok, out


def identities(index):
    """Every identity with at least one verified lap: [{'key', 'car', 'car_class', 'layout', 'sessions', 'laps'}]."""
    found = {}
    for entry in (index or {}).get('files', {}).values():
        s = _session(entry)
        if s is None:
            continue
        laps, _ = _laps(s)
        if not laps:
            continue
        i = identity_of(s)
        row = found.setdefault(ident_key(i), dict(i, key=ident_key(i), sessions=0, laps=0))
        row['sessions'] += 1
        row['laps'] += len(laps)
    return sorted(found.values(), key=lambda r: -r['laps'])


def contexts(index):
    """COACH-03: every LMU identity of the catalogue (entry, class, circuit, layout), also those with only partial
    segments (short tests): [{'key', 'car', 'car_class', 'circuit', 'layout', 'sessions', 'laps', 'partial', 'last'}].
    `laps` are the D1 eligible ones; `partial` counts recordings with partial segments and no eligible lap. The
    identity stays the comparison unit: grouping by car model is only how the selector shows them."""
    found, seen = {}, set()
    for entry in (index or {}).get('files', {}).values():
        s = _session(entry)
        if s is None or s['file_sha256'] in seen:
            continue
        seen.add(s['file_sha256'])
        laps, _ = _laps(s)
        i = identity_of(s)
        row = found.setdefault(ident_key(i), dict(i, key=ident_key(i), sessions=0, laps=0, partial=0, last=''))
        row['sessions'] += 1
        row['laps'] += len(laps)
        row['partial'] += 0 if laps or not (s.get('partial_segment_count') or 0) else 1
        row['last'] = max(row['last'], s.get('session_date') or '')
    return sorted(found.values(), key=lambda r: r['last'], reverse=True)


def history_verdict(rows):
    """COACH-03: observed change or supported improvement of the lap-time median, with the goals' own rule: the last
    two measurable sessions (>= MIN_LAPS eligible laps) both better than an earlier baseline beyond the noise (the
    larger of NOISE and the baseline's MAD) AND certifiable against it (same type, known equal weather and setup).
    {'status': insufficient | supported | worse | observed, 'delta', 'why', 'base', 'last'}; never a cause."""
    m = [r for r in rows if len(r['laps']) >= MIN_LAPS]
    if len(m) < 3:
        return {'status': 'insufficient', 'delta': None, 'why': 'sessions', 'base': None, 'last': None}
    base, last = m[-3], m[-2:]
    bs = stats([l['t'] for l in base['laps']])
    meds = [stats([l['t'] for l in s['laps']])['median'] for s in last]
    delta = round(meds[-1] - bs['median'], 3)
    noise = max(NOISE['lap_median'], bs['spread'] or 0.0)
    why = next((w for w in (certifiable(base, s) for s in last) if w != 'ok'), None)
    out = {'delta': delta, 'why': why, 'base': base['date'], 'last': last[-1]['date'], 'noise': round(noise, 3)}
    if why is None and all(bs['median'] - v > noise for v in meds):
        return dict(out, status='supported')
    if why is None and all(v - bs['median'] > noise for v in meds):
        return dict(out, status='worse')
    return dict(out, status='observed', why=why or 'within_noise')


def sessions(index, key, kind=None):
    """This identity's sessions with eligible laps, oldest first; `kind`: one session type or None (all)."""
    out, seen = [], set()
    for entry in (index or {}).get('files', {}).values():
        s = _session(entry)
        if s is None or ident_key(identity_of(s)) != key or (kind and s.get('session_type') != kind):
            continue
        if s['file_sha256'] in seen:
            continue                              # COACH-02: the same recording under two paths is ONE session
        seen.add(s['file_sha256'])
        laps, excluded = _laps(s)
        if not laps:
            continue
        meta = s.get('raw_metadata') or {}
        out.append({'sha': s['file_sha256'], 'file': s.get('file_name'), 'path': s.get('file_path'),
                    'date': s.get('session_date') or '', 'type': s.get('session_type'),
                    'weather': meta.get('WeatherConditions'), 'setup': setup_print(s.get('car_setup')),
                    'setup_changed': list((s.get('car_setup') or {}).get('changed_in_session') or ()),
                    'laps': laps, 'excluded': excluded, 'identity': identity_of(s)})
    return sorted(out, key=lambda r: r['date'])


_NOT_SETUP = ('VM_FUEL_LEVEL', 'VM_NUM_PITSTOPS', 'VM_PITSTOP_', 'VM_VIRTUAL_ENERGY')


def setup_print(car_setup):
    """A short fingerprint of the setup values LMU recorded (fuel, energy and pit plans left out), None if absent."""
    import hashlib
    values = (car_setup or {}).get('values')
    if not isinstance(values, dict) or not values:
        return None
    keep = sorted((k, str(v[1] if isinstance(v, list) and len(v) > 1 else v)) for k, v in values.items()
                  if not k.startswith(_NOT_SETUP))
    return hashlib.sha256(repr(keep).encode('utf-8')).hexdigest()[:10]


def mad(values):
    """Median absolute deviation (robust spread), None under two values."""
    if len(values) < 2:
        return None
    m = st.median(values)
    return st.median(abs(v - m) for v in values)


def stats(times):
    """CALCULATED from MEASURED LMU lap times: n, best, median, spread (MAD); None where too few laps."""
    if not times:
        return {'n': 0, 'best': None, 'median': None, 'spread': None}
    return {'n': len(times), 'best': min(times), 'median': st.median(times), 'spread': mad(times)}


def evolution(rows):
    """Per session: date, type, stats of its eligible laps (oldest first), for the history chart."""
    return [dict(stats([l['t'] for l in s['laps']]), date=s['date'], type=s['type'], sha=s['sha'], file=s['file'])
            for s in rows]


def comparable(a, b):
    """Why two sessions cannot be compared ('ok' when they can): identity, session type, weather."""
    if ident_key(a['identity']) != ident_key(b['identity']):
        return 'identity'
    if a['type'] != b['type']:
        return 'session_type'
    if a.get('weather') and b.get('weather') and a['weather'] != b['weather']:
        return 'weather'
    return 'ok'


def certifiable(a, b):
    """COACH-02: comparable() plus what certifying a goal or taking a reference across sessions needs: both weathers
    and both setup fingerprints known and equal. Anything else is shown as descriptive only."""
    why = comparable(a, b)
    if why != 'ok':
        return why
    if not (a.get('weather') and b.get('weather')):
        return 'weather_unknown'
    if not (a.get('setup') and b.get('setup')):
        return 'setup_unknown'
    if a.get('setup_changed') or b.get('setup_changed'):
        return 'setup_changed'                    # LMU recorded a setup change during that session
    return 'ok' if a['setup'] == b['setup'] else 'setup'


def differences(rows):
    """What keeps several sessions of one identity from being a controlled test: {'type' | 'weather' | 'setup':
    'differs' | 'unknown' | 'changed'}, empty when all three are recorded and equal. The same facts `certifiable`
    asks of a pair, all of them at once; never the cause of a time difference."""
    found = {}
    for key in ('type', 'weather', 'setup'):
        seen = {r.get(key) or None for r in rows}
        if len(seen - {None}) > 1:
            found[key] = 'differs'
        elif None in seen:
            found[key] = 'unknown'
    if 'setup' not in found and any(r.get('setup_changed') for r in rows):
        found['setup'] = 'changed'
    return found


# -- detail of one session: Stint + D1 events ---------------------------------------------------------------------
def detail_laps(stint, session):
    """The stint's laps that are eligible in the catalogue (same lap_uid), outside the pits and without impacts:
    [{'n', 't', 'sectors', 'track_c', 'wet', 'driving', 'gps'}], plus excluded (n, why)."""
    prefix = session['sha'] + ':'                # the catalogue's lap_uid carries the file's SHA-256 in front
    keep = {(l['uid'] or '')[len(prefix):] if (l['uid'] or '').startswith(prefix) else l['uid']: l
            for l in session['laps']}
    ok, out = [], []
    if stint.get('file_sha256') != session['sha']:
        return ok, out                            # another file: nothing of it is this session
    for lap in stint.get('laps') or ():
        cat = keep.get(lap.get('lap_uid'))
        if cat is None:
            continue
        if lap.get('pit'):
            out.append((cat['n'], 'pit'))
        elif lap.get('impacts') or lap.get('detached'):
            out.append((cat['n'], 'impact'))
        else:
            temp = ((lap.get('channels') or {}).get('Track Temperature') or {}).get('values') or [{}]
            sec = lap.get('sectors') or {}         # S1 MEASURED, S2/S3 CALCULATED by Stint; only when they add up
            sectors = [sec.get(k) for k in ('s1', 's2', 's3')] if sec.get('status') == 'ok' else [None] * 3
            ok.append({'n': cat['n'], 't': cat['t'], 'gps': cat['gps'], 'sectors': sectors,
                       'track_c': temp[0].get('avg'), 'driving': lap.get('driving') or {}})
    return ok, out


def zones(laps, tol=ZONE_TOL_M, share=ZONE_SHARE):
    """Braking zones repeated in most laps: D1 brake events grouped by their MEASURED start (Lap Dist), one per lap
    (the strongest). [{'id', 'at_m', 'laps': {n: event}}], ordered along the lap."""
    events = sorted(((e['m'], l['n'], e) for l in laps for e in (l['driving'].get('brake') or ())
                     if isinstance(e.get('m'), (int, float))), key=lambda x: x[0])
    groups, cur = [], []
    for item in events:
        if cur and item[0] - cur[-1][0] > tol:
            groups.append(cur)
            cur = []
        cur.append(item)
    if cur:
        groups.append(cur)
    out = []
    for g in groups:
        per = {}
        for m, n, e in g:
            if n not in per or (e.get('peak') or 0) > (per[n].get('peak') or 0):
                per[n] = e
        if len(per) >= max(MIN_LAPS, share * len(laps)):
            out.append({'at_m': round(st.median(e['m'] for e in per.values())), 'laps': per})
    for k, z in enumerate(out, 1):
        z['id'] = f'Z{k}'
    return out


ZONE_METRICS = {'brake_m': 'm', 'entry_kmh': 'entry_kmh', 'min_kmh': 'min_kmh', 'gas_s': 'gas_s'}


def zone_values(zone, metric):
    return {n: e[ZONE_METRICS[metric]] for n, e in zone['laps'].items()
            if isinstance(e.get(ZONE_METRICS[metric]), (int, float))}


def _corr(xs, ys):
    """Spearman rank correlation, None when it cannot be computed. COACH-02: average ranks for ties (ordinal ranks
    let the input order fabricate a correlation, e.g. three identical laps "following" the lap order)."""
    from stintoryx.driving.performance_lab import spearman
    return spearman(xs, ys)


def _why(values_by_lap, laps):
    """'conditions' when the value follows the lap order or the track temperature (evolution during the session:
    fuel, tyres or track; not separable here), else 'execution' (spread around your own best)."""
    ns = [n for n in values_by_lap]
    order = _corr(ns, [values_by_lap[n] for n in ns])
    temp = {l['n']: l['track_c'] for l in laps if isinstance(l['track_c'], (int, float))}
    tn = [n for n in ns if n in temp]
    tcorr = _corr([temp[n] for n in tn], [values_by_lap[n] for n in tn]) \
        if tn and max(temp[n] for n in tn) - min(temp[n] for n in tn) >= 3 else None
    if order is not None and abs(order) >= 0.6:
        return 'conditions', 'lap_order', round(order, 2)
    if tcorr is not None and abs(tcorr) >= 0.6:
        return 'conditions', 'track_temp', round(tcorr, 2)
    return 'execution', None, None


def opportunities(laps, zs):
    """Repeated losses against the driver's own best in this session, largest first. Each: {'kind', 'class'
    (execution | conditions), 'metric', 'zone'/'sector', 'value' (now), 'best', 'size', 'laps' (examples), ...}.
    Sizes are CALCULATED; no cause is given ('conditions' only says the value follows lap order or track temp)."""
    out = []
    if len(laps) < MIN_LAPS:
        return out
    times = {l['n']: l['t'] for l in laps}
    s = stats(list(times.values()))
    cls, why, r = _why(times, laps)
    out.append({'kind': 'consistency', 'class': cls, 'why': why, 'r': r, 'metric': 'lap_spread', 'value': s['spread'],
                'best': s['best'], 'median': s['median'], 'size': round(s['median'] - s['best'], 3),
                'laps': sorted(times, key=times.get)[-2:]})
    for k in range(3):
        vals = {l['n']: l['sectors'][k] for l in laps if len(l['sectors']) > k and isinstance(l['sectors'][k], (int, float))}
        if len(vals) < MIN_LAPS:
            continue
        best, med = min(vals.values()), st.median(vals.values())
        cls, why, r = _why(vals, laps)
        losing = sum(1 for v in vals.values() if v - best > 0.1)
        if med - best > 0.05 and losing >= MIN_LAPS:          # repeated, not a single slow lap
            out.append({'kind': 'sector', 'sector': k + 1, 'class': cls, 'why': why, 'r': r, 'metric': 'sector_median',
                        'value': round(med, 3), 'best': round(best, 3), 'size': round(med - best, 3),
                        'losing': losing, 'n': len(vals), 'laps': sorted(vals, key=vals.get)[-2:]})
    fast = set(sorted(times, key=times.get)[:max(2, len(times) // 3)])
    found = []
    for z in zs:
        for metric in ('min_kmh', 'brake_m', 'gas_s'):
            vals = zone_values(z, metric)
            f = [v for n, v in vals.items() if n in fast]
            rest = [v for n, v in vals.items() if n not in fast]
            if len(vals) < MIN_LAPS or len(f) < 2 or len(rest) < 2:
                continue
            spread = mad(list(vals.values())) or 0.0
            gap = st.median(f) - st.median(rest)
            floor = {'min_kmh': 1.5, 'brake_m': 8.0, 'gas_s': 0.08}[metric]   # below: inside the measurement step
            effect = abs(gap) / max(spread, floor)
            if abs(gap) < floor or effect < 1.0:
                continue                          # no clear difference between your fast laps and the rest
            cls, why, r = _why(vals, laps)
            ref = st.median(f)
            found.append({'kind': 'zone', 'zone': z['id'], 'at_m': z['at_m'], 'class': cls, 'why': why, 'r': r,
                          'metric': metric, 'value': round(st.median(vals.values()), 3), 'best': round(ref, 3),
                          'spread': round(spread, 3), 'gap_fast': round(gap, 3), 'effect': round(effect, 2),
                          'size': None, 'n': len(vals), 'fast': sorted(fast),
                          'laps': sorted(vals, key=lambda n: abs(vals[n] - ref))[-2:]})   # furthest from it
    found.sort(key=lambda o: -o['effect'])
    timed = sorted((o for o in out if o['size'] is not None and o['kind'] != 'consistency'), key=lambda o: -o['size'])
    return [out[0]] + timed + found[:4]


def setup_split(rows):
    """Sessions of one identity and type with different setup fingerprints: per fingerprint the median of its
    eligible laps. A difference is a HYPOTHESIS for the Engineer (conditions and driving also differ), never a cause."""
    by = {}
    for s in rows:
        if s.get('setup'):
            by.setdefault(s['setup'], []).extend(l['t'] for l in s['laps'])
    return {k: stats(v) for k, v in by.items() if len(v) >= MIN_LAPS} if len(by) > 1 else {}


# -- training plans ---------------------------------------------------------------------------------------------------
CATEGORIES = ('braking', 'entry', 'rotation', 'apex', 'exit', 'traction', 'consistency')
PRIORITY = {'braking_confidence': 'braking', 'traction': 'traction', 'rotation': 'rotation',
            'steering_response': 'entry', 'mid_stability': 'apex'}


def _category(o):
    if o['kind'] == 'zone':
        return {'brake_m': 'braking', 'min_kmh': 'apex', 'gas_s': 'exit'}[o['metric']]
    return 'consistency'


def drills(opps, profile=None, limit=3):
    """Short, measurable exercises for this session's opportunities ('execution' first), ordered by the driver's
    documented priorities. Each: {'category', 'metric', 'zone'/'sector', 'at_m', 'laps', 'baseline', 'target'}.
    A rotation drill is offered only as the driver's priority and is measured by minimum speed (no rotation channel
    is accredited)."""
    prio = [PRIORITY[p] for p in (profile or {}).get('priorities') or () if p in PRIORITY]
    rank = {c: k for k, c in enumerate(prio)}
    out = []
    for o in opps:
        cat = _category(o)
        if o['class'] != 'execution' and o['kind'] != 'consistency':
            continue                              # a value that follows conditions is not a driving drill
        d = {'category': cat, 'metric': o['metric'], 'zone': o.get('zone'), 'at_m': o.get('at_m'),
             'sector': o.get('sector'), 'laps': 8 if cat == 'consistency' else 5, 'baseline': None, 'target': None,
             'from': o}
        if o['metric'] == 'lap_spread':
            d.update(baseline=o['value'], target=None if o['value'] is None else round(o['value'] * 0.7, 3))
        elif o['metric'] == 'sector_median':
            d.update(category='consistency', baseline=o['value'], target=round(o['value'] - o['size'] / 2, 3))
        elif o['metric'] in ('brake_m', 'min_kmh', 'gas_s'):
            # the reference is what YOUR fast laps of this session did there; the goal is to get closer to it
            d.update(reference=o['best'], baseline=round(abs(o['value'] - o['best']), 3), target=NOISE[o['metric']])
            if o['metric'] == 'gas_s':
                d['category'] = 'traction' if rank.get('traction', 99) < rank.get('exit', 99) else 'exit'
        out.append(d)
    if 'rotation' in prio:
        apex = next((d for d in out if d['metric'] == 'min_kmh'), None)
        if apex is not None:                       # the same exercise, named by the driver's priority, not twice
            out.remove(apex)
            out.append(dict(apex, category='rotation'))
    out.sort(key=lambda d: (rank.get(d['category'], 50), -(d['from'].get('size') or d['from'].get('effect') or 0)))
    seen, one = set(), []
    for d in out:                                  # one exercise per category: short, focused practice
        if d['category'] not in seen:
            seen.add(d['category'])
            one.append(d)
    return one[:limit]


def metric_value(spec, laps, zs):
    """The value of a goal's metric in one session's eligible detail laps (None when not measurable there)."""
    if len(laps) < MIN_LAPS:
        return None
    if spec['metric'] in ('lap_spread', 'lap_median'):
        s = stats([l['t'] for l in laps])
        return s['spread'] if spec['metric'] == 'lap_spread' else s['median']
    if spec['metric'] == 'sector_median':
        v = [l['sectors'][spec['sector'] - 1] for l in laps if len(l['sectors']) >= spec['sector']
             and isinstance(l['sectors'][spec['sector'] - 1], (int, float))]
        return st.median(v) if len(v) >= MIN_LAPS else None
    z = next((z for z in zs if abs(z['at_m'] - spec['at_m']) <= ZONE_TOL_M), None)
    if z is None:
        return None
    vals = list(zone_values(z, spec['metric']).values())
    if len(vals) < MIN_LAPS:
        return None
    return round(abs(st.median(vals) - spec['reference']), 3)     # distance to your fast-lap reference


LOWER_IS_BETTER = {'lap_spread': True, 'lap_median': True, 'sector_median': True, 'brake_m': True, 'min_kmh': True,
                   'gas_s': True, 'zone_time': True}
NOISE = {'lap_spread': 0.03, 'lap_median': 0.05, 'sector_median': 0.03, 'brake_m': 5.0, 'min_kmh': 1.0,
         'gas_s': 0.03, 'zone_time': 0.05}           # zone_time: stintoryx.driving.performance_lab.NOISE_S (evaluated there)


def evaluate(goal, after):
    """`after`: [{'date', 'sha', 'value', 'n'}] sessions recorded after the goal's baseline, oldest first.
    {'status': insufficient | sustained | improved | not_improved | worse | reached, 'rows', 'why'}: sustained =
    better than the baseline beyond the metric's noise in the last two measurable sessions."""
    rows = [r for r in after if r['value'] is not None and r['n'] >= MIN_LAPS]
    base, low, noise = goal['baseline'], LOWER_IS_BETTER[goal['metric']], NOISE[goal['metric']]
    if base is None:
        return {'status': 'insufficient', 'rows': rows, 'why': 'no_baseline'}
    if not rows:
        return {'status': 'insufficient', 'rows': rows, 'why': 'no_session' if not after else 'too_few_laps'}

    def better(v):
        return (base - v if low else v - base) > noise

    def worse(v):
        return (v - base if low else base - v) > noise
    last = rows[-2:]
    target = goal.get('target')
    if target is not None and len(last) == 2 and all((v['value'] <= target) if low else (v['value'] >= target)
                                                     for v in last):
        return {'status': 'reached', 'rows': rows, 'why': None}
    if len(last) == 2 and all(better(r['value']) for r in last):
        return {'status': 'sustained', 'rows': rows, 'why': None}
    if all(worse(r['value']) for r in last):
        return {'status': 'worse', 'rows': rows, 'why': None}
    if better(rows[-1]['value']):
        return {'status': 'improved', 'rows': rows, 'why': 'one_session' if len(rows) == 1 else 'not_repeated'}
    return {'status': 'not_improved', 'rows': rows, 'why': None}


# -- goals: the driver's training record --------------------------------------------------------------------------
def _empty():
    return {'kind': KIND, 'version': VERSION, 'goals': []}


def load(path=TRAINING_PATH):
    """(data, error): 'unreadable' | 'foreign' leaves the file untouched and refuses every write."""
    import json
    path = Path(path)
    if not path.exists():
        return _empty(), None
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, UnicodeError):
        return _empty(), 'unreadable'
    if not isinstance(data, dict) or data.get('kind') != KIND or data.get('version') not in READS \
            or not isinstance(data.get('goals'), list):
        return _empty(), 'foreign'
    return dict(data, goals=[g for g in data['goals'] if isinstance(g, dict) and isinstance(g.get('id'), str)]), None


def _write(path, change):
    if load(path)[1]:
        raise ValueError(load(path)[1])

    def guarded(data):
        if not data:
            data.update(_empty())
        change(data)
        data['version'] = VERSION                 # a version-1 record is upgraded in place, goals kept
    update_json(Path(path), guarded)


def _now():
    return datetime.now(timezone.utc).isoformat()


def create_goal(driver, demo, identity, session_type, drill, session, path=TRAINING_PATH):
    """A goal from one drill and the session it was measured on (the baseline)."""
    if demo:
        raise ValueError('demo')                  # the coach reads REAL recordings only
    if not (driver or '').strip():
        raise ValueError('driver')
    g = {'id': uuid.uuid4().hex[:12], 'created': _now(), 'driver': driver.strip()[:60], 'demo': False,
         'identity': {k: identity.get(k) or '' for k in ('car', 'car_class', 'circuit', 'layout')}, 'type': session_type,
         'category': drill['category'], 'metric': drill['metric'], 'zone': drill.get('zone'),
         'at_m': drill.get('at_m'), 'sector': drill.get('sector'), 'laps': drill['laps'],
         'reference': drill.get('reference'),
         'baseline': drill['baseline'], 'target': drill['target'],
         'base_session': {'sha': session['sha'], 'file': session['file'], 'date': session['date'],
                          'weather': session.get('weather'), 'setup': session.get('setup'),
                          'setup_changed': list(session.get('setup_changed') or ())},
         'evaluation': None, 'conclusion': None, 'closed': None}
    for k in ('levels', 'level', 'success', 'focus', 'ref_lap', 'lab'):   # COACH-02 segment drills
        if drill.get(k) is not None:
            g[k] = drill[k]
    _write(path, lambda data: data['goals'].append(g))
    return g


def update_goal(goal_id, path=TRAINING_PATH, **changes):
    """evaluation (the last evaluate()) or conclusion + closed; anything else is refused."""
    if set(changes) - {'evaluation', 'conclusion', 'closed', 'level', 'target'}:
        raise ValueError('field')
    found = []

    def change(data):
        for g in data['goals']:
            if g['id'] == goal_id:
                g.update(changes)
                found.append(dict(g))
    _write(path, change)
    if not found:
        raise ValueError('unknown')
    return found[0]


def goals_for(data, driver, key=None, index=None):
    """This driver's goals (REAL only), optionally of one identity key, oldest first. With `index`, a goal saved
    without its circuit is matched through goal_identity() (its base session's catalogue entry)."""
    who = (driver or '').strip().casefold()

    def key_of(g):
        full = goal_identity(g, index) if index is not None else g['identity']
        return ident_key(full) if full else None
    return [g for g in data['goals'] if g.get('driver', '').casefold() == who and not g.get('demo')
            and (key is None or key_of(g) == key)]


# -- the Engineer reads the coach's conclusions, never its reasoning -----------------------------------------------
_SNAPSHOT = None


PARTS = ('session', 'drills', 'goals')          # ENGINEER-AI-03: [(kind, text)] each, kind = the line's label


def publish(snapshot):
    """{'identity', 'lines', 'session', 'drills', 'goals'}: what the coach concluded for one identity (None: nothing
    shown). The Engineer reads these texts; it never reruns the coach's reasoning."""
    global _SNAPSHOT
    if snapshot is None:
        _SNAPSHOT = None
        return
    _SNAPSHOT = {'identity': dict(snapshot['identity']), 'lines': [str(x) for x in snapshot['lines']]}
    for part in PARTS:                             # (kind, text) or (kind, text, structured evidence)
        _SNAPSHOT[part] = [(str(x[0]), str(x[1])) + ((list(x[2]),) if len(x) > 2 and x[2] else ())
                           for x in snapshot.get(part) or ()]


def snapshot():
    if _SNAPSHOT is None:
        return None
    out = {'identity': dict(_SNAPSHOT['identity']), 'lines': list(_SNAPSHOT['lines'])}
    out.update({part: list(_SNAPSHOT.get(part) or ()) for part in PARTS})
    return out

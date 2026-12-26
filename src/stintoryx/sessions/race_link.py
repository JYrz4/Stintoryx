"""RACE-DATA-01: verifiable link between an LMU race result (XML) and the telemetry recordings of that race (no Qt,
no DuckDB: the recordings are the History catalogue's RealSessionInfo, which already carries D1's verified laps).

A recording belongs to a race only on evidence, never because the car, the circuit or an approximate time agree:
* identity: LMU entry (XML VehName = recording CarName), class, circuit, layout and session type;
* time: the recording's UTC RecordingTime inside the session's UTC span (LMU's <DateTime>; the local TimeString is never
  used: a copy read in another time zone would move it);
* the LMU lap-time sequence: both sources write LMU's own lap clock, so the recording's lap n has the XML lap n+k's time
  to the millisecond; every overlapping lap must agree;
* the clocks: the XML session time (et) of those laps against the recording's GPS Time (same clock in LMU): their
  offset must be stable.
The driver is not identified: LMU does not write it in a recording (NOT AVAILABLE).
"""
from __future__ import annotations

import statistics as st
from datetime import datetime, timezone

LAP_TOL_S = 0.002            # same LMU lap clock in both files: float32 vs 4 decimals
MIN_LAPS = 3                 # matched laps for a confirmation
EARLY_S = 120                # a recording may start this much before LMU's session start
ANCHOR_S = 1.0               # same session clock: a lap's XML et_start and recording GPS start (real: 0.03-0.07)
RESIDUAL_S = 0.15            # each paired lap's clock offset within this of the median (10 Hz grid)
STATUSES = ('confirmed', 'probable', 'incompatible', 'insufficient')


def _same(a, b):
    """'ok' | 'differs' | 'unknown' (one side missing), case and spacing insensitive."""
    if not a or not b:
        return 'unknown'
    norm = lambda s: ' '.join(str(s).casefold().split())
    return 'ok' if norm(a) == norm(b) else 'differs'


def recording_utc(meta):
    """LMU's RecordingTime ('2026-11-06T16_01_55Z', UTC) as epoch seconds, None when absent or malformed."""
    try:
        return datetime.strptime((meta or {}).get('RecordingTime') or '', '%Y-%m-%dT%H_%M_%SZ').replace(
            tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def race_facts(analysis):
    r = analysis['race']
    laps = [{'lap': l['lap'], 't': l['time_s'], 'start': l.get('et_start'), 'end': l.get('et'), 'pit': l['pit']}
            for l in analysis.get('laps') or ()]
    ends = [l['end'] for l in laps if l['end'] is not None]
    return {'entry': r.get('vehicle'), 'model': r.get('car'), 'car_class': r.get('car_class'), 'track': r.get('track'),
            'course': r.get('course'), 'session': r.get('session'), 'start_utc': r.get('start_utc'),
            'start_source': r.get('start_source'), 'end_session_s': max(ends) if ends else None, 'laps': laps}


def recording_facts(session):
    """From a catalogue RealSessionInfo: identity, UTC recording start and its D1 laps with LMU's lap time."""
    meta = getattr(session, 'raw_metadata', None) or {}
    laps = [{'n': l.lap_number, 't': l.recorded_lap_time_s if l.time_source == 'lmu_lap_time' else None,
             'start': l.gps_start_s, 'end': l.gps_end_s, 'verified': bool(l.complete_lap_verified),
             'uid': l.lap_uid} for l in session.laps]
    return {'path': session.file_path, 'file': session.file_name, 'sha': getattr(session, 'file_sha256', None),
            'entry': session.car_name or meta.get('CarName'), 'car_class': session.car_class or meta.get('CarClass'),
            'track': meta.get('TrackName') or session.circuit_id, 'course': session.track_layout or meta.get('TrackLayout'),
            'session_type': session.session_type or meta.get('SessionType'), 'utc': recording_utc(meta),
            'duration_s': getattr(session, 'gps_duration_s', None),
            'weather': meta.get('WeatherConditions'), 'laps': laps,
            # RACE-DATA-02: an epoch recovered by SEGMENT-01 (k of n) of the original above; copies with the same SHA
            'segment': getattr(session, 'segment', None), 'segment_of': getattr(session, 'segment_of', None),
            'copies': list(getattr(session, 'copies', None) or ())}


def _pairs(race, rec):
    """Recording laps paired with the XML lap that STARTS at the same session time (|GPS start - et_start| <= ANCHOR_S:
    LMU writes both on its session clock), then compared by LMU lap time. (pairs, comparable, matched, mismatched)."""
    from bisect import bisect_left, bisect_right
    xml = sorted((l for l in race['laps'] if l['start'] is not None), key=lambda l: l['start'])
    starts = [x['start'] for x in xml]
    pairs = []
    for l in rec['laps']:
        if l['start'] is None:
            continue
        # RACE-DATA-02: indexed by start (identical pairs: the same |start - et_start| <= ANCHOR_S rule)
        near = [x for x in xml[bisect_left(starts, l['start'] - ANCHOR_S):bisect_right(starts, l['start'] + ANCHOR_S)]
                if abs(x['start'] - l['start']) <= ANCHOR_S]
        if len(near) == 1:
            pairs.append((l, near[0]))
    comparable = [(a, b) for a, b in pairs if a['t'] is not None and b['t']]
    matched = [(a, b) for a, b in comparable if round(abs(a['t'] - b['t']), 6) <= LAP_TOL_S]
    mismatched = [(a, b) for a, b in comparable if round(abs(a['t'] - b['t']), 6) > LAP_TOL_S]
    return pairs, comparable, matched, mismatched


def link(race, rec):
    """{'status', 'checks': [(name, result, xml value, recording value)], 'offset' (recording lap n = XML lap n+k),
    'matched', 'overlap' (comparable pairs), 'clock_s' (median GPS start - et_start), 'clock_spread_s', 'reasons',
    'laps': {recording lap n: XML lap} (confirmed only)}.

    Precedence: a MEASURED contradiction (identity field, UTC window, a lap at the same session time with another LMU
    time, an unstable clock) makes it incompatible; then missing evidence (no session UTC of its own, no lap at a common
    session time) makes it insufficient; then fewer than MIN_LAPS agreeing laps or an unknown identity field makes it
    probable; otherwise confirmed."""
    checks = [('entry', _same(race['entry'], rec['entry']), race['entry'], rec['entry']),
              ('class', _same(race['car_class'], rec['car_class']), race['car_class'], rec['car_class']),
              ('circuit', _same(race['track'], rec['track']), race['track'], rec['track']),
              ('layout', _same(race['course'], rec['course']), race['course'], rec['course']),
              ('session', _same(race['session'] and 'Race', rec['session_type']), 'Race', rec['session_type']),
              ('driver', 'unknown', None, None)]               # LMU writes no driver in a recording
    pairs, comparable, matched, mismatched = _pairs(race, rec)
    offsets = [a['start'] - b['start'] for a, b in matched]
    clock = round(st.median(offsets), 3) if offsets else None
    spread = round(max(offsets) - min(offsets), 3) if len(offsets) >= 2 else None
    residual = max((abs(o - clock) for o in offsets), default=0.0) if offsets else None
    ks = {b['lap'] - a['n'] for a, b in matched}
    stable = bool(matched) and not mismatched and (residual or 0) <= RESIDUAL_S
    start, utc = race['start_utc'], rec['utc']
    if start is None or utc is None or race['end_session_s'] is None or race.get('start_source') != 'xml_session':
        time_check = 'unknown'                            # only the session's own UTC start anchors the window
    elif start - EARLY_S <= utc <= start + race['end_session_s']:
        time_check = 'ok'
    elif utc < start - EARLY_S and len(matched) >= MIN_LAPS and stable:
        # a resumed race's result repeats the laps of earlier sittings on the same session clock: a recording made
        # before this sitting is of those laps only when their session times AND lap times agree
        time_check = 'earlier_sitting'
    else:
        time_check = 'differs'
    checks.append(('time', time_check, start, utc))
    reasons = [name for name, res, _a, _b in checks if res == 'differs']
    if mismatched:
        reasons.append('lap_times')                       # the same session moment with another LMU lap time
    if matched and (residual or 0) > RESIDUAL_S:
        reasons.append('clock')
    if len(ks) > 1:
        reasons.append('numbering')                       # the lap numbering jumps inside the recording
    if reasons:
        status = 'incompatible'
    elif not comparable or time_check == 'unknown' and not matched:
        status = 'insufficient'
        reasons.append('no_common_laps' if not comparable else 'no_session_utc')
    elif len(matched) >= MIN_LAPS and time_check in ('ok', 'earlier_sitting') \
            and all(res == 'ok' for name, res, _a, _b in checks if name in ('entry', 'circuit', 'layout', 'session')):
        status = 'confirmed'
    else:
        status = 'probable'
        reasons.append('few_laps' if len(matched) < MIN_LAPS else 'no_session_utc' if time_check == 'unknown'
                       else 'identity_unknown')
    k = next(iter(ks)) if len(ks) == 1 else None
    return {'status': status, 'checks': checks, 'offset': k, 'matched': len(matched), 'overlap': len(comparable),
            'clock_s': clock, 'clock_spread_s': spread, 'reasons': reasons, 'time': time_check,
            # navigation and coverage: only laps whose LMU time agrees AND that D1 verified complete (a cut segment
            # at the same session moment stays context, never a lap to open)
            'laps': {a['n']: b['lap'] for a, b in matched if a.get('verified')} if status == 'confirmed' else {},
            'context': {a['n']: b['lap'] for a, b in pairs} if status == 'confirmed' else {}}


def link_all(race, recordings):
    """Every catalogue recording that could be of this race, each with its link. Two confirmed recordings claiming the
    same XML laps are both downgraded to probable ('ambiguous'); confirmed recordings of distinct laps add up."""
    out = []
    for session in recordings:
        rec = recording_facts(session)
        if _same(race['track'], rec['track']) == 'differs' or str(rec['session_type'] or '')[:1] not in ('R', ''):
            continue                                       # another circuit or a practice: not a candidate at all
        out.append(dict(link(race, rec), recording=rec))
    confirmed = [x for x in out if x['status'] == 'confirmed']
    clash = [a for a in confirmed if any(b is not a and set(a['laps'].values()) & set(b['laps'].values())
                                         for b in confirmed)]      # decided for all before any is downgraded
    for a in clash:
        a.update(status='probable', laps={})
        a['reasons'].append('ambiguous')
    order = {s: k for k, s in enumerate(STATUSES)}
    return sorted(out, key=lambda x: (order[x['status']], -(x['matched'] or 0)))


def confirmed(links):
    return [x for x in links if x['status'] == 'confirmed']


# -- result files of the same race (saved and resumed) ----------------------------------------------------------------------
def signature(analysis):
    """{(lap, LMU lap time to 0.1 ms)} of the player's timed laps."""
    return {(l['lap'], round(l['time_s'], 4)) for l in analysis.get('laps') or () if l.get('time_s')}


def chains(signatures):
    """`signatures`: {key: signature()}. Groups the result files of ONE race: LMU writes, at every resumed sitting, a
    result that repeats the laps already driven (same lap numbers, same lap times to 0.1 ms). Two files sharing at least
    MIN_LAPS identical (lap, time) pairs are the same race. Returns [[keys]] with the longest file first."""
    keys = list(signatures)
    parent = {k: k for k in keys}

    def root(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            if len(signatures[a] & signatures[b]) >= MIN_LAPS:
                parent[root(a)] = root(b)
    groups = {}
    for k in keys:
        groups.setdefault(root(k), []).append(k)
    return [sorted(g, key=lambda k: -len(signatures[k])) for g in groups.values()]


def sittings(files):
    """`files`: [{'key', 'start_utc', 'signature'}] of ONE chain. Ordered by LMU's UTC start, each file's laps split into
    'carried' (the same lap and time as an earlier file of the chain), 'replaced' (a lap number an earlier file had with
    another time: driven again after reloading a save) and 'new'. MEASURED from LMU's results; nothing is inferred
    about what happened between sittings."""
    seen = {}
    out = []
    for f in sorted(files, key=lambda f: (f.get('start_utc') or 0)):
        sig = f['signature']
        carried = {x for x in sig if seen.get(x[0]) == x[1]}
        replaced = {x for x in sig if x[0] in seen and seen[x[0]] != x[1]}
        new = sig - carried - replaced
        laps = sorted(n for n, _t in sig)
        out.append({'key': f['key'], 'start_utc': f.get('start_utc'), 'laps': len(sig), 'carried': len(carried),
                    'replaced': len(replaced), 'new': len(new), 'first_new': min((n for n, _t in new), default=None),
                    'last': laps[-1] if laps else None})
        for n, t in sig:
            seen[n] = t
    return out


# -- reconstruction ------------------------------------------------------------------------------------------------
def timeline(analysis, links):
    """One row per XML lap: the LMU result (MEASURED) and, from a CONFIRMED recording, its own lap (number, LMU time,
    GPS interval, D1 verification). Laps no confirmed recording covers have telemetry None; recording laps without an
    XML lap (formation, the start) are returned apart. Nothing is filled in."""
    tel = {}
    extra = []
    for x in confirmed(links):
        rec = x['recording']
        mapped = x['laps']                         # recording lap n -> XML lap: agreeing and D1-verified
        context = x.get('context') or {}           # every lap at a common session moment (partial ones included)
        for l in rec['laps']:
            xml_lap = mapped.get(l['n'], context.get(l['n']))
            agrees = l['n'] in mapped
            row = {'file': rec['file'], 'path': rec['path'], 'sha': rec.get('sha'), 'n': l['n'], 't': l['t'],
                   'gps': (l['start'], l['end']), 'verified': l['verified'], 'uid': l['uid'], 'matched': agrees}
            if xml_lap in {r['lap'] for r in analysis.get('laps') or ()}:
                tel[xml_lap] = row
            else:
                extra.append(row)
    rows = []
    stint_of = {}
    for s in analysis.get('stints') or ():
        for lap in range(s['first'], s['last'] + 1):
            stint_of[lap] = s['n']
    for l in analysis.get('laps') or ():
        rows.append({'lap': l['lap'], 'stint': stint_of.get(l['lap']),
                     'xml': {k: l.get(k) for k in ('time_s', 'et_start', 'et', 'p', 'cp', 'pit', 'out', 'fuel_pct',
                                                   've_pct', 'wear_pct', 'compound')},
                     'tel': tel.get(l['lap'])})
    return {'rows': rows, 'extra': extra, 'covered': sum(1 for r in rows if r['tel'] and r['tel']['matched']),
            'laps': len(rows)}

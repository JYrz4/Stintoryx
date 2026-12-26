"""RACE-DATA-01: the analysis of one reconstructed race (no Qt). Input: stintoryx.sessions.race_analysis.analyze() of the LMU result
and, optionally, the Stint detail of a CONFIRMED recording (track temperature, sectors, pits, impacts per lap).

Every item carries its kind: 'measured' (LMU's result or the recording), 'calculated' (formula on measured values),
'correlation' (an association, never a cause), 'hypothesis', or 'na' (not available). Pace change inside a stint is
'observable': fuel burn, track evolution, traffic and tyres all move it, and none is singled out.
"""
from __future__ import annotations

import statistics as st

WINDOW, MIN_GREEN, SLOW_MAD, SLOW_MIN_S = 5, 5, 3.0, 1.0


def _green(analysis):
    """Laps that say something about pace: timed, not a pit in-lap or out-lap, not the first lap."""
    return [l for l in analysis.get('laps') or () if l.get('time_s') and not l.get('pit') and not l.get('out')
            and l['lap'] > 1]


def mad(v):
    if len(v) < 2:
        return None
    m = st.median(v)
    return st.median(abs(x - m) for x in v)


def rolling(analysis, window=WINDOW):
    """[(lap, rolling median of the last `window` green laps OF THE SAME STINT)] (CALCULATED): it restarts at every stop,
    so a change between stints never reads as a trend inside one."""
    green = _green(analysis)
    out = []
    for s in analysis.get('stints') or ():
        mine = [l for l in green if s['first'] <= l['lap'] <= s['last']]
        for k in range(window - 1, len(mine)):
            out.append((mine[k]['lap'], round(st.median(l['time_s'] for l in mine[k - window + 1:k + 1]), 3)))
    return out


def _slope(points):
    if len(points) < 3:
        return None
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    mx, my = st.mean(xs), st.mean(ys)
    den = sum((x - mx) ** 2 for x in xs)
    return None if den == 0 else round(sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den, 4)


def stints(analysis):
    """Per stint: laps, green laps, median, MAD, trend (s/lap), first-5 vs last-5 green median ('observable change'),
    compound; 'complete' when it ended in a stop or the race was finished; 'compatible' for comparing = complete with at
    least MIN_GREEN green laps."""
    finished = ((analysis.get('summary') or {}).get('finish') or '').casefold().startswith('finished')
    green = {l['lap']: l for l in _green(analysis)}
    all_stints = analysis.get('stints') or []
    out = []
    for k, s in enumerate(all_stints):
        g = [green[n] for n in range(s['first'], s['last'] + 1) if n in green]
        times = [l['time_s'] for l in g]
        last_lap = next((l for l in analysis.get('laps') or () if l['lap'] == s['last']), {})
        complete = k < len(all_stints) - 1 or finished or bool(last_lap.get('pit'))   # it ended with a pit entry
        change = None
        if len(times) >= 2 * WINDOW:
            change = round(st.median(times[-WINDOW:]) - st.median(times[:WINDOW]), 3)
        out.append({'n': s['n'], 'first': s['first'], 'last': s['last'], 'laps': s['laps'], 'green': len(g),
                    'median': round(st.median(times), 3) if times else None,
                    'mad': None if mad(times) is None else round(mad(times), 3),
                    'trend': _slope([(l['lap'], l['time_s']) for l in g]), 'change': change,
                    'compound': s.get('compound'), 'complete': complete,
                    'compatible': complete and len(g) >= MIN_GREEN})
    return out


def compare_stints(rows):
    """Differences between compatible stints of the same compound (when known), each against the first such stint."""
    ok = [r for r in rows if r['compatible']]
    out = []
    for r in ok[1:]:
        base = next((b for b in ok if b['compound'] == r['compound'] or not (b['compound'] and r['compound'])), None)
        if base is None or base is r:
            continue
        out.append({'n': r['n'], 'base': base['n'], 'median_delta': round(r['median'] - base['median'], 3),
                    'mad_delta': None if None in (r['mad'], base['mad']) else round(r['mad'] - base['mad'], 3)})
    return out


def slow_laps(analysis):
    """Green laps slower than their stint's median + max(SLOW_MAD x MAD, SLOW_MIN_S) (CALCULATED: a millisecond spread
    never makes a lap "slow"), with the contacts LMU reported on that lap (MEASURED by LMU's result, when there is one).
    A slow lap has no stated cause."""
    contacts = {}
    for e in analysis.get('events') or ():
        if e.get('kind') == 'contact' and e.get('lap'):
            contacts.setdefault(e['lap'], []).append(e)
    green = {l['lap']: l for l in _green(analysis)}
    out = []
    for s in analysis.get('stints') or ():
        g = [green[n] for n in range(s['first'], s['last'] + 1) if n in green]
        times = [l['time_s'] for l in g]
        m, d = (st.median(times), mad(times)) if len(times) >= MIN_GREEN else (None, None)
        if m is None:
            continue
        for l in g:
            if l['time_s'] > m + max(SLOW_MAD * (d or 0), SLOW_MIN_S):
                out.append({'lap': l['lap'], 'stint': s['n'], 'time_s': l['time_s'], 'over_s': round(l['time_s'] - m, 3),
                            'contact': bool(contacts.get(l['lap']))})
    return out


def fast_slow(analysis):
    """The fastest and slowest third of the green laps (laps and medians), for Compare A/B or the Lab."""
    g = sorted(_green(analysis), key=lambda l: l['time_s'])
    if len(g) < 6:
        return None
    third = len(g) // 3
    fast, slow = g[:third], g[-third:]
    return {'fast': [l['lap'] for l in fast], 'slow': [l['lap'] for l in slow],
            'fast_median': round(st.median(l['time_s'] for l in fast), 3),
            'slow_median': round(st.median(l['time_s'] for l in slow), 3)}


def _ranks(v):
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
    if len(xs) < 8 or len(set(xs)) < 2 or len(set(ys)) < 2:
        return None
    a, b = _ranks(xs), _ranks(ys)
    ma, mb = st.mean(a), st.mean(b)
    den = (sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b)) ** 0.5
    return None if den == 0 else round(sum((x - ma) * (y - mb) for x, y in zip(a, b)) / den, 2)


def conditions(analysis, track_c):
    """`track_c`: {XML lap: track temperature from the confirmed recording}. Spearman of lap time against track
    temperature and against the lap order over the green laps (CORRELATION; confounded with fuel burn and track
    evolution: never a cause). None where there are fewer than 8 laps with a temperature."""
    g = [l for l in _green(analysis) if (track_c or {}).get(l['lap']) is not None]
    if len(g) < 8:
        return {'temp_rho': None, 'order_rho': None, 'n': len(g), 'range_c': None}
    temps = [track_c[l['lap']] for l in g]
    times = [l['time_s'] for l in g]
    return {'temp_rho': spearman(temps, times), 'order_rho': spearman([l['lap'] for l in g], times), 'n': len(g),
            'range_c': round(max(temps) - min(temps), 1)}


def story(analysis, track_c=None):
    """Everything above for one race, plus the race-level facts it starts from."""
    green = _green(analysis)
    rows = stints(analysis)
    return {'green': len(green), 'laps': len(analysis.get('laps') or ()),
            'median': round(st.median(l['time_s'] for l in green), 3) if green else None,
            'trend': _slope([(l['lap'], l['time_s']) for l in green]), 'rolling': rolling(analysis), 'stints': rows,
            'stint_deltas': compare_stints(rows), 'slow': slow_laps(analysis), 'fast_slow': fast_slow(analysis),
            'stops': [{'lap': s['lap'], 'loss_s': s['loss_s']} for s in analysis.get('stops') or ()],
            'conditions': conditions(analysis, track_c) if track_c else None}

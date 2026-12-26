"""ENGINEER-CONTEXT-01: what the Engineer can say about ONE race, from its post-race analysis (RACE-LOG-02), the
driver's own memory of tests (guided sessions), the telemetry diagnosis of that same race when there is one, and the
driver's remarks. No Qt, nothing written, no new engine: the coach, the session memory and parse_sensations decide.

Every item has a kind: 'measured' (LMU or Stintoryx), 'calculated' (formula from measured values), 'subjective' (the
driver's words or verdicts), 'hypothesis' (testable, with the test that would check it; its cause is never stated
as proven) and 'na' (not available, with why). Identity is exact: the race (file + session, always REAL), the
driver, the car and circuit of the Base .svm used for the memory, and the mode. A Base of another car or circuit,
or the DEMO mode, never brings its memory into a real race.
"""
from __future__ import annotations

from math import ceil
from statistics import median

from stintoryx.engineering import race_engineer_session as ses
from stintoryx.core.race_identity import canonical_circuit, cars_mentioned, svm_car

SLOW_LAP_S = 1.0            # a clean lap this much over your clean median is listed as slow (and looked into)
TREND_S = 0.1               # s/lap: a stint whose clean laps get slower by at least this much is pointed out
MEMORY_LAST = 3


def _item(kind, key, **values):
    return {'kind': kind, 'key': key, **values}


def identity(analysis, driver, demo, base):
    """Who and what this report is about, and whether the driver's memory may be read for it."""
    race = analysis['race']
    named = cars_mentioned(race.get('car') or race.get('vehicle') or '')
    race_car = next((c for c in named if '_' in c or c in ('bmw', 'cadillac', 'toyota', 'oreca')), None)
    base_car = svm_car(base.car) if base is not None else None
    race_track = canonical_circuit(race.get('track') or '') or canonical_circuit(race.get('course') or '')
    base_track = canonical_circuit(base.track_identity[0] or '') if base is not None else None
    if demo:
        memory = 'demo'
    elif base is None:
        memory = 'no_base'
    elif race_track is None or base_track is None or race_track != base_track:
        memory = 'other_track'
    elif race_car is None or base_car is None:
        memory = 'unknown_car'
    elif race_car != base_car:
        memory = 'other_car'
    else:
        memory = 'linked'
    return {'race': {'file': race['file'], 'session': race['session'], 'track': race['track'], 'car': race['car'],
                     'car_class': race['car_class'], 'source': analysis['source']},
            'driver': (driver or '').strip(), 'mode': 'demo' if demo else 'real',
            'base': None if base is None else {'name': base.name, 'car': base.car, 'track': base.track_identity[0],
                                               'digest': base.digest[:12]},
            'race_car_id': race_car, 'base_car_id': base_car, 'memory': memory,
            # LMU's result never says which setup was used: the Base only selects the memory
            'setup': 'na'}


# ----------------------------------------------------------------------------------------------- sections
def _green(analysis):
    return [l for l in analysis['laps'] if l['time_s'] and l['lap'] > 1 and not l['pit'] and not l['out']]


def _pace(analysis):
    s, items = analysis['summary'], []
    if s.get('best_lap_s'):
        items.append(_item('measured', 'best', time_s=s['best_lap_s'], lap=s['best_lap']))
    cb = s.get('class_best')
    if cb and not cb['player']:
        items.append(_item('measured', 'class_best', time_s=cb['time_s'], driver=cb['driver'], lap=cb['lap']))
    pace = next((l for l in analysis['strategy']['lines'] if l['key'] == 'pace'), None)
    if pace:
        items.append(_item('calculated', 'class_pace', you_s=pace['you_s'], class_s=pace['class_s'], rank=pace['rank'],
                           cars=pace['cars']))
    for st in analysis['stints']:
        if st['median_s']:
            items.append(_item('calculated', 'stint', n=st['n'], first=st['first'], last=st['last'], median_s=st['median_s'],
                               trend=st['trend_s_per_lap']))
    return items or [_item('na', 'no_pace')]


def _laps_with(analysis, kind):
    return {e.get('lap') for e in analysis['events'] if e['kind'] == kind and e.get('lap')}


def _consistency(analysis):
    green = _green(analysis)
    if len(green) < 5:
        return [_item('na', 'few_laps', n=len(green))]
    times = sorted(l['time_s'] for l in green)
    mid = median(times)
    q = lambda f: times[min(len(times) - 1, int(f * (len(times) - 1) + 0.5))]
    items = [_item('calculated', 'spread', n=len(times), median_s=round(mid, 3), iqr_s=round(q(.75) - q(.25), 3))]
    contacts = _laps_with(analysis, 'contact')
    for l in green:
        if l['time_s'] > mid + SLOW_LAP_S:
            items.append(_item('measured', 'slow_lap', lap=l['lap'], time_s=l['time_s'], over_s=round(l['time_s'] - mid, 3),
                               contact=l['lap'] in contacts))
    return items


def _positions(analysis):
    s, items = analysis['summary'], []
    if s.get('grid') is not None and s.get('position') is not None:
        items.append(_item('measured', 'start_finish', grid=s['grid'], position=s['position'], class_grid=s['class_grid'],
                           class_position=s['class_position']))
    for stop in analysis['stops']:
        if None not in (stop['p_before'], stop['p_after']):
            items.append(_item('measured', 'stop_positions', lap=stop['lap'], before=stop['p_before'], after=stop['p_after']))
    laps = [l for l in analysis['laps'] if l['p']]
    stop_laps = {x for st in analysis['stops'] for x in (st['lap'], st['lap'] + 1)}
    moves = [(b['p'] - a['p'], b['lap']) for a, b in zip(laps, laps[1:]) if b['lap'] not in stop_laps]
    worst = max(moves, default=None)
    if worst and worst[0] > 0:
        items.append(_item('measured', 'worst_lap', lap=worst[1], lost=worst[0], contact=worst[1] in _laps_with(analysis, 'contact')))
    return items or [_item('na', 'no_positions')]


def _stops(analysis):
    items = []
    for line in analysis['strategy']['lines']:
        if line['key'] == 'stop':
            items.append(_item('calculated', 'stop_loss', lap=line['lap'], loss_s=line['loss_s'], class_s=line['class_loss_s']))
        elif line['key'] in ('ve_load', 'fuel_load'):
            items.append(_item('calculated', line['key'], start=line['start_pct'], need=line['need_pct'],
                               class_start=line['class_start_pct'], laps=line['laps'], end=line['end_pct']))
        elif line['key'] == 'stops':
            items.append(_item('measured', 'stops', n=line['n'], stopped=line['stopped'], cars=line['cars']))
    if analysis['strategy']['status'] != 'evaluated':
        items.append(_item('na', f"strategy_{analysis['strategy']['reason']}"))
    return items


def _contacts(analysis):
    contacts = [e for e in analysis['events'] if e['kind'] == 'contact']
    if analysis['source'] == 'nexo':
        return [_item('na', 'contacts_not_logged')]
    if not contacts:
        return [_item('measured', 'no_contacts')]
    biggest = max((c for c in contacts if c.get('magnitude') is not None), key=lambda c: c['magnitude'], default=None)
    return [_item('measured', 'contacts', n=len(contacts), laps=sorted({c['lap'] for c in contacts if c['lap']}),
                  biggest=biggest and {'lap': biggest['lap'], 'magnitude': biggest['magnitude'], 'other': biggest['other']})]


def _car(telemetry):
    """Braking, rotation and the car's behaviour: only the Diagnosis of a recording of THIS race."""
    if telemetry['status'] != 'analyzed':
        return [_item('na', f"car_{telemetry['status']}", file=telemetry.get('file'))]
    out = [_item('coach', 'finding', text=t) for t in telemetry['titles']] or [_item('measured', 'coach_none',
                                                                                    file=telemetry['file'])]
    if telemetry.get('scope'):                      # RACE-DATA-02: the Diagnosis covers these laps of the race only
        out.append(_item('measured', 'car_scope', file=telemetry['file'], laps=telemetry['scope']))
    return out


def _memory(log, ident):
    if ident['memory'] != 'linked':
        return [_item('na', f"memory_{ident['memory']}")], []
    ctx = (ident['driver'], ident['base']['car'], ident['base']['track'])
    past = ses.history(log, ctx, demo=False)
    if not past:
        return [_item('na', 'memory_empty')], []
    items = []
    for s in past[:MEMORY_LAST]:
        r = s.get('result')
        items.append(_item('subjective', 'test', date=s['created'][:10],
                           changes=[f"{c['key']} ({c['direction']})" for c in s['changes'][:3]],
                           verdict=r['verdict'] if r else None, decision=r['decision'] if r else None,
                           measured=((r or {}).get('measured') or {}).get('status') == 'measured'))
    return items, past


# ----------------------------------------------------------------------------------------------- remarks
def remarks(text, track, coach_result):
    """The driver's words about this race (SUBJECTIVE), each related to the Diagnosis of this race when there is one."""
    if not (text or '').strip():
        return []
    parsed = ses.parse_sensations(text, track)
    relations = ses.relate(coach_result, parsed['items']) if coach_result else [None] * len(parsed['items'])
    return [{'item': it, 'relation': rel, 'status': 'contrasted' if rel else
             ('no_telemetry' if not coach_result else 'not_checkable')} for it, rel in zip(parsed['items'], relations)]


# ----------------------------------------------------------------------------------------------- hypotheses
def _sources(coverage):
    """RACE-DATA-02: which laps of each stint have verified telemetry, from which source, and what is missing."""
    out = [_item('measured', 'src_files', n=coverage['files'])]
    for n, c in sorted(coverage['stints'].items()):
        if c['covered']:
            out.append(_item('measured', 'src_stint', n=n, first=c['first'], last=c['last'], covered=c['covered'],
                             laps=c['laps'], sources=', '.join(c['sources'])))
        else:
            out.append(_item('na', 'src_stint_none', n=n, first=c['first'], last=c['last']))
    if coverage['gaps']:
        out.append(_item('na', 'src_gaps', laps=', '.join(f'{a}-{b}' if a != b else str(a) for a, b in coverage['gaps'])))
    return out


def _hypotheses(analysis, sections, telemetry, words, coverage=None):
    out = []
    covered = set(coverage['laps']) if coverage else None
    for line in analysis['strategy']['lines']:
        if line['key'] in ('ve_load', 'fuel_load') and line['start_pct'] is not None and line['need_pct'] \
                and line['start_pct'] < line['need_pct']:
            out.append(_item('hypothesis', f"{line['key']}_short", start=line['start_pct'], need=line['need_pct'],
                             laps=line['laps'], test={'key': 'start_with', 'pct': ceil(line['need_pct'] + 3),
                                                      'laps': line['laps']}))
    recorded = telemetry['status'] in ('analyzed', 'not_analyzed')
    for st in analysis['stints']:
        if st['trend_s_per_lap'] is not None and st['trend_s_per_lap'] >= TREND_S:
            # RACE-DATA-02: with a reconstruction, only a stint that HAS verified telemetry can be diagnosed
            here = recorded if covered is None else any(st['first'] <= n <= st['last'] for n in covered)
            out.append(_item('hypothesis', 'stint_fades', n=st['n'], trend=st['trend_s_per_lap'],
                             test={'key': 'diagnose_stint' if here else 'record_stint', 'first': st['first'],
                                   'last': st['last']}))
    slow = [i for i in sections['consistency'] if i['key'] == 'slow_lap' and not i['contact']]
    if slow and covered is None:
        out.append(_item('hypothesis', 'slow_laps', laps=[i['lap'] for i in slow],
                         test={'key': 'diagnose_laps' if recorded else 'record_race'}))
    elif slow:
        with_tel = [i['lap'] for i in slow if i['lap'] in covered]
        without = [i['lap'] for i in slow if i['lap'] not in covered]
        if with_tel:
            out.append(_item('hypothesis', 'slow_laps', laps=with_tel, test={'key': 'diagnose_laps'}))
        if without:
            out.append(_item('hypothesis', 'slow_laps', laps=without, test={'key': 'record_race'}))
    unchecked = [w for w in words if w['status'] != 'contrasted']
    if unchecked:
        here = recorded if covered is None else bool(covered)
        out.append(_item('hypothesis', 'remarks_unchecked', n=len(unchecked),
                         test={'key': 'diagnose_remarks' if here else 'record_remarks'}))
    return out


def report(analysis, *, driver='', demo=False, base=None, log=None, telemetry=None, coach_result=None, words='',
           coverage=None):
    """The Engineer's view of one race. `telemetry`: {'status': 'none' | 'many' | 'not_analyzed' | 'analyzed',
    'file', 'titles'} for the recording of THIS race; `coach_result` its Diagnosis (only when analyzed).
    RACE-DATA-02 `coverage` (race_multi.engineer_coverage): the race rebuilt from several recordings; adds the
    'sources' section and limits every telemetry-based test to the laps that have verified telemetry."""
    telemetry = telemetry or {'status': 'none'}
    ident = identity(analysis, driver, demo, base)
    memory, past = _memory(log or {'sessions': [], 'track_prefs': {}}, ident)
    sections = {'pace': _pace(analysis), 'consistency': _consistency(analysis), 'positions': _positions(analysis),
                'stops': _stops(analysis), 'contacts': _contacts(analysis), 'car': _car(telemetry), 'memory': memory}
    if coverage:
        sections['sources'] = _sources(coverage)
    said = remarks(words, analysis['race'].get('track'),
                   coach_result if telemetry['status'] == 'analyzed' else None)
    return {'identity': ident, 'sections': sections, 'remarks': said,
            'hypotheses': _hypotheses(analysis, sections, telemetry, said, coverage), 'telemetry': telemetry,
            'pending': next(({'date': s['created'][:10], 'id': s['id']} for s in past if not s.get('result')), None)}

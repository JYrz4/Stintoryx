"""RACE-LOG-02: post-race analysis of one race, from LMU's own result file and, when one matches, Stintoryx's race log.

No Qt, nothing written. Every item carries its evidence:
* 'measured'   LMU's result file (positions, lap times, pit laps, fuel/VE/tyre fractions, reported contacts);
* 'nexo'       Stintoryx's race log of an authorized live session (gaps to the class rivals, flags, penalties);
* 'calculated' derived here from measured values (class position at each of your laps, stints, pit loss,
               pace trend, energy needed): the formula is part of the label, never a guess;
* None         not available: shown as absent, never filled in.
Rivals appear only as LMU measured them. The demo is never recorded, so no analysis can come from it.
"""
from __future__ import annotations

import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from statistics import median

from stintoryx.sessions import race_results

MIN_GREEN_LAPS = 5          # a strategy evaluation needs at least this many of your green laps
MAX_SERIES = 12             # class cars drawn in the position chart
CONTACT_GAP_S = 3.0         # reports of the same pair closer than this are one contact
_STAMP = re.compile(r'_(\d{4}-\d\d-\d\dT\d\d_\d\d_\d\dZ)\.duckdb$')


def _local_ts(text):
    try:
        return time.mktime(datetime.strptime(text, '%Y/%m/%d %H:%M:%S').timetuple())
    except (TypeError, ValueError):
        return None


def _pct(fraction):
    return None if fraction is None else round(fraction * 100, 1)


def _green(laps):
    """Laps that say something about pace: timed, not the first, not an in- or out-lap."""
    return [l for l in laps if l['time_s'] and l['lap'] > 1 and not l['pit'] and not l['out']]


def _slope(points):
    """Least-squares seconds per lap over (lap, time) points (CALCULATED), or None with fewer than 5."""
    if len(points) < 5:
        return None
    n = len(points)
    mx, my = sum(x for x, _ in points) / n, sum(y for _, y in points) / n
    den = sum((x - mx) ** 2 for x, _ in points)
    return round(sum((x - mx) * (y - my) for x, y in points) / den, 3) if den else None


# ----------------------------------------------------------------------------------------------- laps
def _laps(driver):
    """One driver's laps from LMU, ordered: when each started and ended (session time) and whether it left the pits.
    LMU's lap `et` is the time the lap STARTED (lap n + its time = lap n+1's et, checked on the real 18/11 race)."""
    raw = sorted((l for l in driver['laps'] if l['num']), key=lambda l: l['num'])
    out, prev_pit = [], False
    for k, l in enumerate(raw):
        start = l['et']
        end = start + l['time_s'] if start is not None and l['time_s'] else (
            raw[k + 1]['et'] if k + 1 < len(raw) else None)
        out.append({'lap': l['num'], 'time_s': l['time_s'], 'p': l['position'], 'pit': l['pit'], 'out': prev_pit,
                    'et': end, 'et_start': start, 'fuel_pct': _pct(l['fuel']), 've_pct': _pct(l['ve']),
                    # a refuel shows as negative use: that lap says nothing about consumption
                    'fuel_used_pct': _pct(l['fuel_used']) if (l['fuel_used'] or 0) > 0 else None,
                    've_used_pct': _pct(l['ve_used']) if (l['ve_used'] or 0) > 0 else None,
                    'wear_pct': _pct(sum(l['wear']) / 4) if all(w is not None for w in l['wear']) else None,
                    'compound': (l['compound'][0] or '').split(',')[-1] or None})
        prev_pit = l['pit']
    return out


def _class_place(drivers, me, at_et, crossings=None):
    """Your class position when you crossed the line at `at_et`: cars ranked by laps completed, then by when they
    completed the last one (CALCULATED from LMU's measured crossings). `crossings`: {id(driver): sorted ets}, built
    once per race so each lap of yours is a bisection, not a scan of every lap of every car."""
    from bisect import bisect_right
    crossings = crossings if crossings is not None else _crossings(drivers)

    def progress(d):
        ets = crossings[id(d)]
        n = bisect_right(ets, at_et + 1e-6)
        return (-n, ets[n - 1] if n else float('inf'))
    ranked = sorted(drivers, key=progress)
    return next(i + 1 for i, d in enumerate(ranked) if d is me)


def _crossings(drivers):
    return {id(d): sorted(l['et'] for l in d['_laps'] if l['et'] is not None) for d in drivers}


def _stints(laps):
    stints, current = [], []
    for l in laps:
        current.append(l)
        if l['pit']:
            stints.append(current)
            current = []
    if current:
        stints.append(current)
    out = []
    for n, s in enumerate(stints, 1):
        green = _green(s)
        times = [l['time_s'] for l in green]
        use = lambda key: (round(median(v), 2) if (v := [l[key] for l in s if l[key] is not None]) else None)
        out.append({'n': n, 'first': s[0]['lap'], 'last': s[-1]['lap'], 'laps': len(s),
                    'median_s': round(median(times), 3) if times else None, 'best_s': min(times) if times else None,
                    'trend_s_per_lap': _slope([(l['lap'], l['time_s']) for l in green]),
                    'fuel_used_pct': use('fuel_used_pct'), 've_used_pct': use('ve_used_pct'),
                    'fuel_end_pct': s[-1]['fuel_pct'], 've_end_pct': s[-1]['ve_pct'], 'wear_end_pct': s[-1]['wear_pct'],
                    'compound': s[0]['compound']})
    return out


def _stops(laps):
    """Each stop: its in-lap (LMU's pit lap) and the out-lap after it; the loss against your green pace."""
    green = [l['time_s'] for l in _green(laps)]
    pace = median(green) if green else None
    by_lap = {l['lap']: l for l in laps}
    out = []
    for l in laps:
        if not l['pit']:
            continue
        nxt, before = by_lap.get(l['lap'] + 1), by_lap.get(l['lap'] - 1)
        loss = None
        if pace and l['time_s'] and nxt and nxt['time_s']:
            loss = round(l['time_s'] + nxt['time_s'] - 2 * pace, 1)
        out.append({'lap': l['lap'], 'in_s': l['time_s'], 'out_s': nxt['time_s'] if nxt else None, 'loss_s': loss,
                    'p_before': (before or l)['p'], 'p_after': nxt['p'] if nxt else None})
    return out


# ----------------------------------------------------------------------------------------------- analysis
def analyze(path, session_tag, log_path=None, results_dir=None):
    """The analysis of one race session of an LMU result file (ValueError: 'session_missing', 'not_a_race',
    'no_player', 'no_laps')."""
    result = race_results.parse(path)
    session = next((s for s in result['sessions'] if s['tag'] == session_tag), None)
    if session is None:
        raise ValueError('session_missing')
    if session['kind'] != 'Race':
        raise ValueError('not_a_race')
    players = [d for d in session['drivers'] if d['player']]
    if len(players) != 1:                     # several cars marked as yours (seen in LMU files): never picked
        raise ValueError('no_player' if not players else 'ambiguous_player')
    me = players[0]
    for d in session['drivers']:
        d['_laps'] = _laps(d)
    laps = me['_laps']
    if not laps:
        raise ValueError('no_laps')
    cls = [d for d in session['drivers'] if d['car_class'] == me['car_class']]
    crossings = _crossings(cls)
    for l in laps:
        l['cp'] = _class_place(cls, me, l['et'], crossings) if l['et'] is not None else None
        l['gap_ahead_s'] = l['gap_behind_s'] = None
    log = _merge_log(laps, log_path, results_dir, Path(path).name)
    green = _green(laps)
    times = [l['time_s'] for l in laps if l['time_s']]
    best = min((l for l in laps if l['time_s']), key=lambda l: l['time_s'], default=None)
    class_best = min(((d, l) for d in cls for l in d['_laps'] if l['time_s']), key=lambda x: x[1]['time_s'], default=None)
    stops = _stops(laps)
    events = _events(me, laps, session, stops, best, class_best, log)
    start = _local_ts(session['time'])
    last_et = max((l['et'] for d in session['drivers'] for l in d['_laps'] if l['et'] is not None), default=None)
    final_cp = laps[-1]['cp']
    return {
        'source': 'lmu+nexo' if log and log['status'] == 'merged' else 'lmu', 'log': log,
        'race': {'file': Path(path).name, 'path': str(path), 'session': session_tag, 'time': session['time'],
                 'track': result['track'], 'course': result['course'], 'car': me['car'], 'vehicle': me['vehicle'],
                 'car_class': me['car_class'], 'minutes': session['minutes'],
                 # COMPETITION-CENTER-02: the session's UTC start as LMU wrote it (None = not verifiable here)
                 # (the file's own DateTime when the session has none: it is written when the event starts, i.e. BEFORE
                 # the race, so it can only make a plan look later than it was, never a later plan look earlier)
                 'start_utc': session.get('timestamp') or result.get('timestamp'),
                 'start_source': 'xml_session' if session.get('timestamp') else 'xml_file' if result.get('timestamp') else None,
                 'laps_setting': session['laps_setting'] if (session['laps_setting'] or 0) < 10000 else None,
                 'field': len(session['drivers']), 'class_size': len(cls)},
        'summary': {'grid': me['grid'], 'class_grid': me['class_grid'], 'position': me['position'],
                    'class_position': me['class_position'], 'finish': me['finish'], 'laps': me['laps_done'],
                    'stops': me['pitstops'], 'best_lap_s': best['time_s'] if best else None,
                    'best_lap': best['lap'] if best else None,
                    'median_lap_s': round(median([l['time_s'] for l in green]), 3) if green else None,
                    'gained': None if None in (me['grid'], me['position']) else me['grid'] - me['position'],
                    'class_gained': None if None in (me['class_grid'], me['class_position'])
                    else me['class_grid'] - me['class_position'],
                    'contacts': sum(1 for e in events if e['kind'] == 'contact'),
                    'class_best': None if class_best is None else {
                        'driver': class_best[0]['name'], 'player': class_best[0] is me, 'lap': class_best[1]['lap'],
                        'time_s': class_best[1]['time_s']},
                    'laps_timed': len(times)},
        'laps': [{k: v for k, v in l.items()} for l in laps],
        'positions': {'class': [{'name': d['name'], 'player': d is me, 'final': d['class_position'],
                                 'points': [[l['lap'], l['p']] for l in d['_laps'] if l['p']]}
                                for d in _series(cls, me)]},
        'stints': _stints(laps), 'stops': stops, 'class_stops': _class_stops(cls, me),
        'events': events, 'strategy': _strategy(me, laps, cls, stops),
        # what LMU says at the flag against the class position worked out from the crossings
        # (only for a finished race: LMU classifies a retirement last, whatever its place when it stopped)
        'checks': {'class_position': {'calculated': final_cp, 'lmu': me['class_position'],
                                      'same': final_cp == me['class_position']
                                      if me['class_position'] and (me['finish'] or '').startswith('Finished') else None}},
        'window': {'track': result['track'], 'course': result['course'], 'start_ts': start,
                   'end_ts': None if None in (start, last_et) else start + last_et + 60},
    }


def _series(cls, me):
    """You and the class cars nearest to you at the flag (at most MAX_SERIES lines)."""
    ranked = sorted(cls, key=lambda d: d['class_position'] or 999)
    k = ranked.index(me)
    lo = max(0, min(k - MAX_SERIES // 2, len(ranked) - MAX_SERIES))
    return ranked[lo:lo + MAX_SERIES]


def _class_stops(cls, me):
    counts = [d['pitstops'] for d in cls if d['pitstops'] is not None]
    losses = [s['loss_s'] for d in cls if d is not me for s in _stops(d['_laps']) if s['loss_s'] is not None]
    return {'cars': len(cls), 'stopped': sum(1 for c in counts if c), 'median_stops': median(counts) if counts else None,
            'min_stops': min(counts, default=None), 'max_stops': max(counts, default=None),
            'median_loss_s': round(median(losses), 1) if losses else None, 'losses': len(losses)}


def _events(me, laps, session, stops, best, class_best, log):
    """What happened, in order: start, position changes, stops, contacts, best laps, flags and penalties, flag."""
    def lap_at(et):
        return next((l['lap'] for l in laps if l['et'] is not None and et is not None and et <= l['et'] + 1e-6), None)
    out = [{'kind': 'start', 'lap': 0, 'et': laps[0]['et_start'], 'evidence': 'measured', 'grid': me['grid'],
            'class_grid': me['class_grid']}]
    prev, prev_cp = me['grid'], me['class_grid']
    for l in laps:
        if l['p'] and prev and l['p'] != prev:
            out.append({'kind': 'position', 'lap': l['lap'], 'et': l['et'], 'evidence': 'measured', 'from': prev,
                        'to': l['p']})
        if l['cp'] and prev_cp and l['cp'] != prev_cp:
            out.append({'kind': 'class_position', 'lap': l['lap'], 'et': l['et'], 'evidence': 'calculated',
                        'from': prev_cp, 'to': l['cp']})
        prev, prev_cp = l['p'] or prev, l['cp'] or prev_cp
    by_lap = {l['lap']: l for l in laps}
    for s in stops:
        out.append(dict(kind='stop', et=by_lap[s['lap']]['et'], evidence='measured', **s))
    last = None
    for inc in session.get('incidents') or ():
        mine = inc['driver'] == me['name']
        if not (mine or inc['other'] == me['name']):
            continue
        other = inc['other'] if mine else inc['driver']
        if last is not None and last['other'] == other and None not in (inc['et'], last['et_last'])                 and inc['et'] - last['et_last'] <= CONTACT_GAP_S:      # LMU reports one collision many times
            last['reports'] += 1
            last['et_last'] = inc['et']
            if mine and inc['magnitude'] is not None:
                last['magnitude'] = max(last['magnitude'] or 0, inc['magnitude'])
            continue
        last = {'kind': 'contact', 'lap': lap_at(inc['et']), 'et': inc['et'], 'et_last': inc['et'], 'evidence': 'measured',
                'magnitude': inc['magnitude'] if mine else None, 'other': other, 'reports': 1}
        out.append(last)
    if best:
        out.append({'kind': 'best_lap', 'lap': best['lap'], 'et': best['et'], 'evidence': 'measured',
                    'time_s': best['time_s']})
    if class_best and class_best[0] is not me:
        out.append({'kind': 'class_best', 'lap': class_best[1]['lap'], 'et': class_best[1]['et'],
                    'evidence': 'measured', 'driver': class_best[0]['name'], 'time_s': class_best[1]['time_s']})
    for e in (log or {}).get('events') or ():
        out.append(dict(e, kind=e['event'].lower(), lap=lap_at(e.get('et')), evidence='nexo'))
    out.append({'kind': 'finish', 'lap': laps[-1]['lap'], 'et': laps[-1]['et'], 'evidence': 'measured',
                'position': me['position'], 'class_position': me['class_position'], 'finish': me['finish']})
    order = {'start': 0, 'finish': 9}
    return sorted(out, key=lambda e: (order.get(e['kind'], 1) if e['kind'] in order else 1,
                                      e['et'] if e['et'] is not None else -1) if e['kind'] != 'finish'
                  else (9, 0))


def _start_load(laps, key):
    """Energy or fuel in the car at the start: what was left after lap 1 plus what lap 1 used (CALCULATED)."""
    first = laps[0]
    left, used = first[f'{key}_pct'], first[f'{key}_used_pct']
    return None if left is None or used is None else round(left + used, 1)


def _strategy(me, laps, cls, stops):
    """Comparisons with the class, every one labelled; nothing here is an order or a judgement of the driver."""
    green = _green(laps)
    if len(green) < MIN_GREEN_LAPS:
        return {'status': 'insufficient', 'reason': 'few_laps', 'lines': []}
    rivals = [d for d in cls if d is not me and _green(d['_laps'])]
    if not rivals:
        return {'status': 'insufficient', 'reason': 'no_class', 'lines': []}
    lines, cs = [], _class_stops(cls, me)
    lines.append({'key': 'stops', 'evidence': 'measured', 'n': me['pitstops'], 'stopped': cs['stopped'],
                  'cars': cs['cars'], 'median': cs['median_stops']})
    for s in stops:
        lines.append({'key': 'stop', 'evidence': 'calculated', 'lap': s['lap'], 'loss_s': s['loss_s'],
                      'class_loss_s': cs['median_loss_s'], 'p_before': s['p_before'], 'p_after': s['p_after']})
    pace = median(l['time_s'] for l in green)
    rival_pace = [median(l['time_s'] for l in _green(d['_laps'])) for d in rivals]
    lines.append({'key': 'pace', 'evidence': 'calculated', 'you_s': round(pace, 3),
                  'class_s': round(median(rival_pace), 3), 'rank': sorted(rival_pace + [pace]).index(pace) + 1,
                  'cars': len(rival_pace) + 1})
    for key in ('ve', 'fuel'):
        start = _start_load(laps, key)
        use = [l[f'{key}_used_pct'] for l in green if l[f'{key}_used_pct'] is not None]
        if start is None or not use:
            continue
        others = [x for d in rivals if (x := _start_load(d['_laps'], key)) is not None]
        need = round(median(use) * len(laps), 1)
        lines.append({'key': f'{key}_load', 'evidence': 'calculated', 'start_pct': start, 'need_pct': need,
                      'per_lap_pct': round(median(use), 2), 'laps': len(laps),
                      'class_start_pct': round(median(others), 1) if others else None,
                      'end_pct': laps[-1][f'{key}_pct']})
    return {'status': 'evaluated', 'reason': None, 'lines': lines}


def _merge_log(laps, log_path, results_dir, xml_name):
    """Stintoryx's race log of this very race (its LMU check names this file): gaps per lap and flags / penalties."""
    if not log_path:
        return None
    from stintoryx.live import race_log
    try:
        review = race_log.review(log_path, results_dir)
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return {'status': 'log_invalid', 'file': Path(log_path).name}
    check = review['check']
    if check.get('status') != 'checked' or check.get('file') != xml_name:
        return {'status': 'log_other_session', 'file': Path(log_path).name, 'reason': check.get('reason')}
    by_lap = {l['lap']: l for l in review['laps']}
    for l in laps:
        r = by_lap.get(l['lap']) or {}
        l['gap_ahead_s'], l['gap_behind_s'] = r.get('gap_ahead_s'), r.get('gap_behind_s')
    events = [e for e in review['events'] if e['event'] in ('PENALTY', 'TRACK_LIMITS')
              or (e['event'] == 'FLAG_CHANGE' and (e.get('yellow_state') or 0) > 0)]
    return {'status': 'merged', 'file': Path(log_path).name, 'all_match': check.get('all_match'),
            'gaps': review['gaps'], 'events': events}


# ----------------------------------------------------------------------------------------------- listing
def races(results_dir=None, log_folder=None):
    """Every race with you in it: LMU result files, and Stintoryx race logs with the result each probably belongs to."""
    from stintoryx.live import race_log
    scan = race_results.scan(results_dir) if results_dir and Path(results_dir).is_dir() else {'rows': [], 'skipped': {}}
    rows = [r for r in scan['rows'] if r['kind'] == 'Race']
    out = [{'source': 'lmu', 'path': str(Path(results_dir) / r['file']), 'file': r['file'], 'session': r['session'],
            'time': r['time'], 'start_ts': _local_ts(r['time']), 'track': r['track'], 'car': r['vehicle'],
            'car_type': r['car'], 'course': r['course'],    # COMPETITION-CENTER-02: the model, for identity checks
            'car_class': r['car_class'], 'position': r['position'], 'class_position': r['class_position'],
            'class_size': r['class_size'], 'laps': r['laps_done'], 'stops': r['pitstops'], 'finish': r['finish'],
            'log': None} for r in rows]
    logs = [l for l in race_log.list_logs(log_folder)['logs'] if l.get('session_kind') == 'Race']
    for log in logs:
        near = [r for r in out if r['start_ts'] and log['started'] and r['car'] == log['car']
                and r['start_ts'] - 900 <= log['started'] <= r['start_ts'] + 6 * 3600]
        target = min(near, key=lambda r: abs(r['start_ts'] - log['started'])) if near else None
        if target is not None and target['log'] is None:
            target['log'] = log['path']          # confirmed or refused by the analysis (its LMU check)
        else:
            out.append({'source': 'nexo', 'path': log['path'], 'file': log['file'], 'session': None,
                        'time': datetime.fromtimestamp(log['started']).strftime('%Y/%m/%d %H:%M:%S') if log['started'] else '',
                        'start_ts': log['started'], 'track': log['track'], 'car': log['car'], 'car_class': log['car_class'],
                        'position': log['place'], 'class_position': log['class_place'], 'class_size': log['class_cars'],
                        'laps': log['laps'], 'stops': log['stops'], 'finish': None, 'log': log['path']})
    out.sort(key=lambda r: r['start_ts'] or 0, reverse=True)
    return {'races': out, 'skipped': scan.get('skipped', {})}


def analyze_log(path, results_dir=None):
    """A race only Stintoryx's log has (no matching LMU result): your laps as the log measured them; rivals absent."""
    from stintoryx.live import race_log
    review = race_log.review(path, results_dir)
    s = review['summary']
    laps = [{'lap': l['lap'], 'time_s': l['time_s'], 'p': l['place'], 'cp': l['class_place'], 'pit': l['pit'], 'out': False,
             'et': None, 'et_start': None, 'fuel_pct': None, 've_pct': l['ve_pct'], 'fuel_used_pct': None,
             've_used_pct': None, 'wear_pct': None, 'compound': None, 'fuel_l': l['fuel_l'],
             'gap_ahead_s': l['gap_ahead_s'], 'gap_behind_s': l['gap_behind_s']} for l in review['laps'] if l['lap']]
    for prev, l in zip(laps, laps[1:]):
        l['out'] = prev['pit']
    if not laps:
        raise ValueError('no_laps')
    best = min((l for l in laps if l['time_s']), key=lambda l: l['time_s'], default=None)
    events = [dict(e, kind=e['event'].lower(), lap=None, evidence='nexo') for e in review['events']
              if e['event'] in ('PENALTY', 'TRACK_LIMITS') or (e['event'] == 'FLAG_CHANGE' and (e.get('yellow_state') or 0) > 0)]
    for s_ in _stops(laps):
        events.append(dict(kind='stop', et=None, evidence='nexo', **s_))
    events.sort(key=lambda e: e.get('lap') or 0)
    green = _green(laps)
    return {'source': 'nexo', 'log': {'status': 'only', 'file': s['file'], 'gaps': review['gaps']},
            'race': {'file': s['file'], 'path': str(path), 'session': None, 'time': None, 'track': s['track'], 'course': None,
                     'car': s['car'], 'vehicle': s['car'], 'car_class': s['car_class'], 'minutes': None,
                     'laps_setting': None, 'field': None, 'class_size': s['class_cars']},
            'summary': {'grid': None, 'class_grid': None, 'position': s['place'], 'class_position': s['class_place'],
                        'finish': None, 'laps': s['laps'], 'stops': s['stops'], 'best_lap_s': best['time_s'] if best else None,
                        'best_lap': best['lap'] if best else None,
                        'median_lap_s': round(median([l['time_s'] for l in green]), 3) if green else None,
                        'gained': None, 'class_gained': None, 'contacts': None, 'class_best': None,
                        'laps_timed': sum(1 for l in laps if l['time_s'])},
            'laps': laps, 'positions': {'class': []}, 'stints': _stints(laps), 'stops': _stops(laps),
            'class_stops': None, 'events': events,
            'strategy': {'status': 'insufficient', 'reason': 'no_class', 'lines': []},
            'checks': {'class_position': None}, 'window': None}


def match_recordings(window, recordings):
    """Catalog recordings of this very race: the same circuit, a race session, starting inside its time window.
    `recordings`: [{'path', 'file_name', 'circuit', 'session_type'}]; the start is the UTC time in LMU's file name."""
    from stintoryx.core.race_identity import circuit_key
    if not window or window.get('start_ts') is None or window.get('end_ts') is None:
        return []
    found = []
    for r in recordings:
        m = _STAMP.search(r.get('file_name') or '')
        if not m or not str(r.get('session_type') or '').startswith('R'):
            continue
        begin = datetime.strptime(m.group(1), '%Y-%m-%dT%H_%M_%SZ').replace(tzinfo=__import__('datetime').timezone.utc)
        if circuit_key(r.get('circuit') or '') not in (circuit_key(window['track'] or ''), circuit_key(window['course'] or '')):
            continue
        if window['start_ts'] - 900 <= begin.timestamp() <= window['end_ts']:
            found.append(r['path'])
    return found


def main():
    out = sys.stdout
    try:
        request = json.loads(sys.stdin.readline(65536))
        if request.get('mode') == 'analyze':
            if request.get('session'):
                item = analyze(request['path'], request['session'], request.get('log'), request.get('results_dir'))
            else:
                item = analyze_log(request['path'], request.get('results_dir'))
            item = {'type': 'analysis', 'analysis': item}
        elif request.get('mode') == 'patterns':        # COMPETITION-CENTER-02: compact summaries of several races
            from stintoryx.strategy.competition import race_summary, slim
            summaries, slims, errors = [], [], []
            for r in (request.get('races') or [])[:60]:
                try:
                    a = analyze(r['path'], r['session'])
                    summaries.append(race_summary(a))
                    slims.append(slim(a))
                except Exception as exc:               # one unreadable race never hides the others
                    errors.append({'file': Path(r.get('path', '')).name,
                                   'reason': str(exc) if str(exc).replace('_', '').isalnum() else 'read_failed'})
            item = {'type': 'patterns', 'summaries': summaries, 'races': slims, 'errors': errors}
        else:
            item = {'type': 'races', 'races': races(request.get('results_dir'), request.get('log_folder'))}
        out.write(json.dumps(item, allow_nan=False) + '\n')
        out.write(json.dumps({'type': 'done'}) + '\n')
    except ValueError as exc:
        reason = str(exc) if str(exc).replace('_', '').isalnum() else 'read_failed'
        out.write(json.dumps({'type': 'error', 'reason': reason}) + '\n')
    except Exception:
        out.write(json.dumps({'type': 'error', 'reason': 'read_failed'}) + '\n')
    out.flush()


if __name__ == '__main__':
    main()

"""STRATEGY-V3: endurance strategy from VERIFIED race history (no Qt, no DuckDB; the XML reads, the grouping of
resumed races and the hindsight review run in the isolated reader at the bottom).

Evidence comes only from LMU's results (stintoryx.sessions.race_analysis), each value on its own sampling unit:
* per timed lap without pit laps (lap 1, in-laps and out-laps excluded; neutralisations cannot be identified): LMU's
  lap time and the fuel / virtual energy LMU says that lap used (MEASURED, % of tank / % of energy - never litres);
* per complete stint (ended in a stop, or the last of a finished race): its length (MEASURED) and its pace trend
  (CALCULATED, never attributed to tyres);
* per stop: its loss (CALCULATED by race_analysis: in-lap + out-lap against the race pace, service INCLUDED) with the
  fuel and energy it put back (ESTIMATED: out-lap level + one median lap of use - in-lap level);
* per race: lap 1's extra use over a median lap (formation and start; CALCULATED) and the joint loads at the start
  and after a service (ESTIMATED), offered only as suggestions for the DECLARED budgets.
A saved-and-resumed race counts once, by its final result (stintoryx.telemetry.race_multi); identical copies are one result.

Alternatives: stop counts from the fewest feasible at low demand to one more than the fewest at high demand, two
distributions, a declared energy saving, a declared tyre limit. Feasible 'robust' (high demand with one lap of
margin per stint), 'tight' (base demand), 'low_only' or 'infeasible'. Timed as laps x pace + stops x loss (ESTIMATE),
only when each stop's refill lies in the observed refill range (the measured loss is of THAT service); an energy
saving needs a declared lap-time cost; a tyre policy is never timed (nothing measures it). Two alternatives are
compared by their PAIRED difference at the same corner (pace x loss): 'worse' only when its sign never changes and
the other is not more robust ('tradeoff' then); otherwise 'indistinguishable'.
"""
from __future__ import annotations

import copy
import json
import math
import statistics as st
import sys
from pathlib import Path

VERSION = 'strategy_v3/1'
MIN_RACE_LAPS = 10
MIN_TREND_LAPS = 5
MAX_STINTS = 60
MAX_RACES = 60
PREFIX_LAPS = 5               # attempts kept per evidence race: enough to recognise another sitting of it (race_multi)
COVERAGE = {'pace_s': 20, 'fuel_pct': 20, 've_pct': 20, 'stop_loss_s': 2, 'trend_s_per_lap': 2, 'stint_laps': 2,
            'refill_fuel_pct': 2, 'refill_ve_pct': 2, 'start_extra_fuel_pct': 1, 'start_extra_ve_pct': 1}
CORNERS = ('low', 'base', 'high')


def _num(v):
    return isinstance(v, (int, float)) and math.isfinite(v)


# -- evidence of one race ------------------------------------------------------------------------------------------
def _timed(analysis):
    return [l for l in analysis.get('laps') or () if _num(l.get('time_s')) and l['lap'] > 1 and not l.get('pit')
            and not l.get('out')]


def finished(analysis):
    return ((analysis.get('summary') or {}).get('finish') or '').casefold().startswith('finished')


def _complete_stints(analysis):
    """Stints that ended in a stop, or the last one of a finished race (a retirement cuts a stint: not a length)."""
    stints = analysis.get('stints') or []
    by_lap = {l['lap']: l for l in analysis.get('laps') or ()}
    return [s for k, s in enumerate(stints)
            if k < len(stints) - 1 or finished(analysis) or (by_lap.get(s['last']) or {}).get('pit')]


def race_evidence(analysis):
    """What one race's LMU result says, each list on its own unit (per lap / per stint / per stop / per race)."""
    from stintoryx.telemetry.race_multi import attempt
    r = analysis['race']
    timed = _timed(analysis)
    laps = {l['lap']: l for l in analysis.get('laps') or ()}
    used = {k: [l[k] for l in timed if _num(l.get(k)) and l[k] > 0] for k in ('fuel_used_pct', 've_used_pct')}
    med = {k: st.median(v) if v else None for k, v in used.items()}
    stints = analysis.get('stints') or []
    complete = _complete_stints(analysis)
    loads, stops = [], []
    first = laps.get(1) or {}
    if _num(first.get('fuel_pct')) and _num(first.get('fuel_used_pct')):
        loads.append({'kind': 'start', 'fuel_pct': round(first['fuel_pct'] + first['fuel_used_pct'], 2),
                      've_pct': round(first['ve_pct'] + first['ve_used_pct'], 2)
                      if _num(first.get('ve_pct')) and _num(first.get('ve_used_pct')) else None})
    for s in analysis.get('stops') or ():
        inlap, out = laps.get(s['lap']) or {}, laps.get(s['lap'] + 1) or {}
        row = {'loss_s': s.get('loss_s')}
        for key, level in (('fuel', 'fuel_pct'), ('ve', 've_pct')):
            m = med[f'{key}_used_pct']
            after = min(100.0, out[level] + m) if _num(out.get(level)) and m is not None else None
            row[f'{key}_after_pct'] = round(after, 2) if after is not None else None
            row[f'{key}_added_pct'] = round(after - inlap[level], 2) if after is not None and _num(inlap.get(level)) \
                else None
        stops.append(row)
        if row['fuel_after_pct'] is not None:
            loads.append({'kind': 'service', 'fuel_pct': row['fuel_after_pct'], 've_pct': row['ve_after_pct']})
    extra = {}
    for key in ('fuel', 've'):
        m, lap1 = med[f'{key}_used_pct'], first.get(f'{key}_used_pct')
        extra[key] = round(lap1 - m, 3) if m is not None and _num(lap1) else None
    return {'ref': {'file': r.get('file'), 'session': r.get('session'), 'start_utc': r.get('start_utc'),
                    'start_source': r.get('start_source'), 'car': r.get('car'), 'vehicle': r.get('vehicle'),
                    'track': r.get('track'), 'course': r.get('course'), 'car_class': r.get('car_class')},
            'prefix': [list(attempt(laps[n])) for n in range(1, PREFIX_LAPS + 1) if n in laps and attempt(laps[n])],
            'minutes': r.get('minutes'), 'laps': len(laps), 'finished': finished(analysis),
            'pace_s': [round(l['time_s'], 4) for l in timed],
            'fuel_pct': used['fuel_used_pct'], 've_pct': used['ve_used_pct'],
            'stint_laps': [s['laps'] for s in complete],
            'trend_s_per_lap': [s['trend_s_per_lap'] for s in complete
                                if _num(s.get('trend_s_per_lap')) and s['laps'] >= MIN_TREND_LAPS],
            'stops': stops, 'loads': loads, 'start_extra': extra,
            'compounds': [s.get('compound') for s in stints],
            'wear_measured': any(_num(l.get('wear_pct')) and l['wear_pct'] > 0 for l in laps.values())}


def _fingerprint(a):
    """Identical copies of one result: same session, UTC start and laps."""
    from stintoryx.telemetry.race_multi import attempt
    return (a['race'].get('session'), a['race'].get('start_utc'), tuple(attempt(l) for l in a.get('laps') or ()))


def dedupe(analyses, me=None):
    """Identical copies of a result (same session, UTC start and laps) are ONE result: ({file: analysis} of the
    representatives, the representative of `me`)."""
    reps, out, mine = {}, {}, me
    for key in sorted(analyses):
        fp = _fingerprint(analyses[key])
        if fp in reps:
            if key == me:
                mine = reps[fp]
            continue
        reps[fp] = key
        out[key] = analyses[key]
    return out, mine


def evidence_from_results(analyses, incomplete=None):
    """`analyses`: {file: analysis} of ONE identity, read whole (before any filter or selection). Identical copies are
    one result; resumed races are joined (race_multi.chain_of) and each counts by its final result. `incomplete`: why
    the read may miss a result (then no race is usable: any of them could be superseded)."""
    from stintoryx.telemetry import race_multi as rm
    unique, copies = {}, {}
    for key in sorted(analyses):
        fp = _fingerprint(analyses[key])
        if fp in copies:
            unique[copies[fp]]['copies'].append(key)
            continue
        copies[fp] = key
        unique[key] = {'copies': []}
    left, out = set(unique), []
    for key in sorted(unique, key=lambda k: (analyses[k]['race'].get('start_utc') or 0, k)):
        if key not in left:
            continue
        group = rm.chain_of({k: analyses[k] for k in left}, key)
        left -= set(group)
        final, why = rm.final_of([(k, analyses[k]) for k in group])
        item = {'files': sorted(group), 'copies': sorted(c for k in group for c in unique[k]['copies']),
                'final': final, 'first_start_utc': min((analyses[k]['race'].get('start_utc') or 0) for k in group)}
        if incomplete:
            item['excluded'] = incomplete
        elif final is None:
            item['excluded'] = why
        elif len(analyses[final].get('laps') or ()) < MIN_RACE_LAPS:
            item['excluded'] = 'few_laps'
        else:
            item['evidence'] = race_evidence(analyses[final])
        out.append(item)
    return out


# -- parameters -----------------------------------------------------------------------------------------------------
def _pct(values, q):
    v = sorted(values)
    pos = (len(v) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    return v[lo] + (v[hi] - v[lo]) * (pos - lo)


def _param(key, values, kind, unit, sample, races, spread='p10_p90'):
    if not values:
        return {'kind': 'na', 'unit': unit, 'sample': sample, 'base': None, 'low': None, 'high': None, 'n': 0,
                'races': 0}
    lo, hi = (_pct(values, 0.1), _pct(values, 0.9)) if spread == 'p10_p90' else (min(values), max(values))
    enough = len(values) >= COVERAGE.get(key, 1)
    return {'kind': kind if enough else 'insufficient', 'unit': unit, 'sample': sample,
            'base': round(st.median(values), 4), 'low': round(lo, 4) if enough else None,
            'high': round(hi, 4) if enough else None, 'n': len(values), 'races': races, 'spread': spread}


def identity_of(items):
    """(car model, circuit, layout) of the usable items, None when they disagree."""
    ids = {(i['evidence']['ref']['car'], i['evidence']['ref']['track'], i['evidence']['ref']['course'])
           for i in items if 'evidence' in i}
    return ids.pop() if len(ids) == 1 else None


def parameters(items, selected=None):
    """The strategy parameters of the selected usable races (all, by default). Each: {'kind' (measured / calculated /
    estimated / insufficient / na), 'unit', 'sample' (lap / stint / stop / race), 'base', 'low', 'high', 'n',
    'races'}; ranges are P10-P90 per lap, min-max otherwise; below COVERAGE the range is None ('insufficient')."""
    ev = [i['evidence'] for i in items if 'evidence' in i and (selected is None or i['final'] in selected)]
    pool = lambda f: [x for e in ev for x in f(e)]
    races = lambda f: sum(1 for e in ev if f(e))
    stop_vals = lambda e, k: [s[k] for s in e['stops'] if _num(s.get(k))]
    p = {'pace_s': _param('pace_s', pool(lambda e: e['pace_s']), 'measured', 's', 'lap', races(lambda e: e['pace_s'])),
         'fuel_pct': _param('fuel_pct', pool(lambda e: e['fuel_pct']), 'measured', '%', 'lap',
                            races(lambda e: e['fuel_pct'])),
         've_pct': _param('ve_pct', pool(lambda e: e['ve_pct']), 'measured', '%', 'lap', races(lambda e: e['ve_pct'])),
         'stop_loss_s': _param('stop_loss_s', pool(lambda e: stop_vals(e, 'loss_s')), 'calculated', 's', 'stop',
                               races(lambda e: stop_vals(e, 'loss_s')), 'min_max'),
         'refill_fuel_pct': _param('refill_fuel_pct', pool(lambda e: stop_vals(e, 'fuel_added_pct')), 'estimated', '%',
                                   'stop', races(lambda e: stop_vals(e, 'fuel_added_pct')), 'min_max'),
         'refill_ve_pct': _param('refill_ve_pct', pool(lambda e: stop_vals(e, 've_added_pct')), 'estimated', '%',
                                 'stop', races(lambda e: stop_vals(e, 've_added_pct')), 'min_max'),
         'trend_s_per_lap': _param('trend_s_per_lap', pool(lambda e: e['trend_s_per_lap']), 'calculated', 's/lap',
                                   'stint', races(lambda e: e['trend_s_per_lap']), 'min_max'),
         'stint_laps': _param('stint_laps', pool(lambda e: e['stint_laps']), 'measured', 'laps', 'stint',
                              races(lambda e: e['stint_laps']), 'min_max')}
    for key in ('fuel', 've'):
        vals = [e['start_extra'][key] for e in ev if _num(e['start_extra'].get(key))]
        p[f'start_extra_{key}_pct'] = _param(f'start_extra_{key}_pct', vals, 'calculated', '%', 'race', len(vals),
                                             'min_max')
    p['loads'] = [dict(l, file=e['ref']['file']) for e in ev for l in e['loads']]     # joint, ESTIMATED suggestions
    minutes = {e['minutes'] for e in ev if e.get('minutes')}
    p['minutes'] = minutes.pop() if len(minutes) == 1 else None            # LMU's session length, when all agree
    p['tyre_wear'] = 'measured' if any(e['wear_measured'] for e in ev) else 'na'
    p['identity'] = identity_of([i for i in items if 'evidence' in i and (selected is None or i['final'] in selected)])
    p['races'] = [dict(e['ref'], prefix=e['prefix']) for e in ev]
    return p


# -- alternatives ---------------------------------------------------------------------------------------------------
def _split(total, stints, cap, distribution):
    if stints < 1 or cap < 1 or total < stints or total > stints * cap:
        return None
    if distribution == 'long_first':
        out, left = [], total
        for k in range(stints):
            take = min(cap, left - (stints - k - 1))
            out.append(take)
            left -= take
        return out
    base, extra = divmod(total, stints)
    return [base + (1 if k < extra else 0) for k in range(stints)]


def _ages(stints):
    """Sum over stints of each lap's age in its stint (0 .. n-1): what an in-stint trend multiplies."""
    return sum(n * (n - 1) / 2 for n in stints)


def laps_in(minutes, pace, stops, loss):
    """Official laps of a timed race: a lap counts when it STARTS before the clock runs out (the simulator's rule);
    every stop is taken before the last lap (ESTIMATE)."""
    avail = minutes * 60 - stops * loss
    return max(1, math.ceil(avail / pace - 1e-9)) if avail > 0 else 1


def _demand(params, corner):
    """Consumption demand corners: 'high' = fast pace, small loss (most laps) and high use; 'low' the opposite."""
    pace, loss = params['pace_s'], params['stop_loss_s']
    pick = lambda p, c: p[c] if p.get(c) is not None else p['base']
    if corner == 'high':
        return pick(pace, 'low'), pick(loss, 'low') or 0.0, 'high'
    if corner == 'low':
        return pick(pace, 'high'), pick(loss, 'high') or 0.0, 'low'
    return pace['base'], loss['base'] or 0.0, 'base'


def _resources(params, target, saving_pct):
    """([(name, rate param, budget, reserve, factor, start extra param)] of the resources that count, [declared
    resources whose per-lap use is NOT measured])."""
    if not 0 <= (saving_pct or 0) < 100:
        raise ValueError('saving')
    out, missing = [], []
    for name, rate, budget, reserve, factor in (
            ('fuel', params['fuel_pct'], target.get('fuel_budget_pct'), target.get('fuel_reserve_pct') or 0.0, 1.0),
            ('ve', params['ve_pct'], target.get('ve_budget_pct'), target.get('ve_reserve_pct') or 0.0,
             1 - (saving_pct or 0) / 100)):
        if not budget:
            continue
        if rate['base'] is None or rate['base'] <= 0:
            missing.append(name)
            continue
        out.append((name, rate, float(budget), float(reserve), factor, params[f'start_extra_{name}_pct']))
    return out, missing


def _start(extra, use, formation, rate):
    """What the first stint needs on top of its laps: lap 1's MEASURED extra (formation and start) when there is
    one, otherwise the DECLARED formation laps at that rate - never both."""
    if extra.get('base') is not None:
        v = extra[use] if extra.get(use) is not None else extra['base']
        return max(0.0, v)
    return formation * rate


def _fits(stints, res, use, formation, margin_laps=0):
    """Every stint's need (laps x rate, plus the start need on the first) within budget - reserve."""
    for name, rate, budget, reserve, factor, extra in res:
        r = (rate[use] if rate.get(use) is not None else rate['base']) * factor
        start = _start(extra, use, formation, r)
        for k, n in enumerate(stints):
            need = (n + margin_laps) * r + (start if k == 0 else 0.0)
            if need > budget - reserve + 1e-9:
                return False
    return True


def _cap(res, use, formation, first=False):
    """Laps a stint can hold at that use (the first one after its start need)."""
    caps = []
    for name, rate, budget, reserve, factor, extra in res:
        r = (rate[use] if rate.get(use) is not None else rate['base']) * factor
        avail = budget - reserve - (_start(extra, use, formation, r) if first else 0.0)
        caps.append(int(math.floor(avail / r + 1e-9)))
    return min(caps) if caps else None


def _cost(target, saving_pct):
    return (target.get('saving_cost_s_per_lap') or 0.0) if saving_pct else 0.0


def _plan_laps(params, target, stops, corner, cost=0.0):
    pace, loss, _use = _demand(params, corner)
    return target['laps'] if target.get('laps') else laps_in(target['minutes'], pace + cost, stops, loss)


def evaluate(params, target, stops, distribution, saving_pct=0.0, tyre_every=None):
    """One alternative. The stint plan is built on the BASE laps; feasibility is checked at each demand corner with
    that corner's own laps (a timed race: more laps when faster). `target` (DECLARED): 'laps' | 'minutes',
    'formation_laps', 'fuel_budget_pct', 'fuel_reserve_pct', 've_budget_pct', 've_reserve_pct', 'tyre_limit_laps',
    'saving_cost_s_per_lap'."""
    res, missing = _resources(params, target, saving_pct)
    formation = int(target.get('formation_laps') or 0)
    cost = _cost(target, saving_pct)
    out = {'stops': stops, 'distribution': distribution, 'saving_pct': saving_pct, 'tyre_every': tyre_every,
           'id': f"s{stops}-{distribution}-e{int(saving_pct)}-t{tyre_every or 0}", 'why': [], 'timed': False}
    laps = {c: _plan_laps(params, target, stops, c, cost) for c in CORNERS}
    out['laps'] = laps
    # the plan on the base laps, within the base caps - or, if only low use allows it, within the low caps
    plan = None
    for use in ('base', 'low'):
        cap, first = _cap(res, use, formation), _cap(res, use, formation, first=True)
        if cap and first is not None and first >= 1:
            plan = _split(laps['base'], stops + 1, cap, distribution)
            if plan and plan[0] > first:          # the first stint carries the start: move its excess on
                spare = plan[0] - first
                plan = [first] + plan[1:]
                for k in range(1, len(plan)):
                    take = min(spare, cap - plan[k])
                    plan[k] += take
                    spare -= take
                plan = plan if not spare else None
        if plan:
            break
    if plan is None:
        return dict(out, feasible='infeasible', stints=None, why=['stint_over_budget'])
    if missing:                                    # a declared limit whose use nobody measured: cannot be checked
        return dict(out, feasible='indeterminate', stints=plan, why=[f'rate_na_{m}' for m in missing])

    def stretched(n):                                   # the same plan with that corner's laps on its last stint
        return plan[:-1] + [plan[-1] + n - laps['base']] if plan[-1] + n - laps['base'] >= 1 else None
    hi, lo = stretched(laps['high']), stretched(laps['low'])
    no_range = [name for name, rate, *_ in res if rate.get('high') is None]   # too few samples for a range
    limit = target.get('tyre_limit_laps')
    hi_tyres = not (limit and hi and not tyre_every and max(hi) > limit)       # F10: the limit in that scenario too
    if hi and not no_range and hi_tyres and _fits(hi, res, 'high', formation, margin_laps=1):
        feasible = 'robust'
    elif _fits(plan, res, 'base', formation):
        feasible = 'tight'
    elif lo and _fits(lo, res, 'low', formation):
        feasible = 'low_only'
    else:
        feasible = 'infeasible'
    out.update(feasible=feasible, stints=plan)
    if feasible == 'tight' and no_range:
        out['why'] = out['why'] + [f'range_na_{m}' for m in no_range]
    if feasible == 'tight' and not hi_tyres:
        out['why'] = out['why'] + ['tyre_limit_high']
    if tyre_every and hi and feasible == 'robust' and limit:
        if max(sum(hi[k:k + tyre_every]) for k in range(0, len(hi), tyre_every)) > limit:
            out.update(feasible='tight', why=out['why'] + ['tyre_limit_high'])   # F10: within the limit only at base
    if tyre_every:
        limit = target.get('tyre_limit_laps')
        groups = [sum(plan[k:k + tyre_every]) for k in range(0, len(plan), tyre_every)]
        out['tyre_sets'] = len(groups)
        if not limit or max(groups) > limit:
            return dict(out, feasible='infeasible', why=['tyre_limit' if limit else 'no_tyre_limit'])
    elif target.get('tyre_limit_laps') and max(plan) > target['tyre_limit_laps']:
        return dict(out, feasible='infeasible', why=['tyre_limit_each_stint'])
    # thresholds: the per-lap use at which a stint no longer fits (the first one with the start extra)
    out['thresholds'] = {}
    for name, rate, budget, reserve, factor, extra in res:
        # per-lap use u at which a stint fails: n*u + start(u) > budget - reserve (start: measured extra, or formation*u)
        measured = extra.get('base') is not None
        start = max(0.0, extra['base']) if measured else 0.0
        worst = min((budget - reserve - (start if k == 0 else 0.0)) / (n + (formation if k == 0 and not measured else 0))
                    for k, n in enumerate(plan))
        out['thresholds'][name] = round(worst / factor, 3)
    # timing (ESTIMATE): only with a measured loss of a comparable service, and a declared cost for a saving
    timed, why = True, []
    loss = params['stop_loss_s']
    if stops and loss['kind'] != 'calculated':
        timed, why = False, ['loss_insufficient' if loss['kind'] == 'insufficient' else 'loss_na']
    if stops and timed:
        for key in ('fuel', 've'):
            ref = params[f'refill_{key}_pct']
            r = next((x for x in res if x[0] == key), None)
            if r is None:
                continue
            if ref['low'] is None:                 # no observed refill of an active resource: its stop is unknown
                timed, why = False, [f'service_unknown_{key}']
                break
            rate = r[1]['base'] * r[4]
            refills = [n * rate for n in plan[1:]]
            if any(x < ref['low'] - rate or x > ref['high'] + rate for x in refills):
                timed, why = False, [f'service_not_comparable_{key}']
                break
    if saving_pct and target.get('saving_cost_s_per_lap') is None:
        timed, why = False, why + ['saving_cost_na']
    if tyre_every:
        timed, why = False, why + ['tyre_time_na']
    out['timed'], out['why'] = timed, out['why'] + why
    grid = {}
    for pc in CORNERS:
        for lc in CORNERS:
            pace = params['pace_s'][pc] if params['pace_s'].get(pc) is not None else params['pace_s']['base']
            l = (loss[lc] if loss.get(lc) is not None else loss['base']) or 0.0
            n = target['laps'] if target.get('laps') else laps_in(target['minutes'], pace + cost, stops, l)
            grid[f'{pc}/{lc}'] = {'laps': n, 'time_s': round(n * (pace + cost) + stops * l, 1)}
    out['grid'] = grid
    out['base'] = grid['base/base']
    return out


def alternatives(params, target, savings=(), tyre_every=()):
    """Candidates from the fewest stops feasible at LOW demand to one more than the fewest at HIGH demand (so the first
    robust plan is always included); both distributions; each declared saving and tyre policy. Deterministic."""
    if params['pace_s']['kind'] in ('na', 'insufficient') or params['fuel_pct']['base'] is None \
            or not target.get('fuel_budget_pct') or not (target.get('laps') or target.get('minutes')):
        return []

    variants = [(d, s, e) for d in ('balanced', 'long_first') for s in (0.0,) + tuple(savings)
                for e in (None,) + tuple(tyre_every)]

    def fewest(ok):
        for stops in range(MAX_STINTS):
            if any(evaluate(params, target, stops, d, s, e)['feasible'] in ok for d, s, e in variants):
                return stops
        return None
    lo = fewest(('robust', 'tight', 'low_only'))
    if lo is None:
        return []
    hi = fewest(('robust',))
    base = fewest(('robust', 'tight'))
    top = (hi if hi is not None else base if base is not None else lo) + 1
    out = []
    for stops in range(lo, min(top, MAX_STINTS - 1) + 1):
        for dist in ('balanced', 'long_first'):
            for saving in (0.0,) + tuple(savings):
                for every in (None,) + tuple(tyre_every):
                    out.append(evaluate(params, target, stops, dist, saving, every))
    return out


ROBUSTNESS = {'robust': 2, 'tight': 1, 'low_only': 0, 'indeterminate': -1, 'infeasible': -1}


def compare(alts, target):
    """Ranking of the timed, base-feasible alternatives (lap race: less time; timed race: more laps, then less time) and
    each one's PAIRED relation to the best over the 9 pace x loss corners."""
    timed_race = not target.get('laps')
    ok = [a for a in alts if a['feasible'] in ('robust', 'tight') and a.get('timed')]
    key = (lambda a: (-a['base']['laps'], a['base']['time_s'], a['stops'])) if timed_race else \
        (lambda a: (a['base']['time_s'], a['stops']))
    ranked = sorted(ok, key=key)
    if not ranked:
        return {'ranked': [], 'best': None}
    best = ranked[0]
    best['vs_best'] = None
    for a in ranked[1:]:
        diffs = [(a['grid'][c]['laps'] - best['grid'][c]['laps']) if timed_race else
                 round(a['grid'][c]['time_s'] - best['grid'][c]['time_s'], 1) for c in best['grid']]
        worse = all(d < 0 for d in diffs) if timed_race else all(d > 0 for d in diffs)
        more_robust = ROBUSTNESS[a['feasible']] > ROBUSTNESS[best['feasible']]
        a['vs_best'] = {'diffs': [min(diffs), max(diffs)],
                        'relation': ('tradeoff' if more_robust else 'worse') if worse else 'indistinguishable'}
    return {'ranked': ranked, 'best': best}


def sensitivity(params, target, best, alts):
    """For the best alternative: its result across each parameter's range, and what would invalidate it."""
    out = {'by': {}, 'invalid_if': []}
    if not best:
        return out
    out['by'] = {'pace_s': [best['grid'][f'{c}/base'] for c in ('low', 'high')],
                 'stop_loss_s': [best['grid'][f'base/{c}'] for c in ('low', 'high')]}
    for name, value in (best.get('thresholds') or {}).items():
        p = params['fuel_pct' if name == 'fuel' else 've_pct']
        out['invalid_if'].append({'code': f'{name}_over', 'value': value, 'observed_high': p['high'],
                                  'inside_range': p['high'] is not None and p['high'] >= value})
    more = next((a for a in alts if a['stops'] == best['stops'] + 1 and a['distribution'] == best['distribution']
                 and a['saving_pct'] == best['saving_pct'] and a['tyre_every'] == best['tyre_every']
                 and a.get('stints')), None)
    loss = params['stop_loss_s']['base']
    if more and loss and best.get('stints') and target.get('laps'):
        gain = _ages(best['stints']) - _ages(more['stints'])
        if gain > 0:
            t = params['trend_s_per_lap']
            star = round(loss / gain, 4)
            out['invalid_if'].append({'code': 'trend_over', 'value': star, 'observed_high': t['high'],
                                      'inside_range': t['high'] is not None and t['high'] >= star,
                                      'stops': more['stops']})
    if not target.get('laps'):
        n = best['base']['laps']
        avail = target['minutes'] * 60 - best['stops'] * (loss or 0.0)
        out['invalid_if'].append({'code': 'pace_band', 'laps': n, 'from_s': round(avail / n, 3),
                                  'to_s': round(avail / (n - 1), 3) if n > 1 else None})
    out['invalid_if'].append({'code': 'not_modelled'})          # neutralisations, weather, driver changes, tyres
    return out


def reasons(best, ranked, alts, params):
    """Why the best leads, with numbers - never from a NOT AVAILABLE metric."""
    if not best:
        return []
    out = [('feasible', {'class': best['feasible'], 'stints': best['stints']})]
    for a in ranked[1:5]:
        out.append((a['vs_best']['relation'], {'id': a['id'], 'stops': a['stops'], 'class': a['feasible'],
                                               'diffs': a['vs_best']['diffs']}))
    untimed = [a for a in alts if a['feasible'] in ('robust', 'tight') and not a.get('timed')]
    if untimed:
        out.append(('untimed', {'n': len(untimed), 'why': sorted({w for a in untimed for w in a['why']})}))
    if best['feasible'] == 'tight':
        out.append(('tight_warning', {'thresholds': best.get('thresholds')}))
    return out


def prepare(params, target, savings=(), tyre_every=()):
    """The whole preparation: alternatives, ranking, reasons and sensitivity."""
    alts = alternatives(params, target, savings, tyre_every)
    cmp_ = compare(alts, target)
    return {'version': VERSION, 'target': dict(target), 'alternatives': alts,
            'ranked': [a['id'] for a in cmp_['ranked']], 'best': cmp_['best']['id'] if cmp_['best'] else None,
            'reasons': reasons(cmp_['best'], cmp_['ranked'], alts, params),
            'sensitivity': sensitivity(params, target, cmp_['best'], alts)}


# -- freeze: a complete COMPETITION-CENTER-02 plan (v1 readers keep working) ----------------------------------------------
def outputs(params, target, alt):
    """Every OUTPUT_KEYS value review_plan and the panel read, from the chosen alternative (equivalent laps; litres
    NOT AVAILABLE, energy in % per lap)."""
    formation = int(target.get('formation_laps') or 0)
    laps = alt['laps']['base']
    stints = [n + (formation if k == 0 else 0) for k, n in enumerate(alt['stints'])]
    windows = _windows(params, target, alt, stints)
    factor = 1 - (alt.get('saving_pct') or 0) / 100
    nrg = params['ve_pct']['base']
    pace = params['pace_s']['base']
    lap_s = round(pace + _cost(target, alt.get('saving_pct')), 3) if pace is not None else None
    return {'laps': laps, 'stops': alt['stops'], 'max_stint': max(stints), 'lap_s': lap_s,
            'nrg_per_lap': round(nrg * factor, 3) if 've' in (alt.get('thresholds') or {}) and nrg is not None else None,
            'fuel_l_per_lap': None, 'total_fuel_l': None, 'formation_laps': formation, 'safety_laps': 0,
            'stints': stints, 'pit_windows': windows, 'tyre_limit_laps': target.get('tyre_limit_laps'),
            'scenarios': [], 'alternatives': [{'name': alt['id'], 'stints': stints, 'stops': alt['stops']}],
            'distribution': alt['distribution']}


def _windows(params, target, alt, stints):
    """[[stop, earliest, latest]] in laps counted with the formation laps (the v1 convention review_plan reads). Each
    stop's window keeps EVERY stint within the cap evaluate() checked at base use (the first one after its start need);
    with a tyre policy or limit only the chosen plan's own stop laps are frozen."""
    formation = int(target.get('formation_laps') or 0)
    exact = [[k + 1, sum(stints[:k + 1]), sum(stints[:k + 1])] for k in range(alt['stops'])]
    if alt.get('tyre_every') or target.get('tyre_limit_laps'):
        return exact
    res, _missing = _resources(params, target, alt.get('saving_pct') or 0.0)
    cap, first = _cap(res, 'base', formation), _cap(res, 'base', formation, first=True)
    if not cap or first is None:
        return exact
    first += formation
    total, n = sum(stints), alt['stops'] + 1
    out = []
    for k in range(1, n):
        earliest = max(k, total - (n - k) * cap)
        latest = min(first + (k - 1) * cap, total - (n - k))
        if earliest > latest:
            return exact
        out.append([k, earliest, latest])
    return out


def snapshot(params, prep, chosen):
    """What a V3 plan keeps besides its outputs: evidence (races with their prefix), parameters, target,
    alternatives, the chosen one and its reasons. Plain JSON."""
    alt = next(a for a in prep['alternatives'] if a['id'] == chosen)
    return json.loads(json.dumps({'version': VERSION, 'params': params, 'target': prep['target'],
                                  'alternatives': prep['alternatives'], 'ranked': prep['ranked'], 'chosen': chosen,
                                  'best': prep['best'], 'reasons': prep['reasons'],
                                  'sensitivity': prep['sensitivity'], 'chosen_alt': alt}))


def uncertainty_codes(params, target):
    codes = ['fuel_not_measured']                       # litres: an LMU result gives none (% only)
    if params['pace_s']['kind'] != 'measured':
        codes.append('lap_not_measured')
    if not target.get('tyre_limit_laps'):
        codes.append('no_tyre_limit')
    if not target.get('laps'):
        codes.append('laps_from_duration')
    return codes


# -- evaluate: a frozen V3 plan against a later race (runs in the reader) ------------------------------------------------
def _same_prefix(prefix, analysis):
    from stintoryx.telemetry.race_multi import CLOCK_TOL_S, attempt
    laps = {l['lap']: attempt(l) for l in analysis.get('laps') or ()}
    k = 0
    for n, t, s in prefix:
        a = laps.get(n)
        if a is None or a[1] != t or abs(a[2] - s) > CLOCK_TOL_S:
            break
        k += 1
    return k >= 3


def eligibility(strategy, chain, final_key, frozen_ts, course):
    """'ok' | 'evidence' (a result of the race is in the plan's evidence) | 'before' (its first sitting started before
    the freeze) | 'no_start' | 'unresolved' (no final result) | 'other_course'."""
    if final_key is None:
        return 'unresolved'
    if any(a['race'].get('start_source') != 'xml_session' or a['race'].get('start_utc') is None for a in chain.values()):
        return 'no_start'
    if (chain[final_key]['race'].get('course') or '') != (course or ''):
        return 'other_course'
    for ref in strategy['params'].get('races') or ():
        for a in chain.values():
            if ref.get('file') == a['race'].get('file') and ref.get('session') == a['race'].get('session') \
                    or _same_prefix(ref.get('prefix') or (), a):
                return 'evidence'
    if frozen_ts is None or min(a['race']['start_utc'] for a in chain.values()) <= frozen_ts:
        return 'before'
    return 'ok'


def review(strategy, analysis):
    """Each measured parameter of the race against its frozen range (inside / below / above) and the alternatives
    recalculated with the race's values (CALCULATED in hindsight, never a forecast)."""
    item = {'final': 'race', 'evidence': race_evidence(analysis)}
    actual = parameters([item])
    rows = []
    for key in ('pace_s', 'fuel_pct', 've_pct', 'stop_loss_s'):
        p, a = strategy['params'][key], actual[key]
        if p.get('low') is None or a['base'] is None:
            rows.append({'key': key, 'kind': 'na', 'planned': p.get('base'), 'actual': a['base']})
            continue
        where = 'inside' if p['low'] <= a['base'] <= p['high'] else ('below' if a['base'] < p['low'] else 'above')
        rows.append({'key': key, 'kind': a['kind'], 'planned': p['base'], 'low': p['low'], 'high': p['high'],
                     'actual': a['base'], 'delta': round(a['base'] - p['base'], 4), 'where': where})
    chosen = strategy['chosen_alt']
    rows.append({'key': 'stops', 'kind': 'measured', 'planned': chosen['stops'],
                 'actual': len(analysis.get('stops') or ())})
    hindsight = None
    if actual['pace_s']['base'] is not None and actual['fuel_pct']['base'] is not None:
        params = copy.deepcopy(strategy['params'])
        for k in ('pace_s', 'fuel_pct', 've_pct', 'stop_loss_s'):
            if actual[k]['base'] is not None:
                v = actual[k]['base']
                params[k] = dict(params[k], base=v, low=v, high=v)
        savings = sorted({a['saving_pct'] for a in strategy['alternatives'] if a.get('saving_pct')})
        tyres = sorted({a['tyre_every'] for a in strategy['alternatives'] if a.get('tyre_every')})
        prep = prepare(params, strategy['target'], savings=savings, tyre_every=tyres)
        again = next((a for a in prep['alternatives'] if a['id'] == chosen['id']), None)
        hindsight = {'best': prep['best'], 'chosen_rank': prep['ranked'].index(chosen['id']) + 1
                     if chosen['id'] in prep['ranked'] else None,
                     'chosen_feasible': again['feasible'] if again else 'not_recalculated',
                     'chosen_timed': bool(again and again.get('timed'))}
    return {'rows': rows, 'hindsight': hindsight, 'finished': item['evidence']['finished']}


# -- isolated reader --------------------------------------------------------------------------------------------------
def _read(races, me=None):
    from stintoryx.sessions.race_analysis import analyze
    races = sorted(races, key=lambda r: r['path'] != me)
    found, errors = {}, []
    for r in races[:MAX_RACES]:
        try:
            found[Path(r['path']).name] = analyze(r['path'], r['session'])
        except Exception as exc:                        # one unreadable result never hides the others
            errors.append({'file': Path(r.get('path', '')).name,
                           'reason': str(exc) if str(exc).replace('_', '').isalnum() else 'read_failed'})
    blocking = [e for e in errors if e['reason'] != 'no_laps']      # a result with no laps of yours is no sitting
    incomplete = 'unreadable' if blocking else 'truncated' if len(races) > MAX_RACES else None
    return found, errors, incomplete


def hashes(races):
    """{path: SHA-256 of its bytes, or None when it cannot be read} of every result file of a request."""
    import hashlib
    out = {}
    for r in races:
        try:
            out[r['path']] = hashlib.sha256(Path(r['path']).read_bytes()).hexdigest()
        except OSError:
            out[r['path']] = None
    return out


def main():
    from stintoryx.telemetry import race_multi as rm
    from stintoryx.strategy.competition import slim
    out = sys.stdout
    try:
        request = json.loads(sys.stdin.readline(1 << 22))
        if request.get('mode') == 'review':
            found, errors, incomplete = _read(request.get('races') or [], request.get('me'))
            me = Path(request.get('me') or '').name
            item = {'type': 'review', 'errors': errors, 'incomplete': incomplete}
            found, me = dedupe(found, me)
            if me not in found:
                item['eligibility'] = 'unreadable'
            else:
                chain = {k: found[k] for k in rm.chain_of(found, me)}
                item['first_start_utc'] = min((a['race'].get('start_utc') or 0) for a in chain.values())
                final, _why = rm.final_of(list(chain.items())) if not incomplete else (None, incomplete)
                item['eligibility'] = 'unresolved' if final is None else 'ok' if request.get('strategy') is None                     else eligibility(request['strategy'], chain, final, request.get('frozen_ts'), request.get('course'))
                item['final'] = final
                if final is not None:
                    item['slim'] = slim(chain[final])
                if item['eligibility'] == 'ok' and request.get('strategy') is not None:
                    item['review'] = review(request['strategy'], chain[final])
            out.write(json.dumps(item, allow_nan=False) + '\n')
        elif request.get('mode') == 'hashes':          # PERF-STRATEGY-01: a cache hit is checked against the content
            out.write(json.dumps({'type': 'hashes', 'hashes': hashes(request.get('races') or [])}) + '\n')
        else:
            races = request.get('races') or []
            digests = hashes(races)                     # before reading: a later change shows in the file's stats
            found, errors, incomplete = _read(races)
            out.write(json.dumps({'type': 'evidence', 'items': evidence_from_results(found, incomplete),
                                  'errors': errors, 'incomplete': incomplete, 'hashes': digests},
                                 allow_nan=False) + '\n')
        out.write(json.dumps({'type': 'done'}) + '\n')
    except ValueError as exc:
        reason = str(exc) if str(exc).replace('_', '').isalnum() else 'read_failed'
        out.write(json.dumps({'type': 'error', 'reason': reason}) + '\n')
    except Exception:
        out.write(json.dumps({'type': 'error', 'reason': 'read_failed'}) + '\n')
    out.flush()


if __name__ == '__main__':
    main()

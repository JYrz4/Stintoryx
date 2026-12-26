"""PIT-WALL-02 (advanced strategy): assessment, situations, recommendations, alerts and offline replay of the Pit Wall.
No Qt, no network, no model, no game access: it reads a stintoryx.live.hub.LiveHub, whatever feeds it (the synthetic demo,
an offline replay or, once the owner authorises it, the LIVE reader). It never opens or lifts a gate.

Facts come from the hub (LMU's MEASURED standings, frames and laps; LIVE-STRATEGY-01 / PIT-WALL-02 calculations).
What a source does not give stays NOT AVAILABLE: tyre degradation, safety car, traffic, rivals' fuel, damage.
Fuel is litres (live) and is never compared with a plan (Strategy V3 freezes no litres); the plan is compared on VE
(% per lap) only. Every new threshold here is a HYPOTHESIS. A recommendation is never an order ("valora").

The driver-facing radio strip (RADIO-TEXT-01) stays the only operational channel for flags, rival pits and positions:
the Pit Wall shows those as context and alerts only on strategy (Codex design review).
"""
from __future__ import annotations

import json
import math
import statistics as st
import sys
from pathlib import Path

NOT_AVAILABLE = ('tyres', 'safety_car', 'traffic', 'rival_fuel', 'damage')
BAND_LAPS = 10                      # the most recent counted laps the consumption spread is read from
P_LAPS = 5                          # from here the spread is p10-p90; below it min-max
SAVE_MAX_PCT = 8.0                  # HYPOTHESIS: a saving above this is not offered as an alternative to a stop
SAVE_INFO_MAX_PCT = 25.0            # HYPOTHESIS (STRATEGY-V4): above this the saving a stop-free finish takes is not
                                    # said (the owner's real saving on 18/11 was 7-10 %)
PLAN_USE_TOL = 0.05                 # HYPOTHESIS: VE use off the plan by more than 5 % (and beyond the spread)
PLAN_PACE_TOL_S = 0.5               # HYPOTHESIS: pace off the plan by more than 0.5 s/lap (and beyond the spread)
MARGIN_LAPS = 1.0                   # within one lap of the flag the stop / no-stop answer is not given (marginal)
STINT_MIN_LAPS = 2                  # STRATEGY-V4: counted laps of the current stint before its own use is read
LEVELS = ('P0', 'P1', 'P2', 'P3')
COVERAGE = {'game': 'full', 'synthetic': 'synthetic', 'log': 'per_lap', 'result': 'player_laps'}


# -- 1 · resources with their observed spread -------------------------------------------------------------------------
def _q(sorted_vals, q):
    k = (len(sorted_vals) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (k - lo)


def values_recent(values):
    """The last BAND_LAPS positive per-lap values, in lap order (values: [(lap, use)] or [use])."""
    seq = [x[1] if isinstance(x, (tuple, list)) else x for x in values or ()]
    return [x for x in seq if isinstance(x, (int, float)) and x > 0][-BAND_LAPS:]


def band(values):
    """(low, median, high, kind) of the OBSERVED spread of a per-lap use; 'p10_p90' (>= 5 laps) or 'min_max' (2-4);
    None under 2. A description of the sample, not a forecast interval."""
    v = sorted(values_recent(values))
    if len(v) < 2:
        return None
    if len(v) >= P_LAPS:
        return (round(_q(v, 0.1), 3), round(st.median(v), 3), round(_q(v, 0.9), 3), 'p10_p90')
    return (round(v[0], 3), round(st.median(v), 3), round(v[-1], 3), 'min_max')


def _stops(left, to_go, stint):
    if left is None or to_go is None:
        return None
    if left >= to_go:
        return 0
    return math.ceil((to_go - left) / stint) if stint else None


def resources(hub):
    """Per resource ('fuel' L, 've' %) the level, use spread and laps left at each end; the limiting one; laps to the
    flag; stops and next-stop window at the median use and at both ends of the spread. CALCULATED from MEASURED laps and
    levels. A resource whose level is given but whose use is not measured makes the answer INDETERMINATE."""
    s = hub.live_strategy()
    if s.get('status') != 'ready':
        return {'status': 'need_laps', 'laps': s.get('laps', 0)}
    f = (hub.frame or {}).get('frame') or {}
    pace = hub._pace
    target = ((hub.race_view() or {}).get('target')) or {}
    to_go = target.get('laps_to_go')
    if to_go is None and s.get('session_laps') is not None:
        to_go = math.ceil(s['session_laps'])
    # laps still to drive: to_go counts the current lap, part of which is already driven (and already spent)
    me = hub._player_row() or {}
    frac = me['lap_dist'] / hub._track_m if hub._track_m >= 1000 and isinstance(me.get('lap_dist'), (int, float)) else 0.0
    need = None if to_go is None else round(max(0.0, to_go - min(max(frac, 0.0), 0.99)), 2)
    level = {'fuel': f.get('fuel_l'), 've': None if f.get('ve') is None else f['ve'] * 100}
    cap = {'fuel': f.get('fuel_capacity_l') if (f.get('fuel_capacity_l') or 0) > 0 else None, 've': 100.0}
    out, unknown = {}, []
    pit_lap = max((l.get('lap_number') or 0 for l in getattr(hub, 'laps', ()) if l.get('pit')), default=None)
    for key, use in (('fuel', pace.fuel), ('ve', pace.energy)):
        b = band(use.per_lap) if use.status == 'ready' else None
        if level[key] is None:
            continue                                  # this source does not give this resource
        if b is None:
            unknown.append(key)                       # given but not measured per lap: never assumed enough
            continue
        lo, med, hi, kind = b
        stint = _stint_use(use.per_lap, pit_lap)
        before = band([(n, u) for n, u in use.per_lap if isinstance(n, int) and n <= pit_lap]) if stint else None
        if stint and before and not before[0] <= stint['median'] <= before[2]:
            # STRATEGY-V4: this stint's own use left the previous stint's observed spread (driving, saving, load
            # changed since the stop): said, and the spread widened to hold it; the median stays the evidence of the
            # last laps (no forecast, no trend extrapolated)
            lo, hi = min(lo, stint['median']), max(hi, stint['median'])
            stint['outside'] = True
            stint['before'] = {'low': before[0], 'median': before[1], 'high': before[2]}
        out[key] = {'level': round(level[key], 2), 'use': {'low': lo, 'median': med, 'high': hi, 'kind': kind,
                                                            'n': len(values_recent(use.per_lap)), 'stint': stint},
                    'laps_left': {'low': round(level[key] / hi, 2), 'median': round(level[key] / med, 2),
                                  'high': round(level[key] / lo, 2)},
                    'full_stint': {k: round(cap[key] / u, 1) if cap[key] else None
                                   for k, u in (('low', hi), ('median', med), ('high', lo))}}
    if not out:
        return {'status': 'no_levels', 'laps': s['laps'], 'unknown': unknown}
    limit = min(out, key=lambda k: out[k]['laps_left']['median'])
    r = out[limit]
    done = s['last_lap'] - int(s['laps_left']) if s.get('last_lap') is not None and s.get('laps_left') is not None \
        else f.get('lap')
    # Codex final review: every resource sets its own stops (the most wins) and its own window (they intersect), from the
    # true position on the lap (`done` + the driven fraction); a stop refills every resource, as LIVE-STRATEGY-01 assumes
    pos = None if done is None or need is None else done + round(to_go - need, 2)
    finish = None if pos is None else pos + need            # = done + to_go: where the flag falls
    stops, window = {}, {}
    for k in ('low', 'median', 'high'):              # low = the pessimistic end (highest use)
        per = [_stops(v['laps_left'][k], need, v['full_stint'][k]) for v in out.values()]
        stops[k] = None if any(x is None for x in per) else max(per)
        n = stops[k]
        window[k] = None
        if n and pos is not None and all(v['full_stint'][k] for v in out.values()):
            first = max([done + 1] + [math.ceil(finish - n * v['full_stint'][k] - 1e-9) for v in out.values()])
            last = min(math.floor(pos + v['laps_left'][k] + 1e-9) for v in out.values())
            window[k] = [first, last] if first <= last else None
    return {'status': 'ready', 'laps': s['laps'], 'resources': out, 'unknown': unknown, 'limit': limit,
            'to_go': to_go, 'need': need, 'done': done, 'stops': stops, 'window': window, 'lap_s': s.get('lap_s'),
            'pace': _pace_band(pace), 'pit_loss_s': target.get('pit_loss_s')}


def _stint_use(per_lap, pit_lap):
    """Median use of the counted laps since the last stop (None before STINT_MIN_LAPS of them, or with no stop)."""
    if pit_lap is None:
        return None
    v = [u for n, u in per_lap or () if isinstance(n, int) and n > pit_lap and isinstance(u, (int, float)) and u > 0]
    v = v[-BAND_LAPS:]
    if len(v) < STINT_MIN_LAPS:
        return None
    return {'median': round(st.median(v), 3), 'n': len(v), 'since': pit_lap, 'outside': False}


def _pace_band(pace):
    b = band([t for _n, t in (pace.lap_times or ())])
    return None if b is None else {'low': b[0], 'median': b[1], 'high': b[2], 'kind': b[3]}


# -- 2 · the frozen plan ------------------------------------------------------------------------------------------------
def plan_for(event, frame):
    """The plan the Pit Wall may compare with: the latest STRATEGY-V3 plan of ONE Competition Center event that fits
    this race (competition.live_fits 'ok': real source, same car and circuit) and only in a Race session; else
    (None, why). Earlier (form) plans are not compared: their units and lap conventions are not V3's."""
    from stintoryx.strategy import competition as comp
    from stintoryx.strategy import strategy_v3 as sv
    if not event:
        return None, 'no_event'
    f = frame or {}
    fit = comp.live_fits(event, {'source': 'game', 'car': f.get('car'), 'track': f.get('track')})
    if fit != 'ok':
        return None, fit
    if f.get('session_kind') != 'Race':
        return None, 'not_a_race'
    plans = [p for p in event.get('plans') or () if p.get('engine') == sv.VERSION and isinstance(p.get('outputs'), dict)]
    return (plans[-1], None) if plans else (None, 'no_v3_plan')


def plan_view(r, plan, stops_done):
    """The frozen plan (COMPETITION-CENTER-02 outputs, STRATEGY-V3 snapshot) against what is measured now, on VE only.
    Plan windows count laps WITH the formation laps (strategy_v3._windows); the live counter counts completed race laps,
    so they are shifted by `formation_laps` (an ASSUMPTION when it is not 0), clamped to the next lap, and a window
    that does not survive the shift is reported invalid, never compared."""
    if not plan or r.get('status') != 'ready':
        return None
    o = plan.get('outputs') or {}
    formation = int(o.get('formation_laps') or 0)
    out = {'id': plan.get('id'), 'stops': o.get('stops'), 'formation': formation, 'formation_assumed': formation > 0,
           'stops_done': stops_done}
    nxt = next((w for w in o.get('pit_windows') or () if isinstance(w, list) and len(w) == 3 and w[0] == stops_done + 1),
               None)
    if nxt is not None:
        first, last = max(nxt[1] - formation, (r['done'] or 0) + 1), nxt[2] - formation
        out['next_window'] = [first, last] if first <= last else None
        out['window_invalid'] = first > last
    if isinstance(o.get('stops'), int) and stops_done > o['stops']:
        out['extra_stops'] = stops_done - o['stops']          # more stops than planned: the plan is behind the race
    ve = r['resources'].get('ve')
    if ve and o.get('nrg_per_lap'):
        p, use = o['nrg_per_lap'], ve['use']
        rel = (use['median'] - p) / p
        half = (use['high'] - use['low']) / 2 / p
        out['ve_vs_plan'] = {'plan': p, 'median': use['median'], 'rel': round(rel, 3),
                             'off': abs(rel) > max(PLAN_USE_TOL, half)}
        stints = [n - (formation if k == 0 else 0) for k, n in enumerate(o.get('stints') or ())]
        if stints and ve['full_stint']['median'] and stops_done < len(stints):
            need = max(stints[stops_done:])
            out['stint'] = {'plan_max': need, 'full': ve['full_stint']['median'], 'full_low': ve['full_stint']['low'],
                            'reachable': ve['full_stint']['median'] >= need,
                            'certain': ve['full_stint']['low'] >= need or ve['full_stint']['high'] < need}
    if o.get('lap_s') and r.get('pace'):
        d = r['pace']['median'] - o['lap_s']
        spread = (r['pace']['high'] - r['pace']['low']) / 2
        out['pace_vs_plan'] = {'plan': o['lap_s'], 'median': r['pace']['median'], 'delta': round(d, 3),
                               'off': abs(d) > max(PLAN_PACE_TOL_S, spread)}
    return out


def evidence_loss(plan):
    """Pit loss from the plan's Strategy V3 evidence ({'low', 'base', 'high'} s, EVIDENCE of earlier comparable stops), or
    None when the plan's evidence did not measure it."""
    p = (((plan or {}).get('strategy') or {}).get('params') or {}).get('stop_loss_s') or {}
    if p.get('base') is None or p.get('kind') != 'measured':
        return None
    return {'low': p.get('low'), 'base': p['base'], 'high': p.get('high')}


# -- 3 · situations and recommendations -----------------------------------------------------------------------------
def _sit(code, level, prov, **data):
    return {'code': code, 'level': level, 'prov': prov, 'data': data}


def _save(r):
    """The saving on the limiting resource that would reach the flag without a stop, or None. Offered only when every
    resource this source gives is measured and every other one reaches the flag even at its highest observed use."""
    if r['unknown']:
        return None
    lim = r['resources'][r['limit']]
    need = r['need']
    if not need or not lim['level']:
        return None
    if any(v['laps_left']['low'] < need for k, v in r['resources'].items() if k != r['limit']):
        return None
    allowed = lim['level'] / need
    pct = (1 - allowed / lim['use']['median']) * 100
    return None if not 0 < pct <= SAVE_MAX_PCT else {'pct': round(pct, 1), 'per_lap': round(lim['use']['median'] - allowed, 3)}


def _save_needed(r):
    """(pct, resource, {resource: pct}): the saving at the median use that reaching the flag without a stop would take
    on each measured resource short of it, the largest one first; said (not offered) when it is above SAVE_MAX_PCT.
    None with an unmeasured resource, or when no resource needs saving or one would need all of it."""
    need = r['need']
    if r['unknown'] or not need:
        return None
    each = {}
    for k, v in r['resources'].items():
        if not v['level'] or not v['use']['median']:
            return None
        pct = (1 - v['level'] / need / v['use']['median']) * 100
        if pct > 0:
            each[k] = round(pct, 1)
    if not each:
        return None
    worst = max(each, key=each.get)
    return (each[worst], worst, each) if SAVE_MAX_PCT < each[worst] <= SAVE_INFO_MAX_PCT else None


def situations(hub, r, pv, stops_done=0, prev=None):
    """What the data shows now, each with its provenance; only from signals that exist. `prev` is the previous call
    ('stop' | 'marginal' | 'ok'): leaving it needs half a lap more than entering it (hysteresis, no flapping at the
    boundary - real race 18/11). The call made is left in r['call']."""
    out = []
    if r.get('status') != 'ready':
        out.append(_sit('need_laps' if r.get('status') == 'need_laps' else 'indeterminate', 'P3', 'calculated',
                        laps=r.get('laps', 0), unknown=r.get('unknown') or []))
    elif r['to_go'] is not None:
        lim, to_go, need, done = r['resources'][r['limit']], r['to_go'], r['need'], r['done']
        left = lim['laps_left']
        f = (hub.frame or {}).get('frame') or {}
        if f.get('in_pits'):                                   # levels move during the service: no call until out
            out.append(_sit('in_pits', 'P3', 'measured'))
            return out + _context(hub)
        if r['unknown']:
            out.append(_sit('indeterminate', 'P2', 'calculated', unknown=r['unknown'], limit=r['limit']))
        enter_stop = MARGIN_LAPS * (0.5 if prev == 'stop' else 1.5 if prev == 'marginal' else 1.0)
        enter_ok = MARGIN_LAPS * (0.5 if prev == 'ok' else 1.5 if prev == 'marginal' else 1.0)
        # STRATEGY-V4: every measured resource has its say, as in its stops. One short even at its lowest observed use
        # is a stop; 'ok' only when all reach at their highest; otherwise marginal (the limit by median alone could
        # call 'marginal' while another resource cannot reach the flag at all)
        short = [k for k, v in r['resources'].items() if v['laps_left']['high'] < need - enter_stop]
        enough = all(v['laps_left']['low'] >= need + enter_ok for v in r['resources'].values())
        r['call'] = 'stop' if short else 'ok' if enough else 'marginal'
        if r['call'] == 'stop':                                 # short even at the lowest observed use
            out.append(_sit('stop_needed', 'P2', 'calculated', stops=r['stops']['median'], low=r['stops']['high'],
                            high=r['stops']['low'], limit=r['limit'] if r['limit'] in short else short[0]))
            if left['median'] < 1.5:
                out.append(_sit('last_lap_range', 'P1', 'calculated', limit=r['limit'], left=left['median']))
            w = r['window']['median']
            if w and done is not None and w[0] <= done + 1 <= w[1]:
                closing = done + 1 >= w[1]
                out.append(_sit('window_closing' if closing else 'window_open', 'P1', 'calculated',
                                stop=stops_done + 1, first=w[0], last=w[1], low=r['window']['low'],
                                high=r['window']['high']))
        elif r['call'] == 'marginal' and not r['unknown']:     # the answer turns on use and the lap fraction
            out.append(_sit('finish_marginal', 'P2', 'calculated', to_go=to_go, need=need, low=left['low'], median=left['median'],
                            high=left['high'], limit=r['limit']))
        save = _save(r) if r['stops']['median'] == 1 or left['low'] < need else None
        if save:
            out.append(_sit('save_to_skip', 'P2', 'calculated', pct=save['pct'], per_lap=save['per_lap'],
                            limit=r['limit'], to_go=to_go, cost='not_available'))
        elif r['call'] == 'stop' and r['stops']['median'] == 1:
            needed = _save_needed(r)                    # STRATEGY-V4: said, not offered (beyond SAVE_MAX_PCT)
            if needed:
                out.append(_sit('save_needed', 'P3', 'calculated', pct=needed[0], limit=needed[1], each=needed[2],
                                max=SAVE_MAX_PCT))
        for k, v in r['resources'].items():            # STRATEGY-V4: this stint's use left the observed spread
            s = v['use'].get('stint')
            if s and s['outside']:
                b = s['before']['median']
                out.append(_sit('use_changed', 'P3', 'calculated', limit=k, stint=s['median'], n=s['n'],
                                median=b, rel=round((s['median'] / b - 1) * 100, 1)))
    if pv:
        if (pv.get('ve_vs_plan') or {}).get('off'):
            v = pv['ve_vs_plan']
            out.append(_sit('plan_consumption_high' if v['rel'] > 0 else 'plan_consumption_low', 'P2', 'plan',
                            plan=v['plan'], median=v['median'], rel=round(v['rel'] * 100, 1)))
        stint = pv.get('stint')
        if stint and not stint['reachable']:
            out.append(_sit('plan_stint_unreachable', 'P2', 'plan', plan=stint['plan_max'], full=stint['full'],
                            certain=stint['certain']))
        live_w = (r.get('window') or {}).get('median') if r.get('status') == 'ready' else None
        if pv.get('window_invalid'):
            out.append(_sit('plan_window_invalid', 'P3', 'plan', formation=pv['formation']))
        elif pv.get('next_window') and live_w and (pv['next_window'][1] < live_w[0] or pv['next_window'][0] > live_w[1]):
            out.append(_sit('plan_window_differs', 'P2', 'plan', plan=pv['next_window'], live=live_w,
                            assumed=pv['formation_assumed']))
        if pv.get('extra_stops'):
            out.append(_sit('plan_extra_stops', 'P2', 'plan', n=pv['extra_stops']))
        if (pv.get('pace_vs_plan') or {}).get('off'):
            p = pv['pace_vs_plan']
            out.append(_sit('plan_pace_off', 'P3', 'plan', plan=p['plan'], median=p['median'], delta=p['delta']))
    return out + _context(hub)


def _context(hub):
    """Context only (the radio is the channel for these): MEASURED by LMU."""
    out = []
    me = hub._player_row()
    for e in hub.rival_events[-3:]:
        if me and e.get('car_class') == me.get('car_class'):
            out.append(_sit('rival_pit', 'P3', 'measured', driver=e.get('driver'), enter=e['event'] == 'RIVAL_PIT_ENTER',
                            place=e.get('place'), at=e.get('capture_ns')))
    pos = hub.positions
    if len(pos) >= 2 and pos[-1][2] != pos[-2][2]:
        out.append(_sit('class_position', 'P3', 'measured', new=pos[-1][2], old=pos[-2][2], lap=pos[-1][0]))
    flag = next((e for e in reversed(hub.events) if e.get('event') == 'FLAG_CHANGE'), None)
    if flag and (flag.get('yellow_state') or 0) > 0 and flag.get('phase') not in (7, 8):   # RADIO-TEXT-01's rule
        out.append(_sit('yellow_flag', 'P0', 'measured'))
    return out


ACTIONS = {'yellow_flag': 'caution', 'last_lap_range': 'consider_stop_now', 'window_closing': 'stop_this_lap',
           'window_open': 'stop_in_window', 'save_to_skip': 'consider_saving', 'finish_marginal': 'watch_use',
           'indeterminate': 'no_call', 'plan_stint_unreachable': 'review_plan', 'plan_window_differs': 'review_plan',
           'plan_consumption_high': 'review_plan', 'plan_consumption_low': 'review_plan', 'plan_extra_stops': 'review_plan',
           'plan_window_invalid': 'note', 'plan_pace_off': 'note', 'stop_needed': 'plan_stop', 'rival_pit': 'note',
           'class_position': 'note', 'need_laps': 'collect', 'in_pits': 'collect', 'save_needed': 'note',
           'use_changed': 'note'}
CONTEXT = ('yellow_flag', 'rival_pit', 'class_position')           # the radio's: shown here, never alerted here
STRATEGY = tuple(k for k in ACTIONS if k not in CONTEXT and ACTIONS[k] not in ('note', 'collect'))


def recommend(r, sits, loss):
    """Prioritised recommendations (P0 first), one per situation, each with why (the situation's data and provenance),
    the observed spread behind it and alternatives. Never an order."""
    recs = []
    for s in sits:
        rec = {'code': s['code'], 'level': s['level'], 'action': ACTIONS[s['code']], 'why': [s], 'alternatives': [],
               'uncertainty': None, 'context': s['code'] in CONTEXT}
        if s['code'] in ('window_open', 'window_closing', 'last_lap_range', 'stop_needed') and r.get('status') == 'ready':
            lim = r['resources'][r['limit']]
            rec['uncertainty'] = {'stops': r['stops'], 'window': r['window'], 'kind': lim['use']['kind'],
                                  'n': lim['use']['n']}
            w = r['window']['median']
            if w:
                rec['alternatives'] = [{'key': 'stop_first', 'lap': w[0]}, {'key': 'stop_last', 'lap': w[1]}]
            save = next((x for x in sits if x['code'] == 'save_to_skip'), None)
            if save:
                rec['alternatives'].append({'key': 'save', 'pct': save['data']['pct'], 'cost': 'not_available'})
            rec['loss'] = loss
        recs.append(rec)
    recs.sort(key=lambda x: LEVELS.index(x['level']))
    return recs


def assess(hub, plan=None, prev=None):
    """Everything the Pit Wall says now: resources (with spreads), plan view, situations, recommendations, pit loss
    (CALCULATED from this session's stop laps, else the plan's measured EVIDENCE, else NOT AVAILABLE) and what is NOT
    AVAILABLE."""
    r = resources(hub)
    stops_done = ((hub.race_view() or {}).get('pitstops')) or 0
    pv = plan_view(r, plan, stops_done)
    here = r.get('pit_loss_s') if r.get('status') == 'ready' else None
    ev = evidence_loss(plan)
    loss = {'value': here, 'prov': 'calculated'} if here is not None else ({'value': ev, 'prov': 'evidence'} if ev else None)
    sits = situations(hub, r, pv, stops_done, prev)
    return {'resources': r, 'plan': pv, 'situations': sits, 'recommendations': recommend(r, sits, loss),
            'pit_loss': loss, 'not_available': list(NOT_AVAILABLE)}


# -- 4 · alerts -------------------------------------------------------------------------------------------------------
class AlertBook:
    """Pit Wall strategy alerts: priority, expiry, duplicate suppression (raised once while the condition holds),
    minimum interval per code, global rate and withdrawal when the condition is gone. Bounded history."""
    TTL = {'P0': 6.0, 'P1': 30.0, 'P2': 45.0, 'P3': 20.0}          # HYPOTHESIS
    GAP = {'P0': 10.0, 'P1': 90.0, 'P2': 180.0, 'P3': 120.0}       # HYPOTHESIS: the same code again, at the earliest
    RATE, RATE_S = 4, 60.0                                         # HYPOTHESIS: at most 4 non-P0 alerts a minute
    MAX_HISTORY = 300

    def __init__(self):
        self.active, self.history, self._last, self.suppressed = [], [], {}, {'duplicate': 0, 'interval': 0, 'rate': 0}
        self._raised = set()           # raised and still true: never raised again until the condition goes away

    def clear(self):
        self.active, self._raised = [], set()

    def offer(self, recs, now_s):
        """Offer the current recommendations; returns the alerts newly raised. A rate-limited one is retried later."""
        keys = {_key(r) for r in recs}
        self._raised &= keys                                     # a condition that went away may be news again later
        self.active = [a for a in self.active if a['key'] in keys and now_s < a['expires']]   # cleared or expired
        shown = set(self._raised)
        new = []
        for r in sorted(recs, key=lambda x: LEVELS.index(x['level'])):
            key = _key(r)
            if key in shown:
                self.suppressed['duplicate'] += 1
                for a in self.active:                    # same alert, current content (a narrower window is shown)
                    if a['key'] == key:
                        a['rec'], a['action'] = r, r['action']
                continue
            last = self._last.get(r['code'])
            if last is not None and now_s - last < self.GAP[r['level']]:
                self.suppressed['interval'] += 1
                continue
            recent = [h for h in self.history if h['level'] != 'P0' and now_s - h['at'] < self.RATE_S]
            if r['level'] != 'P0' and len(recent) >= self.RATE:
                self.suppressed['rate'] += 1
                continue
            a = {'key': key, 'code': r['code'], 'level': r['level'], 'action': r['action'], 'at': now_s,
                 'expires': now_s + self.TTL[r['level']], 'rec': r}
            self.active.append(a)
            self.history = (self.history + [a])[-self.MAX_HISTORY:]
            self._last[r['code']] = now_s
            self._raised.add(key)
            shown.add(key)
            new.append(a)
        self.active.sort(key=lambda a: LEVELS.index(a['level']))
        return new


def _key(rec):
    """Same code and same key facts = the same alert: the window of the same stop moving by a lap is not news; another
    stop, another stop count or another saving (whole %) is."""
    d = rec['why'][0]['data'] if rec.get('why') else {}
    facts = tuple(round(d[k]) if k == 'pct' else d.get(k) for k in ('stop', 'stops', 'pct', 'n') if k in d)
    return (rec['code'],) + facts


# -- 5 · the Pit Wall over any hub ---------------------------------------------------------------------------------
class PitWall:
    """Assessment + strategy alerts over a LiveHub, on an injected clock. Inactive (alerts cleared) outside LIVE, with
    stale data, or before a frame; a new session starts a new book."""

    def __init__(self, hub, plan=None):
        self.hub, self.plan, self.book, self._session, self._call = hub, plan, AlertBook(), None, None

    def update(self, now_s):
        hub = self.hub
        if hub.session_uid != self._session:
            self.book, self._session, self._call = AlertBook(), hub.session_uid, None
        state = (hub.status or {}).get('state')
        if state != 'LIVE' or hub.frame is None or hub.is_stale(int(now_s * 1e9)):
            self.book.clear()
            return {'state': 'inactive', 'why': 'STALE' if state == 'LIVE' else state}
        a = assess(hub, self.plan, self._call)
        self._call = a['resources'].get('call', self._call)
        new = self.book.offer([r for r in a['recommendations'] if r['code'] in STRATEGY], now_s)
        return {'state': 'live', 'assessment': a, 'new': new, 'active': list(self.book.active)}


# -- 6 · offline replay ---------------------------------------------------------------------------------------------
def replay(lines, plan=None, min_step_s=1.0):
    """Feed NEXO_LIVE/1 lines to a fresh LiveHub and run the Pit Wall exactly as live (same evaluator, same book) on
    the capture clock: on each of your laps and each standings update, at most once per `min_step_s`. The timeline
    keeps a row whenever the recommendations change or alerts are raised. `coverage` says what the source holds."""
    from stintoryx.live.hub import LiveHub
    hub = LiveHub()
    wall = PitWall(hub, plan)
    rows, last_eval, last_sig, n, pending = [], None, None, 0, False
    source = None
    for item in lines:
        if item.get('type') == 'track_m':                 # a race log's saved lap length (race_log.review restores it)
            hub._track_m = max(hub._track_m, item.get('value') or 0.0)
            continue
        kind = hub.ingest(item)
        if kind is None:
            continue
        n += 1
        source = source or item.get('evidence')           # the hub keeps only 'game' / 'synthetic'; the source says more
        ns = item.get('capture_ns')
        if kind == 'event' and item.get('event') == 'LAP_COMPLETED':
            pending = True                               # the reader sends the lap, then its frame and standings:
            continue                                     # the call waits for them (as the panel does)
        if not ns or kind != 'standings':
            continue
        now = ns / 1e9
        if not pending and last_eval is not None and now - last_eval < min_step_s:
            continue
        last_eval, pending = now, False
        out = wall.update(now)
        if out['state'] != 'live':
            continue
        a = out['assessment']
        sig = tuple((r['code'], r['level']) for r in a['recommendations'])
        if out['new'] or sig != last_sig:
            f = (hub.frame or {}).get('frame') or {}
            rows.append({'t': round(now, 1), 'lap': f.get('lap'), 'recs': [_brief(r) for r in a['recommendations']],
                         'new': [{'code': x['code'], 'level': x['level']} for x in out['new']],
                         'resources': _brief_res(a['resources']), 'plan': a['plan']})
            last_sig = sig
    return {'lines': n, 'timeline': rows, 'coverage': COVERAGE.get(source, 'unknown'),
            'alerts': [{'t': round(h['at'], 1), 'code': h['code'], 'level': h['level'], 'data': h['rec']['why'][0]['data']}
                       for h in wall.book.history],
            'suppressed': dict(wall.book.suppressed), 'evidence': source}


def _brief(rec):
    return {'code': rec['code'], 'level': rec['level'], 'action': rec['action'], 'data': rec['why'][0]['data'],
            'prov': rec['why'][0]['prov'], 'alternatives': rec['alternatives'], 'context': rec['context']}


def _brief_res(r):
    if r.get('status') != 'ready':
        return {'status': r.get('status'), 'laps': r.get('laps')}
    lim = r['resources'][r['limit']]
    return {'limit': r['limit'], 'level': lim['level'], 'use': lim['use'], 'laps_left': lim['laps_left'],
            'to_go': r['to_go'], 'stops': r['stops'], 'window': r['window'], 'unknown': r['unknown']}


# -- sources --------------------------------------------------------------------------------------------------------
def capture_lines(path):
    """A G3 capture (stintoryx.live.trial): the reader's own lines, one JSON object per line; damaged lines skipped."""
    with open(path, encoding='utf-8') as fh:
        for line in fh:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict):
                yield item


def captures_lines(paths):
    """STRATEGY-V4: several G3 captures of ONE race (consecutive trial runs) as one continuous session, as the live
    reader would have seen it: the later files' SESSION_START and session uid (a new trial run, not a new LMU session)
    are folded into the first one. The files must be in time order."""
    uid = None
    for k, path in enumerate(paths):
        for item in capture_lines(path):
            uid = uid or item.get('session_uid')
            if k and item.get('type') == 'event' and item.get('event') == 'SESSION_START':
                continue
            if item.get('session_uid') is not None:
                item = dict(item, session_uid=uid)
            yield item


def log_lines(path):
    """A RACE-LOG-01 log as reader lines (MEASURED rows only, one snapshot per lap: a PARTIAL reconstruction, coverage
    'per_lap'); its flags go through the hub too, its gaps stay gaps."""
    from stintoryx import live
    from stintoryx.live import race_log
    rows, _cut, _damaged = race_log._load(path)
    base = {'contract': live.CONTRACT, 'session_uid': 'log', 'evidence': 'log'}
    yield dict(base, type='event', event='SESSION_START', capture_ns=1)
    yield dict(base, type='status', state='LIVE', reason='', capture_ns=1)
    for k, row in enumerate(rows):
        ns = int((row.get('w') or 0) * 1e9) or k + 2
        if row['t'] == 'lap':
            yield dict(base, type='event', event='LAP_COMPLETED', lap=row['lap'], capture_ns=ns)
        elif row['t'] == 'snap':
            yield dict(base, type='frame', state='LIVE', frame=row['frame'], capture_ns=ns)
            yield {'type': 'track_m', 'value': row.get('track_m') or 0.0}
            yield dict(base, type='standings', cars=row['cars'], capture_ns=ns)
        elif row['t'] == 'event' and row.get('event') == 'FLAG_CHANGE':
            yield dict(base, type='event', **{k2: v for k2, v in row.items() if k2 not in ('t', 'w')}, capture_ns=ns)


def results_lines(analysis):
    """An LMU result (stintoryx.sessions.race_analysis.analyze) as reader lines for YOUR car only (coverage 'player_laps'): lap
    times, pit laps and VE in %. The result gives fuel only as % of an unknown tank, so fuel is NOT fed (never mixed
    with litres). Rivals, flags and the leader's position are NOT AVAILABLE from this source."""
    from stintoryx import live
    r = analysis['race']
    base = {'contract': live.CONTRACT, 'session_uid': 'result:' + str(r.get('file')), 'evidence': 'result'}
    minutes = r.get('minutes')
    yield dict(base, type='event', event='SESSION_START', capture_ns=1)
    yield dict(base, type='status', state='LIVE', reason='', capture_ns=1)
    et, stops = 0.0, 0
    for lap in analysis.get('laps') or ():
        t = lap.get('time_s') or 0.0
        et = lap['et'] if isinstance(lap.get('et'), (int, float)) else et + t
        ns = int(et * 1e9) + 2
        stops += 1 if lap.get('pit') else 0
        level, used = lap.get('ve_pct'), lap.get('ve_used_pct')
        ve = {'values': [{'first': level + used, 'last': level}]} if isinstance(level, (int, float)) \
            and isinstance(used, (int, float)) and used >= 0 else {}
        lapd = {'lap_uid': f"r{lap['lap']}", 'lap_number': lap['lap'], 'lap_time_s': t or None, 'complete': bool(t),
                'count_flag': 2, 'invalidated': False, 'pit': bool(lap.get('pit') or lap.get('out')),
                'channels': {'Virtual Energy': ve}}
        yield dict(base, type='event', event='LAP_COMPLETED', lap=lapd, capture_ns=ns)
        frame = {'lap': lap['lap'], 'fuel_l': None, 'fuel_capacity_l': None,
                 've': None if level is None else level / 100, 'phase': 5, 'in_pits': False,
                 'remaining_s': None if not minutes else max(0.0, minutes * 60 - et),
                 'max_laps': r.get('laps_setting') if isinstance(r.get('laps_setting'), int) else None,
                 'car': r.get('car'), 'car_class': r.get('car_class'), 'track': r.get('track'), 'session_kind': 'Race'}
        yield dict(base, type='frame', state='LIVE', frame=dict(FRAME_NOT_GIVEN, **frame), capture_ns=ns)
        yield dict(base, type='standings', capture_ns=ns,
                   cars=[{'slot': 0, 'is_player': True, 'place': lap.get('p'), 'car_class': r.get('car_class'),
                          'laps': lap['lap'], 'pitstops': stops, 'in_pits': False}])


SCENARIOS = ('consumption_rises', 'plan_unreachable', 'save_to_finish')
# the reader's frame keys this module does not give: None (not given), so a replayed frame has the live frame's shape
FRAME_NOT_GIVEN = {'speed_mps': None, 'rpm': None, 'max_rpm': None, 'throttle': None, 'brake': None, 'steering': None,
                   'gear': None, 'sector': None, 'place': None, 'delta_best': None, 'battery': None, 'tc': None,
                   'abs': None, 'motor_map': None, 'wheels': [],
                   'weather': {'track_c': None, 'air_c': None, 'raining': None, 'wet_avg': None}}


def scenario(name):
    """A SYNTHETIC race (evidence 'synthetic'), labelled so wherever it is shown: VE only (fuel not given), 100 s laps.
    consumption_rises: 40 min, VE use climbs from 6.2 % a lap by 0.2 % each lap; plan_unreachable: 40 min at 7 % a lap
    against a plan of 5.5 % with a 16-lap first stint; save_to_finish: 25 laps on 4.2 % (a small saving avoids the stop)."""
    from stintoryx import live
    if name not in SCENARIOS:
        raise ValueError('scenario')
    use = {'consumption_rises': lambda n: 6.0 + 0.2 * n, 'plan_unreachable': lambda n: 7.0,
           'save_to_finish': lambda n: 4.2}[name]
    minutes = 25 * 100 / 60 if name == 'save_to_finish' else 40
    base = {'contract': live.CONTRACT, 'session_uid': f'synthetic:{name}', 'evidence': 'synthetic'}
    yield dict(base, type='event', event='SESSION_START', capture_ns=1)
    yield dict(base, type='status', state='LIVE', reason='', capture_ns=1)
    ve, stops = 100.0, 0
    for n in range(1, int(minutes * 60 // 100) + 2):
        u = use(n)
        pit = ve - u < 0
        if pit:
            ve, stops = 100.0, stops + 1
        first, ve = ve, ve - u
        ns = int(n * 100e9)
        lapd = {'lap_uid': f's{n}', 'lap_number': n, 'lap_time_s': 100.0 + (25.0 if pit else 0.0), 'complete': True,
                'count_flag': 2, 'invalidated': False, 'pit': pit,
                'channels': {'Virtual Energy': {'values': [{'first': first, 'last': ve}]}}}
        yield dict(base, type='event', event='LAP_COMPLETED', lap=lapd, capture_ns=ns)
        frame = {'lap': n, 'fuel_l': None, 'fuel_capacity_l': None, 've': ve / 100, 'phase': 5, 'in_pits': False,
                 'remaining_s': max(0.0, minutes * 60 - n * 100.0), 'max_laps': None, 'car': 'Synthetic Hypercar',
                 'car_class': 'Hypercar', 'track': 'Synthetic Circuit', 'session_kind': 'Race'}
        yield dict(base, type='frame', state='LIVE', frame=dict(FRAME_NOT_GIVEN, **frame), capture_ns=ns)
        yield dict(base, type='standings', capture_ns=ns, cars=[
            {'slot': 7, 'is_player': True, 'place': 1, 'car_class': 'Hypercar', 'laps': n, 'pitstops': stops,
             'in_pits': False, 'driver': 'You'}])


def synthetic_plan(name):
    """The SYNTHETIC frozen plan of a scenario (outputs in the COMPETITION-CENTER-02 shape, engine Strategy V3)."""
    from stintoryx.strategy import strategy_v3 as sv
    if name == 'plan_unreachable':
        return {'id': 'synthetic', 'engine': sv.VERSION,
                'outputs': {'stops': 1, 'stints': [16, 8], 'pit_windows': [[1, 14, 16]], 'nrg_per_lap': 5.5,
                            'lap_s': 100.0, 'formation_laps': 0}}
    return None


def event_plan(event_id, path=None):
    """The latest Strategy V3 plan of one Competition Center event (read-only), or None."""
    from stintoryx.strategy import competition as comp
    from stintoryx.strategy import strategy_v3 as sv
    data, error = comp.load(path) if path else comp.load()
    if error:
        return None
    e = next((x for x in data['events'] if x.get('id') == event_id), None)
    plans = [p for p in (e or {}).get('plans') or () if p.get('engine') == sv.VERSION]
    return plans[-1] if plans else None


def main(argv=None):
    """python -m stintoryx.strategy.pit_wall replay (--capture F [F ...] | --log F | --scenario NAME) [--event ID | --plan plan.json]
    -> JSON on stdout. Reads only; never connects to the game."""
    import argparse
    ap = argparse.ArgumentParser(prog='stintoryx.strategy.pit_wall')
    sub = ap.add_subparsers(dest='cmd', required=True)
    rp = sub.add_parser('replay')
    src = rp.add_mutually_exclusive_group(required=True)
    src.add_argument('--capture', nargs='+', help='one G3 capture, or several of one race in time order')
    src.add_argument('--log')
    src.add_argument('--scenario', choices=SCENARIOS)
    which = rp.add_mutually_exclusive_group()
    which.add_argument('--plan')
    which.add_argument('--event')
    a = ap.parse_args(argv)
    plan = json.loads(Path(a.plan).read_text(encoding='utf-8')) if a.plan else event_plan(a.event) if a.event else None
    if a.scenario:
        lines, plan = scenario(a.scenario), plan or synthetic_plan(a.scenario)
    else:
        lines = captures_lines(a.capture) if a.capture else log_lines(a.log)
    json.dump(replay(lines, plan), sys.stdout, ensure_ascii=False)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

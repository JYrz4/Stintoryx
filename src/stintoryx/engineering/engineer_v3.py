"""ENGINEER-V3: driving style, physical diagnosis, setup recommendations, test protocols and A/B/A evaluation.

A layer over what Stintoryx already does (no Qt, no DuckDB, no model):
* sensations: stintoryx.engineering.race_engineer_session.parse_sensations (SUBJECTIVE), its options (`propose`, svm parameters
  that exist in the Base, coach.parameter_mapping for verified index steps) and tiers (blocked/exploratory/backed);
* measured symptom on a recording: the coach's relation (agrees / contradicts / not_seen / no_data);
* the driving lab (stintoryx.driving.performance_lab): segment times, phase metrics, validated correlations, association with lap
  order or track temperature;
* the setup ranges LMU recorded in each recording's CarSetup ([index, shown, min, max]) - the real limits;
* the A/B check of the Guided session (stintoryx.engineering.race_engineer_session.evaluate: applied changes, chronology).

The deterministic engine gives and checks the facts; nothing here claims a cause. A sensation stays SUBJECTIVE, a
correlation stays a CORRELATION, and an A/B/A verdict says whether THIS test supports, contradicts or cannot decide
a hypothesis - never that a change "caused" an improvement.

Personal data: config/race_driver_style.json (stintoryx.core.user_data.PERSONAL): the driver's DECLARED style, one entry per
declaration (the history is kept; nothing is overwritten). Written only by the driver's clicks; a damaged file is
never overwritten.
"""
from __future__ import annotations

from stintoryx.core.paths import USER_DIR
import statistics as st
import uuid
from datetime import datetime, timezone
from pathlib import Path

from stintoryx.core.json_store import update_json

STYLE_PATH = USER_DIR / 'config' / 'race_driver_style.json'
KIND, VERSION = 'nexo.driver_style', 1
# DECLARED preferences (the existing profile keeps entry style, under/oversteer tolerance, priorities, objective)
STYLE = {'braking': ('trail', 'straight_line', 'mixed'),
         'rotation': ('pointy', 'neutral', 'stable'),
         'stability': ('critical', 'normal', 'relaxed'),
         'traction': ('early_throttle', 'progressive'),
         'tyres': ('protect', 'balanced', 'push')}
# an option whose stated risk takes away what the declared style asks for is flagged (never hidden)
STYLE_RISKS = {('braking', 'trail'): {'longer_braking', 'entry_stability'},
               ('rotation', 'pointy'): {'entry_understeer', 'mid_understeer', 'slower_response'},
               ('rotation', 'stable'): {'entry_stability', 'high_speed_oversteer'},
               ('stability', 'critical'): {'entry_stability', 'high_speed_oversteer', 'straight_line_stability'},
               ('traction', 'early_throttle'): {'exit_traction', 'power_cut'},
               ('tyres', 'protect'): {'power_cut'}}


def _now():
    return datetime.now(timezone.utc).isoformat()


# -- 1 · driving style: declared (history kept) and measured (never mixed) ----------------------------------------------
def _empty():
    return {'kind': KIND, 'version': VERSION, 'entries': []}


def load_style(path=STYLE_PATH):
    """(data, error): 'unreadable' | 'foreign' leaves the file untouched and refuses every write."""
    import json
    path = Path(path)
    if not path.exists():
        return _empty(), None
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, UnicodeError):
        return _empty(), 'unreadable'
    if not isinstance(data, dict) or data.get('kind') != KIND or data.get('version') != VERSION \
            or not isinstance(data.get('entries'), list):
        return _empty(), 'foreign'
    return dict(data, entries=[e for e in data['entries'] if isinstance(e, dict) and isinstance(e.get('choices'), dict)]), None


def declare_style(driver, demo, choices, note='', path=STYLE_PATH):
    """Append one DECLARED style of this driver (earlier ones stay as its history). Unknown keys or values refuse."""
    if demo:
        raise ValueError('demo')
    if not (driver or '').strip():
        raise ValueError('driver')
    clean = {}
    for k, v in (choices or {}).items():
        if k not in STYLE or v not in STYLE[k]:
            raise ValueError('choice')
        clean[k] = v
    if not clean:
        raise ValueError('choice')
    entry = {'id': uuid.uuid4().hex[:12], 'at': _now(), 'driver': driver.strip()[:60], 'choices': clean,
             'note': (note or '').strip()[:300] or None, 'declared': True}
    if load_style(path)[1]:
        raise ValueError(load_style(path)[1])

    def change(data):
        if not data:
            data.update(_empty())
        data['entries'].append(entry)
    update_json(Path(path), change)
    return entry


def style_history(data, driver):
    """This driver's declarations, oldest first; the last one is the current style."""
    who = (driver or '').strip().casefold()
    return [e for e in data['entries'] if (e.get('driver') or '').casefold() == who]


def current_style(data, driver):
    h = style_history(data, driver)
    return dict(h[-1]['choices']) if h else {}


def measured_traits(profiles, session=None):
    """CALCULATED from the lab's MEASURED phase points of one session (never stored as a declaration):
    braking-point spread (median over zones of each zone's MAD, m), release-to-throttle time (median, s),
    throttle pickup to flat out (median, m) and the share of zone passes with a second braking before flat out."""
    from stintoryx.driving import performance_lab as pl
    if not profiles or len(profiles) < pl.MIN_LAPS:
        return []
    zones = range(len(profiles[0]['zone_at']))
    per_zone = [[p['phases'][z]['brake_m'] for p in profiles if p['phases'][z]] for z in zones]
    spreads = [pl.mad(v) for v in per_zone if len(v) >= pl.MIN_LAPS]      # zones braked in >= 3 laps
    corner = [p['phases'][z]['corner_s'] for p in profiles for z in zones
              if p['phases'][z] and p['phases'][z]['corner_s'] is not None and not p['phases'][z]['rebrake']]
    pickup = [p['phases'][z]['full_m'] - p['phases'][z]['gas_m'] for p in profiles for z in zones
              if p['phases'][z] and p['phases'][z]['full_m'] is not None and p['phases'][z]['gas_m'] is not None]
    passes = [p['phases'][z] for p in profiles for z in zones if p['phases'][z]]
    src = None if session is None else {'sha': session['sha'], 'file': session['file'], 'date': session['date']}
    out = []
    for key, vals, unit, f in (('brake_spread_m', spreads, 'm', st.median), ('release_to_gas_s', corner, 's', st.median),
                               ('pickup_to_full_m', pickup, 'm', st.median)):
        if len(vals) >= (1 if key == 'brake_spread_m' else pl.MIN_LAPS):
            out.append({'key': key, 'value': round(f(vals), 2), 'unit': unit, 'n': len(vals), 'cls': 'calculated',
                        'source': src})
    if passes:
        out.append({'key': 'rebrake_share', 'value': round(sum(1 for x in passes if x['rebrake']) / len(passes), 2),
                    'unit': 'ratio', 'n': len(passes), 'cls': 'calculated', 'source': src})
    return out


def style_notes(style, option):
    """[(style key, value)] whose declared preference the option's stated risk works against."""
    return [(k, v) for (k, v), risks in STYLE_RISKS.items() if style.get(k) == v and option.get('risk') in risks]


# -- 2 · physical diagnosis ---------------------------------------------------------------------------------------------
CATEGORIES = ('driving', 'setup', 'conditions', 'insufficient')
PHASE_METRICS = {'entry': ('brake_m', 'entry_kmh', 'release_m'), 'mid': ('min_kmh', 'corner_s'),
                 'exit': ('gas_m', 'full_m', 'exit_kmh')}
_SYMPTOM_PHASES = {'braking_instability': ('entry',), 'traction': ('exit',), 'instability': ('mid',)}


def _phases(item):
    return tuple(item.get('phases') or ()) or _SYMPTOM_PHASES.get(item.get('symptom'), ())


def diagnose(items, relations, options, lab=None):
    """Per sensation: its category and the evidence behind it, each piece with its provenance.

    driving      - your own fast laps do the symptom's phase differently (a VALIDATED lab correlation in that phase, in a
                   segment that does not follow the lap order or the track temperature):
                   the car allows it; work on the driving first (setup options stay available, exploratory);
    setup        - a linked observation agrees with the reported symptom. Setup options are relevant;
                   the mechanism remains open.
    conditions   - the driver declares a condition for it (cold or worn tyres, fuel, wet, traffic) or EVERY lab
                   opportunity segment follows the lap order or the track temperature (a sensation cannot be placed
                   on one segment: the driver's corners are not Lap Dist);
    insufficient - the telemetry contradicts the sensation, or there is nothing measured: any setup change is an
                   exploratory, reversible test - never presented as backed.
    `lab`: stintoryx.driving.performance_lab.diagnose() of a session of the SAME circuit (None = no lab evidence)."""
    relations = list(relations or ()) + [None] * (len(items) - len(relations or ()))
    out = []
    for i, item in enumerate(items):
        if item.get('dominated'):
            continue
        ev = [('subjective', 'sensation', {'symptom': item.get('symptom'), 'phases': list(_phases(item)),
                                           'corners': item.get('corners') or []})]
        rel = relations[i]
        status = (rel or {}).get('status')
        if status:
            ev.append(('calculated', f'relation.{status}', {}))
        for c in item.get('conditions') or ():
            ev.append(('subjective', 'condition', {'condition': c}))
        metrics = {m for ph in _phases(item) for m in PHASE_METRICS.get(ph, ())}
        driving, assoc = [], []
        top = (lab or {}).get('top') or ()
        for t in top:
            if t.get('assoc') in ('lap_order', 'track_temp'):
                assoc.append(t)                   # the whole segment follows the session's evolution...
                continue                          # ...so its correlations may be that evolution: not driving evidence
            for c in t.get('corr') or ():
                if c['metric'] in metrics and c['validated']:
                    driving.append((t, c))
        # a sensation cannot be placed on a lab segment (the driver's corners are not Lap Dist): the session's
        # evolution explains it only when EVERY opportunity segment follows it
        evolving = bool(top) and len(assoc) == len(top)
        for t, c in driving:
            ev.append(('correlation', 'lab_driving', {'seg': t['seg'], 'metric': c['metric'], 'fast': c['fast'],
                                                      'slow': c['slow'], 'rho': c['rho'], 'n': c['n']}))
        for t in assoc:
            ev.append(('measured', 'lab_assoc', {'seg': t['seg'], 'assoc': t['assoc'], 'r': t['r']}))
        if (rel or {}).get('opposite') and status != 'contradicts':
            ev.append(('calculated', 'relation.contradicts', {'corners': sorted(rel['opposite'])}))
        if status == 'contradicts' or (rel or {}).get('opposite'):
            cat = 'insufficient'
        elif item.get('conditions') or (evolving and not driving):
            cat = 'conditions'
        elif driving:
            cat = 'driving'
        elif status == 'agrees':
            cat = 'setup'
        else:
            cat = 'insufficient'
        mine = [k for k, o in enumerate(options or ()) if o['item'] == i]
        shared = [row for row in ev if row[1] in ('sensation', 'relation.agrees')]
        opposing = [row for row in ev if row[1] == 'relation.contradicts']
        hypotheses = [
            {'family': family, 'support': support, 'contradiction': opposing,
             'unknowns': f'hyp.{family}.unknown', 'discriminating_test': f'hyp.{family}.test'}
            for family, support in (
                ('pilot_input', [row for row in ev if row[1] == 'lab_driving']),
                ('vehicle_mechanical', shared),
                ('vehicle_aero', shared if item.get('speed') == 'high' else []),
                ('conditions', [row for row in ev if row[1] in ('condition', 'lab_assoc')]),
            )
        ]
        out.append({'item': i, 'category': cat, 'evidence': ev, 'hypotheses': hypotheses,
                    'options': mine, 'codes': _codes(item),
                    'segments': sorted({t['seg'] for t, _c in driving}),       # where a test can check it
                    'evolving': sorted(t['seg'] for t in assoc)})              # context only, never a test target
    return out


def _codes(item):
    from stintoryx.engineering import race_engineer_session as ses
    return ses.codes(item)


# -- 3 · recommendations ------------------------------------------------------------------------------------------------
# expected measurable effect IF the hypothesis is right (lab metric, the direction that would support it)
EFFECT = {'understeer_entry': ('min_kmh', 'higher'), 'understeer_mid': ('min_kmh', 'higher'),
          'understeer_exit': ('exit_kmh', 'higher'), 'oversteer_entry': ('brake_m', 'higher'),
          'oversteer_mid': ('min_kmh', 'higher'), 'oversteer_exit': ('full_m', 'lower'),
          'traction_exit': ('full_m', 'lower'), 'abs_entry': ('brake_m', 'higher')}
AREA = {'understeer_entry': 'rotation', 'understeer_mid': 'apex', 'understeer_exit': 'traction',
        'oversteer_entry': 'braking', 'oversteer_mid': 'stability', 'oversteer_exit': 'traction',
        'traction_exit': 'traction', 'abs_entry': 'braking'}
_PRIORITY = {'setup': 0, 'insufficient': 2, 'driving': 3, 'conditions': 4}


def limits(option, car_setup):
    """The setting's real range from a recording's CarSetup of THIS setup ([index, shown, min, max]):
    {'min', 'max', 'current', 'target', 'status': inside | at_limit | outside | no_target | unknown}. 'unknown' when
    the recording does not carry this setting or its range (then LMU's own menu is the only check); 'no_target' when
    the range is known but the coach's mapping did not verify an index step."""
    from stintoryx.engineering import race_engineer_session as ses
    from stintoryx.setups.race_setup_memory import ident
    target = (option.get('mapping') or {}).get('target_raw')
    wheel_name = ses._planned(option)
    found = None
    for key, v in ((car_setup or {}).get('values') or {}).items():
        wheel, name = ident(key)
        if name == wheel_name[1] and (wheel_name[0] is None or wheel is None or wheel[:4] == wheel_name[0][:4]):
            found = v
            break
    if not found or len(found) < 4 or found[2] is None or found[3] is None or found[3] <= found[2]:
        return {'min': None, 'max': None, 'current': option.get('raw'), 'target': target, 'status': 'unknown'}
    lo, hi = found[2], found[3]
    try:
        cur = int(option['raw'])
    except (TypeError, ValueError):
        return {'min': lo, 'max': hi, 'current': option.get('raw'), 'target': target, 'status': 'unknown'}
    if target is None:
        status = 'no_target'                      # the range is real; the step is not verified: no number proposed
    elif target < lo or target > hi:
        status = 'outside'
    elif target in (lo, hi):
        status = 'at_limit'
    else:
        status = 'inside'
    result = {'min': lo, 'max': hi, 'current': cur, 'target': target, 'status': status}
    if lo <= cur <= hi:
        result['headroom'] = {'lower_steps': cur - lo, 'upper_steps': hi - cur}
    return result


def recommend(diagnosis, options, style=None, car_setup=None):
    """Prioritised, reversible recommendations: one per proposed option of a diagnosed sensation, with the parameter,
    direction, target index (only when the coach's mapping verified the step), the real range, the objective, the
    expected measurable effect, the risk, what would support and what would refute it. An option whose target falls
    outside the recorded range is blocked; a blocked option stays blocked. Driving and conditions sensations rank
    their setup options last (driving first, or stable conditions first)."""
    out = []
    for d in diagnosis:
        for k in d['options']:
            o = options[k]
            lim = limits(o, car_setup)
            blocked = o.get('blocked') or ('outside_range' if lim['status'] == 'outside' else None)
            metric = EFFECT.get(o['code'])
            out.append({'option': k, 'item': d['item'], 'category': d['category'], 'code': o['code'],
                        'param': o['key'], 'section': o['section'], 'raw': o['raw'], 'annotation': o['annotation'],
                        'direction': o['direction'], 'tier': o.get('tier', 'exploratory'), 'risk': o['risk'],
                        'mapping': o.get('mapping') or {}, 'limits': lim, 'blocked': blocked,
                        'objective': o['code'], 'area': AREA.get(o['code']),
                        'effect': None if metric is None else {'metric': metric[0], 'direction': metric[1]},
                        'segments': d['segments'],
                        'support': ['aba_segment_better', 'feel_not_worse'] + (['effect_metric'] if metric else []),
                        'refute': ['aba_segment_worse', 'feel_worse'],
                        'conflicts': list(o.get('conflicts') or ()), 'style': style_notes(style or {}, o),
                        'previous': o.get('previous') or []})
    out.sort(key=lambda r: (bool(r['blocked']), _PRIORITY[r['category']], r['tier'] != 'backed',
                            bool(r['conflicts'] or r['style']), r['item']))
    for n, r in enumerate(out, 1):
        r['priority'] = n
    return out


# -- 4 · test protocols -------------------------------------------------------------------------------------------------
AREAS = ('braking', 'rotation', 'apex', 'traction', 'stability')
MEASURES = {'braking': ('brake_m', 'entry_kmh'), 'rotation': ('release_m', 'min_kmh'), 'apex': ('min_kmh', 'corner_s'),
            'traction': ('gas_m', 'full_m', 'exit_kmh'), 'stability': ('min_kmh', 'entry_kmh')}
_PHASE_OF_AREA = {'braking': 'entry', 'rotation': 'entry', 'apex': 'mid', 'traction': 'exit', 'stability': 'mid'}


def protocol(area, lab=None, kind='short', objective='race'):
    """A test to run with A/B/A: laps per leg (short: 3, complete: 5; qualifying: 3 attempts), the lab segments to
    watch (those whose validated correlations fall in the area's phase, else every segment), the measures, and the
    sensation to report after each leg (SUBJECTIVE, never presented as telemetry)."""
    if area not in AREAS or kind not in ('short', 'full'):
        raise ValueError('area')
    from stintoryx.driving import performance_lab as pl
    laps = 3 if kind == 'short' or objective == 'qualifying' else pl.BLOCK
    metrics = set(MEASURES[area]) | set(PHASE_METRICS[_PHASE_OF_AREA[area]])
    segs = [t['seg'] for t in (lab or {}).get('top') or () if any(c['metric'] in metrics for c in t.get('corr') or ())]
    if not segs:
        segs = [r['seg'] for r in (lab or {}).get('rows') or () if r['seg'] != 'S0']
    return {'area': area, 'kind': kind, 'legs': ('A', 'B', 'A2'), 'laps': laps, 'segments': segs,
            'measures': ('segment_time',) + MEASURES[area], 'ask': area,
            'rules': ('same_conditions', 'one_change', 'revert_exactly', 'no_other_changes')}


# -- 5 · A/B/A evaluation -----------------------------------------------------------------------------------------------
FEELS = ('better', 'same', 'worse')


def _leg_ok(a, b):
    """Two legs can be compared: same identity and type, both weathers known and equal, no setup change inside."""
    from stintoryx.driving import performance_coach as pc
    why = pc.comparable(a, b)
    if why != 'ok':
        return why
    if (a['identity'].get('circuit') or '').casefold() != (b['identity'].get('circuit') or '').casefold():
        return 'circuit'                          # the same layout name on another circuit is another track
    if not (a.get('weather') and b.get('weather')):
        return 'weather_unknown'
    if a.get('setup_changed') or b.get('setup_changed'):
        return 'setup_changed'
    return 'ok'


def aba(legs, seg_times, feel=None, ab=None, ba=None):
    """A (Base), B (Candidate) and A2 (back to Base): does THIS test support, contradict or not decide the change?

    `legs`: {'A', 'B', 'A2'} Entrenador session rows (identity, type, weather, setup fingerprint, setup_changed, date).
    `seg_times`: {seg: {'A': [s], 'B': [s], 'A2': [s]}} lab segment times of each leg's usable laps, on ONE stored
    segmentation. `feel`: the driver's B-against-A sensation (SUBJECTIVE). `ab` / `ba`: race_engineer_session.evaluate()
    of A->B and B->A2 (planned change really applied / really reverted, nothing else changed, chronology).

    Per segment: B against both A and A2, beyond max(noise, drift) where drift = |A2 - A| (session evolution, learning,
    track). Verdict: supports (some segment better, none worse, feeling not worse), contradicts (some segment worse and
    none better, or feeling worse with no segment better), undecided otherwise or whenever the test is not clean."""
    from stintoryx.driving import performance_lab as pl
    reasons = []
    order = [legs.get(k) for k in ('A', 'B', 'A2')]
    if any(x is None for x in order):
        return {'verdict': 'undecided', 'reasons': ['missing_leg'], 'segments': {}, 'clean': False}
    if not (order[0]['date'] < order[1]['date'] < order[2]['date']):
        reasons.append('order')
    for a, b in ((order[0], order[1]), (order[1], order[2])):
        why = _leg_ok(a, b)
        if why != 'ok':
            reasons.append(why)
    if not order[0].get('setup') or order[0]['setup'] != order[2].get('setup'):
        reasons.append('not_reverted')            # A2 must carry exactly the Base setup again
    if order[1].get('setup') == order[0].get('setup'):
        reasons.append('nothing_changed')
    for name, check in (('ab', ab), ('ba', ba)):
        if check is not None and check.get('status') == 'measured' and (check.get('missing') or check.get('unplanned')):
            reasons.append(f'{name}_changes')     # not exactly the planned change, or something else changed too
        if check is not None and check.get('status') == 'measured' and check.get('chronology') == 'reversed':
            reasons.append(f'{name}_chronology')
    rows = {}
    for seg, t in (seg_times or {}).items():
        if any(len(t.get(k) or ()) < pl.MIN_LAPS for k in ('A', 'B', 'A2')):
            rows[seg] = {'verdict': 'undecided', 'why': 'too_few_laps'}
            continue
        ma, mb, ma2 = (round(st.median(t[k]), 3) for k in ('A', 'B', 'A2'))
        drift = round(abs(ma2 - ma), 3)
        margin = max(pl.NOISE_S, drift)
        v = 'better' if mb < min(ma, ma2) - margin else 'worse' if mb > max(ma, ma2) + margin else 'same'
        rows[seg] = {'A': ma, 'B': mb, 'A2': ma2, 'drift': drift, 'margin': round(margin, 3), 'verdict': v,
                     'n': [len(t[k]) for k in ('A', 'B', 'A2')]}
    better = [s for s, r in rows.items() if r['verdict'] == 'better']
    worse = [s for s, r in rows.items() if r['verdict'] == 'worse']
    reasons = list(dict.fromkeys(reasons))        # one reason once, even when both pairs of legs share it
    clean = not reasons
    if not clean or not rows:
        verdict = 'undecided'
        reasons = reasons or ['no_segments']
    elif better and not worse and feel != 'worse':
        verdict = 'supports'
    elif (worse and not better) or (feel == 'worse' and not better):
        verdict = 'contradicts'
    else:
        verdict = 'undecided'
        reasons.append('mixed' if better and worse else 'within_noise' if not feel == 'worse' else 'feel_vs_data')
    return {'verdict': verdict, 'reasons': reasons, 'segments': rows, 'clean': clean, 'feel': feel,
            'better': better, 'worse': worse}


def measured_record(result, ab, changes, legs=None, ba=None):
    """The A/B/A result as the Guided session's `measured` record: the A->B check kept beside it (`ab_measure`), and
    `attributable` only for a clean test of ONE change that supports or contradicts it (so the next proposal can show
    that option as backed by YOUR test, the existing rule of race_engineer_session.tier). `measure` keeps the fields the
    Guided session shows (lap-time delta and noise from the A->B check when there is one; laps per leg).

    ENGINEER-V4 (Codex design review): attributable also needs (1) a MEASURED basis - a verdict carried only by the
    driver's feeling (no segment beyond the margin) stays the driver's, never a measured 'worse'; (2) a verified target
    index for the change (without it the recorded check accepts any movement, even the opposite direction); and (3) the
    B->A2 check of the recorded setups showing the change undone with nothing else changed."""
    from stintoryx.driving import performance_lab as pl
    one = len(changes or ()) == 1
    verdict = {'supports': 'better', 'contradicts': 'worse'}.get(result['verdict'], 'not_measured')
    feel_only = verdict != 'not_measured' and not result.get('better' if verdict == 'better' else 'worse')
    if feel_only:
        verdict = 'not_measured'                  # the segments stayed within the margin: no measured verdict at all
    base = dict(ab) if isinstance(ab, dict) and ab.get('status') == 'measured' else {}
    lap = base.get('measure') or {}
    n = next(iter((result.get('segments') or {}).values()), {}).get('n') or [None, None, None]
    files = {k: (legs or {}).get(k) or {} for k in ('A', 'B')}
    measure = {'verdict': verdict, 'basis': 'aba_segments', 'delta_s': lap.get('delta_s'), 'noise_s': lap.get('noise_s'),
               'base_laps': n[0], 'cand_laps': n[1], 'required': pl.MIN_LAPS}
    # attributable needs the A->B check of the recorded setups: the fingerprint only says "another setup", not which
    verified = bool(base) and not base.get('missing') and not base.get('unplanned')
    blocks = [] if verified else ['not_verified']
    if feel_only:
        blocks.append('feel_only')                # the driver's feeling stays in result['aba']['feel'] (SUBJECTIVE)
    if any((c or {}).get('target') is None for c in changes or ()):
        blocks.append('direction_unverified')
    if not (isinstance(ba, dict) and ba.get('status') == 'measured' and not ba.get('missing') and not ba.get('unplanned')):
        blocks.append('revert_unverified')
    if not result['clean']:
        blocks.append('other_changes' if any(r.endswith('_changes') for r in result['reasons']) else 'legacy')
    if verdict == 'not_measured':
        blocks.append('not_measured')
    if result.get('short'):
        blocks.append('short_test')               # ENGINEER-V5: a short-test leg is descriptive, never attributable
    return dict(base, status='measured', kind='aba', ab_measure=lap or None, measure=measure,
                reference=base.get('reference') or {'file': files['A'].get('file')},
                run=base.get('run') or {'file': files['B'].get('file'), 'sha': files['B'].get('sha')},
                applied=base.get('applied', '—'), missing=base.get('missing') or [], unplanned=base.get('unplanned') or [],
                caveats=base.get('caveats') or [], chronology=base.get('chronology', 'unknown'),
                blocks=sorted(set(base.get('blocks') or []) | set(blocks)),
                attributable=result['clean'] and one and verified and verdict in ('better', 'worse')
                and not {'feel_only', 'direction_unverified', 'revert_unverified', 'short_test'} & set(blocks),
                aba=result)

"""RACE-ENGINEER-04: guided setup development, rebuilt from the driver's own recordings.

Every LMU recording carries the setup it started with (RACE-ENGINEER-03), so the development history
of a car on a track writes itself: each setup change between two runs is a STEP, measured on the
verified LMU lap times of the runs before and after it. Nothing extra is stored.

Stages (a coaching convention, not physics):
* exploration - big swings (>= RADICAL_SHARE of a setting's range) of the main levers, short runs of
  EXPLORE_LAPS, to learn what this car responds to. No direction is assumed: both ends are tried.
* refinement  - one small change at a time (one menu step, REFINE_LAPS) from the best measured
  reference, in the direction the driver's own measured steps improved.
* validation  - a long run (race) or repeated attempts (qualifying) on the reference; only the
  driver's own "validated" mark closes it.
Lap-time deltas between runs are DESCRIPTIVE: fuel, tyres, track and the driver's own learning move them
too. A step is "better"/"worse" only beyond the runs' own spread (and NOISE_FLOOR_S), several changes at
once are a package that no single setting can claim, and returning to the base (A-B-A) confirms a gain.
"""
from __future__ import annotations

from statistics import median

from stintoryx.setups.race_setup_memory import STINT, ident, shown, version_id

EXPLORE_LAPS = 3      # = coach MIN_REPEAT_LAPS: the least that shows a pattern
REFINE_LAPS = 5       # = coach TEST_LAPS: a one-step change needs more laps to rise above the noise
VALIDATE_LAPS = 10    # a race reference must hold over a long run
NOISE_FLOOR_S = 0.10
RADICAL_SHARE = 0.25  # a change of >= 1/4 of the setting's range is an exploration swing
EXPLORE_MIN_LEVERS = 3
PLATEAU_STEPS = 3     # this many inconclusive one-step refinements in a row: time to validate
# Main levers, front/rear representatives (the other wheel of the axle counts as the same lever).
LEVERS = ('VM_REAR_WING', 'VM_FRONT_WING', 'VM_FRONT_ANTISWAY', 'VM_REAR_ANTISWAY', 'WM_SPRING-W_FL',
          'WM_SPRING-W_RL', 'WM_RIDEHEIGHT-W_FL', 'WM_RIDEHEIGHT-W_RL', 'VM_BRAKE_BALANCE', 'VM_DIFF_PRELOAD',
          'WM_CAMBER-W_FL', 'WM_CAMBER-W_RL')
_NOT_ADJUSTABLE = ('non-adjustable', 'n/a', 'n/d', 'fixed', 'desacoplada', 'detached')


def lever_of(key):
    return key.replace('-W_FR', '-W_FL').replace('-W_RR', '-W_RL')


def _range(v):
    return (v[2], v[3]) if len(v) >= 4 and v[2] is not None and v[3] is not None and v[3] > v[2] else (None, None)


def adjustable(car_setup, key):
    v = car_setup['values'].get(key)
    return bool(v) and _range(v)[0] is not None and not any(w in (v[1] or '').casefold() for w in _NOT_ADJUSTABLE)


def changes(old, new):
    """Setup changes between two recordings, one row per lever/setting (stint choices left out)."""
    a, b = old['values'], new['values']
    out = {}
    for key in sorted(set(a) & set(b)):
        if a[key][0] == b[key][0] or ident(key)[1] in STINT:
            continue
        lo, hi = _range(b[key])
        steps = b[key][0] - a[key][0]
        share = abs(steps) / (hi - lo) if lo is not None else None
        row = out.setdefault(lever_of(key), {'key': key, 'lever': lever_of(key), 'old': shown(a[key]), 'new': shown(b[key]),
                                             'steps': steps, 'share': share, 'keys': []})
        row['keys'].append(key)
        if share is not None and (row['share'] is None or share > row['share']):
            row.update(share=share, steps=steps)
    return list(out.values())


def kind(rows):
    if not rows:
        return 'none'
    if any(r['share'] is not None and r['share'] >= RADICAL_SHARE for r in rows):
        return 'radical'
    return 'fine' if len(rows) == 1 and abs(rows[0]['steps']) <= 1 else 'moderate'


def _times(sessions):
    return [lap.recorded_lap_time_s for s in sessions for lap in s.laps if lap.comparable and lap.recorded_lap_time_s]


def _spread(times):
    if len(times) < 2:
        return 0.0
    t = sorted(times)
    if len(t) < 4:
        return (t[-1] - t[0]) / 2
    q = len(t) // 4
    return t[-1 - q] - t[q]


def metric(times, objective):
    return (min(times) if objective == 'qualifying' else median(times)) if times else None


def measure(base, cand, objective, required=EXPLORE_LAPS):
    """Descriptive comparison of two lists of verified lap times (lower is better)."""
    out = {'base_laps': len(base), 'cand_laps': len(cand), 'required': required, 'delta_s': None, 'noise_s': None}
    if len(base) < required or len(cand) < required:
        out['verdict'] = 'not_measured'
        return out
    delta = metric(cand, objective) - metric(base, objective)
    noise = max(NOISE_FLOOR_S, (_spread(base) + _spread(cand)) / 2)
    out.update(delta_s=round(delta, 3), noise_s=round(noise, 3),
               verdict='better' if delta < -noise else 'worse' if delta > noise else 'inconclusive')
    return out


def _caveats(a, b):
    """What else changed between the runs and can move lap time on its own."""
    out = []
    va, vb = a.car_setup['values'], b.car_setup['values']
    if (va.get('VM_FUEL_LEVEL') or [None])[0] != (vb.get('VM_FUEL_LEVEL') or [None])[0]:
        out.append('fuel')
    if any((va.get(k) or [None, ''])[1] != (vb.get(k) or [None, ''])[1] for k in va if ident(k)[1] == 'compound'):
        out.append('compound')
    if a.raw_metadata.get('WeatherConditions') != b.raw_metadata.get('WeatherConditions'):
        out.append('weather')
    if a.session_type != b.session_type:
        out.append('session_type')
    return out


def timeline(group, objective='race'):
    """Steps of one car+track group in time order: what changed and what it measured.

    LMU writes one file per outing, so a 'block' is the consecutive recordings on one setup;
    each step compares the block before a change with the block after it.
    """
    runs = sorted((s for v in group['versions'] for s in v['sessions']), key=lambda s: (s.session_date, s.file_name))
    index = {v['id']: i + 1 for i, v in enumerate(group['versions'])}
    blocks = []
    for run in runs:
        vid = version_id(run.car_setup)
        if blocks and blocks[-1][0] == vid:
            blocks[-1][1].append(run)
        else:
            blocks.append((vid, [run]))
    steps = []
    for (old, before), (new, after) in zip(blocks, blocks[1:]):
        rows = changes(before[-1].car_setup, after[0].car_setup)
        k = kind(rows)
        steps.append({'from': index.get(old), 'to': index.get(new), 'from_id': old, 'to_id': new,
                      'date': after[0].session_date, 'changes': rows, 'kind': k, 'single': len(rows) == 1,
                      'runs': (len(before), len(after)),
                      'measure': measure(_times(before), _times(after), objective,
                                         REFINE_LAPS if k == 'fine' else EXPLORE_LAPS),
                      'caveats': sorted({c for a in before for b in after for c in _caveats(a, b)}),
                      'circuit': group['circuit']})
    seen = {blocks[0][0]} if blocks else set()
    for step in steps:                       # back to a setup already run: a revert, not a new candidate
        step['revert'] = step['to_id'] in seen
        seen.add(step['to_id'])
    for i, step in enumerate(steps):          # A-B-A: going back to the base later measured worse
        step['confirmed'] = step['measure']['verdict'] == 'better' and any(
            s['from_id'] == step['to_id'] and s['to_id'] == step['from_id'] and s['measure']['verdict'] == 'worse'
            for s in steps[i + 1:])
    return steps


def lever_effects(groups, space, objective='race'):
    """What each lever did when it was the ONLY change, on this car at every track (measured steps)."""
    out = {}
    for g in groups:
        if g['space'] != space:
            continue
        for step in timeline(g, objective):
            if step['single'] and step['measure']['verdict'] in ('better', 'worse', 'inconclusive'):
                out.setdefault(step['changes'][0]['lever'], []).append(step)
    return out


def guide(group, groups, objective='race', marks=None):
    """Stage, reference and next step for this car on this track."""
    marks = marks or {}
    versions = group['versions']
    steps = timeline(group, objective)
    latest = max((s for v in versions for s in v['sessions']), key=lambda s: s.session_date)
    cs = latest.car_setup
    levers = [k for k in LEVERS if adjustable(cs, k)]
    measured = [s for s in steps if s['measure']['verdict'] != 'not_measured']
    explored = {r['lever'] for s in measured if s['kind'] == 'radical' for r in s['changes']
                if r['share'] is not None and r['share'] >= RADICAL_SHARE}
    # Reference: the driver's validated version wins; otherwise the best measured one (provisional).
    scored = [(metric(_times(v['sessions']), objective), i + 1, v) for i, v in enumerate(versions)
              if len(_times(v['sessions'])) >= EXPLORE_LAPS]
    validated = [(i + 1, v) for i, v in enumerate(versions) if marks.get(v['id'], {}).get('validated')]
    if validated:
        ref_idx, ref = validated[-1]
        reference = {'version': ref_idx, 'source': 'validated', 'metric_s': metric(_times(ref['sessions']), objective),
                     'laps': len(_times(ref['sessions']))}
    elif scored:
        best = min(scored, key=lambda x: x[0])
        ref_idx, ref = best[1], best[2]
        reference = {'version': ref_idx, 'source': 'best_measured', 'metric_s': best[0], 'laps': len(_times(ref['sessions']))}
    else:
        ref_idx, ref, reference = None, None, None
    tail = [s for s in measured if s['kind'] == 'fine'][-PLATEAU_STEPS:]
    plateau = len(tail) == PLATEAU_STEPS and all(s['measure']['verdict'] == 'inconclusive' for s in tail)
    if validated:
        stage = 'validated'
    elif len(explored) < min(EXPLORE_MIN_LEVERS, len(levers)):
        stage = 'exploration'
    elif plateau:
        stage = 'validation'
    else:
        stage = 'refinement'
    effects = lever_effects(groups, group['space'], objective)
    out = {'stage': stage, 'objective': objective, 'reference': reference, 'steps': steps, 'levers': levers,
           'explored': sorted(explored), 'effects': effects, 'next': None}
    last = measured[-1] if measured else None
    if (last and last['measure']['verdict'] == 'better' and not last['confirmed'] and not last['revert']
            and stage != 'validated'):
        out['next'] = {'action': 'confirm', 'back_to': last['from'], 'keep': last['to'], 'laps': EXPLORE_LAPS}
    elif stage == 'exploration':
        lever = next(k for k in levers if k not in explored)
        v = cs['values'][lever]
        lo, hi = _range(v)
        target = hi if v[0] - lo < hi - v[0] else lo        # the far end: direction-agnostic bracketing
        out['next'] = {'action': 'swing', 'lever': lever, 'current': shown(v), 'index': v[0], 'min': lo, 'max': hi,
                       'target_index': target, 'laps': EXPLORE_LAPS}
    elif stage == 'refinement':
        out['next'] = _refine(ref, effects, levers) or {'action': 'one_step', 'laps': REFINE_LAPS}
    elif stage == 'validation':
        out['next'] = {'action': 'long_run' if objective == 'race' else 'attempts', 'version': ref_idx,
                       'laps': VALIDATE_LAPS if objective == 'race' else EXPLORE_LAPS}
    return out


def _refine(ref, effects, levers):
    """One menu step on the lever whose measured single change helped most, the way it helped."""
    if ref is None:
        return None
    cs = max(ref['sessions'], key=lambda s: s.session_date).car_setup
    best = None
    for lever, steps in effects.items():
        if lever not in levers:
            continue
        for s in steps:
            if s['measure']['verdict'] != 'better':
                continue
            if best is None or s['measure']['delta_s'] < best[1]['measure']['delta_s']:
                best = (lever, s)
    if best is None:
        return None
    lever, step = best
    v = cs['values'].get(lever)
    lo, hi = _range(v) if v else (None, None)
    direction = 1 if step['changes'][0]['steps'] > 0 else -1
    target = v[0] + direction if v and lo is not None else None
    if target is None or not lo <= target <= hi:
        return {'action': 'at_limit', 'lever': lever, 'current': shown(v) if v else ''}
    return {'action': 'step', 'lever': lever, 'current': shown(v), 'index': v[0], 'target_index': target,
            'min': lo, 'max': hi, 'evidence': step, 'laps': REFINE_LAPS}

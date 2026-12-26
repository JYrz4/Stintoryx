"""Context and evidence grades for the existing Guided Session log."""
from __future__ import annotations

import math
from statistics import median

NUMERIC = {'fuel_start_l': (0, 300, 5), 'tyre_temp_c': (-40, 200, 8), 'track_temp_c': (-40, 100, 4),
           'tyre_wear_pct': (0, 100, 5), 'wetness': (0, 100, 0.02)}
CONDITIONS = (*NUMERIC, 'compound')


def conditions(raw):
    values = raw if isinstance(raw, dict) else {}
    out = {}
    for key, (low, high, _) in NUMERIC.items():
        value = values.get(key)
        if type(value) in (float, int) and math.isfinite(value) and low <= value <= high:
            out[key] = value
    compound = values.get('compound')
    if isinstance(compound, (list, tuple)) and len(compound) == 4:
        values = [conditions({'compound': value}).get('compound') for value in compound
                  if not isinstance(value, (list, tuple))]
        if len(values) == 4 and all(v is not None for v in values):
            out['compound'] = tuple(values)
    elif type(compound) is int and 0 <= compound < 100 or isinstance(compound, str) and compound.strip():
        out['compound'] = str(compound).strip().casefold()[:60]
    return out


def differences(a, b, *, require_known=False):
    """Lab thresholds flag condition changes. Missing values are recorded separately from observed changes."""
    left, right = conditions(a), conditions(b)
    unknown = [key for key in CONDITIONS if key not in left or key not in right] if require_known else []
    changed = [key for key, (_, _, tolerance) in NUMERIC.items() if key in left and key in right
               and abs(left[key] - right[key]) > tolerance]
    if 'compound' in left and 'compound' in right:
        if type(left['compound']) is not type(right['compound']):
            if require_known:
                unknown.append('compound')
        elif left['compound'] != right['compound']:
            changed.append('compound')
    return changed, unknown


def game_version(value):
    return value.strip()[:60] if isinstance(value, str) and value.strip() else None


def stored(result):
    value = (result or {}).get('trial_context')
    return value if isinstance(value, dict) else {}


def observed(report):
    rows = [conditions(lap) for lap in (report or {}).get('lap_conditions') or ()]
    out = {}
    for key in CONDITIONS:
        values = [row[key] for row in rows if key in row]
        if values and key in NUMERIC:
            out[key] = values[0] if key == 'fuel_start_l' else median(values)
        elif values and len(set(values)) == 1:
            out[key] = values[0]
    return out


def snapshot(session, observed=None):
    """Snapshot only available values. Catalog metadata and channel observations keep their provenance."""
    if session is None:
        return {}
    raw = getattr(session, 'raw_metadata', {}) or {}
    versions = {key.casefold(): value for key, value in raw.items()}
    version = next((v for key in ('gameversion', 'game_version', 'lmuversion', 'lmu_version', 'buildversion')
                    if (v := game_version(versions.get(key)))), None)
    setup = getattr(session, 'car_setup', {}) or {}
    values = conditions(observed)
    out = {'layout': getattr(session, 'track_layout', None), 'class': getattr(session, 'car_class', None),
           'space': setup.get('space'), 'game_version': version, 'conditions': values,
           'weather': raw.get('WeatherConditions'), 'session_type': getattr(session, 'session_type', None),
           'in_session_changes': list(setup.get('changed_in_session') or ())}
    return {key: value for key, value in out.items() if value not in (None, '', [], {})}


def applicability(past, current):
    """Known mismatches force revalidation. Older records remain readable with unknown context."""
    if not isinstance(past, dict) or not isinstance(current, dict):
        return []
    reasons, _ = differences(past.get('conditions'), current.get('conditions'))
    reasons += [key for key in ('game_version', 'layout', 'space', 'session_type', 'weather')
                if past.get(key) and current.get(key) and past[key] != current[key]]
    return reasons


def similarity(past, current):
    keys = ('game_version', 'layout', 'space', 'session_type', 'weather')
    past = past if isinstance(past, dict) else {}
    current = current if isinstance(current, dict) else {}
    return {'matching': [k for k in keys if past.get(k) and past[k] == current.get(k)],
            'unknown': [k for k in keys if not past.get(k) or not current.get(k)]}


def record(measured, reference, changes, applied):
    m = measured if isinstance(measured, dict) else {}
    legs = dict(m.get('trial_legs') or {})
    if not legs.get('A') and reference:
        legs['A'] = reference
    a, b, a2 = (legs.get(k) or {} for k in ('A', 'B', 'A2'))
    confounders = (applicability(a, b) + applicability(a, a2) + list(m.get('caveats') or ())
                   + list(m.get('trial_context_caveats') or ()))
    if len(changes) > 1:
        confounders.append('multi_change')
    if any(leg.get('in_session_changes') for leg in legs.values()):
        confounders.append('in_session_changes')
    if applied in ('partial', 'none'):
        confounders.append('application')
    if (m.get('aba') or {}).get('short'):
        comparison = (m['aba']['short'].get('comparison') or {})
        confounders += (comparison.get('blockers') or []) + (comparison.get('confounders') or [])
    confounders = list(dict.fromkeys(confounders))
    out = {'legs': legs, 'grade': evidence_grade(m, confounders), 'confounders': confounders}
    short = (m.get('aba') or {}).get('short') or {}
    comparison = short.get('comparison') or {}
    if comparison.get('matched_maneuvers'):
        out['maneuvers'] = comparison['matched_maneuvers']
        out['sources'] = short.get('sources', {})
        out['recovered'] = bool(short.get('recovered'))
    return out


def evidence_grade(measured, confounders=()):
    """Classify the existing verdict without upgrading a partial or confounded observation."""
    m = measured if isinstance(measured, dict) else {}
    aba = m.get('aba') if isinstance(m.get('aba'), dict) else {}
    short = (aba.get('short') or {}).get('comparison') if isinstance(aba.get('short'), dict) else None
    if short and short.get('evidence_level') == 'partial_directional_signal' and not confounders:
        return 'partial_directional_signal'
    if short and short.get('matched_maneuvers'):
        return 'correlated_observation'
    if m.get('attributable') and not confounders:
        return 'aba_replicated' if m.get('kind') == 'aba' else 'controlled_ab_signal'
    verdict = (m.get('measure') or {}).get('verdict')
    if m.get('status') == 'measured' and not aba.get('short') and verdict != 'not_measured':
        return 'correlated_observation'
    return 'subjective_only'

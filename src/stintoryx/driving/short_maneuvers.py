"""Partial corner manoeuvres adapted from the Engineer Intelligence Lab.

Inputs are already D1 synchronized to the recording clock. The reader supplies
additional channels only if their alignment and units have been checked.
"""
from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import asdict, dataclass
from typing import Any, Literal

G = 9.81
LOW_SPEED_KMH = 110.0
HIGH_SPEED_KMH = 150.0


@dataclass(frozen=True)
class FilteredWindow:
    """Audit trail for non-informative windows excluded from maneuver extraction."""

    window_kind: str  # pit_exit_crawl | cooldown_tail | stationary_pause | too_short
    start_m: float
    end_m: float
    duration_s: float
    reason: str


@dataclass(frozen=True)
class ManeuverUnit:
    """One discrete corner/braking/exit maneuver extracted from a partial segment."""

    maneuver_id: str
    segment_index: int
    maneuver_kind: Literal["braking_corner", "lift_corner"]
    start_m: float
    apex_m: float
    end_m: float
    duration_s: float
    speed_band: Literal["low", "medium", "high"]
    entry_kmh: float
    min_kmh: float
    exit_kmh: float | None
    brake_start_m: float | None
    release_m: float | None
    braking_s: float | None
    peak_brake_pct: float | None
    peak_decel_g: float | None
    pedal_overlap_s: float
    rebrake: bool
    abs_active: bool | None
    coast_s: float
    gas_pickup_m: float | None
    full_throttle_m: float | None
    pickup_to_full_m: float | None
    exit_kmh_plus100m: float | None
    throttle_lifts_on_exit: int
    tc_active: bool | None
    steering_corrections: int | None
    steer_peak_pct: float | None
    lat_g_peak: float | None
    anchors: tuple[tuple[float, float, float], ...]
    window_s: tuple[float, float]
    epistemic_class: Literal["calculated"] = "calculated"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _anchors(samples, apex):
    """Three interpolated GPS positions attest to the approach, apex and exit."""
    distances = [r[1] for r in samples]
    anchors = []
    for offset in (-25, 0, 25):
        target = apex + offset
        i = bisect_left(distances, target)
        if not 0 < i < len(samples) or distances[i] - distances[i - 1] <= 0:
            return ()
        a, b = samples[i - 1], samples[i]
        if b[0] - a[0] > 0.35 or any(p is None for p in (*a[9:11], *b[9:11])):
            return ()
        f = (target - a[1]) / (b[1] - a[1])
        lat, lon = (a[j] + f * (b[j] - a[j]) for j in (9, 10))
        if abs(lat) > 90 or abs(lon) > 180 or (lat == 0 and lon == 0):
            return ()
        anchors.append((target, round(lat, 7), round(lon, 7)))
    if _gps_gap(anchors[0], anchors[-1]) < 12:
        return ()
    return tuple(anchors)


def _gps_gap(a, b):
    lat = math.radians((a[1] + b[1]) / 2)
    lon_delta = (a[2] - b[2] + 180) % 360 - 180
    return 111_195 * math.hypot(a[1] - b[1], lon_delta * math.cos(lat))


def extract(segments):
    maneuvers, filtered, candidates = [], [], []
    for i, samples in enumerate(segments, 1):
        found, excluded = _extract_maneuvers_from_segment(i, samples)
        maneuvers.extend(found)
        for window in excluded:
            filtered.append(dict(asdict(window), segment_index=i, quality='heuristic'))
        if excluded:
            untrimmed, _ = _extract_maneuvers_from_segment(i, samples, trim=False)
            for m in untrimmed:
                reasons = [w.window_kind for w in excluded if w.start_m <= m.end_m and m.start_m <= w.end_m]
                if reasons:
                    replaces = next((x.maneuver_id for x in found if abs(x.apex_m - m.apex_m) <= 25), None)
                    candidates.append(dict(m.to_dict(), maneuver_id=f'{m.maneuver_id}_edge',
                                           exclusion_reasons=reasons, replaces=replaces, quality='heuristic'))
    return {'maneuvers': [m.to_dict() for m in maneuvers[:150]], 'candidates': candidates[:150],
            'filtered': filtered, 'truncated': len(maneuvers) > 150 or len(candidates) > 150}


def selected(report, recovered=()):
    restored = [m for m in report.get('candidates', ()) if m['maneuver_id'] in recovered]
    replaced = {m.get('replaces') for m in restored}
    maneuvers = [m for m in report.get('maneuvers', ()) if m['maneuver_id'] not in replaced]
    return dict(report, maneuvers=[*maneuvers, *restored])


def _pair_is_aligned(a, b):
    if abs(a['apex_m'] - b['apex_m']) > 35:
        return False
    aa, ab = a.get('anchors', ()), b.get('anchors', ())
    return len(aa) == len(ab) == 3 and all(_gps_gap(x, y) <= 20 for x, y in zip(aa, ab))


def _pairs(a, b):
    """Only mutual unique matches. Do not resolve ambiguous adjacent corners by distance alone."""
    pairs = [(i, j) for i, x in enumerate(a) for j, y in enumerate(b) if _pair_is_aligned(x, y)]
    left, right = (Counter(pair[k] for pair in pairs) for k in (0, 1))
    return ({i: j for i, j in pairs if left[i] == right[j] == 1},
            [{'A': a[i]['maneuver_id'], 'B': b[j]['maneuver_id']} for i, j in pairs
             if left[i] != 1 or right[j] != 1][:150])


def _leg_checks(a, b):
    from stintoryx.core.race_identity import circuit_key, plain
    from stintoryx.engineering import trial_context
    from stintoryx.setups.race_setup_development import changes

    blockers, confounders = [], []
    ida, idb = a.get('identity') or {}, b.get('identity') or {}
    if not a.get('sha') or not b.get('sha') or a['sha'] == b['sha']:
        blockers.append('same_recording')
    for key in ('car_id', 'car_class', 'circuit_id', 'track_layout'):
        normal = circuit_key if key == 'circuit_id' else plain
        av, bv = (normal(str(identity.get(key) or '')) for identity in (ida, idb))
        if not av or not bv or av != bv:
            blockers.append(key)
    if not a.get('aligned') or not b.get('aligned'):
        blockers.append('alignment')
    sa, sb = a.get('setup') or {}, b.get('setup') or {}
    if sa.get('space') and sb.get('space') and sa['space'] != sb['space']:
        blockers.append('setup_space')
    elif not (sa.get('values') and sb.get('values') and sa.get('space') and sb.get('space')):
        confounders.append('setup_unknown')
    elif set(sa['values']) != set(sb['values']):
        confounders.append('setup_unknown')
    elif len(changes(sa, sb)) > 1:
        confounders.append('multi_change')
    if sa.get('changed_in_session') or sb.get('changed_in_session'):
        confounders.append('in_session_changes')
    if ida.get('session_type') != idb.get('session_type') or not ida.get('session_type'):
        confounders.append('session_type')
    if a.get('discontinuous') or b.get('discontinuous'):
        confounders.append('discontinuous')
    if a.get('truncated') or b.get('truncated'):
        confounders.append('truncated')
    if not a.get('game_version') or not b.get('game_version'):
        confounders.append('game_version_unknown')
    elif a['game_version'] != b['game_version']:
        confounders.append('game_version')
    changed, unknown = trial_context.differences(a.get('conditions'), b.get('conditions'), require_known=True)
    confounders += changed + [f'unknown_{key}' for key in unknown]
    return blockers, confounders


DELTA_METRICS = ('entry_kmh', 'min_kmh', 'exit_kmh_plus100m', 'brake_start_m', 'braking_s',
                 'peak_decel_g', 'coast_s', 'pickup_to_full_m', 'steering_corrections', 'throttle_lifts_on_exit')


def compare(base, candidate, confirm=None, *, intent=None):
    """Match partial manoeuvres before comparing metrics. A2 is independently gated and never proves causality."""
    blocks, confounders = _leg_checks(base, candidate)
    a, b = base.get('maneuvers') or [], candidate.get('maneuvers') or []
    pairs, pending = _pairs(a, b) if not blocks else ({}, [])
    if pending:
        confounders.append('ambiguous_pairs')
    if not blocks and not pairs:
        blocks.append('no_aligned_pairs')
    c = (confirm or {}).get('maneuvers') or []
    confirm_pairs, confirm_issues = {}, []
    if confirm is not None:
        blocked, confounded = _leg_checks(base, confirm)
        confirm_issues = blocked + confounded
        if confirm.get('sha') == candidate.get('sha'):
            confirm_issues.append('same_recording')
        if not confirm_issues:
            confirm_pairs, _ = _pairs(a, c)
            if set(pairs) - confirm_pairs.keys():
                confirm_issues.append('no_aligned_pairs')
            sa, sc = base.get('setup') or {}, confirm.get('setup') or {}
            if sa.get('values') != sc.get('values'):
                confirm_pairs = {}
                confirm_issues.append('base_not_restored')
    matched = []
    for i, j in pairs.items():
        x, y = a[i], b[j]
        z = c[confirm_pairs[i]] if i in confirm_pairs else {}
        drift = {k: round(z[k] - x[k], 2) for k in ('min_kmh', 'exit_kmh_plus100m')
                 if z.get(k) is not None and x.get(k) is not None}
        deltas = {k: round(y[k] - x[k], 2) for k in DELTA_METRICS if x.get(k) is not None and y.get(k) is not None}
        dynamic = []
        if abs(deltas['entry_kmh']) > 8:
            dynamic.append('entry_speed')
        if x['speed_band'] != y['speed_band']:
            dynamic.append('speed_regime')
        if x['maneuver_kind'] != y['maneuver_kind']:
            dynamic.append('driver_approach')
        if z and (abs(z['entry_kmh'] - x['entry_kmh']) > 8
                  or z['speed_band'] != x['speed_band'] or z['maneuver_kind'] != x['maneuver_kind']):
            dynamic.append('control_approach')
        if any(m.get('exclusion_reasons') for m in (x, y, z)):
            dynamic.append('recovered_edge')
        for name in ('Minimum Path Wetness', 'TyresCompound'):
            states = [(m.get('context') or {}).get(name) for m in (x, y, z) if m]
            values = [state.get('first') for state in states if state and state.get('first') is not None]
            values = [tuple(value) if isinstance(value, list) else value for value in values]
            if len(set(values)) > 1 or any(state and state.get('changes') for state in states):
                dynamic.append('window_conditions_changed')
                break
        confounders.extend(dynamic)
        speed = (intent or {}).get('speed')
        matched.append({'A': x['maneuver_id'], 'B': y['maneuver_id'], 'A2': z.get('maneuver_id'),
                        'apex_m': x['apex_m'], 'speed_band': x['speed_band'],
                        'candidate_speed_band': y['speed_band'], 'spatial_identity': 'unique_gps',
                        'dynamic_confounds': dynamic, 'deltas': deltas, 'drift': drift,
                        'windows_s': {k: m.get('gps_window_s') for k, m in zip(('A', 'B', 'A2'), (x, y, z)) if m},
                        'context': {k: m.get('context') for k, m in zip(('A', 'B', 'A2'), (x, y, z)) if m},
                        'within_intent_speed': x['speed_band'] == speed if speed else None})
    if confirm_issues:
        confounders.append('confirm_unverified')
    return {'evidence_level': 'not_comparable' if blocks else 'descriptive_only_confounded' if confounders
            else 'partial_directional_signal', 'comparable': not (blocks or confounders), 'blockers': blocks,
            'confounders': list(dict.fromkeys(confounders)), 'confirm_issues': list(dict.fromkeys(confirm_issues)),
            'matched_maneuvers': matched, 'pending_pairs': pending, 'causal': False, 'full_lap_validated': False}


def _speed_band(min_kmh: float) -> Literal["low", "medium", "high"]:
    if min_kmh >= HIGH_SPEED_KMH:
        return "high"
    if min_kmh < LOW_SPEED_KMH:
        return "low"
    return "medium"


def _trim_non_informative_edges(
    samples: list[list[Any]],
) -> tuple[list[list[Any]], list[FilteredWindow]]:
    """Trim pit-exit crawls, stationary pauses, and cooldown deceleration tails without altering interior ticks."""
    filtered: list[FilteredWindow] = []
    if len(samples) < 10:
        return samples, filtered

    # 1. Pit-exit crawl at start: speed < 23.6 m/s (85 km/h) and no significant brake before accelerating past 95 km/h
    start_idx = 0
    while start_idx < len(samples) - 10:
        _t, _d, v_mps, b01, _a01 = samples[start_idx][:5]
        if v_mps >= 95.0 / 3.6 or b01 >= 0.15:
            break
        start_idx += 1
    if start_idx >= 5:
        filtered.append(
            FilteredWindow(
                window_kind="pit_exit_crawl",
                start_m=round(samples[0][1], 1),
                end_m=round(samples[start_idx - 1][1], 1),
                duration_s=round(samples[start_idx - 1][0] - samples[0][0], 2),
                reason="Tramo inicial de salida/velocidad baja (<95 km/h) sin frenada de evaluación.",
            )
        )

    # 2. Cooldown tail at end: trailing crawl (< 85 km/h) with near-zero throttle after last active corner/acceleration
    end_idx = len(samples)
    while end_idx > start_idx + 10:
        _t, _d, v_mps, b01, a01 = samples[end_idx - 1][:5]
        if v_mps >= 85.0 / 3.6 or a01 >= 0.20 or b01 >= 0.15:
            break
        end_idx -= 1
    if len(samples) - end_idx >= 5:
        filtered.append(
            FilteredWindow(
                window_kind="cooldown_tail",
                start_m=round(samples[end_idx][1], 1),
                end_m=round(samples[-1][1], 1),
                duration_s=round(samples[-1][0] - samples[end_idx][0], 2),
                reason="Cola final de desaceleración/enfriamiento (<85 km/h).",
            )
        )

    # Require a sustained edge before trimming. Keep small transitions as part of the useful window.
    if start_idx < 5 or samples[start_idx - 1][0] - samples[0][0] < 1.0:
        start_idx = 0
        filtered = [w for w in filtered if w.window_kind != "pit_exit_crawl"]
    if len(samples) - end_idx < 5 or samples[-1][0] - samples[end_idx][0] < 1.0:
        end_idx = len(samples)
        filtered = [w for w in filtered if w.window_kind != "cooldown_tail"]
    trimmed = samples[start_idx:end_idx]
    return trimmed, filtered


def _extract_maneuvers_from_segment(
    seg_idx: int,
    samples: list[list[Any]], *, trim=True,
) -> tuple[list[ManeuverUnit], list[FilteredWindow]]:
    """Extract discrete braking/corner/exit maneuvers from one synchronized partial segment."""
    trimmed, filtered = _trim_non_informative_edges(samples) if trim else (samples, [])
    if len(trimmed) < 12 or (trimmed[-1][0] - trimmed[0][0]) < 1.5:
        if samples:
            filtered.append(
                FilteredWindow(
                    window_kind="too_short",
                    start_m=round(samples[0][1], 1),
                    end_m=round(samples[-1][1], 1),
                    duration_s=round(samples[-1][0] - samples[0][0], 2),
                    reason="Ventana útil demasiado corta tras filtrar salida de pit y enfriamiento.",
                )
            )
        return [], filtered

    T, D, V, B, A, S, AY, _AX, TC, _LAT, _LON, ABS = range(12)
    maneuvers: list[ManeuverUnit] = []
    n = len(trimmed)
    times = [row[T] for row in trimmed]
    distances = [row[D] for row in trimmed]
    steer_ok = any(row[S] is not None for row in trimmed)
    lat_g_ok = any(row[AY] is not None for row in trimmed)
    tc_ok = any(row[TC] is not None for row in trimmed)
    events_ok = any(row[ABS] is not None for row in trimmed)
    i = 0
    m_counter = 0

    while i < n - 6:
        # Look for a braking onset (B >= 0.15 held for >= 2 ticks) OR a significant lift/cornering drop (>= 12 km/h)
        is_brake_start = (
            i + 1 < n
            and trimmed[i][B] >= 0.15
            and trimmed[i + 1][B] >= 0.15
            and trimmed[i][V] > 18.0
        )
        is_lift_corner = False
        lift_apex = None
        if not is_brake_start and i + 6 < n and trimmed[i][V] > 32.0:
            # High-speed lift corner: speed drops >= 12 km/h within next 3.5 s while turning (or recovering after apex)
            look_ahead = range(i + 1, bisect_right(times, times[i] + 3.5))
            if look_ahead:
                min_j = min(look_ahead, key=lambda j: trimmed[j][V])
                min_v_ahead = trimmed[min_j][V]
                if (trimmed[i][V] - min_v_ahead) * 3.6 >= 12.0 and trimmed[i][A] < 0.85:
                    if not any(trimmed[j][B] >= 0.15 for j in look_ahead):
                        # A lift corner needs both turning activity and recovery after the minimum speed.
                        has_turn = (
                            (steer_ok and any(abs(trimmed[j][S] or 0.0) >= 5.0 for j in look_ahead))
                            or (lat_g_ok and any(abs(trimmed[j][AY] or 0.0) >= 0.35 for j in look_ahead))
                        )
                        recovers = any(
                            trimmed[j][A] >= 0.25 or trimmed[j][V] >= min_v_ahead + 2.5
                            for j in range(min_j + 1, bisect_right(times, times[min_j] + 2.0))
                        )
                        if has_turn and recovers:
                            is_lift_corner = True
                            lift_apex = min_j

        if not is_brake_start and not is_lift_corner:
            i += 1
            continue

        m_counter += 1
        kind: Literal["braking_corner", "lift_corner"] = "braking_corner" if is_brake_start else "lift_corner"
        brake_i: int | None = i if is_brake_start else None

        # Find brake release
        rel_i = i
        if is_brake_start:
            j = i
            while j + 1 < n and not (trimmed[j][B] < 0.15 and trimmed[j + 1][B] < 0.15):
                j += 1
            rel_i = min(j, n - 1)

        # Find throttle pickup (>= 0.20 held 2 samples) after release (or after lift start)
        search_from = rel_i if is_brake_start else lift_apex
        gas_i: int | None = None
        for j in range(search_from, n - 1):
            if trimmed[j][T] - trimmed[search_from][T] > 3.5 or trimmed[j][B] >= 0.15:
                break
            if trimmed[j][A] >= 0.20 and trimmed[j + 1][A] >= 0.20:
                gas_i = j
                break

        # Find minimum speed between maneuver start and gas pickup (or +3.5 s)
        apex_stop = gas_i + 2 if gas_i is not None else bisect_right(times, times[search_from] + 3.5)
        apex_stop = max(i + 1, min(n, apex_stop))
        apex_i = min(range(i, apex_stop), key=lambda k: trimmed[k][V])

        if not i < apex_i < n - 2 or (trimmed[i][V] - trimmed[apex_i][V]) * 3.6 < 8:
            i = max(i + 1, rel_i)
            continue

        # Find full throttle (>= 0.95 held 2 samples) after gas pickup
        full_i: int | None = None
        if gas_i is not None:
            for j in range(gas_i, n - 1):
                if trimmed[j][T] - trimmed[gas_i][T] > 3.5 or trimmed[j][B] >= 0.15:
                    break
                if trimmed[j][A] >= 0.95 and trimmed[j + 1][A] >= 0.95:
                    full_i = j
                    break

        # End at 120 m past the apex, capped before the next braking zone.
        end_target_m = trimmed[apex_i][D] + 120.0
        end_i = apex_i + 1
        while end_i < n - 1:
            if trimmed[end_i][D] >= end_target_m:
                break
            if times[end_i] - times[apex_i] > 0.4 and trimmed[end_i][B] >= 0.15 and trimmed[end_i + 1][B] >= 0.15:
                end_i -= 1
                break
            end_i += 1
        end_i = min(n - 1, max(end_i, apex_i + 2))
        if full_i is not None and full_i > end_i:
            full_i = None
        if gas_i is not None and gas_i > end_i:
            gas_i = full_i = None

        window = trimmed[i : end_i + 1]
        if (window[-1][T] - window[0][T]) < 1.2:
            i = end_i + 1
            continue

        # Metrics
        entry_kmh = round(trimmed[i][V] * 3.6, 1)
        min_kmh = round(trimmed[apex_i][V] * 3.6, 1)
        exit_kmh = round(trimmed[end_i][V] * 3.6, 1) if end_i > apex_i else None

        # Deceleration from -dv/dt / G inside braking phase
        decel_vals: list[float] = []
        if is_brake_start and rel_i > i:
            for k in range(i + 1, rel_i + 1):
                dt_k = trimmed[k][T] - trimmed[k - 1][T]
                if dt_k > 0:
                    decel_vals.append(-(trimmed[k][V] - trimmed[k - 1][V]) / dt_k / G)
        peak_decel_g = round(max(decel_vals), 2) if decel_vals else None

        # Pedal overlap inside maneuver before gas pickup
        overlap_end = gas_i if gas_i is not None else apex_i
        overlap_s = round(
            sum(
                trimmed[k + 1][T] - trimmed[k][T]
                for k in range(i, min(overlap_end, n - 1))
                if trimmed[k][B] >= 0.15 and trimmed[k][A] >= 0.20
            ),
            2,
        )

        # Coasting between release and gas pickup
        coast_s = 0.0
        if gas_i is not None and gas_i > rel_i:
            coast_s = round(
                sum(
                    trimmed[k + 1][T] - trimmed[k][T]
                    for k in range(rel_i, gas_i)
                    if trimmed[k][B] < 0.05 and trimmed[k][A] < 0.05
                ),
                2,
            )

        # Rebrake between release and full throttle
        rebrake = False
        if is_brake_start:
            chk_end = full_i if full_i is not None else end_i
            for k in range(rel_i + 1, max(rel_i + 1, chk_end - 1)):
                if trimmed[k][B] >= 0.15 and trimmed[k + 1][B] >= 0.15:
                    rebrake = True
                    break

        # Exit speed at +100 m past apex
        exit_plus100 = None
        target_100 = trimmed[apex_i][D] + 100.0
        k = bisect_left(distances, target_100, apex_i + 1, end_i + 1)
        if k <= end_i and distances[k] > distances[k - 1]:
            fraction = (target_100 - distances[k - 1]) / (distances[k] - distances[k - 1])
            exit_plus100 = round((trimmed[k - 1][V] + fraction * (trimmed[k][V] - trimmed[k - 1][V])) * 3.6, 1)

        # Throttle lifts on exit (throttle drops by >= 15% after gas pickup before end)
        lifts = 0
        if gas_i is not None and end_i > gas_i + 2:
            peak_a = trimmed[gas_i][A]
            in_lift = False
            for k in range(gas_i + 1, end_i + 1):
                cur_a = trimmed[k][A]
                if cur_a > peak_a:
                    peak_a = cur_a
                    in_lift = False
                elif peak_a - cur_a >= 0.15 and not in_lift:
                    lifts += 1
                    in_lift = True

        # Optional channels guarded by alignment & check status
        abs_active: bool | None = None
        if events_ok and is_brake_start:
            abs_active = any(bool(trimmed[k][ABS]) for k in range(i, rel_i + 1) if trimmed[k][ABS] is not None)

        tc_active: bool | None = None
        if tc_ok and gas_i is not None:
            tc_active = any(bool(trimmed[k][TC]) for k in range(gas_i, end_i + 1) if trimmed[k][TC] is not None)

        steer_corrections: int | None = None
        steer_peak_pct: float | None = None
        if steer_ok:
            s_vals = [trimmed[k][S] for k in range(i, end_i + 1) if trimmed[k][S] is not None]
            if s_vals:
                steer_peak_pct = round(max(abs(x) for x in s_vals), 1)
                # Count sign changes of delta-steer exceeding 4% inside corner/exit
                diffs = [b - a for a, b in zip(s_vals, s_vals[1:]) if abs(b - a) >= 4.0]
                steer_corrections = sum(1 for d0, d1 in zip(diffs, diffs[1:]) if (d0 > 0) != (d1 > 0))

        lat_g_peak: float | None = None
        if lat_g_ok:
            g_vals = [abs(trimmed[k][AY]) for k in range(i, end_i + 1) if trimmed[k][AY] is not None]
            if g_vals:
                lat_g_peak = round(max(g_vals), 2)

        band = _speed_band(min_kmh)
        braking_s = round(trimmed[rel_i][T] - trimmed[i][T], 2) if is_brake_start else None
        gas_pickup_m = round(trimmed[gas_i][D], 1) if gas_i is not None else None
        full_m = round(trimmed[full_i][D], 1) if full_i is not None else None
        pickup_to_full = round(full_m - gas_pickup_m, 1) if (full_m is not None and gas_pickup_m is not None) else None

        maneuvers.append(
            ManeuverUnit(
                maneuver_id=f"S{seg_idx}_M{m_counter}",
                segment_index=seg_idx,
                maneuver_kind=kind,
                start_m=round(trimmed[i][D], 1),
                apex_m=round(trimmed[apex_i][D], 1),
                end_m=round(trimmed[end_i][D], 1),
                duration_s=round(trimmed[end_i][T] - trimmed[i][T], 2),
                speed_band=band,
                entry_kmh=entry_kmh,
                min_kmh=min_kmh,
                exit_kmh=exit_kmh,
                brake_start_m=round(trimmed[brake_i][D], 1) if brake_i is not None else None,
                release_m=round(trimmed[rel_i][D], 1) if is_brake_start else None,
                braking_s=braking_s,
                peak_brake_pct=round(max(trimmed[k][B] * 100.0 for k in range(i, rel_i + 1)), 1)
                if is_brake_start
                else None,
                peak_decel_g=peak_decel_g,
                pedal_overlap_s=overlap_s,
                rebrake=rebrake,
                abs_active=abs_active,
                coast_s=coast_s,
                gas_pickup_m=gas_pickup_m,
                full_throttle_m=full_m,
                pickup_to_full_m=pickup_to_full,
                exit_kmh_plus100m=exit_plus100,
                throttle_lifts_on_exit=lifts,
                tc_active=tc_active,
                steering_corrections=steer_corrections,
                steer_peak_pct=steer_peak_pct,
                lat_g_peak=lat_g_peak,
                anchors=_anchors(window, trimmed[apex_i][D]),
                window_s=(times[i], times[end_i]),
            )
        )
        i = end_i + 1

    return maneuvers, filtered

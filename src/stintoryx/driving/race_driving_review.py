"""PRACTICE-COACH-01: "review the driving before the setup" over verified laps (no Qt, no I/O).

Rules taken from the SETUP-ENGINEER-RESEARCH-01 setup advisor (lab study): a pattern
counts only when it repeats on >= 3 verified laps; review thresholds 10 % of the lap spent coasting, 0.2 s of pedal
overlap per lap and 5 m of brake-start spread per matched braking zone. HOST adds one honest limit: a spread is only
reported above twice the distance resolution of the aligned samples (stintoryx.telemetry.race_duckdb consistency payload).

Everything here is CALCULATED from MEASURED pedals and distance. It never names a cause: each item keeps the
three families (driver input, setup or vehicle response, external conditions) open, and overlap can be intentional.
The per-corner fast/slow comparison stays where it already is (stintoryx.engineering.race_engineer_coach._driving_findings).
"""
from __future__ import annotations

MIN_REPEAT_LAPS = 3
COAST_SHARE_REVIEW = 0.10
OVERLAP_REVIEW_S = 0.2
BRAKE_START_SPREAD_REVIEW_M = 5.0
CAUSES = ('driver_input', 'setup_or_vehicle_response', 'external_conditions')


def review(consistency, laps):
    """-> {'status': 'review_driving_first' | 'consistent' | 'not_enough_laps', 'label': 'calculated', 'laps': n,
    'items': [{'code', ...}], 'consistency': 'ready' | reason}. `laps`: D1 verified laps (overview fields)."""
    laps = [lap for lap in laps or () if isinstance(lap, dict)]
    out = {'label': 'calculated', 'laps': len(laps), 'items': [], 'causes': list(CAUSES),
           'consistency': (consistency or {}).get('status') or 'not_available'}
    if len(laps) < MIN_REPEAT_LAPS:
        out['status'] = 'not_enough_laps'
        return out
    coast = [lap for lap in laps if (lap.get('observed_coasting_share') or 0) >= COAST_SHARE_REVIEW]
    if len(coast) >= MIN_REPEAT_LAPS:
        out['items'].append({'code': 'repeated_coasting', 'laps': len(coast), 'of': len(laps),
                             'max_share': round(max(lap['observed_coasting_share'] for lap in coast), 3)})
    overlap = [lap for lap in laps if (lap.get('observed_pedal_overlap_s') or 0) >= OVERLAP_REVIEW_S]
    if len(overlap) >= MIN_REPEAT_LAPS:
        out['items'].append({'code': 'repeated_pedal_overlap', 'laps': len(overlap), 'of': len(laps),
                             'max_s': round(max(lap['observed_pedal_overlap_s'] for lap in overlap), 2),
                             'may_be_intentional': True})
    c = consistency or {}
    if c.get('status') == 'ready':
        resolution = c.get('distance_resolution_m') or 0.0
        threshold = max(BRAKE_START_SPREAD_REVIEW_M, 2 * resolution)
        zones = sorted(({'start_m': z['reference_start_m'], 'spread_m': z['start_distance_spread_m'],
                         'min_speed_spread_mps': z.get('minimum_speed_spread_mps')}
                        for z in c.get('matched_zones') or () if z.get('start_distance_spread_m', 0) >= threshold),
                       key=lambda z: -z['spread_m'])
        if zones:
            out['items'].append({'code': 'variable_brake_start', 'zones': zones, 'threshold_m': round(threshold, 1),
                                 'resolution_m': resolution, 'laps_used': c.get('laps_used'),
                                 'laps_available': c.get('laps_available'),
                                 'matched_zones': len(c.get('matched_zones') or ())})
    out['status'] = 'review_driving_first' if out['items'] else 'consistent'
    return out


def segments(driving_analysis):
    """OFFLINE-TRAMOS-01: what a recording WITHOUT a complete verified lap still offers. Only D1's own synchronized
    partial segments (contract verified: GPS clock, units, pedals, speed, distance) are used; nothing is joined into
    a lap and no lap time, sector or comparison is made. None when D1 gave no such segment."""
    da = driving_analysis or {}
    if da.get('status') != 'ready' or not da.get('contract_verified'):
        return None
    rows = []
    for lap in da.get('laps') or ():
        if lap.get('complete_lap_verified') or not lap.get('covered_duration_s'):
            continue
        kmh = lambda v: round(v * 3.6) if isinstance(v, (int, float)) else None
        rows.append({'duration_s': round(lap['covered_duration_s'], 1), 'distance_m': round(lap.get('distance_span_m') or 0),
                     'brake_events': lap.get('brake_events_count'),
                     'coasting_share': lap.get('observed_coasting_share'),
                     'pedal_overlap_s': lap.get('observed_pedal_overlap_s'),
                     'min_kmh': kmh(lap.get('minimum_speed_mps')), 'max_kmh': kmh(lap.get('maximum_speed_mps')),
                     'verification': lap.get('verification_status')})
    if not rows:
        return None
    return {'label': 'calculated', 'segments': rows, 'count': len(rows),
            'duration_s': round(sum(r['duration_s'] for r in rows), 1),
            'distance_m': sum(r['distance_m'] for r in rows),
            'brake_events': sum(r['brake_events'] or 0 for r in rows),
            'not_available': ['lap_times', 'sectors', 'corner_analysis', 'lap_consistency', 'balance', 'setup_proposals']}

"""RE-UX-02 B: A/B comparison of two verified laps, from one recording or two.

Reuses the existing contracts instead of a new engine:
  * stintoryx.sessions.race_catalog      -> verified-lap inventory and identity eligibility;
  * stintoryx.telemetry.race_telemetry    -> LapTrace / validate_trace / analyze_lap / compare_laps
                              (distance-normalised delta, which rejects incompatible spans);
  * stintoryx.driving.overview  -> braking-zone consistency.
This module only adds the gate for lap payloads read back from disk (same file, same lap,
same identity) and the side-by-side table. Missing information is never equal information.
"""
from dataclasses import dataclass
from typing import Optional

from stintoryx.sessions.race_catalog import ComparisonEligibility, RealSessionInfo, evaluate_comparison_eligibility, find_lap
from stintoryx.telemetry.race_telemetry import LapTrace, Sample, analyze_lap, compare_laps, validate_trace
from stintoryx.i18n import translate
from stintoryx.driving.overview import AnalysisUnavailable, summarize_braking_consistency
from stintoryx.i18n import tr

DELTA_POINTS = 101


class CompareError(ValueError):
    """Integrity or contract failure; ``code`` maps to race_compare.error_<code>."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class LapChoice:
    """D1: a lap is identified by its lap_uid; the number is only a display label."""
    session: RealSessionInfo
    lap_uid: str

    @property
    def lap(self):
        return find_lap(self.session, self.lap_uid)

    @property
    def lap_number(self):
        lap = self.lap
        return lap.lap_number if lap is not None else None

    @property
    def local_uid(self) -> str:
        """Segment id inside the file (what the async reader sees, without the file SHA)."""
        prefix = self.session.file_sha256 + ':'
        return self.lap_uid[len(prefix):] if self.lap_uid.startswith(prefix) else self.lap_uid


def _not_available_values():
    return {translate(lang, 'race_catalog.not_available') for lang in ('es-ES', 'en-US')}


def declared(value) -> bool:
    """True only for a real declared value; 'N/A' placeholders in any language are not values."""
    return isinstance(value, str) and bool(value.strip()) and value not in _not_available_values()


def _same(a, b):
    return declared(a) and declared(b) and a.strip().casefold() == b.strip().casefold()


def eligibility(a: Optional[LapChoice], b: Optional[LapChoice], catalog=None) -> ComparisonEligibility:
    if a is None or b is None:
        return evaluate_comparison_eligibility(None, None, None, None, catalog_sessions=catalog)
    if a.lap_uid == b.lap_uid:
        return ComparisonEligibility(False, 'same_lap', tr('race_compare.same_lap'),
                                     a.lap_number, b.lap_number)
    base = evaluate_comparison_eligibility(a.session, a.lap_uid, b.session, b.lap_uid, catalog)
    if not base.eligible:
        return base
    # The reused distance-delta engine only compares laps of the same car.
    if not _same(a.session.car_name, b.session.car_name):
        return ComparisonEligibility(False, 'car_mismatch', tr('race_compare.car_mismatch').format(
            car_a=a.session.car_name, car_b=b.session.car_name), a.lap_number, b.lap_number,
            base.circuit, base.track_layout)
    return base


def complete_lap_choices(sessions):
    """Every verified complete lap of every readable recording, in catalog order."""
    return [LapChoice(session, lap.lap_uid)
            for session in sessions if session.data_status == 'VERIFIED_READY'
            for lap in session.laps if lap.comparable and lap.lap_uid
            and sum(x.lap_uid == lap.lap_uid for x in session.laps) == 1]


def read_trace(choice, payload, car_id, circuit_id):
    """(LapTrace, lap) of a payload that is still the file and the lap selected. Raises CompareError."""
    if not isinstance(payload, dict) or payload.get('error'):
        raise CompareError((payload or {}).get('error') or 'read_failed')
    if payload.get('file_sha256') != choice.session.file_sha256:
        raise CompareError('file_changed')
    lap = payload.get('lap') or {}
    # The re-read segment must be the very one selected (same uid) and still verified.
    if str(lap.get('lap_uid')) != choice.local_uid:
        raise CompareError('identity_changed')
    if lap.get('complete_lap_verified') is not True or lap.get('verification_status') != 'verified':
        raise CompareError('not_complete')
    meta = payload.get('session_metadata') or {}
    if not _same(meta.get('circuit_id'), choice.session.circuit_id):
        raise CompareError('identity_changed')
    try:
        samples = tuple(Sample(*map(float, point)) for point in lap.get('samples') or ())
        trace = LapTrace(car_id, circuit_id, samples, True)
        validate_trace(trace)
    except (TypeError, ValueError):
        raise CompareError('invalid_samples') from None
    return trace, lap


def _row(key, unit, provenance, a, b, decimals):
    delta = None if a is None or b is None else round(b - a, decimals)
    fmt = (lambda v: None if v is None else round(v, decimals))
    return {'key': key, 'unit': unit, 'provenance': provenance, 'a': fmt(a), 'b': fmt(b), 'delta': delta}


def build_comparison(a: LapChoice, b: LapChoice, payload_a: dict, payload_b: dict) -> dict:
    """Side-by-side metrics and distance-normalised delta. Raises CompareError when unsafe."""
    verdict = eligibility(a, b)
    if not verdict.eligible:
        raise CompareError(verdict.reason_code)
    # Same declared identity (case-insensitive) is required above; use A's labels for both traces.
    car_id, circuit_id = a.session.car_name.strip(), a.session.circuit_id.strip()
    trace_a, lap_a = read_trace(a, payload_a, car_id, circuit_id)
    trace_b, lap_b = read_trace(b, payload_b, car_id, circuit_id)
    try:
        delta = compare_laps(trace_a, trace_b, points=DELTA_POINTS)
    except ValueError:
        raise CompareError('distance_incompatible') from None
    sum_a, sum_b = analyze_lap(trace_a), analyze_lap(trace_b)

    def span(t):
        return t.samples[-1].time_s - t.samples[0].time_s

    def mean_speed(t):
        return sum(s.speed_mps for s in t.samples) / len(t.samples) * 3.6

    rows = [
        _row('lap_time_lmu', 's', 'lmu_lap_time', lap_a.get('recorded_lap_time_s'),
             lap_b.get('recorded_lap_time_s'), 3),
        _row('gps_duration', 's', 'gps_time', span(trace_a), span(trace_b), 3),
        _row('distance', 'm', 'lap_dist', sum_a.distance_span_m, sum_b.distance_span_m, 1),
        _row('min_speed', 'km/h', 'ground_speed', sum_a.minimum_speed_mps * 3.6, sum_b.minimum_speed_mps * 3.6, 1),
        _row('max_speed', 'km/h', 'ground_speed', sum_a.maximum_speed_mps * 3.6, sum_b.maximum_speed_mps * 3.6, 1),
        _row('mean_speed', 'km/h', 'ground_speed', mean_speed(trace_a), mean_speed(trace_b), 1),
        _row('braking_share', '%', 'brake_pos', sum_a.braking_time_share_0_1 * 100,
             sum_b.braking_time_share_0_1 * 100, 1),
        _row('brake_events', '', 'brake_events', lap_a.get('brake_events_count'),
             lap_b.get('brake_events_count'), 0),
        _row('samples', '', 'aligned_samples', len(trace_a.samples), len(trace_b.samples), 0),
    ]
    # compare_laps has just accepted start points and spans; the braking engine needs that
    # same distance-origin evidence and is called only after it.
    braking = summarize_braking_consistency((trace_a, trace_b), contract_verified=True,
                                            boundaries_verified=True, distance_origin_verified=True)
    braking_payload = None if isinstance(braking, AnalysisUnavailable) else {
        'comparable_zones': braking.comparable_braking_zones,
        'unmatched_reference_zones': braking.unmatched_reference_braking_zones,
        'greatest_start_spread_m': braking.greatest_brake_start_spread_m,
    }
    start_a, start_b = trace_a.samples[0].distance_m, trace_b.samples[0].distance_m
    return {
        'circuit': a.session.circuit_id,
        'layout': a.session.track_layout,
        'car': a.session.car_name,
        'a': {'file': a.session.file_name, 'lap': a.lap_number, 'lap_uid': a.lap_uid,
              'sha256': a.session.file_sha256},
        'b': {'file': b.session.file_name, 'lap': b.lap_number, 'lap_uid': b.lap_uid,
              'sha256': b.session.file_sha256},
        'b_minus_a_s': round(delta.candidate_minus_reference_s, 3),
        'rows': rows,
        'delta_points': [(p.progress_percent, p.delta_time_s, p.speed_delta_mps * 3.6) for p in delta.delta_points],
        'speed_a': [(s.distance_m - start_a, s.speed_mps * 3.6) for s in trace_a.samples],
        'speed_b': [(s.distance_m - start_b, s.speed_mps * 3.6) for s in trace_b.samples],
        'braking': braking_payload,
    }

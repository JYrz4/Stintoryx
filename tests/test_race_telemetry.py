import math
import unittest
from dataclasses import replace
from stintoryx.telemetry.race_telemetry import (
    Sample, LapTrace, analyze_lap, compare_laps, validate_trace,
)


def make_trace(*, duration=10.0, car='Ferrari 499P', circuit='Fuji', complete=False):
    # SOLO para pruebas matemáticas sintéticas. No representa una grabación de LMU.
    samples = tuple(
        Sample(time_s=i * duration / 10, distance_m=i * 100.0,
               speed_mps=100 if i < 4 else 80, brake_0_1=0.7 if 3 <= i <= 6 else 0.0,
               throttle_0_1=0.0 if 3 <= i <= 6 else 0.8)
        for i in range(11)
    )
    return LapTrace(car, circuit, samples, complete)


class AnalysisTests(unittest.TestCase):
    def test_summary_reports_sample_duration_not_official_lap(self):
        report = analyze_lap(make_trace())
        self.assertEqual(report.sampled_duration_s, 10.0)
        self.assertEqual(report.distance_span_m, 1000)
        self.assertFalse(report.complete_lap_verified)
        self.assertIn('NO tiempo oficial', report.warnings[0])

    def test_brake_zone_detected_and_bounded(self):
        report = analyze_lap(make_trace())
        self.assertEqual(len(report.brake_zones), 1)
        zone = report.brake_zones[0]
        self.assertEqual((zone.start_distance_m, zone.end_distance_m), (300, 600))
        self.assertAlmostEqual(zone.duration_s, 3)
        self.assertEqual(zone.peak_brake_0_1, 0.7)

    def test_brake_share_fraction_and_average(self):
        summary = analyze_lap(make_trace())
        self.assertAlmostEqual(summary.average_brake_0_1, .28)
        self.assertAlmostEqual(summary.braking_time_share_0_1, .5)
        self.assertAlmostEqual(summary.minimum_speed_mps, 80)
        self.assertAlmostEqual(summary.maximum_speed_mps, 100)

    def test_first_and_last_braking_zone(self):
        points = (
            Sample(0, 0, 50, 1, 0), Sample(1, 20, 30, 1, 0),
            Sample(2, 40, 30, 0, 1), Sample(3, 60, 40, 1, 0),
            Sample(4, 80, 50, 1, 0),
        )
        zones = analyze_lap(LapTrace('A', 'B', points)).brake_zones
        self.assertEqual(len(zones), 2)
        self.assertEqual((zones[0].start_distance_m, zones[-1].end_distance_m), (0, 80))

    def test_short_braking_zone_ignored(self):
        x = analyze_lap(make_trace(), minimum_brake_duration_s=3.1)
        self.assertFalse(x.brake_zones)

    def test_invalid_threshold_rejected(self):
        for level in (0, -1, 2, float('nan'), float('inf')):
            with self.subTest(level=level), self.assertRaises(ValueError):
                analyze_lap(make_trace(), brake_threshold=level)

    def test_reject_non_monotonic_times(self):
        x = make_trace()
        points = list(x.samples)
        points[2] = replace(points[2], time_s=points[1].time_s)
        with self.assertRaisesRegex(ValueError, 'tiempo'):
            validate_trace(replace(x, samples=tuple(points)))

    def test_reject_distance_reset(self):
        x = make_trace()
        points = list(x.samples)
        points[4] = replace(points[4], distance_m=100)
        with self.assertRaisesRegex(ValueError, 'retrocede'):
            validate_trace(replace(x, samples=tuple(points)))

    def test_stationary_equal_distance_allowed(self):
        x = make_trace()
        points = list(x.samples)
        points[4] = replace(points[4], distance_m=points[3].distance_m)
        validate_trace(replace(x, samples=tuple(points)))

    def test_reject_nan_inf_negative_speed_and_inputs(self):
        x = make_trace()
        for field, val in [('time_s', float('nan')), ('distance_m', float('inf')),
                           ('speed_mps', -1), ('brake_0_1', 1.4), ('throttle_0_1', -0.1)]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                pts = list(x.samples)
                pts[5] = replace(pts[5], **{field: val})
                validate_trace(replace(x, samples=tuple(pts)))

    def test_context_required(self):
        with self.assertRaisesRegex(ValueError, 'coche'):
            validate_trace(replace(make_trace(), car_id=''))
        with self.assertRaisesRegex(ValueError, 'circuito'):
            validate_trace(replace(make_trace(), circuit_id='  '))

    def test_not_enough_samples(self):
        with self.assertRaises(ValueError):
            validate_trace(replace(make_trace(), samples=make_trace().samples[:1]))

    def test_no_progress_rejected(self):
        samples = (Sample(0, 0, 0, 0, 0), Sample(2, 0, 0, 1, 0))
        with self.assertRaisesRegex(ValueError, 'progreso'):
            validate_trace(LapTrace('A','B', samples))

    def test_compare_reject_partial_laps(self):
        with self.assertRaisesRegex(ValueError, 'completas'):
            compare_laps(make_trace(), make_trace())

    def test_compare_reject_car_or_circuit_mismatch(self):
        ref = make_trace(complete=True)
        for b in [make_trace(car='BMW', complete=True), make_trace(circuit='Spa', complete=True)]:
            with self.subTest(b=b.car_id), self.assertRaisesRegex(ValueError, 'coincidir'):
                compare_laps(ref, b)

    def test_compare_reject_different_distance_span(self):
        ref = make_trace(complete=True)
        cand = replace(ref, samples=tuple(replace(s, distance_m=s.distance_m * 1.05) for s in ref.samples))
        with self.assertRaisesRegex(ValueError, 'Distancias'):
            compare_laps(ref, cand)

    def test_compare_reject_shifted_start(self):
        ref = make_trace(complete=True)
        cand = replace(ref, samples=tuple(replace(s, distance_m=s.distance_m + 50) for s in ref.samples))
        with self.assertRaisesRegex(ValueError, 'inicio'):
            compare_laps(ref, cand)

    def test_compare_accept_full_laps_and_sign_correct(self):
        a = make_trace(duration=10, complete=True)
        b = make_trace(duration=9, complete=True)
        result = compare_laps(a, b)
        self.assertAlmostEqual(result.candidate_minus_reference_s, -1.0)
        self.assertAlmostEqual(result.delta_points[0].delta_time_s, 0)
        self.assertAlmostEqual(result.delta_points[-1].delta_time_s, -1)
        self.assertEqual(len(result.delta_points), 21)
        self.assertEqual(result.delta_points[10].progress_percent, 50)
        self.assertIn('no demuestra causalidad', result.warnings[-1])

    def test_compare_reject_invalid_number_of_points(self):
        a = make_trace(complete=True)
        for n in (1, 202, 0, True):
            with self.subTest(n=n), self.assertRaises(ValueError):
                compare_laps(a, a, points=n)

    def test_cannot_mutate_points_after_creation(self):
        x = make_trace()
        with self.assertRaises(Exception):
            x.samples[0].time_s = 0.4

    def test_reports_convert_to_plain_dict(self):
        a = analyze_lap(make_trace()).to_dict()
        self.assertIn('brake_zones', a)
        b = compare_laps(make_trace(complete=True), make_trace(complete=True)).to_dict()
        self.assertEqual(b['candidate_minus_reference_s'], 0)

# Regresión de la interpolación del extremo cuando hay repeticiones de distancia.
class FinalDistanceTests(unittest.TestCase):
    def test_last_distance_has_last_time_even_if_stopped(self):
        a = LapTrace('X', 'Y', (
            Sample(0,0,10,0,1),Sample(1,20,20,0,1),
            Sample(2,30,0,0,0),Sample(3,30,0,0,0),
        ), True)
        b = LapTrace('X', 'Y', (
            Sample(0,0,10,0,1),Sample(1,20,20,0,1),
            Sample(2,30,0,0,0),Sample(2.5,30,0,0,0),
        ), True)
        result = compare_laps(a, b)
        self.assertAlmostEqual(result.delta_points[-1].delta_time_s, -0.5)
        self.assertAlmostEqual(result.candidate_minus_reference_s, -0.5)


class NormalizedContractTests(unittest.TestCase):
    def test_unrepresentable_number_is_controlled(self):
        trace = make_trace()
        samples = (replace(trace.samples[0], speed_mps=10**500), *trace.samples[1:])
        with self.assertRaises(ValueError):
            validate_trace(replace(trace, samples=samples))

    def test_numeric_options_reject_non_numbers(self):
        for option in ('brake_threshold', 'minimum_brake_duration_s'):
            for value in (True, None, '0.2', 10**500):
                with self.subTest(option=option, value_type=type(value).__name__):
                    with self.assertRaises(ValueError):
                        analyze_lap(make_trace(), **{option: value})

    def test_unrepresentable_duration_rejected(self):
        trace = LapTrace('A', 'B', (Sample(-1e308, 0, 1, 0, 1),
                                   Sample(1e308, 1, 1, 0, 1)))
        with self.assertRaises(ValueError):
            analyze_lap(trace)

    def test_native_percent_not_silently_normalized(self):
        trace = make_trace()
        for key in ('brake_0_1', 'throttle_0_1'):
            samples = (replace(trace.samples[0], **{key: 100}), *trace.samples[1:])
            with self.subTest(key=key), self.assertRaises(ValueError):
                analyze_lap(replace(trace, samples=samples))

    def test_irregular_intervals_are_time_weighted(self):
        trace = LapTrace('A', 'B', (Sample(0, 0, 10, 0, 1),
                                   Sample(1, 10, 10, 1, 0),
                                   Sample(4, 40, 10, 1, 0)))
        summary = analyze_lap(trace)
        self.assertAlmostEqual(summary.average_brake_0_1, 3.5 / 4)
        self.assertAlmostEqual(summary.average_throttle_0_1, 0.5 / 4)
        self.assertFalse(summary.complete_lap_verified)

    def test_trace_requires_immutable_sample_container(self):
        with self.assertRaises(ValueError):
            validate_trace(replace(make_trace(), samples=list(make_trace().samples)))

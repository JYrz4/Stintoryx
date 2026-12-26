"""Consistencia sintética de pedales en vueltas VERIFICADAS por adaptador hipotético."""
from __future__ import annotations

import unittest
from dataclasses import dataclass, replace
from math import nan, inf
from stintoryx.driving.consistency import (
    analyze_lap_consistency, ConsistencyPolicy, LapConsistencyReport,
)
from stintoryx.driving.engine import DrivingPolicy


@dataclass(frozen=True)
class Sample:
    time_s: float
    distance_m: float
    speed_mps: float
    brake_0_1: float
    throttle_0_1: float


@dataclass(frozen=True)
class Lap:
    car_id: str
    circuit_id: str
    samples: tuple[Sample, ...]
    complete_lap_verified: bool = True


def lap(*, shift: int = 0, throttle_shift: int = 0, peak: float = .8,
        dt: float = .1, start_dist: float = 0, span_step: float = 5,
        brake2=True, complete=True):
    pts=[]
    for i in range(90):
        in_b1 = 10+shift <= i <= 18+shift
        in_b2 = brake2 and 45+shift <= i <= 53+shift
        b = peak if in_b1 or in_b2 else 0
        a = .7 if 21+throttle_shift <= i <= 36+throttle_shift else 0
        pts.append(Sample(round(dt*i,9), start_dist + span_step*i, 40-i/10, b, a))
    return Lap('ferrari','fuji',tuple(pts),complete)


def compare(laps=None, **kw):
    return analyze_lap_consistency(laps if laps is not None else (lap(), lap(shift=1)),
                                   contract_verified=True, boundaries_verified=True,
                                   distance_origin_verified=True, **kw)


class TestConsistency(unittest.TestCase):
    def test_two_laps_simple(self):
        r=compare()
        self.assertIsInstance(r,LapConsistencyReport)
        self.assertEqual(r.car_id,'ferrari')
        self.assertEqual(len(r.laps),2)
        self.assertEqual(len(r.matched_braking_zones),2)
        self.assertEqual(r.unmatched_reference_events,())
        self.assertAlmostEqual(r.matched_braking_zones[0].start_distance_spread_m,5)
        self.assertAlmostEqual(r.matched_braking_zones[0].peak_brake_spread_0_1,0)
        self.assertAlmostEqual(r.observed_span_spread_s,0)
        self.assertEqual(r.laps[0].brake_event_count,2)

    def test_three_laps(self):
        r=compare((lap(),lap(shift=1),lap(shift=2)))
        self.assertEqual(len(r.laps),3)
        self.assertEqual(len(r.matched_braking_zones),2)
        self.assertAlmostEqual(r.matched_braking_zones[0].start_distance_spread_m,10)

    def test_observed_time_spread(self):
        r=compare((lap(),lap(dt=.105)))
        self.assertAlmostEqual(r.observed_span_spread_s,.445)

    def test_minmax_time(self):
        r=compare((lap(),lap(dt=.105),lap(dt=.11)))
        self.assertAlmostEqual(r.observed_span_min_s,8.9)
        self.assertAlmostEqual(r.observed_span_max_s,9.79)

    def test_brake_peak_spread(self):
        r=compare((lap(),lap(peak=.5)))
        self.assertAlmostEqual(r.matched_braking_zones[0].peak_brake_spread_0_1,.3)

    def test_acceleration_count(self):
        r=compare((lap(),lap(throttle_shift=5)))
        self.assertEqual([x.acceleration_event_count for x in r.laps],[1,1])

    def test_no_release_is_none_not_zero(self):
        r=compare()
        self.assertIsNone(r.matched_braking_zones[0].release_duration_spread_s)

    def test_no_delayed_reapplication_is_none_not_zero(self):
        r=compare()
        self.assertIsNone(r.matched_braking_zones[1].throttle_delay_spread_s)

    def test_missing_brake(self):
        r=compare((lap(),lap(brake2=False)))
        self.assertEqual(len(r.matched_braking_zones),1)
        self.assertEqual(r.unmatched_reference_events,(1,))
        self.assertTrue(any('sin pareja' in x for x in r.warnings))

    def test_no_brakes(self):
        a=lap(); b=lap(shift=2)
        a=replace(a,samples=tuple(replace(s,brake_0_1=0) for s in a.samples))
        b=replace(b,samples=tuple(replace(s,brake_0_1=0) for s in b.samples))
        r=compare((a,b))
        self.assertEqual(r.matched_braking_zones,())
        self.assertTrue(any('No se han encontrado' in x for x in r.warnings))

    def test_ambiguous_brakes_not_forced(self):
        a=lap(); b=lap()
        # Dos eventos breves separados por descanso a 25m de la referencia.
        pts=list(b.samples)
        for i in range(10,19): pts[i]=replace(pts[i],brake_0_1=0)
        for i in list(range(5,9))+list(range(12,17)):
            pts[i]=replace(pts[i],brake_0_1=.8)
        b=replace(b,samples=tuple(pts))
        r=compare((a,b))
        self.assertIn(0,r.unmatched_reference_events)
        self.assertTrue(all(z.reference_event_index!=0 for z in r.matched_braking_zones))

    def test_close_reference_brakes_not_forced(self):
        base=lap(); other=lap()
        def close_brakes(t):
            pts=list(t.samples)
            pts=[replace(s,brake_0_1=0) for s in pts]
            for i in list(range(10,16))+list(range(22,28)):
                pts[i]=replace(pts[i],brake_0_1=.8)
            return replace(t,samples=tuple(pts))
        r=compare((close_brakes(base),close_brakes(other)))
        self.assertEqual(r.matched_braking_zones,())
        self.assertEqual(r.unmatched_reference_events,(0,1))

    def test_mismatch_car(self):
        with self.assertRaisesRegex(ValueError,'Coche'):
            compare((lap(),replace(lap(),car_id='bmw')))

    def test_mismatch_circuit(self):
        with self.assertRaisesRegex(ValueError,'circuito'):
            compare((lap(),replace(lap(),circuit_id='lemans')))

    def test_partial_lap_rejected(self):
        with self.assertRaisesRegex(ValueError,'completa'):
            compare((lap(),lap(complete=False)))

    def test_missing_contract_rejected(self):
        with self.assertRaisesRegex(ValueError,'verificados'):
            analyze_lap_consistency((lap(),lap()),contract_verified=False,
                                    boundaries_verified=True,distance_origin_verified=True)

    def test_missing_boundaries_rejected(self):
        with self.assertRaises(ValueError):
            analyze_lap_consistency((lap(),lap()),contract_verified=True,
                                    boundaries_verified=False,distance_origin_verified=True)

    def test_missing_distance_origin_rejected(self):
        with self.assertRaises(ValueError):
            analyze_lap_consistency((lap(),lap()),contract_verified=True,
                                    boundaries_verified=True,distance_origin_verified=False)

    def test_require_two_laps(self):
        with self.assertRaises(ValueError):compare((lap(),))

    def test_max_laps(self):
        with self.assertRaises(ValueError):compare((lap(),)*13)

    def test_generator_rejected(self):
        with self.assertRaises(ValueError):compare(iter((lap(),lap())))

    def test_start_offset(self):
        with self.assertRaisesRegex(ValueError,'orígenes'):
            compare((lap(),lap(start_dist=4)))

    def test_length_difference(self):
        with self.assertRaisesRegex(ValueError,'recorridos'):
            compare((lap(),lap(span_step=5.2)))

    def test_compatible_length_difference(self):
        r=compare((lap(),lap(span_step=5.05)))
        self.assertAlmostEqual(r.distance_span_spread_m,4.45)

    def test_gap_time_rejected(self):
        b=lap();pts=list(b.samples)
        for i in range(30,len(pts)):
            pts[i]=replace(pts[i],time_s=pts[i].time_s+1)
        with self.assertRaisesRegex(ValueError,'Hueco'):
            compare((lap(),replace(b,samples=tuple(pts))))

    def test_invalid_sample_rejected(self):
        b=lap(); pts=list(b.samples);pts[3]=replace(pts[3],brake_0_1=nan)
        with self.assertRaises(ValueError):compare((lap(),replace(b,samples=tuple(pts))))

    def test_speed_inf_rejected(self):
        b=lap();pts=list(b.samples);pts[0]=replace(pts[0],speed_mps=inf)
        with self.assertRaises(ValueError):compare((lap(),replace(b,samples=tuple(pts))))

    def test_policy_negative_tolerance_rejected(self):
        with self.assertRaises(ValueError):ConsistencyPolicy(brake_match_tolerance_m=-1)

    def test_policy_bool_rejected(self):
        with self.assertRaises(ValueError):ConsistencyPolicy(max_lap_span_difference_m=True)

    def test_policy_nan_rejected(self):
        with self.assertRaises(ValueError):ConsistencyPolicy(max_start_offset_difference_m=nan)

    def test_policy_inf_rejected(self):
        with self.assertRaises(ValueError):ConsistencyPolicy(brake_match_tolerance_m=inf)

    def test_invalid_policy_types(self):
        with self.assertRaises(TypeError):compare(driving_policy='foo')
        with self.assertRaises(TypeError):compare(consistency_policy='foo')

    def test_custom_match_tolerance(self):
        r=compare((lap(),lap(shift=5)),consistency_policy=ConsistencyPolicy(brake_match_tolerance_m=10))
        self.assertEqual(r.matched_braking_zones,())

    def test_report_immutable(self):
        from dataclasses import FrozenInstanceError
        r=compare()
        with self.assertRaises(FrozenInstanceError):r.car_id='other'

    def test_source_unchanged(self):
        original=lap();before=original.samples
        compare((original,lap(shift=1)))
        self.assertEqual(original.samples,before)

    def test_repeatable(self):
        a=compare();b=compare()
        self.assertEqual(a,b)

    def test_missing_release_span_none(self):
        r=compare((lap(),lap()))
        self.assertIsNone(r.matched_braking_zones[1].release_duration_spread_s)

    def test_metric_no_causality_claim(self):
        r=compare()
        self.assertTrue(any('no errores' in x for x in r.warnings))

    def test_cannot_compare_more_than_twelve(self):
        with self.assertRaises(ValueError):compare([lap()]*100)


if __name__=='__main__':
    unittest.main()

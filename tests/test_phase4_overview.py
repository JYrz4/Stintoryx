"""Fase 4B: resumen sin reinterpretar freno ni vueltas."""
from __future__ import annotations

import unittest
from dataclasses import dataclass, replace
from math import inf

from stintoryx.driving.overview import (AnalysisUnavailable, DrivingOverview,
                                  ConsistencyOverview, summarize_driving,
                                  summarize_braking_consistency)

@dataclass(frozen=True)
class Sample:
    time_s:float
    distance_m:float
    speed_mps:float
    brake_0_1:float
    throttle_0_1:float

@dataclass(frozen=True)
class Trace:
    car_id:str
    circuit_id:str
    samples:tuple[Sample,...]
    complete_lap_verified:bool=True

def lap(shift:int=0, *, complete=True):
    points=[]
    for i in range(90):
        brake=.8 if (10+shift<=i<=18+shift or 45+shift<=i<=53+shift) else 0
        throttle=.7 if 21<=i<=36 else 0
        points.append(Sample(round(i*.1,10),i*5,40-i/10,brake,throttle))
    return Trace('car','track',tuple(points),complete)

class OverviewTests(unittest.TestCase):
    def test_no_contract_unavailable(self):
        self.assertEqual(summarize_driving(lap(),contract_verified=False),
                         AnalysisUnavailable('clock_or_units_unverified'))

    def test_none_contract_unavailable(self):
        self.assertIsInstance(summarize_driving(lap(),contract_verified=None),AnalysisUnavailable)

    def test_driving_valid(self):
        r=summarize_driving(lap(),contract_verified=True)
        self.assertIsInstance(r,DrivingOverview)
        self.assertEqual((r.brake_events,r.acceleration_events),(2,1))
        self.assertGreater(r.covered_duration_s,0)
        self.assertGreaterEqual(r.observed_coasting_share,0)
        self.assertLessEqual(r.observed_coasting_share,1)

    def test_partial_trace_marked(self):
        r=summarize_driving(lap(complete=False),contract_verified=True)
        self.assertFalse(r.marked_complete)
        self.assertIn('partial_trace',r.warning_codes)

    def test_invalid_values_raise_not_unavailable(self):
        t=lap();points=list(t.samples);points[0]=replace(points[0],speed_mps=inf)
        with self.assertRaises(ValueError):summarize_driving(replace(t,samples=tuple(points)),contract_verified=True)

    def test_no_inferred_diagnostic(self):
        r=summarize_driving(lap(),contract_verified=True)
        self.assertIn('descriptive_not_causal',r.warning_codes)
        self.assertIn('not_official_lap_time',r.warning_codes)

    def test_missing_boundaries_unavailable(self):
        r=summarize_braking_consistency((lap(),lap()),contract_verified=True,boundaries_verified=False,distance_origin_verified=True)
        self.assertEqual(r.reason_code,'lap_boundaries_unverified')

    def test_missing_distance_origin_unavailable(self):
        r=summarize_braking_consistency((lap(),lap()),contract_verified=True,boundaries_verified=True,distance_origin_verified=False)
        self.assertEqual(r.reason_code,'distance_origin_unverified')

    def test_missing_contract_consistency(self):
        r=summarize_braking_consistency((lap(),lap()),contract_verified=False,boundaries_verified=True,distance_origin_verified=True)
        self.assertEqual(r.reason_code,'clock_or_units_unverified')

    def test_consistency_two_laps(self):
        r=summarize_braking_consistency((lap(),lap(1)),contract_verified=True,boundaries_verified=True,distance_origin_verified=True)
        self.assertIsInstance(r,ConsistencyOverview)
        self.assertEqual(r.lap_count,2)
        self.assertEqual(r.comparable_braking_zones,2)
        self.assertAlmostEqual(r.greatest_brake_start_spread_m,5)

    def test_source_unchanged(self):
        t=lap();before=t.samples
        summarize_driving(t,contract_verified=True)
        self.assertEqual(t.samples,before)

    def test_consistency_requires_multiple_laps(self):
        with self.assertRaises(ValueError):summarize_braking_consistency((lap(),),contract_verified=True,boundaries_verified=True,distance_origin_verified=True)

    def test_car_mismatch_rejected(self):
        with self.assertRaises(ValueError):summarize_braking_consistency((lap(),replace(lap(),car_id='other')),
                        contract_verified=True,boundaries_verified=True,distance_origin_verified=True)

    def test_all_coasting_no_acceleration(self):
        t=lap()
        t=replace(t,samples=tuple(replace(p,brake_0_1=0,throttle_0_1=0) for p in t.samples))
        r=summarize_driving(t,contract_verified=True)
        self.assertEqual(r.brake_events,0)
        self.assertEqual(r.acceleration_events,0)
        self.assertAlmostEqual(r.observed_coasting_share,1)

    def test_consistency_three_laps(self):
        r=summarize_braking_consistency((lap(),lap(1),lap(2)),contract_verified=True,
                        boundaries_verified=True,distance_origin_verified=True)
        self.assertEqual(r.lap_count,3)
        self.assertEqual(r.comparable_braking_zones,2)
        self.assertAlmostEqual(r.greatest_brake_start_spread_m,10)

    def test_no_automatic_verification_from_trace(self):
        t=lap()
        r=summarize_driving(t,contract_verified=False)
        self.assertIsInstance(r,AnalysisUnavailable)
        self.assertFalse(hasattr(r,'brake_events'))

    def test_consistency_partial_lap_refused(self):
        with self.assertRaises(ValueError):
            summarize_braking_consistency((lap(),lap(complete=False)),contract_verified=True,
                            boundaries_verified=True,distance_origin_verified=True)

    def test_report_has_no_coaching_inference(self):
        r=summarize_braking_consistency((lap(),lap(1)),contract_verified=True,
                        boundaries_verified=True,distance_origin_verified=True)
        self.assertIn('descriptive_not_causal',r.warning_codes)

    def test_no_braking_events(self):
        t=lap();
        t=replace(t,samples=tuple(replace(p,brake_0_1=0) for p in t.samples))
        r=summarize_braking_consistency((t,t),contract_verified=True,boundaries_verified=True,distance_origin_verified=True)
        self.assertEqual(r.comparable_braking_zones,0)
        self.assertIsNone(r.greatest_brake_start_spread_m)

if __name__=='__main__':unittest.main()

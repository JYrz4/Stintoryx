"""Contratos de pedales sintéticos, sin LMU y sin IO."""
from __future__ import annotations

import unittest
from dataclasses import dataclass, replace
from math import inf, nan
from stintoryx.driving import DrivingPolicy, analyze_driving


@dataclass(frozen=True)
class Sample:
    time_s: float
    distance_m: float
    speed_mps: float
    brake_0_1: float
    throttle_0_1: float


@dataclass(frozen=True)
class Trace:
    car_id: str
    circuit_id: str
    samples: tuple[Sample, ...]
    complete_lap_verified: bool = False


def trace(points: list[tuple[float, float]] | None = None, *, complete=False):
    """(brake, throttle) para puntos a 0.1s y 4m."""
    if points is None:
        points = [(0,0),(.2,0),(.8,0),(.7,0),(.45,0),(.2,0),(0,0),(0,.3),(0,.7),(0,.8),(0,.8)]
    return Trace("car", "track", tuple(Sample(i/10, i*4, 55-i, b, a)
                                        for i,(b,a) in enumerate(points)), complete)


class TestDrivingEngine(unittest.TestCase):
    def check(self, t=None, **kw):
        return analyze_driving(t if t is not None else trace(), contract_verified=True, **kw)

    def test_explicit_contract_required(self):
        with self.assertRaisesRegex(ValueError, "alineación"):
            analyze_driving(trace(), contract_verified=False)

    def test_contract_is_not_inferred_from_data(self):
        with self.assertRaisesRegex(ValueError, "verificadas"):
            analyze_driving(trace(), contract_verified=None)

    def test_canonical_events(self):
        r=self.check()
        self.assertEqual(len(r.brake_events),1)
        self.assertEqual(len(r.acceleration_events),1)
        self.assertEqual(r.brake_events[0].peak_brake_0_1,.8)
        self.assertAlmostEqual(r.brake_events[0].release_after_peak_s,.3)
        self.assertAlmostEqual(r.brake_events[0].start_s,.1)
        self.assertAlmostEqual(r.brake_events[0].end_s,.5)
        self.assertAlmostEqual(r.acceleration_events[0].start_s,.7)
        self.assertAlmostEqual(r.acceleration_events[0].end_s,1.0)
        self.assertAlmostEqual(r.brake_events[0].throttle_reapplication_delay_s,.2)

    def test_warning_partial_not_official(self):
        r=self.check()
        self.assertFalse(r.complete_lap_verified)
        self.assertTrue(any("NO es tiempo de vuelta" in x for x in r.warnings))
        self.assertTrue(any("trail braking" in x for x in r.warnings))

    def test_complete_flag_only_passthrough(self):
        r=self.check(trace(complete=True))
        self.assertTrue(r.complete_lap_verified)
        self.assertFalse(any("NO es tiempo" in x for x in r.warnings))

    def test_speeds_are_observed_not_causal(self):
        r=self.check()
        self.assertAlmostEqual(r.acceleration_events[0].speed_change_mps,-3)

    def test_no_events(self):
        pts=[(0,0)]*8
        r=self.check(trace(pts))
        self.assertEqual(r.brake_events,())
        self.assertEqual(r.acceleration_events,())
        self.assertAlmostEqual(r.observed_coasting_s,.7)

    def test_full_coast_only_if_both_off(self):
        r=self.check(trace([(.1,.02)]*6))
        self.assertEqual(r.observed_coasting_s,0)

    def test_no_brake_if_too_short(self):
        r=self.check(trace([(0,0),(.7,0),(0,0)]))
        self.assertEqual(r.brake_events,())

    def test_minimum_duration_can_be_configured(self):
        r=self.check(trace([(0,0),(.7,0),(.6,0),(0,0)]),policy=DrivingPolicy(minimum_event_s=.1))
        self.assertEqual(len(r.brake_events),1)

    def test_hysteresis_continues_below_on(self):
        t=trace([(0,0),(.8,0),(.12,0),(.11,0),(0,0)])
        r=self.check(t)
        self.assertEqual(len(r.brake_events),1)
        self.assertAlmostEqual(r.brake_events[0].end_s,.3)

    def test_no_reentry_when_below_on(self):
        r=self.check(trace([(0,0),(.11,0),(.11,0),(.11,0),(0,0)]))
        self.assertFalse(r.brake_events)

    def test_two_braking_events(self):
        seq=[(.8,0)]*4+[(0,0)]*3+[(.7,0)]*4
        r=self.check(trace(seq))
        self.assertEqual(len(r.brake_events),2)

    def test_accel_two_bursts(self):
        seq=[(0,.8)]*4+[(0,0)]*3+[(0,.8)]*4
        self.assertEqual(len(self.check(trace(seq)).acceleration_events),2)

    def test_brake_and_throttle_overlap(self):
        seq=[(.4,.4)]*4+[(0,0)]*3
        r=self.check(trace(seq))
        self.assertEqual(len(r.brake_events),1)
        self.assertAlmostEqual(r.brake_events[0].pedal_overlap_s,.3)
        self.assertEqual(r.brake_events[0].throttle_reapplication_delay_s,0)

    def test_no_throttle_reapplication(self):
        r=self.check(trace([(.8,0)]*4+[(0,0)]*4))
        self.assertIsNone(r.brake_events[0].throttle_reapplication_delay_s)

    def test_no_release_if_peak_is_last(self):
        r=self.check(trace([(.2,0),(.3,0),(.6,0),(.9,0)]))
        self.assertIsNone(r.brake_events[0].release_after_peak_s)

    def test_no_release_if_reapply(self):
        r=self.check(trace([(.9,0),(.6,0),(.8,0),(.5,0),(.2,0)]))
        self.assertIsNone(r.brake_events[0].release_after_peak_s)

    def test_release_requires_drop(self):
        r=self.check(trace([(.8,0),(.75,0),(.7,0),(.7,0)]))
        self.assertIsNone(r.brake_events[0].release_after_peak_s)

    def test_gap_breaks_events_and_warns(self):
        original=trace([(.8,0)]*10)
        pts=list(original.samples)
        for i in range(5,len(pts)):
            pts[i]=replace(pts[i],time_s=pts[i].time_s+1)
        r=self.check(replace(original,samples=tuple(pts)))
        self.assertEqual(len(r.brake_events),2)
        self.assertTrue(any("huecos" in x for x in r.warnings))
        self.assertAlmostEqual(r.covered_duration_s,.8)
        self.assertAlmostEqual(r.sampled_span_s,1.9)

    def test_gap_breaks_throttle_delay(self):
        pts=[Sample(i*.1, i*5, 10, .8 if i<4 else 0, .8 if i>=5 else 0) for i in range(8)]
        pts[4:]=[replace(q,time_s=q.time_s+2) for q in pts[4:]]
        r=self.check(Trace("a","b",tuple(pts)))
        self.assertIsNone(r.brake_events[0].throttle_reapplication_delay_s)

    def test_missing_sample_fields(self):
        with self.assertRaises(ValueError):
            self.check(Trace("car","track",(object(),object())))

    def test_unordered_time(self):
        t=trace()
        pts=list(t.samples);pts[3]=replace(pts[3],time_s=pts[2].time_s)
        with self.assertRaisesRegex(ValueError, "ordenados"):
            self.check(replace(t,samples=tuple(pts)))

    def test_backward_distance(self):
        t=trace()
        pts=list(t.samples);pts[3]=replace(pts[3],distance_m=0)
        with self.assertRaises(ValueError):
            self.check(replace(t,samples=tuple(pts)))

    def test_no_progress(self):
        t=trace()
        pts=tuple(replace(s,distance_m=0) for s in t.samples)
        with self.assertRaises(ValueError):
            self.check(replace(t,samples=pts))

    def test_nan_invalid(self):
        t=trace()
        pts=list(t.samples);pts[0]=replace(pts[0],brake_0_1=nan)
        with self.assertRaises(ValueError):
            self.check(replace(t,samples=tuple(pts)))

    def test_inf_invalid(self):
        t=trace()
        pts=list(t.samples);pts[0]=replace(pts[0],speed_mps=inf)
        with self.assertRaises(ValueError):
            self.check(replace(t,samples=tuple(pts)))

    def test_big_integer_invalid(self):
        t=trace()
        pts=list(t.samples);pts[0]=replace(pts[0],speed_mps=10**1000)
        with self.assertRaises(ValueError):
            self.check(replace(t,samples=tuple(pts)))

    def test_bools_invalid(self):
        t=trace()
        pts=list(t.samples);pts[0]=replace(pts[0],throttle_0_1=True)
        with self.assertRaises(ValueError):
            self.check(replace(t,samples=tuple(pts)))

    def test_negative_speed_invalid(self):
        t=trace()
        pts=list(t.samples);pts[0]=replace(pts[0],speed_mps=-1)
        with self.assertRaises(ValueError):
            self.check(replace(t,samples=tuple(pts)))

    def test_out_of_range_pedals(self):
        t=trace()
        for attribute,value in (("brake_0_1",1.1),("throttle_0_1",-.1)):
            pts=list(t.samples);pts[0]=replace(pts[0],**{attribute:value})
            with self.subTest(attribute=attribute), self.assertRaises(ValueError):
                self.check(replace(t,samples=tuple(pts)))

    def test_empty_identity(self):
        with self.assertRaises(ValueError):
            self.check(replace(trace(),car_id=""))

    def test_nonboolean_complete(self):
        with self.assertRaises(ValueError):
            self.check(replace(trace(),complete_lap_verified=1))

    def test_one_sample(self):
        with self.assertRaises(ValueError):
            self.check(replace(trace(),samples=trace().samples[:1]))

    def test_bad_sample_container(self):
        with self.assertRaises(ValueError):
            self.check(replace(trace(),samples=iter(trace().samples)))

    def test_policy_bad_thresholds(self):
        for p in [dict(brake_on=0),dict(brake_off=.15),dict(throttle_on=1.2),
                  dict(minimum_event_s=-1),dict(maximum_sample_gap_s=0),
                  dict(release_drop=0),dict(coast_pedal_max=2)]:
            with self.subTest(p=p),self.assertRaises(ValueError):
                DrivingPolicy(**p)

    def test_policy_bool_rejected(self):
        with self.assertRaises(ValueError):
            DrivingPolicy(brake_on=True)

    def test_policy_is_typechecked(self):
        with self.assertRaises(TypeError):
            self.check(policy="bad")

    def test_default_policy_stable(self):
        self.assertEqual(DrivingPolicy(),DrivingPolicy())

    def test_source_samples_not_modified(self):
        t=trace();before=t.samples
        self.check(t)
        self.assertEqual(t.samples,before)

    def test_result_immutable(self):
        r=self.check()
        with self.assertRaises(Exception):
            r.sample_count=999

    def test_accel_hysteresis(self):
        seq=[(0,.8),(0,.15),(0,.12),(0,.0)]
        r=self.check(trace(seq))
        self.assertEqual(len(r.acceleration_events),1)

    def test_coasting_ignores_gaps(self):
        t=trace([(0,0)]*5)
        pts=list(t.samples)
        pts[3]=replace(pts[3],time_s=1.3)
        pts[4]=replace(pts[4],time_s=1.4)
        r=self.check(replace(t,samples=tuple(pts)))
        self.assertAlmostEqual(r.observed_coasting_s,.3)

if __name__ == "__main__":
    unittest.main()

"""24 pruebas sintéticas F4A; sin LMU, GUI, DB personal ni código de Astra."""
from __future__ import annotations

import unittest

from stintoryx.sessions.models import Identity, LapRecord, Session, new_id
from stintoryx.driving.lap_variability import analyze_lap_variability


class LapVariabilityTests(unittest.TestCase):
    def setUp(self):
        self.sid = new_id()

    def lap(self, n, time=None, status="verified_complete", sid=None):
        return LapRecord(self.sid if sid is None else sid, n, status, time)

    def test_01_empty_input_no_metrics(self):
        x=analyze_lap_variability([])
        self.assertIsNone(x.session_id)
        self.assertIsNone(x.population_stddev_s)
        self.assertEqual(x.lap_summary.coverage,"no_records")
        self.assertIn("no_four_contiguous_complete_laps",x.warning_codes)

    def test_02_empty_input_with_session_identity(self):
        s=Session(self.sid,Identity("Prototype","user"),Identity("Test Ring","user"))
        x=analyze_lap_variability([], session=s)
        self.assertEqual(x.session,s)
        self.assertEqual(x.session_id,self.sid)
        self.assertNotIn("session_identity_not_provided",x.warning_codes)

    def test_03_single_lap_no_variability(self):
        x=analyze_lap_variability([self.lap(1,90)])
        self.assertEqual(x.included_lap_numbers,(1,))
        self.assertIsNone(x.population_stddev_s)
        self.assertEqual(x.lap_summary.median_seconds,90)

    def test_04_two_laps_stddev_mad_spread(self):
        x=analyze_lap_variability([self.lap(1,90),self.lap(2,100)])
        self.assertEqual((x.population_stddev_s,x.median_absolute_deviation_s,x.spread_s),(5,5,10))

    def test_05_three_complete_no_comparison(self):
        x=analyze_lap_variability([self.lap(1,90),self.lap(2,91),self.lap(3,92)])
        self.assertIsNone(x.trend_delta_seconds)
        self.assertEqual(x.trend_lap_numbers,())

    def test_06_four_consecutive_trend_medians(self):
        x=analyze_lap_variability([self.lap(i,t) for i,t in enumerate((80,82,84,86),1)])
        self.assertEqual((x.first_half_median_s,x.second_half_median_s,x.trend_delta_seconds),(81,85,4))
        self.assertEqual(x.trend_lap_numbers,(1,2,3,4))

    def test_07_five_consecutive_odd_split(self):
        x=analyze_lap_variability([self.lap(i,t) for i,t in enumerate((100,102,104,108,110),1)])
        self.assertEqual((x.first_half_median_s,x.second_half_median_s),(101,108))
        self.assertEqual(x.trend_delta_seconds,7)

    def test_08_unsorted_input_uses_lap_number(self):
        laps=[self.lap(3,84),self.lap(1,80),self.lap(4,86),self.lap(2,82)]
        x=analyze_lap_variability(laps)
        self.assertEqual(x.included_lap_numbers,(1,2,3,4))
        self.assertEqual(x.trend_delta_seconds,4)

    def test_09_longest_complete_run_only(self):
        x=analyze_lap_variability([self.lap(1,80),self.lap(2,82),self.lap(4,90),self.lap(5,92),self.lap(6,94),self.lap(7,96)])
        self.assertEqual(x.trend_lap_numbers,(4,5,6,7))
        self.assertIn("trend_uses_contiguous_subset",x.warning_codes)
        self.assertEqual(x.record_number_gaps,((3,3),))

    def test_10_equal_length_runs_choose_earlier(self):
        x=analyze_lap_variability([self.lap(i,float(i)) for i in (1,2,3,4,7,8,9,10)])
        self.assertEqual(x.trend_lap_numbers,(1,2,3,4))

    def test_11_partial_breaks_trend(self):
        x=analyze_lap_variability([self.lap(1,90),self.lap(2,91),self.lap(3,status="partial"),self.lap(4,93),self.lap(5,94)])
        self.assertIsNone(x.trend_delta_seconds)
        self.assertEqual(x.excluded_lap_numbers,(3,))

    def test_12_unverified_breaks_trend(self):
        x=analyze_lap_variability([self.lap(1,90),self.lap(2,91),self.lap(3,status="unverified"),self.lap(4,93),self.lap(5,94)])
        self.assertEqual(x.trend_lap_numbers,())
        self.assertEqual(x.lap_summary.unverified,1)

    def test_13_incomplete_records_not_in_dispersion(self):
        x=analyze_lap_variability([self.lap(1,90),self.lap(2,100),self.lap(3,status="partial")])
        self.assertEqual((x.population_stddev_s,x.spread_s),(5,10))
        self.assertEqual(x.lap_summary.recorded,3)

    def test_14_absent_record_number_ranges(self):
        x=analyze_lap_variability([self.lap(2,95),self.lap(6,96),self.lap(10,97)])
        self.assertEqual(x.record_number_gaps,((3,5),(7,9)))
        self.assertIn("record_number_gaps",x.warning_codes)

    def test_15_partial_count_and_warning(self):
        x=analyze_lap_variability([self.lap(3,status="partial"),self.lap(4,101)])
        self.assertEqual(x.lap_summary.partial,1)
        self.assertIn("non_complete_laps_excluded",x.warning_codes)

    def test_16_identical_times_no_variation(self):
        x=analyze_lap_variability([self.lap(i,100) for i in (1,2,3,4)])
        self.assertEqual((x.population_stddev_s,x.median_absolute_deviation_s,x.spread_s,x.trend_delta_seconds),(0,0,0,0))

    def test_17_all_unverified_returns_no_metrics(self):
        x=analyze_lap_variability([self.lap(1,status="unverified"),self.lap(2,status="partial")])
        self.assertIsNone(x.population_stddev_s)
        self.assertEqual(x.lap_summary.coverage,"no_complete_records")
        self.assertEqual(x.included_lap_numbers,())

    def test_18_bad_input_element_rejected_by_f3a(self):
        with self.assertRaises(TypeError):
            analyze_lap_variability([42])

    def test_19_mixed_sessions_rejected(self):
        with self.assertRaises(ValueError):
            analyze_lap_variability([self.lap(1,100),self.lap(2,101,sid=new_id())])

    def test_20_duplicate_numbers_rejected(self):
        with self.assertRaises(ValueError):
            analyze_lap_variability([self.lap(1,100),self.lap(1,101)])

    def test_21_explicit_session_mismatch_rejected(self):
        with self.assertRaises(ValueError):
            analyze_lap_variability([self.lap(1,100)],session=Session(new_id()))

    def test_22_invalid_session_metadata_type_rejected(self):
        with self.assertRaises(TypeError):
            analyze_lap_variability([],session="not-session")

    def test_23_explicit_identity_origin_retained_no_upgrade(self):
        s=Session(self.sid,Identity("Test Car","user"),Identity("Circuit A","folder"))
        x=analyze_lap_variability([self.lap(1,100)],session=s)
        self.assertEqual(x.session.car.origin,"user")
        self.assertEqual(x.session.track.origin,"folder")
        self.assertIn("source_not_independently_verified",x.warning_codes)

    def test_24_no_mutation_and_repeatable(self):
        original=[self.lap(4,80),self.lap(1,90),self.lap(2,89),self.lap(3,87)]
        before=tuple(original)
        a=analyze_lap_variability(original)
        b=analyze_lap_variability(original)
        self.assertEqual(original,list(before))
        self.assertEqual(a,b)
        self.assertEqual(a.trend_lap_numbers,(1,2,3,4))

if __name__ == "__main__":
    unittest.main()

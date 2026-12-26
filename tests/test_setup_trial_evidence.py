"""Fase 5: pruebas del resumen descriptivo de ensayos de reglajes."""
from __future__ import annotations

from dataclasses import FrozenInstanceError
import math
import unittest

from stintoryx.sessions.models import Identity, Session, SetupTrial, LapRecord, new_id
from stintoryx.setups.trial_evidence import TrialEvidence, assess_trial


def fixture(*, same_car=True, same_track=True, trial_keys=("FrontARB",), verified=True, decision="undecided"):
    base = Session(new_id(), Identity("Ligier JS P325", "user"), Identity("Fuji", "user"))
    cand = Session(new_id(), Identity("Ligier JS P325" if same_car else "Ginetta G61", "user"),
                   Identity("Fuji" if same_track else "Spa", "user"))
    trial = SetupTrial(new_id(), cand.session_id, tuple(trial_keys), verified, "Subviraje", "Comparación manual", decision)
    return base, cand, trial


def laps(session, times, statuses=None, numbers=None):
    statuses = statuses or ["verified_complete"] * len(times)
    numbers = numbers or list(range(1, len(times) + 1))
    return tuple(LapRecord(session.session_id, n, s, t) for n, s, t in zip(numbers, statuses, times))


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.base, self.cand, self.trial = fixture()
        self.baselaps = laps(self.base, [80.0, 81.0, 82.0])
        self.candlaps = laps(self.cand, [79.0, 80.0, 81.0])

    def evaluate(self, **kw):
        return assess_trial(kw.get("trial", self.trial), kw.get("base", self.base),
                            kw.get("cand", self.cand), kw.get("baselaps", self.baselaps),
                            kw.get("candlaps", self.candlaps),
                            conditions_comparable=kw.get("comparable", True))

    def test_lower_median(self):
        r=self.evaluate()
        self.assertTrue(r.comparison_available)
        self.assertAlmostEqual(r.median_delta_seconds, -1.0)
        self.assertAlmostEqual(r.median_delta_percent, -100/81)
        self.assertEqual(r.direction, "lower_recorded_median")

    def test_higher_median(self):
        r=self.evaluate(candlaps=laps(self.cand,[82,83,84]))
        self.assertEqual(r.direction, "higher_recorded_median")
        self.assertEqual(r.median_delta_seconds,2.0)

    def test_equal_median(self):
        r=self.evaluate(candlaps=laps(self.cand,[78,81,90]))
        self.assertEqual(r.direction, "equal_recorded_median")
        self.assertEqual(r.median_delta_seconds,0.0)

    def test_sorted_independent(self):
        r=self.evaluate(baselaps=tuple(reversed(self.baselaps)))
        self.assertEqual(r.baseline.median_seconds,81.0)

    def test_frozen_dataclass(self):
        with self.assertRaises(FrozenInstanceError):
            self.evaluate().median_delta_seconds = 42

    def test_contains_source_warning_even_when_comparable(self):
        r=self.evaluate()
        self.assertIn("source_verification_external",r.warning_codes)
        self.assertIn("non_causal_observation",r.warning_codes)
        self.assertIsInstance(r,TrialEvidence)

    def test_block_on_different_car(self):
        _, c, t=fixture(same_car=False)
        r=self.evaluate(cand=c,trial=t,candlaps=laps(c,[79,80,81]))
        self.assertFalse(r.comparison_available)
        self.assertIsNone(r.median_delta_seconds)

    def test_block_on_different_track(self):
        _, c, t=fixture(same_track=False)
        r=self.evaluate(cand=c,trial=t,candlaps=laps(c,[79,80,81]))
        self.assertFalse(r.comparison_available)

    def test_block_on_conditions_not_comparable(self):
        r=self.evaluate(comparable=False)
        self.assertFalse(r.comparison_available)
        self.assertIn("comparison_blocked",r.warning_codes)

    def test_block_on_multiple_changes(self):
        _,c,t=fixture(trial_keys=("FrontARB","RearARB"))
        r=self.evaluate(cand=c,trial=t,candlaps=laps(c,[79,80,81]))
        self.assertFalse(r.comparison_available)

    def test_block_on_unverified_diff(self):
        _,c,t=fixture(verified=False)
        r=self.evaluate(cand=c,trial=t,candlaps=laps(c,[79,80,81]))
        self.assertFalse(r.comparison_available)

    def test_block_on_no_keys(self):
        _,c,t=fixture(trial_keys=())
        self.assertFalse(self.evaluate(cand=c,trial=t,candlaps=laps(c,[79,80,81])).comparison_available)

    def test_block_on_one_complete(self):
        r=self.evaluate(candlaps=laps(self.cand,[80]))
        self.assertFalse(r.comparison_available)
        self.assertIsNone(r.median_delta_percent)

    def test_block_on_no_complete(self):
        r=self.evaluate(candlaps=())
        self.assertFalse(r.comparison_available)
        self.assertEqual(r.candidate.coverage,"no_records")

    def test_partial_laps_not_in_median(self):
        r=self.evaluate(candlaps=laps(self.cand,[79,None,81], statuses=["verified_complete","partial","verified_complete"]))
        self.assertEqual(r.candidate.marked_complete,2)
        self.assertEqual(r.candidate.median_seconds,80)
        self.assertTrue(r.comparison_available)
        self.assertIn("incomplete_lap_coverage",r.warning_codes)

    def test_gaps_warn_no_fabricated_laps(self):
        r=self.evaluate(candlaps=laps(self.cand,[79,80], numbers=[1,4]))
        self.assertEqual(r.candidate.recorded,2)
        self.assertIn("missing_recorded_lap_numbers",r.warning_codes)

    def test_manual_user_decision_untouched(self):
        _,c,t=fixture(decision="keep")
        r=self.evaluate(cand=c,trial=t,candlaps=laps(c,[79,80,81]))
        self.assertEqual(r.trial.decision,"keep")
        self.assertIn("preexisting_user_decision_not_evaluated",r.warning_codes)

    def test_bad_lap_session_rejected(self):
        with self.assertRaises(ValueError):
            self.evaluate(candlaps=self.baselaps)

    def test_mixed_lap_session_rejected(self):
        with self.assertRaises(ValueError):
            self.evaluate(candlaps=(self.candlaps[0],self.baselaps[0]))

    def test_duplicate_lap_number_rejected(self):
        with self.assertRaises(ValueError):
            self.evaluate(candlaps=(self.candlaps[0],self.candlaps[0]))

    def test_unexpected_list_type_rejected(self):
        with self.assertRaises(TypeError):
            self.evaluate(candlaps="bad")

    def test_non_lap_record_rejected(self):
        with self.assertRaises(TypeError):
            self.evaluate(candlaps=[None])

    def test_wrong_trial_type_rejected(self):
        with self.assertRaises(TypeError):
            self.evaluate(trial=None)

    def test_wrong_session_type_rejected(self):
        with self.assertRaises(TypeError):
            self.evaluate(base=None)

    def test_bool_conditions_rejected(self):
        with self.assertRaises(ValueError):
            self.evaluate(comparable="yes")

    def test_trial_must_match_candidate(self):
        self.assertFalse(self.evaluate(trial=SetupTrial(new_id(),self.base.session_id,("FrontARB",),True,"test","test")).comparison_available)

    def test_sessions_must_be_different(self):
        r=self.evaluate(cand=self.base,trial=SetupTrial(new_id(),self.base.session_id,("FrontARB",),True,"test","test"),candlaps=self.baselaps)
        self.assertFalse(r.comparison_available)

    def test_reference_median_is_positive(self):
        r=self.evaluate(baselaps=laps(self.base,[0.001,0.002]),candlaps=laps(self.cand,[0.001,0.002]))
        self.assertTrue(math.isfinite(r.median_delta_percent))

    def test_extreme_valid_lap_times_do_not_emit_infinity(self):
        r=self.evaluate(baselaps=laps(self.base,[5e-324,5e-324]),
                        candlaps=laps(self.cand,[86399.0,86400.0]))
        self.assertTrue(r.comparison_available)
        self.assertIsNone(r.median_delta_percent)
        self.assertTrue(math.isfinite(r.median_delta_seconds))
        self.assertIn("relative_delta_unrepresentable",r.warning_codes)

    def test_result_not_a_keep_recommendation(self):
        r=self.evaluate()
        self.assertFalse(hasattr(r,"recommended_decision"))
        self.assertFalse(hasattr(r,"causal_improvement"))


if __name__ == '__main__':
    unittest.main()

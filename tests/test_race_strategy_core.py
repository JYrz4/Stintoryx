"""Pruebas sintéticas del adaptador independiente destinado a core/.

No prueba Windows/UI, telemetría LMU ni reglas deportivas reales.
"""
import math
import json
import unittest
from dataclasses import asdict, replace
from decimal import Decimal

from stintoryx.strategy.race_strategy import (
    NRGStatus, RaceInputs, MAX_LAPS, estimate_laps_from_duration,
    plan_strategy, what_if,
)
from stintoryx.strategy.race_strategy_scenarios import ConsumptionVariations, compare_scenarios


def basic(**changes):
    return replace(RaceInputs(25, 3.0, 50.0, fuel_reserve_l=5.0), **changes)


class StrategyCoreTests(unittest.TestCase):
    def test_windows_manual_example(self):
        race = basic()
        summary = plan_strategy(race)
        self.assertEqual(summary.max_stint_laps, 15)
        self.assertEqual(summary.options[0].pit_stops, 1)
        self.assertEqual(summary.options[1].pit_stops, 1)
        self.assertEqual(summary.limiting_resources, ('fuel',))

    def test_scenarios_match_user_windows_example(self):
        result = compare_scenarios(
            basic(), variations=ConsumptionVariations(fuel_better_pct=20, fuel_worse_pct=20),
            nrg_status='unknown')
        self.assertEqual([x.fuel_l_per_lap for x in result.scenarios], [2.4, 3.0, 3.6])
        self.assertEqual([x.pit_stops for x in result.scenarios], [1, 1, 2])
        self.assertIn('nrg_unknown_partial', result.notes)

    def test_three_laps_no_pit(self):
        s = plan_strategy(basic(race_laps=3))
        self.assertEqual(s.options[0].pit_stops, 0)
        self.assertEqual(s.max_stint_laps, 15)

    def test_long_first_balanced_both_cover_race(self):
        s = plan_strategy(basic(race_laps=34, fuel_stint_budget_l=20.0))
        self.assertEqual(s.options[0].pit_stops, s.options[1].pit_stops)
        for option in s.options:
            self.assertEqual(sum(st.planned_laps for st in option.stints), 34)
            self.assertFalse(option.stints[-1].pit_after)

    def test_manual_tyre_limit(self):
        s = plan_strategy(basic(tyre_stint_limit_laps=4))
        self.assertEqual(s.max_stint_laps, 4)
        self.assertIn('tyres_manual', s.limiting_resources)

    def test_nrg_can_limit(self):
        s = plan_strategy(basic(nrg_pct_per_lap=20, nrg_stint_budget_pct=100))
        self.assertEqual(s.max_stint_laps, 5)
        self.assertEqual(s.limiting_resources, ('nrg',))
        self.assertIsNotNone(s.min_nrg_pct_sum)

    def test_nrg_status_is_independent_of_display(self):
        self.assertEqual(NRGStatus.__args__, ('confirmed', 'not_applicable', 'unknown'))

    def test_nrg_status_consistency(self):
        with self.assertRaises(ValueError):
            compare_scenarios(basic(), variations=ConsumptionVariations(), nrg_status='confirmed')
        with self.assertRaises(ValueError):
            compare_scenarios(basic(nrg_pct_per_lap=3, nrg_stint_budget_pct=100),
                              variations=ConsumptionVariations(), nrg_status='unknown')

    def test_nrg_known_and_unknown_differ_in_warnings(self):
        x = compare_scenarios(basic(), variations=ConsumptionVariations(), nrg_status='not_applicable')
        y = compare_scenarios(basic(), variations=ConsumptionVariations(), nrg_status='unknown')
        self.assertNotIn('nrg_unknown_partial', x.notes)
        self.assertIn('nrg_unknown_partial', y.notes)

    def test_no_nrg_variation_without_data(self):
        with self.assertRaises(ValueError):
            compare_scenarios(basic(), variations=ConsumptionVariations(nrg_worse_pct=5), nrg_status='unknown')

    def test_stints_with_reserve(self):
        s = plan_strategy(basic())
        for option in s.options:
            for stint in option.stints:
                self.assertLessEqual(stint.required_fuel_l, 50)

    def test_no_outputs_nan_or_inf(self):
        for s in (plan_strategy(basic()), plan_strategy(basic(race_laps=9, fuel_l_per_lap=1e-300, fuel_stint_budget_l=1e308, fuel_reserve_l=0))):
            json.dumps(asdict(s), allow_nan=False)

    def test_regression_extreme_total(self):
        with self.assertRaisesRegex(ValueError, 'min_fuel_l'):
            plan_strategy(RaceInputs(10_000, 1e308, 1e308))

    def test_regression_too_many_duration_laps(self):
        with self.assertRaises(ValueError):
            estimate_laps_from_duration(1e308, 1e-300)

    def test_regression_decimal_underflow(self):
        with self.assertRaises(ValueError):
            plan_strategy(RaceInputs(2, Decimal('1e-500'), 10.0))

    def test_max_laps_bounded(self):
        self.assertLessEqual(plan_strategy(RaceInputs(9, 1e-300, 1e308)).max_stint_laps, MAX_LAPS)

    def test_zero_or_negative_rejected(self):
        for r in (basic(fuel_l_per_lap=0), basic(race_laps=-1), basic(fuel_reserve_l=50)):
            with self.subTest(r=r), self.assertRaises(ValueError):
                plan_strategy(r)

    def test_bad_float_rejected(self):
        for v in (float('inf'), float('nan')):
            with self.subTest(v=v), self.assertRaises(ValueError):
                plan_strategy(basic(fuel_l_per_lap=v))

    def test_scenario_bad_float_rejected(self):
        with self.assertRaises(ValueError):
            compare_scenarios(basic(), variations=ConsumptionVariations(fuel_better_pct=float('nan')), nrg_status='unknown')

    def test_scenario_infeasible_gives_no_false_stops(self):
        result = compare_scenarios(
            basic(race_laps=5, fuel_l_per_lap=9, fuel_stint_budget_l=10, fuel_reserve_l=0),
            variations=ConsumptionVariations(fuel_worse_pct=30), nrg_status='unknown')
        self.assertIsNone(result.scenarios[-1].summary)
        self.assertIsNone(result.scenarios[-1].pit_stops)
        self.assertEqual(result.scenarios[-1].reason, 'scenario_infeasible')

    def test_scenario_overflow_rejected(self):
        with self.assertRaises(ValueError):
            compare_scenarios(RaceInputs(1, 1.7e308, 1.7e308),
                              variations=ConsumptionVariations(fuel_worse_pct=30),
                              nrg_status='unknown')

    def test_scenario_variations_non_destructive(self):
        r = basic()
        compare_scenarios(r, variations=ConsumptionVariations(fuel_better_pct=20), nrg_status='unknown')
        self.assertEqual(r, basic())

    def test_future_ui_sees_codes_not_translated_text(self):
        a = plan_strategy(basic())
        b = compare_scenarios(basic(), variations=ConsumptionVariations(), nrg_status='unknown')
        self.assertTrue(all(' ' not in code for code in a.assumptions))
        self.assertTrue(all(' ' not in code for code in a.limiting_resources))
        self.assertTrue(all(' ' not in code for code in b.notes))

    def test_what_if_is_manual_assumption(self):
        x = what_if(basic(), fuel_saving_pct=20)
        self.assertIn('manual_savings_unverified', x.assumptions)

    def test_duration_estimate(self):
        self.assertEqual(estimate_laps_from_duration(3600, 120, safety_laps=1), 31)

    def test_duration_unrepresentable_magnitudes_rejected(self):
        huge = Decimal('1e1000000')
        for seconds, lap in ((huge, 120), (3600, huge), (huge, huge)):
            with self.subTest(seconds=seconds, lap=lap), self.assertRaises(ValueError):
                estimate_laps_from_duration(seconds, lap)

    def test_duration_underflow_rejected(self):
        tiny = Decimal('1e-500')
        for seconds, lap in ((tiny, 120), (3600, tiny), (tiny, tiny)):
            with self.subTest(seconds=seconds, lap=lap), self.assertRaises(ValueError):
                estimate_laps_from_duration(seconds, lap)

    def test_unknown_consumption_not_inferred(self):
        self.assertNotIn('car', RaceInputs.__dataclass_fields__)
        self.assertNotIn('track', RaceInputs.__dataclass_fields__)


if __name__ == '__main__':
    unittest.main()

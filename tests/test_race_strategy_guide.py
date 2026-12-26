"""STRATEGY-UX-01: planning aids derived from the existing engine (SYNTHETIC manual inputs)."""
from __future__ import annotations

from itertools import product

import pytest

from stintoryx.strategy import race_strategy_guide as guide
from stintoryx.strategy.race_strategy import RaceInputs, plan_strategy


def race(**kw) -> RaceInputs:
    values = dict(race_laps=25, fuel_l_per_lap=3.0, fuel_stint_budget_l=50.0, fuel_reserve_l=5.0)
    values.update(kw)
    return RaceInputs(**values)


def _feasible(total, limit, stops):
    """Brute force: every assignment of stop laps that keeps each stint within the limit."""
    plans = []
    for laps in product(range(1, total), repeat=stops):
        cuts = (0, *laps, total)
        if all(a < b for a, b in zip(cuts, cuts[1:])) and all(b - a <= limit for a, b in zip(cuts, cuts[1:])):
            plans.append(laps)
    return plans


@pytest.mark.parametrize('total, limit', [(25, 15), (40, 15), (30, 10), (31, 10), (12, 5), (7, 7), (9, 2)])
def test_pit_windows_are_exactly_the_feasible_range_of_each_stop(total, limit):
    stops = (total + limit - 1) // limit - 1
    windows = guide.pit_windows(total, limit, stops)
    assert len(windows) == stops
    plans = _feasible(total, limit, stops)
    assert plans, 'the engine minimum must be feasible'
    for window in windows:
        laps = [plan[window.stop - 1] for plan in plans]
        assert (window.earliest_lap, window.latest_lap) == (min(laps), max(laps))


def test_pit_windows_match_the_engine_plan_and_reject_impossible_stop_counts():
    summary = plan_strategy(race(race_laps=40))
    windows = guide.pit_windows(summary.total_budgeted_laps, summary.max_stint_laps,
                                summary.options[0].pit_stops)
    for option in summary.options:      # both engine distributions pit inside the windows
        for window, stint in zip(windows, option.stints):
            assert window.earliest_lap <= stint.budgeted_lap_end <= window.latest_lap
    assert guide.pit_windows(10, 20, 0) == ()
    with pytest.raises(ValueError):
        guide.pit_windows(40, 10, 1)    # fewer stops than the limit allows


def test_fuel_steps_add_up_to_the_fuel_needed():
    r = race(race_laps=40, safety_laps=2)
    summary = plan_strategy(r)
    for option in summary.options:
        steps = guide.fuel_steps(r, option)
        assert steps[0].added_l is None
        assert steps[0].load_l == pytest.approx(option.stints[0].required_fuel_l)
        loaded = steps[0].load_l + sum(s.added_l for s in steps[1:])
        assert loaded == pytest.approx(guide.total_fuel_needed_l(r, summary.total_budgeted_laps))
        assert all(s.load_l <= r.fuel_stint_budget_l + 1e-9 for s in steps)
    assert guide.total_fuel_needed_l(r, 42) == pytest.approx(42 * 3.0 + 5.0)


def test_resource_ranges_use_the_engine_rounding_and_report_each_limit():
    r = race(nrg_pct_per_lap=7.0, nrg_stint_budget_pct=100.0, tyre_stint_limit_laps=20)
    ranges = dict((x.resource, x.laps_per_stint) for x in guide.resource_ranges(r))
    assert ranges == {'fuel': 15, 'nrg': 14, 'tyres_manual': 20}   # floor(45/3), floor(100/7)
    assert plan_strategy(r).max_stint_laps == min(ranges.values())
    assert [x.resource for x in guide.resource_ranges(race())] == ['fuel']


def test_tyre_changes_double_stint_when_the_manual_limit_allows():
    r = race(race_laps=60, fuel_stint_budget_l=35.0, tyre_stint_limit_laps=20)   # 10-lap fuel stints
    option = plan_strategy(r).options[0]
    assert [s.planned_laps for s in option.stints] == [10] * 6
    assert guide.tyre_changes(option, 20) == (2, 4)    # new tyres every second stop
    assert guide.tyre_changes(option, None) == ()
    assert guide.tyre_changes(option, 10) == (1, 2, 3, 4, 5)


def test_guide_warnings_are_plain_input_cautions():
    summary = plan_strategy(race(race_laps=31, fuel_reserve_l=0.0, fuel_stint_budget_l=30.0))
    long_first = summary.options[0]
    assert [s.planned_laps for s in long_first.stints] == [10, 10, 10, 1]
    codes = guide.guide_warnings(race(race_laps=31, fuel_reserve_l=0.0, fuel_stint_budget_l=30.0),
                                 long_first, summary.max_stint_laps)
    assert codes == ('no_fuel_reserve', 'no_extra_laps', 'short_last_stint')
    balanced = summary.options[1]
    assert 'short_last_stint' not in guide.guide_warnings(race(safety_laps=1), balanced, summary.max_stint_laps)
    assert guide.guide_warnings(race(safety_laps=1), plan_strategy(race(safety_laps=1)).options[0], 15) == ()

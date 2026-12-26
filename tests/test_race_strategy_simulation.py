"""STRATEGY-UX-03: race time simulation (synthetic manual parameters)."""
from __future__ import annotations

import pytest

from stintoryx.strategy.race_strategy import RaceInputs, plan_strategy
from stintoryx.strategy.race_strategy_simulation import CHECK_FAIL, CHECK_NA, CHECK_OK, CHECK_WARN, SimParams, simulate

RACE = RaceInputs(race_laps=40, fuel_l_per_lap=2.5, fuel_stint_budget_l=55.0, fuel_reserve_l=2.5)  # 21 laps/stint
PARAMS = SimParams(base_lap_s=100.0, pit_lane_loss_s=20.0, refuel_l_per_s=2.0, tyre_change_s=25.0,
                   tyre_deg_s_per_lap=0.1, fuel_effect_s_per_l=0.03)


def brute(race, stints, changes, p):
    """Lap-by-lap reference of the documented model."""
    total, age, timed = 0.0, 0, race.race_laps
    for index, laps in enumerate(stints, 1):
        fuel = laps * race.fuel_l_per_lap + race.fuel_reserve_l
        for _ in range(laps):
            if timed:
                total += p.base_lap_s + p.tyre_deg_s_per_lap * age + p.fuel_effect_s_per_l * fuel
                timed -= 1
            age += 1
            fuel -= race.fuel_l_per_lap
        if index < len(stints):
            refuel = stints[index] * race.fuel_l_per_lap / p.refuel_l_per_s
            tyres = p.tyre_change_s if index in changes else 0.0
            total += p.pit_lane_loss_s + (max(refuel, tyres) if p.simultaneous_service else refuel + tyres)
            if index in changes:
                age = 0
    return total


@pytest.mark.parametrize("stints, changes, simultaneous", [
    ((20, 20), {1}, True), ((20, 20), (), True), ((20, 20), {1}, False), ((14, 13, 13), {2}, True),
])
def test_closed_form_matches_lap_by_lap_model(stints, changes, simultaneous):
    p = SimParams(**{**PARAMS.__dict__, "simultaneous_service": simultaneous})
    result = simulate(RACE, 21, stints, changes, p)
    assert result.total_s == pytest.approx(brute(RACE, stints, changes, p))
    assert result.total_s == pytest.approx(result.drive_s + result.pit_s)
    assert result.viable


def test_stop_service_times_and_fuel():
    result = simulate(RACE, 21, (20, 20), {1}, PARAMS)
    stop = result.stops[0]
    assert (stop.refuel_l, stop.refuel_s, stop.tyre_s) == (50.0, 25.0, 25.0)
    assert stop.service_s == 25.0 and stop.total_s == 45.0             # simultaneous: longer one
    seq = simulate(RACE, 21, (20, 20), {1}, SimParams(**{**PARAMS.__dict__, "simultaneous_service": False}))
    assert seq.stops[0].total_s == 70.0                                 # 20 + 25 + 25
    assert result.fuel_l == pytest.approx(40 * 2.5 + 2.5)               # same as the UX-01 fuel needed
    assert result.tyre_sets == 2
    s1, s2 = result.stints
    assert (s1.tyre_age_start, s2.tyre_age_start) == (0, 0)
    assert s1.first_lap_s == pytest.approx(100 + 0.03 * 52.5)
    assert s1.last_lap_s == pytest.approx(100 + 0.1 * 19 + 0.03 * (52.5 - 19 * 2.5))


def test_margin_laps_are_fuelled_but_not_timed():
    race = RaceInputs(race_laps=40, fuel_l_per_lap=2.5, fuel_stint_budget_l=55.0, fuel_reserve_l=2.5, safety_laps=2)
    result = simulate(race, 21, (21, 21), {1}, PARAMS)
    assert [s.timed_laps for s in result.stints] == [21, 19]
    assert "sim_margin_not_timed" in result.warnings
    assert result.total_s == pytest.approx(brute(race, (21, 21), {1}, PARAMS))


def test_viability_checks():
    limited = RaceInputs(**{**RACE.__dict__, "tyre_stint_limit_laps": 30})
    keep = simulate(limited, 21, (20, 20), (), PARAMS)                   # 40 laps on one set > 30
    assert dict(keep.checks)["tyres"] == CHECK_FAIL and keep.failed() == ("tyres",)
    assert dict(simulate(RACE, 21, (20, 20), (), PARAMS).checks)["tyres"] == CHECK_NA
    too_long = simulate(RACE, 19, (20, 20), {1}, PARAMS)
    assert dict(too_long.checks)["stint_laps"] == CHECK_FAIL
    timed = SimParams(**{**PARAMS.__dict__, "max_stint_s": 1900.0})
    assert dict(simulate(RACE, 21, (20, 20), {1}, timed).checks)["stint_time"] == CHECK_FAIL
    over_tank = RaceInputs(**{**RACE.__dict__, "fuel_stint_budget_l": 50.0})
    assert dict(simulate(over_tank, 21, (20, 20), {1}, PARAMS).checks)["fuel"] == CHECK_FAIL


def test_duration_race_reports_lost_laps_instead_of_failing():
    clock = SimParams(**{**PARAMS.__dict__, "race_duration_s": 4000.0})
    result = simulate(RACE, 21, (20, 20), {1}, clock)
    assert dict(result.checks)["duration"] == CHECK_WARN and result.viable
    assert result.duration_excess_s == pytest.approx(result.total_s - result.stints[-1].last_lap_s - 4000.0)
    roomy = SimParams(**{**PARAMS.__dict__, "race_duration_s": 10_000.0})
    assert dict(simulate(RACE, 21, (20, 20), {1}, roomy).checks)["duration"] == CHECK_OK


def test_engine_plan_simulates_and_bad_inputs_are_rejected():
    summary = plan_strategy(RACE)
    option = summary.options[0]
    result = simulate(RACE, summary.max_stint_laps, tuple(s.planned_laps for s in option.stints), {1}, PARAMS)
    assert result.viable and len(result.stops) == option.pit_stops
    for bad in ((20, 19), (40, 0), ()):
        with pytest.raises(ValueError):
            simulate(RACE, 21, bad, (), PARAMS)
    with pytest.raises(ValueError):
        simulate(RACE, 21, (20, 20), {2}, PARAMS)                       # no stop 2 in a 1-stop plan
    for field, value in (("base_lap_s", 0.0), ("refuel_l_per_s", 0.0), ("pit_lane_loss_s", -1.0),
                         ("tyre_deg_s_per_lap", float("nan")), ("max_stint_s", 0.0)):
        with pytest.raises(ValueError):
            simulate(RACE, 21, (20, 20), (), SimParams(**{**PARAMS.__dict__, field: value}))


# -- STRATEGY-RELIABILITY-02 (BUG-HUNT-01 regressions, initial regression investigation) --------
def test_bh002_no_timed_stop_after_the_finish_for_margin_only_laps():
    race = RaceInputs(20, 2, 40, safety_laps=1)
    summary = plan_strategy(race)
    option = next(o for o in summary.options if o.name == "long_first")
    result = simulate(race, summary.max_stint_laps, tuple(s.planned_laps for s in option.stints), (),
                      SimParams(100, 20, 2, 25))
    assert [s.timed_laps for s in result.stints] == [20, 0]
    assert result.stops == () and result.pit_s == 0 and result.total_s == 2000
    assert result.fuel_l == 21 * 2                                   # the margin stays budgeted
    assert "sim_margin_not_timed" in result.warnings


def test_bh001_overflowing_results_are_rejected_not_viable():
    with pytest.raises(ValueError, match="unrepresentable_result"):
        simulate(RACE, 21, (20, 20), (), SimParams(**{**PARAMS.__dict__, "refuel_l_per_s": 1e-308}))

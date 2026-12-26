"""STRATEGY-UX-04: bounded deterministic optimisation (synthetic manual parameters)."""
from __future__ import annotations

import time
from dataclasses import replace

import pytest

from stintoryx.strategy.race_strategy import RaceInputs, plan_strategy
from stintoryx.strategy import race_strategy_optimizer as opt
from stintoryx.strategy.race_strategy_simulation import SimParams, simulate

RACE = RaceInputs(race_laps=60, fuel_l_per_lap=2.5, fuel_stint_budget_l=55.0, fuel_reserve_l=2.5)   # 21 laps/stint
PARAMS = SimParams(base_lap_s=100.0, pit_lane_loss_s=20.0, refuel_l_per_s=2.0, tyre_change_s=25.0,
                   tyre_deg_s_per_lap=0.1)


def test_best_is_the_minimum_of_every_bounded_candidate():
    result = opt.optimize(RACE, PARAMS)
    assert result.best is not None and result.evaluated == len(result.ranked) + sum(n for _, n in result.discarded)
    totals = [c.result.total_s for c in result.ranked]
    assert totals == sorted(totals)
    # brute force over the same space: every split/policy the optimiser may build
    summary = plan_strategy(RACE)
    best = min(simulate(RACE, summary.max_stint_laps, laps, opt._changes(len(laps) - 1, k), PARAMS).total_s
               for n in range(3, 3 + opt.EXTRA_STINTS + 1) for d in opt.DISTRIBUTIONS
               for laps in [opt._split(60, n, summary.max_stint_laps, d)] if laps and (d == "balanced" or n == 3)
               for k in opt.TYRE_POLICIES)
    assert result.best.result.total_s == pytest.approx(best)
    assert all(c.result.viable for c in result.ranked)


def test_trade_off_follows_degradation_and_pit_loss():
    no_wear = opt.optimize(RACE, replace(PARAMS, tyre_deg_s_per_lap=0.0)).best
    assert (no_wear.stops, no_wear.tyre_every) == (2, None)          # minimum stops, no tyre time
    heavy = opt.optimize(RACE, replace(PARAMS, tyre_deg_s_per_lap=2.0, pit_lane_loss_s=5.0)).best
    assert heavy.stops > 2 and heavy.tyre_every == 1                 # wear makes extra stops pay
    assert heavy.result.total_s < opt.optimize(RACE, replace(PARAMS, tyre_deg_s_per_lap=2.0,
                                                             pit_lane_loss_s=5.0)).ranked[-1].result.total_s


def test_constraints_discard_candidates():
    limited = replace(RACE, tyre_stint_limit_laps=21)
    result = opt.optimize(limited, PARAMS)
    assert dict(result.discarded).get("tyres", 0) > 0
    for c in result.ranked:                                           # no tyre run beyond the manual limit
        runs, run = [], 0
        for index, laps in enumerate(c.stint_laps, 1):
            run += laps
            if index in c.tyre_changes or index == len(c.stint_laps):
                runs.append(run)
                run = 0
        assert max(runs) <= 21
    assert any(c.tyre_every == 2 for c in result.ranked)             # 10-lap stints may double-stint
    timed = opt.optimize(RACE, replace(PARAMS, max_stint_s=1900.0))   # 19 laps of 100 s
    assert all(max(s.drive_s for s in c.result.stints) <= 1900.0 for c in timed.ranked)
    assert dict(timed.discarded).get("stint_time", 0) > 0


def test_deterministic_and_bounded():
    a, b = opt.optimize(RACE, PARAMS), opt.optimize(RACE, PARAMS)
    assert [c.key for c in a.ranked] == [c.key for c in b.ranked]
    assert a.evaluated <= (opt.EXTRA_STINTS + 2) * len(opt.TYRE_POLICIES)
    huge = RaceInputs(race_laps=9000, fuel_l_per_lap=2.5, fuel_stint_budget_l=55.0, fuel_reserve_l=2.5)
    assert opt.optimize(huge, PARAMS).skipped_reason == "too_many_stints"
    big = RaceInputs(race_laps=6000, fuel_l_per_lap=2.5, fuel_stint_budget_l=55.0, fuel_reserve_l=2.5)  # 286 stints
    start = time.perf_counter()
    base = opt.optimize(big, PARAMS)
    opt.sensitivity(big, PARAMS, base)
    assert time.perf_counter() - start < 3.0                        # worst case of the UI click


def test_sensitivity_rows_and_choice_stability():
    base = opt.optimize(RACE, PARAMS)
    rows = opt.sensitivity(RACE, PARAMS, base)
    assert [(r.parameter, r.change_pct) for r in rows] == [
        ("fuel", -5.0), ("fuel", 5.0), ("pace", -1.0), ("pace", 1.0),
        ("degradation", -50.0), ("degradation", 50.0), ("pit_loss", -20.0), ("pit_loss", 20.0)]
    pace = {r.change_pct: r for r in rows if r.parameter == "pace"}
    assert pace[1.0].same_choice and pace[1.0].delta_s == pytest.approx(60 * 1.0)   # 60 laps × 1 s
    assert all((r.delta_s is None) == (r.best is None) for r in rows)
    tight = RaceInputs(race_laps=60, fuel_l_per_lap=2.6, fuel_stint_budget_l=2.62)   # one lap per stint
    assert opt.sensitivity(tight, PARAMS, opt.optimize(tight, PARAMS))[1].best is None  # +5 %: no full lap

"""STRATEGY-UX-03: race time simulation for a stint plan (no Qt, no telemetry).

Every time here is an ESTIMATE built from explicit manual parameters; nothing is
measured. Lap model, per lap of a stint (tyre age `a` laps, fuel on board `f` L):

    lap_s = base_lap_s + tyre_deg_s_per_lap * a + fuel_effect_s_per_l * f

Stint times use the closed form of that sum, so long races cost O(stints).
A pit stop costs `pit_lane_loss_s` (pit-lane drive versus a racing lap) plus the
stationary service: refuel time (litres / flow) and tyre change, done at the same
time (the longer one counts) or one after the other.
Margin laps (formation + extra) are fuel only: they are budgeted, never timed.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from stintoryx.strategy.race_strategy import RaceInputs

CHECK_OK, CHECK_FAIL, CHECK_WARN, CHECK_NA = "ok", "fail", "warn", "na"
_EPS = 1e-9


@dataclass(frozen=True)
class SimParams:
    base_lap_s: float                 # race pace on fresh tyres, empty-tank reference
    pit_lane_loss_s: float            # extra time of driving through the pit lane
    refuel_l_per_s: float             # refuel flow
    tyre_change_s: float              # stationary time of a tyre change
    simultaneous_service: bool = True
    tyre_deg_s_per_lap: float = 0.0   # added per lap of tyre age
    fuel_effect_s_per_l: float = 0.0  # added per litre on board
    max_stint_s: float | None = None  # optional driving-time limit per stint
    race_duration_s: float | None = None  # timed races: the clock to compare against

    def validated(self) -> "SimParams":
        for name in ("base_lap_s", "refuel_l_per_s"):
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(name)
        for name in ("pit_lane_loss_s", "tyre_change_s", "tyre_deg_s_per_lap", "fuel_effect_s_per_l"):
            value = getattr(self, name)
            if not math.isfinite(value) or value < 0:
                raise ValueError(name)
        for name in ("max_stint_s", "race_duration_s"):
            value = getattr(self, name)
            if value is not None and (not math.isfinite(value) or value <= 0):
                raise ValueError(name)
        return self


@dataclass(frozen=True)
class StintSim:
    stint: int
    laps: int                 # budgeted laps (fuel)
    timed_laps: int           # laps that count for time
    tyre_age_start: int
    tyre_age_end: int
    fuel_load_l: float
    drive_s: float
    first_lap_s: float | None
    last_lap_s: float | None


@dataclass(frozen=True)
class StopSim:
    stop: int                 # after stint `stop`
    refuel_l: float
    refuel_s: float
    tyres_changed: bool
    tyre_s: float
    service_s: float
    total_s: float            # pit lane loss + service


@dataclass(frozen=True)
class SimResult:
    stints: tuple[StintSim, ...]
    stops: tuple[StopSim, ...]
    drive_s: float
    pit_s: float
    total_s: float
    fuel_l: float
    tyre_sets: int
    checks: tuple[tuple[str, str], ...]   # (code, CHECK_*)
    duration_excess_s: float = 0.0
    warnings: tuple[str, ...] = ()

    @property
    def viable(self) -> bool:
        return all(status != CHECK_FAIL for _, status in self.checks)

    def failed(self) -> tuple[str, ...]:
        return tuple(code for code, status in self.checks if status == CHECK_FAIL)


def _lap_time(params: SimParams, age: int, fuel_l: float) -> float:
    return params.base_lap_s + params.tyre_deg_s_per_lap * age + params.fuel_effect_s_per_l * fuel_l


def simulate(race: RaceInputs, max_stint_laps: int, stint_laps: tuple[int, ...],
             tyre_changes: tuple[int, ...] | frozenset[int], params: SimParams) -> SimResult:
    """Time one plan: `stint_laps` must cover the budgeted laps; `tyre_changes` are stop numbers."""
    params.validated()
    if not stint_laps or any(n < 1 for n in stint_laps):
        raise ValueError("stint_laps")
    margin = race.formation_laps + race.safety_laps
    if sum(stint_laps) != race.race_laps + margin:
        raise ValueError("stint_laps")
    changes = frozenset(tyre_changes)
    if not changes <= set(range(1, len(stint_laps))):
        raise ValueError("tyre_changes")
    rate, reserve = race.fuel_l_per_lap, race.fuel_reserve_l
    timed_left = race.race_laps
    age = 0
    stints, stops = [], []
    tyre_runs, run = [], 0
    for index, laps in enumerate(stint_laps, 1):
        load = laps * rate + reserve
        m = min(laps, timed_left)
        timed_left -= m
        # sum over i < m of base + deg*(age+i) + fe*(load - i*rate)
        tri = m * (m - 1) / 2
        drive = (m * params.base_lap_s + params.tyre_deg_s_per_lap * (m * age + tri)
                 + params.fuel_effect_s_per_l * (m * load - rate * tri))
        stints.append(StintSim(
            index, laps, m, age, age + laps, load, drive,
            _lap_time(params, age, load) if m else None,
            _lap_time(params, age + m - 1, load - (m - 1) * rate) if m else None,
        ))
        age += laps
        run += laps
        # BH-002: margin-only stints (fuel equivalents) after the finish get no timed stop.
        if index < len(stint_laps) and timed_left > 0:
            changed = index in changes
            refuel_l = stint_laps[index] * rate       # arrives with the reserve, leaves with the next load
            refuel_s = refuel_l / params.refuel_l_per_s
            tyre_s = params.tyre_change_s if changed else 0.0
            service = max(refuel_s, tyre_s) if params.simultaneous_service else refuel_s + tyre_s
            stops.append(StopSim(index, refuel_l, refuel_s, changed, tyre_s, service,
                                 params.pit_lane_loss_s + service))
            if changed:
                tyre_runs.append(run)
                run, age = 0, 0
    tyre_runs.append(run)

    drive_s = sum(s.drive_s for s in stints)
    pit_s = sum(s.total_s for s in stops)
    total_s = drive_s + pit_s
    fuel_l = sum(stint_laps) * rate + reserve       # whole budget, margin included, stop or not
    # BH-001: finite inputs can still overflow (e.g. a near-zero refuel flow): never a viable plan.
    if not all(math.isfinite(v) for v in (total_s, fuel_l, *(s.total_s for s in stops),
                                          *(s.drive_s for s in stints))):
        raise ValueError("unrepresentable_result")
    limit = race.tyre_stint_limit_laps
    checks = [
        ("fuel", CHECK_OK if all(s.fuel_load_l <= race.fuel_stint_budget_l + _EPS for s in stints) else CHECK_FAIL),
        ("stint_laps", CHECK_OK if max(stint_laps) <= max_stint_laps else CHECK_FAIL),
        ("tyres", CHECK_NA if limit is None else CHECK_OK if max(tyre_runs) <= limit else CHECK_FAIL),
        ("stint_time", CHECK_NA if params.max_stint_s is None
         else CHECK_OK if all(s.drive_s <= params.max_stint_s + _EPS for s in stints) else CHECK_FAIL),
    ]
    excess = 0.0
    if params.race_duration_s is None:
        checks.append(("duration", CHECK_NA))
    else:
        # A timed race ends at the first line crossing after the clock: the last lap must START
        # before the clock runs out, otherwise fewer laps are completed than planned.
        last_lap = next(s.last_lap_s for s in reversed(stints) if s.last_lap_s is not None)
        excess = max(0.0, total_s - last_lap - params.race_duration_s)
        checks.append(("duration", CHECK_WARN if excess > 0 else CHECK_OK))
    warnings = []
    if params.tyre_deg_s_per_lap == 0:
        warnings.append("sim_no_degradation")
    if stops and params.pit_lane_loss_s == 0:
        warnings.append("sim_no_pit_loss")
    if margin:
        warnings.append("sim_margin_not_timed")
    return SimResult(tuple(stints), tuple(stops), drive_s, pit_s, total_s, fuel_l,
                     sum(s.tyres_changed for s in stops) + 1, tuple(checks), excess, tuple(warnings))

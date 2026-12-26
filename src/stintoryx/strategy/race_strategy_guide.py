"""STRATEGY-UX-01: planning aids derived from the existing engine (stintoryx.strategy.race_strategy).

Nothing here adds physics, pace, pit-loss or tyre-wear models. Every figure is a
deterministic consequence of the user's manual inputs and of the engine's own
stint plan: pit windows, the fuel to load at the start and to add at each stop,
the laps each resource allows per stint, and tyre changes for a MANUAL tyre limit.
Codes are stable and language-neutral; the UI translates them.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from .race_strategy import RaceInputs, StrategyOption, _decimal, _finite_float, _whole_laps


@dataclass(frozen=True)
class PitWindow:
    """Stop `stop` can happen at the end of any lap in [earliest_lap, latest_lap].

    The bounds keep the minimum number of stops: before `earliest_lap` the remaining
    stints could not cover the race; after `latest_lap` a stint would exceed the
    per-stint limit. Each stint must still stay within `max_stint_laps` of the previous stop.
    """
    stop: int
    earliest_lap: int
    latest_lap: int


@dataclass(frozen=True)
class ResourceRange:
    resource: str          # 'fuel' | 'nrg' | 'tyres_manual' (same codes as the engine)
    laps_per_stint: int


@dataclass(frozen=True)
class FuelStep:
    stint: int
    load_l: float          # fuel on board when the stint starts (laps x rate + reserve)
    added_l: float | None  # fuel to add at the stop before this stint; None for the start


def pit_windows(total_laps: int, max_stint_laps: int, pit_stops: int) -> tuple[PitWindow, ...]:
    if total_laps < 1 or max_stint_laps < 1 or pit_stops < 0:
        raise ValueError("pit_windows: invalid plan")
    stints = pit_stops + 1
    windows = []
    for stop in range(1, stints):
        earliest = max(stop, total_laps - (stints - stop) * max_stint_laps)
        latest = min(stop * max_stint_laps, total_laps - (stints - stop))
        if earliest > latest:  # only possible if pit_stops is not the engine's minimum
            raise ValueError("pit_windows: stop count is not feasible for this stint limit")
        windows.append(PitWindow(stop, earliest, latest))
    return tuple(windows)


def resource_ranges(race: RaceInputs) -> tuple[ResourceRange, ...]:
    """Laps per stint each resource allows, with the engine's own rounding (whole laps)."""
    race.validated()
    ranges = [ResourceRange("fuel", _whole_laps(
        _decimal("fuel_stint_budget_l", race.fuel_stint_budget_l) - _decimal("fuel_reserve_l", race.fuel_reserve_l),
        _decimal("fuel_l_per_lap", race.fuel_l_per_lap)))]
    if race.nrg_pct_per_lap is not None:
        ranges.append(ResourceRange("nrg", _whole_laps(
            _decimal("nrg_stint_budget_pct", race.nrg_stint_budget_pct) - _decimal("nrg_reserve_pct", race.nrg_reserve_pct),
            _decimal("nrg_pct_per_lap", race.nrg_pct_per_lap))))
    if race.tyre_stint_limit_laps is not None:
        ranges.append(ResourceRange("tyres_manual", race.tyre_stint_limit_laps))
    return tuple(ranges)


def fuel_steps(race: RaceInputs, option: StrategyOption) -> tuple[FuelStep, ...]:
    """Start load and refuel per stop, assuming each stint is driven as planned.

    A stint arrives at its stop with the planned reserve still on board, so the fuel
    to add equals the next stint's consumption (laps x rate).
    """
    rate = _decimal("fuel_l_per_lap", race.fuel_l_per_lap)
    reserve = _decimal("fuel_reserve_l", race.fuel_reserve_l)
    steps = []
    for stint in option.stints:
        burn = rate * Decimal(stint.planned_laps)
        steps.append(FuelStep(
            stint=stint.number,
            load_l=_finite_float("load_l", burn + reserve),
            added_l=None if stint.number == 1 else _finite_float("added_l", burn),
        ))
    return tuple(steps)


def total_fuel_needed_l(race: RaceInputs, total_laps: int) -> float:
    """Consumption for every budgeted lap plus the reserve kept until the finish."""
    return _finite_float("total_fuel_needed_l", _decimal("fuel_l_per_lap", race.fuel_l_per_lap) * total_laps
                         + _decimal("fuel_reserve_l", race.fuel_reserve_l))


def tyre_changes(option: StrategyOption, tyre_limit_laps: int | None) -> tuple[int, ...]:
    """Stops where a MANUAL tyre limit forces new tyres; double stints when they fit.

    Greedy and deterministic: keep the tyres while the next stint still fits in the
    limit. This is not a wear model; without a limit nothing is suggested.
    """
    if tyre_limit_laps is None:
        return ()
    changes, age = [], 0
    for stint in option.stints:
        if stint.planned_laps > tyre_limit_laps:
            raise ValueError("tyre_changes: a stint exceeds the manual tyre limit")
        if age and age + stint.planned_laps > tyre_limit_laps:
            changes.append(stint.number - 1)  # change at the stop before this stint
            age = 0
        age += stint.planned_laps
    return tuple(changes)


def guide_warnings(race: RaceInputs, option: StrategyOption, max_stint_laps: int) -> tuple[str, ...]:
    """Plain planning cautions derived from the inputs; never a recommendation of pace."""
    codes = []
    if _decimal("fuel_reserve_l", race.fuel_reserve_l) == 0:
        codes.append("no_fuel_reserve")
    if race.safety_laps == 0:
        codes.append("no_extra_laps")
    last = option.stints[-1].planned_laps
    if option.pit_stops and option.name == "long_first" and last * 4 < max_stint_laps:
        codes.append("short_last_stint")
    return tuple(codes)

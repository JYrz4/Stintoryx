"""STRATEGY-UX-04: bounded, deterministic search of alternative strategies (no Qt).

Candidates, for the engine's minimum number of stints and up to EXTRA_STINTS more:
  * distribution: "balanced" (every stint count) and "long_first" (engine minimum only;
    with more stints a full-length-first split only adds 1-lap stints);
  * tyre policy: change every 1, 2 or 3 stops, or never.
Each candidate is timed with stintoryx.strategy.race_strategy_simulation and must pass its checks.
Ranking key: (estimated total time, stops, distribution, tyre policy) — fully
deterministic. At most (EXTRA_STINTS + 2) * 4 simulations per run, each O(stints).
"""
from __future__ import annotations

from dataclasses import dataclass, replace

from stintoryx.strategy.race_strategy import RaceInputs, plan_strategy
from stintoryx.strategy.race_strategy_simulation import SimParams, SimResult, simulate

EXTRA_STINTS = 4
TYRE_POLICIES = (1, 2, 3, None)          # change every k stops; None = never
DISTRIBUTIONS = ("balanced", "long_first")
MAX_OPT_STINTS = 300                     # beyond this the search is skipped (UI stays responsive)


@dataclass(frozen=True)
class Candidate:
    distribution: str
    tyre_every: int | None
    stint_laps: tuple[int, ...]
    tyre_changes: tuple[int, ...]
    result: SimResult

    @property
    def stops(self) -> int:
        return len(self.stint_laps) - 1

    @property
    def key(self) -> tuple:
        return (self.stops, self.distribution, self.tyre_every)


@dataclass(frozen=True)
class Optimization:
    ranked: tuple[Candidate, ...]            # viable, best first
    discarded: tuple[tuple[str, int], ...]   # (failed check, count)
    evaluated: int
    skipped_reason: str | None = None

    @property
    def best(self) -> Candidate | None:
        return self.ranked[0] if self.ranked else None


def _split(total: int, stints: int, cap: int, distribution: str) -> tuple[int, ...] | None:
    if stints < 1 or stints > total or stints * cap < total:
        return None
    if distribution == "long_first":
        last = total - cap * (stints - 1)
        return (cap,) * (stints - 1) + (last,) if last >= 1 else None
    base, extra = divmod(total, stints)
    return tuple(base + (1 if i < extra else 0) for i in range(stints))


def _changes(stops: int, every: int | None) -> tuple[int, ...]:
    return () if every is None else tuple(s for s in range(1, stops + 1) if s % every == 0)


def optimize(race: RaceInputs, params: SimParams) -> Optimization:
    summary = plan_strategy(race)                     # same limits as the plan shown
    total, cap = summary.total_budgeted_laps, summary.max_stint_laps
    minimum = summary.options[0].pit_stops + 1
    if minimum > MAX_OPT_STINTS:
        return Optimization((), (), 0, "too_many_stints")
    seen, viable, discarded = set(), [], {}
    for stints in range(minimum, min(total, minimum + EXTRA_STINTS) + 1):
        for distribution in DISTRIBUTIONS:
            if distribution == "long_first" and stints != minimum:
                continue
            laps = _split(total, stints, cap, distribution)
            if laps is None:
                continue
            for every in TYRE_POLICIES:
                changes = _changes(stints - 1, every)
                if every is not None and not changes:  # "every 3" with 2 stops is "never": label it so
                    continue
                if (laps, changes) in seen:
                    continue
                seen.add((laps, changes))
                result = simulate(race, cap, laps, changes, params)
                if result.viable:
                    viable.append(Candidate(distribution, every, laps, changes, result))
                else:
                    for code in result.failed():
                        discarded[code] = discarded.get(code, 0) + 1
    order = {name: i for i, name in enumerate(DISTRIBUTIONS)}
    policy = {k: i for i, k in enumerate(TYRE_POLICIES)}
    viable.sort(key=lambda c: (round(c.result.total_s, 6), c.stops, order[c.distribution], policy[c.tyre_every]))
    return Optimization(tuple(viable), tuple(sorted(discarded.items())), len(seen))


@dataclass(frozen=True)
class Sensitivity:
    parameter: str          # fuel, pace, degradation, pit_loss
    change_pct: float
    best: Candidate | None  # best strategy under the changed parameter
    delta_s: float | None   # its total minus the base best total
    same_choice: bool


SENSITIVITY_STEPS = (("fuel", 5.0), ("pace", 1.0), ("degradation", 50.0), ("pit_loss", 20.0))


def sensitivity(race: RaceInputs, params: SimParams, base: Optimization) -> tuple[Sensitivity, ...]:
    """Re-optimise with each parameter moved -x % and +x %: does the best choice survive?"""
    rows = []
    for parameter, pct in SENSITIVITY_STEPS:
        for sign in (-1, 1):
            factor = 1 + sign * pct / 100
            r, p = race, params
            if parameter == "fuel":
                r = replace(race, fuel_l_per_lap=race.fuel_l_per_lap * factor)
            elif parameter == "pace":
                p = replace(params, base_lap_s=params.base_lap_s * factor)
            elif parameter == "degradation":
                p = replace(params, tyre_deg_s_per_lap=params.tyre_deg_s_per_lap * factor)
            else:
                p = replace(params, pit_lane_loss_s=params.pit_lane_loss_s * factor)
            try:
                best = optimize(r, p).best
            except (ValueError, ArithmeticError):     # e.g. the new consumption allows no full lap
                best = None
            base_best = base.best
            rows.append(Sensitivity(
                parameter, sign * pct, best,
                None if best is None or base_best is None else best.result.total_s - base_best.result.total_s,
                best is not None and base_best is not None and best.key == base_best.key))
    return tuple(rows)

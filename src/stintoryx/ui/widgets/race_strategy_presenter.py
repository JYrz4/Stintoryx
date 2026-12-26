"""Fase 2B / Stintoryx: adaptador de formulario a motor de estrategia.

Sin Qt, disco, red ni telemetría. Diseñado para probarse sin abrir la GUI.
El motor 2A existente es la única fuente de cálculos; aquí no se calculan
paradas, consumo ni reparto deportivo. Cadenas UI: solo claves de i18n.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import math
from typing import Mapping

from stintoryx.strategy.race_strategy import (
    MAX_LAPS, RaceInputs, estimate_laps_from_duration, plan_strategy,
)
from stintoryx.strategy.race_strategy_scenarios import ConsumptionVariations, compare_scenarios
from stintoryx.strategy import race_strategy_guide as guide
from stintoryx.strategy.race_strategy_optimizer import Optimization, Sensitivity, optimize, sensitivity
from stintoryx.strategy.race_strategy_simulation import SimParams, SimResult, simulate


class FormInputError(ValueError):
    """Error localizable por la UI; nunca expone el mensaje crudo del motor.

    `field` names the form field at fault (None for whole-plan problems).
    """

    def __init__(self, code: str, field: str | None = None):
        super().__init__(code)
        self.code = code
        self.field = field


# STRATEGY-UX-01: who produced a number. Declared by the user; Stintoryx does not verify it here.
SOURCES = ("manual", "measured", "estimated")


@dataclass(frozen=True)
class ScenarioRow:
    name: str
    fuel_l_per_lap: float
    max_stint_laps: int | None
    pit_stops: int | None
    reason: str | None


@dataclass(frozen=True)
class StintRow:
    number: int
    start: int
    end: int
    laps: int
    fuel_l: float
    nrg_pct: float | None
    pit_after: bool


@dataclass(frozen=True)
class StrategyView:
    status_key: str
    estimated_from_duration: bool
    total_budgeted_laps: int
    max_stint_laps: int
    min_fuel_l: float
    limiting_keys: tuple[str, ...]
    warnings: tuple[str, ...]
    scenarios: tuple[ScenarioRow, ...]
    # Pares de nombre de distribución y filas de stints.
    options: tuple[tuple[str, tuple[StintRow, ...]], ...]
    # STRATEGY-UX-01 (derived from the same plan; codes, never translated text).
    total_fuel_needed_l: float = 0.0
    average_lap_s: float | None = None
    circuit: str = ""
    fuel_source: str = "manual"
    lap_source: str = "manual"
    resource_ranges: tuple[tuple[str, int], ...] = ()
    pit_windows: tuple[tuple[int, int, int], ...] = ()          # (stop, earliest, latest)
    fuel_steps: tuple[tuple[str, tuple[tuple[int, float, float | None], ...]], ...] = ()
    tyre_changes: tuple[tuple[str, tuple[int, ...]], ...] = ()  # per distribution: stops
    guide_warnings: tuple[tuple[str, tuple[str, ...]], ...] = ()  # per distribution
    # STRATEGY-UX-02: inputs echoed for A/B comparison.
    fuel_l_per_lap: float = 0.0
    fuel_reserve_l: float = 0.0
    margin_laps: int = 0                     # formation + extra, equivalent laps
    tyre_limit_laps: int | None = None
    # STRATEGY-UX-03: the validated engine inputs, reused by the simulation.
    race: RaceInputs | None = None
    duration_s: float | None = None


# STRATEGY-UX-03/04: temporary simulation parameters (never stored in plans v1).
SIM_SOURCES = ("hypothesis", "estimated", "measured")
SERVICE_MODES = ("simultaneous", "sequential")


@dataclass(frozen=True)
class SimulationView:
    plans: tuple[tuple[str, SimResult], ...]      # engine distributions, tyre changes as in UX-01
    optimization: Optimization
    sensitivity: tuple[Sensitivity, ...]
    lap_source: str
    pit_source: str
    deg_source: str


def _choice(raw: Mapping[str, object], field: str, choices: tuple[str, ...]) -> str:
    value = _str(raw, field, choices[0]) or choices[0]
    if value not in choices:
        raise FormInputError("invalid_input", field)
    return value


def sim_params(raw: Mapping[str, object], view: StrategyView) -> SimParams:
    """Parse the explicit simulation inputs; errors name the field at fault."""
    if not _str(raw, "average_lap_seconds"):
        raise FormInputError("required_input", "average_lap_seconds")
    stint_minutes = (_decimal(raw, "max_stint_minutes", positive=True)
                     if _str(raw, "max_stint_minutes") else None)
    return SimParams(
        base_lap_s=_decimal(raw, "average_lap_seconds", positive=True),
        pit_lane_loss_s=_decimal(raw, "pit_lane_loss_s"),
        refuel_l_per_s=_decimal(raw, "refuel_l_per_s", positive=True),
        tyre_change_s=_decimal(raw, "tyre_change_s"),
        simultaneous_service=_choice(raw, "service_mode", SERVICE_MODES) == "simultaneous",
        tyre_deg_s_per_lap=_decimal(raw, "tyre_deg_s_per_lap", "0"),
        fuel_effect_s_per_l=_decimal(raw, "fuel_effect_s_per_l", "0"),
        max_stint_s=None if stint_minutes is None else stint_minutes * 60.0,
        race_duration_s=view.duration_s,
    )


def _representable(value) -> bool:
    """Every time and quantity the page will show is finite even in tenths (format_race_time works in tenths)."""
    import dataclasses
    if isinstance(value, float):
        return math.isfinite(value * 10)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return all(_representable(getattr(value, f.name)) for f in dataclasses.fields(value))
    if isinstance(value, (tuple, list)):
        return all(_representable(v) for v in value)
    return True


def build_simulation(raw: Mapping[str, object], view: StrategyView, *,
                     with_sensitivity: bool = True) -> SimulationView:
    """Time the engine plan, search alternatives and test sensitivity: all estimates."""
    params = sim_params(raw, view)
    race = view.race
    try:
        summary = plan_strategy(race)
        plans = tuple((o.name, simulate(race, summary.max_stint_laps, tuple(s.planned_laps for s in o.stints),
                                        guide.tyre_changes(o, race.tyre_stint_limit_laps), params))
                      for o in summary.options)
        found = optimize(race, params)
        rows = sensitivity(race, params, found) if with_sensitivity else ()
    except (ValueError, OverflowError, ArithmeticError):
        raise FormInputError("infeasible_plan") from None
    if not _representable((plans, found, rows)):     # AUDIT-FIX-02: checked before the page announces it
        raise FormInputError("result_out_of_range")
    return SimulationView(plans, found, rows, view.lap_source,
                          _choice(raw, "pit_source", SIM_SOURCES), _choice(raw, "deg_source", SIM_SOURCES))


def format_race_time(seconds: float) -> str:
    """h:mm:ss.s or m:ss.s; estimates keep one decimal, no false precision."""
    if not math.isfinite(seconds * 10):
        raise ValueError("non finite value")
    tenths = int(round(abs(seconds) * 10))
    whole, tenth = divmod(tenths, 10)
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    text = f"{hours}:{minutes:02d}:{secs:02d}.{tenth}" if hours else f"{minutes}:{secs:02d}.{tenth}"
    return ("-" if seconds < 0 and tenths else "") + text


def format_time_delta(seconds: float) -> str:
    text = format_race_time(seconds)
    return text if text.startswith("-") or text == "0:00.0" else "+" + text


@dataclass(frozen=True)
class CompareRow:
    key: str      # strategy-texts label key
    a: str
    b: str
    delta: str    # B − A for numbers, "≠" for other differences, "" when equal


def _signed(value: float, suffix: str = "") -> str:
    return ("+" if value > 0 else "") + format_quantity(value, suffix)


def compare_views(a: StrategyView, b: StrategyView, sim_a: SimulationView | None = None,
                  sim_b: SimulationView | None = None) -> tuple[CompareRow, ...]:
    """A/B of two freshly calculated plans, on the first distribution (long_first).

    With both simulations (same temporary parameters), estimated times are appended.
    """
    def facts(v: StrategyView) -> dict[str, object]:
        name, stints = v.options[0] if v.options else ("", ())
        changes = dict(v.tyre_changes).get(name, ())
        return {
            "card_laps": v.total_budgeted_laps,
            "card_fuel_total": v.total_fuel_needed_l,
            "compare_fuel_rate": v.fuel_l_per_lap,
            "card_start_fuel": stints[0].fuel_l if stints else 0.0,
            "card_stops": len(stints) - 1 if stints else 0,
            "card_autonomy": v.max_stint_laps,
            "compare_stints": " / ".join(str(s.laps) for s in stints[:12]) + (" …" if len(stints) > 12 else ""),
            "compare_first_window": f"{v.pit_windows[0][1]}–{v.pit_windows[0][2]}" if v.pit_windows else "—",
            "compare_tyre_sets": len(changes) + 1 if v.tyre_limit_laps is not None else "—",
            "compare_reserve": v.fuel_reserve_l,
            "compare_margin_laps": v.margin_laps,
        }
    fa, fb = facts(a), facts(b)
    rows = []
    for key in fa:
        x, y = fa[key], fb[key]
        if isinstance(x, (int, float)) and isinstance(y, (int, float)):
            unit = "L" if isinstance(x, float) else ""
            text_a = format_quantity(x, unit) if unit else str(x)
            text_b = format_quantity(y, unit) if unit else str(y)
            # Compare what is shown: float noise must not produce a "+0.000 L" difference.
            delta = "" if text_a == text_b else (_signed(y - x, unit) if unit else f"{y - x:+d}")
        else:
            text_a, text_b = str(x), str(y)
            delta = "" if text_a == text_b else "≠"
        rows.append(CompareRow(key, text_a, text_b, delta))
    if sim_a is not None and sim_b is not None:
        def times(s: SimulationView) -> dict[str, float | None]:
            plan = s.plans[0][1]
            best = s.optimization.best
            return {"compare_sim_total": plan.total_s, "compare_sim_pit": plan.pit_s,
                    "compare_opt_best": None if best is None else best.result.total_s}
        ta, tb = times(sim_a), times(sim_b)
        for key in ta:
            x, y = ta[key], tb[key]
            text_a = "—" if x is None else format_race_time(x)
            text_b = "—" if y is None else format_race_time(y)
            delta = ("" if text_a == text_b else "≠" if x is None or y is None
                     else format_time_delta(y - x))
            rows.append(CompareRow(key, text_a, text_b, delta))
    return tuple(rows)


def _str(raw: Mapping[str, object], field: str, default: str = "") -> str:
    value = raw.get(field, default)
    if not isinstance(value, str) or len(value) > 64:
        raise FormInputError("invalid_input", field)
    return value.strip()


def _decimal(raw: Mapping[str, object], field: str, default: str = "", *, positive: bool = False) -> float:
    s = _str(raw, field, default).replace(",", ".")
    if not s:
        raise FormInputError("required_input", field)
    try:
        n = Decimal(s)
        f = float(n)
    except (ValueError, InvalidOperation, OverflowError):
        raise FormInputError("invalid_number", field) from None
    if not n.is_finite() or not math.isfinite(f) or (positive and f <= 0) or f < 0:
        raise FormInputError("invalid_number", field)
    return f


def _integer(raw: Mapping[str, object], field: str, default: str = "0", *, positive: bool = False) -> int:
    s = _str(raw, field, default)
    # Evita redondeos de float y notación exponencial para los contadores.
    if not s or not s.isascii() or not s.isdigit():
        raise FormInputError("invalid_integer", field)
    n = int(s)
    if n > MAX_LAPS or (positive and n < 1):
        raise FormInputError("invalid_integer", field)
    return n


def _source(raw: Mapping[str, object], field: str) -> str:
    value = _str(raw, field, "manual") or "manual"
    if value not in SOURCES:
        raise FormInputError("invalid_input", field)
    return value


def _optional_integer(raw: Mapping[str, object], field: str) -> int | None:
    if not _str(raw, field):
        return None
    return _integer(raw, field, positive=True)


def build_view(raw: Mapping[str, object]) -> StrategyView:
    """Calcula y prepara un plan sin depender del hilo de GUI ni del idioma.

    Los modos desconocido y no aplicable NRG difieren explícitamente. Un modo
    temporal estima vueltas; nunca declara que son vueltas oficiales de LMU.
    Cualquier excepción numérica se transforma en una clave estable y amable.
    """
    nrg_status = _str(raw, "nrg_status", "unknown")
    if nrg_status not in ("confirmed", "unknown", "not_applicable"):
        raise FormInputError("invalid_nrg_status")
    race_mode = _str(raw, "race_mode", "laps")
    circuit = _str(raw, "circuit")
    fuel_source = _source(raw, "fuel_source")
    lap_source = _source(raw, "lap_source")
    if race_mode == "laps":
        race_laps = _integer(raw, "race_laps", positive=True)
        # Optional here: it only turns laps into indicative times.
        lap_time = (_decimal(raw, "average_lap_seconds", positive=True)
                    if _str(raw, "average_lap_seconds") else None)
        estimated = False
    elif race_mode == "duration":
        minutes = _decimal(raw, "duration_minutes", positive=True)
        lap_time = _decimal(raw, "average_lap_seconds", positive=True)
        try:
            race_laps = estimate_laps_from_duration(minutes * 60.0, lap_time, safety_laps=0)
        except (ValueError, OverflowError):
            raise FormInputError("infeasible_plan") from None
        estimated = True
    else:
        raise FormInputError("invalid_race_mode", "race_mode")

    nrg_data = {}
    if nrg_status == "confirmed":
        nrg_data = {
            "nrg_pct_per_lap": _decimal(raw, "nrg_pct_per_lap", positive=True),
            "nrg_stint_budget_pct": _decimal(raw, "nrg_stint_budget_pct", positive=True),
            "nrg_reserve_pct": _decimal(raw, "nrg_reserve_pct", "0"),
        }

    fuel_better = _decimal(raw, "fuel_better_pct", "0")
    fuel_worse = _decimal(raw, "fuel_worse_pct", "0")
    nrg_better = _decimal(raw, "nrg_better_pct", "0") if nrg_status == "confirmed" else 0.0
    nrg_worse = _decimal(raw, "nrg_worse_pct", "0") if nrg_status == "confirmed" else 0.0
    race = RaceInputs(
        race_laps=race_laps,
        fuel_l_per_lap=_decimal(raw, "fuel_l_per_lap", positive=True),
        fuel_stint_budget_l=_decimal(raw, "fuel_stint_budget_l", positive=True),
        fuel_reserve_l=_decimal(raw, "fuel_reserve_l", "0"),
        tyre_stint_limit_laps=_optional_integer(raw, "tyre_stint_limit_laps"),
        formation_laps=_integer(raw, "formation_laps"),
        safety_laps=_integer(raw, "safety_laps"),
        **nrg_data,
    )
    variations = ConsumptionVariations(
        fuel_better_pct=fuel_better, fuel_worse_pct=fuel_worse,
        nrg_better_pct=nrg_better, nrg_worse_pct=nrg_worse,
    )
    try:
        summary = plan_strategy(race)
        comparison = compare_scenarios(race, variations=variations, nrg_status=nrg_status)
        windows = guide.pit_windows(summary.total_budgeted_laps, summary.max_stint_laps,
                                    summary.options[0].pit_stops)
        ranges = guide.resource_ranges(race)
        steps = tuple((o.name, tuple((s.stint, s.load_l, s.added_l) for s in guide.fuel_steps(race, o)))
                      for o in summary.options)
        tyres = tuple((o.name, guide.tyre_changes(o, race.tyre_stint_limit_laps)) for o in summary.options)
        cautions = tuple((o.name, guide.guide_warnings(race, o, summary.max_stint_laps)) for o in summary.options)
        fuel_needed = guide.total_fuel_needed_l(race, summary.total_budgeted_laps)
    except (ValueError, OverflowError, ArithmeticError):
        raise FormInputError("infeasible_plan") from None

    option_rows = tuple((option.name, tuple(StintRow(
        stint.number, stint.budgeted_lap_start, stint.budgeted_lap_end,
        stint.planned_laps, stint.required_fuel_l,
        stint.required_nrg_pct, stint.pit_after,
    ) for stint in option.stints)) for option in summary.options)
    scenario_rows = tuple(ScenarioRow(
        scenario.name, scenario.fuel_l_per_lap,
        scenario.summary.max_stint_laps if scenario.summary else None,
        scenario.pit_stops, scenario.reason,
    ) for scenario in comparison.scenarios)
    warnings = list(dict.fromkeys(summary.assumptions + comparison.notes))
    if estimated:
        warnings.append("duration_laps_estimated")
    # Nombre deliberadamente no oficial: completo SOLO respecto al input manual.
    return StrategyView(
        status_key="plan_partial" if nrg_status == "unknown" else "plan_manual",
        estimated_from_duration=estimated,
        total_budgeted_laps=summary.total_budgeted_laps,
        max_stint_laps=summary.max_stint_laps,
        min_fuel_l=summary.min_fuel_l,
        limiting_keys=summary.limiting_resources,
        warnings=tuple(warnings),
        scenarios=scenario_rows,
        options=option_rows,
        total_fuel_needed_l=fuel_needed,
        average_lap_s=lap_time,
        circuit=circuit,
        fuel_source=fuel_source,
        lap_source=lap_source if lap_time is not None else "manual",
        resource_ranges=tuple((r.resource, r.laps_per_stint) for r in ranges),
        pit_windows=tuple((w.stop, w.earliest_lap, w.latest_lap) for w in windows),
        fuel_steps=steps,
        tyre_changes=tyres,
        guide_warnings=cautions,
        fuel_l_per_lap=race.fuel_l_per_lap,
        fuel_reserve_l=race.fuel_reserve_l,
        margin_laps=race.formation_laps + race.safety_laps,
        tyre_limit_laps=race.tyre_stint_limit_laps,
        race=race,
        duration_s=minutes * 60.0 if estimated else None,
    )


def format_quantity(value: float, suffix: str = "") -> str:
    """Mostrar magnitudes muy pequeñas sin redondearlas falsamente a cero."""
    if not math.isfinite(value):
        raise ValueError("non finite value")
    if value != 0 and (abs(value) < 0.0005 or abs(value) >= 1e8):
        formatted = f"{value:.5g}"
    else:
        formatted = f"{value:.3f}"
    return formatted + (" " + suffix if suffix else "")

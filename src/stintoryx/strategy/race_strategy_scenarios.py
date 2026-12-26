"""Comparador manual de hipotesis de consumo para pre-carrera, sin acceso a LMU.

Tres escenarios deterministas calculados sobre el planificador existente.
No son intervalos estadisticos, no prueban un ritmo alcanzable ni garantizan paradas.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Literal

from .race_strategy import RaceInputs, StrategySummary, NRGStatus, _decimal, _finite_float, plan_strategy


ScenarioName = Literal["optimistic", "baseline", "conservative"]


def _variation(name: str, value: float) -> Decimal:
    number = _decimal(name, value)
    if number > 30:
        raise ValueError(f"{name}: solo se admiten hipotesis de variacion de 0 a 30%.")
    return number


@dataclass(frozen=True)
class ConsumptionVariations:
    """Desviaciones MANUALES respecto a consumos por vuelta de referencia.

    `better` reduce el consumo, `worse` lo aumenta. Las cuatro cifras son
    porcentajes hipoteticos no inferidos del historial ni del simulador.
    """
    fuel_better_pct: float = 0.0
    fuel_worse_pct: float = 0.0
    nrg_better_pct: float = 0.0
    nrg_worse_pct: float = 0.0

    def validated(self, *, has_nrg: bool) -> "ConsumptionVariations":
        for key in ("fuel_better_pct", "fuel_worse_pct", "nrg_better_pct", "nrg_worse_pct"):
            _variation(key, getattr(self, key))
        if not has_nrg and (self.nrg_better_pct != 0 or self.nrg_worse_pct != 0):
            raise ValueError("No pueden variarse consumos NRG sin datos NRG confirmados.")
        return self


@dataclass(frozen=True)
class ConsumptionScenario:
    name: ScenarioName
    fuel_l_per_lap: float
    nrg_pct_per_lap: float | None
    summary: StrategySummary | None
    reason: str | None

    @property
    def pit_stops(self) -> int | None:
        return None if self.summary is None else self.summary.options[0].pit_stops


@dataclass(frozen=True)
class ScenarioComparison:
    nrg_status: NRGStatus
    variations: ConsumptionVariations
    scenarios: tuple[ConsumptionScenario, ...]
    notes: tuple[str, ...]


def compare_scenarios(
    race: RaceInputs,
    *,
    variations: ConsumptionVariations,
    nrg_status: NRGStatus,
) -> ScenarioComparison:
    """Calcula optimista/base/conservador sin alterar `race` ni el motor V10.

    Si un escenario no puede completar una vuelta con el presupuesto manual,
    se declara no viable BAJO SUS HIPOTESIS en lugar de fabricar una estrategia.
    """
    if nrg_status not in ("confirmed", "not_applicable", "unknown"):
        raise ValueError("Estado de NRG no reconocido.")
    race.validated()
    has_nrg = race.nrg_pct_per_lap is not None
    if (nrg_status == "confirmed") != has_nrg:
        raise ValueError("La declaracion NRG no coincide con los datos introducidos.")
    variations.validated(has_nrg=has_nrg)

    fuel = _decimal("fuel_l_per_lap", race.fuel_l_per_lap)
    nrg = None if not has_nrg else _decimal("nrg_pct_per_lap", race.nrg_pct_per_lap)
    numbers = {
        "optimistic": ("fuel_better_pct", "nrg_better_pct", -1),
        "baseline": (None, None, 0),
        "conservative": ("fuel_worse_pct", "nrg_worse_pct", +1),
    }
    outcomes: list[ConsumptionScenario] = []
    for name, (fuel_key, nrg_key, sign) in numbers.items():
        f_delta = Decimal(0) if fuel_key is None else _variation(fuel_key, getattr(variations, fuel_key))
        n_delta = Decimal(0) if nrg_key is None else _variation(nrg_key, getattr(variations, nrg_key))
        fuel_rate = fuel * (Decimal(100) + sign * f_delta) / Decimal(100)
        nrg_rate = None if nrg is None else nrg * (Decimal(100) + sign * n_delta) / Decimal(100)
        candidate = replace(race, fuel_l_per_lap=_finite_float("scenario_fuel_l_per_lap", fuel_rate, positive=True),
                            nrg_pct_per_lap=None if nrg_rate is None else _finite_float("scenario_nrg_pct_per_lap", nrg_rate, positive=True))
        try:
            summary = plan_strategy(candidate)
            reason = None
        except ValueError:
            # No se inventa un numero de paradas para un escenario imposible.
            summary = None
            reason = "scenario_infeasible"  # Codigo neutro traducible en la UI.
        outcomes.append(ConsumptionScenario(
            name=name, fuel_l_per_lap=candidate.fuel_l_per_lap,
            nrg_pct_per_lap=candidate.nrg_pct_per_lap,
            summary=summary, reason=reason,
        ))

    notes = (
        "manual_variations_not_probabilities",
        "pit_rules_unverified",
        "no_live_timing_weather_or_pace",
    )
    if nrg_status == "unknown":
        notes += ("nrg_unknown_partial",)
    return ScenarioComparison(nrg_status, variations, tuple(outcomes), notes)

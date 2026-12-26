"""Stintoryx Fase 2A: planificador pre-carrera Qt-free, offline y manual.

Calcula necesidades teóricas de combustible en litros y, si procede, NRG
como porcentaje de presupuesto por stint. No interpreta Fuel Ratio, bits SVM,
estado del juego, desgaste real, reglas de boxes ni cronometraje oficial.

Valores proporcionados por el usuario y/o por una fuente posterior *verificada*;
ninguna cifra de coches ni circuitos se incorpora aquí.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import math
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR
from typing import Literal

# Estado explícito, neutro e independiente de UI y CLI.
NRGStatus = Literal["confirmed", "not_applicable", "unknown"]


MAX_LAPS = 10_000


def _decimal(name: str, value: object, *, positive: bool = False) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValueError(f"{name}: se requiere un numero finito.")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError(f"{name}: numero invalido.") from None
    if not result.is_finite() or result < 0 or (positive and result == 0):
        raise ValueError(f"{name}: debe ser {'mayor que cero' if positive else 'no negativo'} y finito.")
    return result



def _finite_float(name: str, value: Decimal, *, positive: bool = False) -> float:
    """No exportar infinito ni cero por underflow desde calculos Decimal.

    Los contratos publicos son float (JSON/Qt); Decimal puede representar
    magnitudes fuera de ese rango aunque la entrada original sea finita.
    """
    try:
        converted = float(value)
    except (OverflowError, ValueError):
        raise ValueError(f"{name}: resultado fuera del rango numerico admitido.") from None
    if not math.isfinite(converted) or (positive and converted <= 0):
        raise ValueError(f"{name}: resultado no finito o demasiado pequeno.")
    return converted


def _count(name: str, value: object, *, min_value: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not (min_value <= value <= MAX_LAPS):
        raise ValueError(f"{name}: entero entre {min_value} y {MAX_LAPS}.")
    return value


@dataclass(frozen=True)
class RaceInputs:
    """Contrato independiente de un coche o formato de LMU.

    `race_laps` es un objetivo suministrado por el usuario o estimado; `formation_laps`
    y `safety_laps` suman equivalentes de consumo por vuelta (no vueltas oficiales).

    `fuel_stint_budget_l` = combustible máximo USABLE/CARGADO al principio de
    cada stint según la hipótesis de planificación, no capacidad inferida del SVM.

    `nrg_*` representa consumo y presupuesto porcentuales por stint. Deben
    facilitarse ambos o ninguno; las reservas se descuentan de los presupuestos.
    `tyre_stint_limit_laps` es un límite MANUAL, nunca un cálculo de desgaste.
    """

    race_laps: int
    fuel_l_per_lap: float
    fuel_stint_budget_l: float
    fuel_reserve_l: float = 0.0
    nrg_pct_per_lap: float | None = None
    nrg_stint_budget_pct: float | None = None
    nrg_reserve_pct: float = 0.0
    tyre_stint_limit_laps: int | None = None
    formation_laps: int = 0
    safety_laps: int = 0

    def validated(self) -> "RaceInputs":
        _count("race_laps", self.race_laps, min_value=1)
        _count("formation_laps", self.formation_laps)
        _count("safety_laps", self.safety_laps)
        if self.race_laps + self.formation_laps + self.safety_laps > MAX_LAPS:
            raise ValueError("Demasiadas vueltas equivalentes para este planificador.")
        fuel = _decimal("fuel_l_per_lap", self.fuel_l_per_lap, positive=True)
        budget = _decimal("fuel_stint_budget_l", self.fuel_stint_budget_l, positive=True)
        reserve = _decimal("fuel_reserve_l", self.fuel_reserve_l)
        for label, number in (("fuel_l_per_lap", fuel),
                              ("fuel_stint_budget_l", budget),
                              ("fuel_reserve_l", reserve)):
            _finite_float(label, number, positive=(label != "fuel_reserve_l"))
        if reserve >= budget:
            raise ValueError("La reserva de combustible debe ser menor que el presupuesto.")
        if budget - reserve < fuel:
            raise ValueError("Combustible insuficiente para completar una vuelta con reserva.")

        if (self.nrg_pct_per_lap is None) != (self.nrg_stint_budget_pct is None):
            raise ValueError("Para NRG se requieren consumo y presupuesto por stint, o ninguno.")
        if self.nrg_pct_per_lap is None:
            if _decimal("nrg_reserve_pct", self.nrg_reserve_pct) != 0:
                raise ValueError("No establezcas reserva NRG si NRG no aplica.")
        else:
            nrg = _decimal("nrg_pct_per_lap", self.nrg_pct_per_lap, positive=True)
            nrg_budget = _decimal("nrg_stint_budget_pct", self.nrg_stint_budget_pct, positive=True)
            nrg_reserve = _decimal("nrg_reserve_pct", self.nrg_reserve_pct)
            for label, number in (("nrg_pct_per_lap", nrg),
                                  ("nrg_stint_budget_pct", nrg_budget),
                                  ("nrg_reserve_pct", nrg_reserve)):
                _finite_float(label, number, positive=(label != "nrg_reserve_pct"))
            if nrg_budget > 100 or nrg_reserve >= nrg_budget:
                raise ValueError("El presupuesto NRG debe ser <=100% y superior a su reserva.")
            if nrg_budget - nrg_reserve < nrg:
                raise ValueError("NRG insuficiente para completar una vuelta con reserva.")
        if self.tyre_stint_limit_laps is not None:
            _count("tyre_stint_limit_laps", self.tyre_stint_limit_laps, min_value=1)
        return self


@dataclass(frozen=True)
class Stint:
    number: int
    planned_laps: int
    budgeted_lap_start: int
    budgeted_lap_end: int
    required_fuel_l: float
    required_nrg_pct: float | None
    pit_after: bool


@dataclass(frozen=True)
class StrategyOption:
    name: Literal["long_first", "balanced"]
    stints: tuple[Stint, ...]
    pit_stops: int


@dataclass(frozen=True)
class StrategySummary:
    total_budgeted_laps: int
    min_fuel_l: float
    min_nrg_pct_sum: float | None
    max_stint_laps: int
    limiting_resources: tuple[str, ...]
    options: tuple[StrategyOption, ...]
    assumptions: tuple[str, ...]


def _whole_laps(available: Decimal, per_lap: Decimal) -> int:
    # Solo se pueden presupuestar MAX_LAPS vueltas equivalentes.
    # Evita crear enteros gigantes con presupuestos y tasas extremos.
    if available >= per_lap * MAX_LAPS:
        return MAX_LAPS
    return int((available / per_lap).to_integral_value(rounding=ROUND_FLOOR))


def _stints(input_: RaceInputs, *, name: Literal["long_first", "balanced"], max_laps: int, total: int) -> StrategyOption:
    count = (total + max_laps - 1) // max_laps
    if name == "long_first":
        lengths = [max_laps] * (count - 1) + [total - max_laps * (count - 1)]
    else:
        base, remainder = divmod(total, count)
        lengths = [base + (1 if i < remainder else 0) for i in range(count)]
    fuel_rate = _decimal("fuel_l_per_lap", input_.fuel_l_per_lap)
    fuel_reserve = _decimal("fuel_reserve_l", input_.fuel_reserve_l)
    nrg_rate = None if input_.nrg_pct_per_lap is None else _decimal("nrg_pct_per_lap", input_.nrg_pct_per_lap)
    nrg_reserve = _decimal("nrg_reserve_pct", input_.nrg_reserve_pct)
    stints: list[Stint] = []
    cursor = 1
    for index, length in enumerate(lengths, 1):
        fuel_required = fuel_rate * length + fuel_reserve
        nrg_required = None if nrg_rate is None else nrg_rate * length + nrg_reserve
        stints.append(Stint(
            number=index, planned_laps=length, budgeted_lap_start=cursor,
            budgeted_lap_end=cursor + length - 1,
            required_fuel_l=_finite_float("required_fuel_l", fuel_required),
            required_nrg_pct=None if nrg_required is None else _finite_float("required_nrg_pct", nrg_required),
            pit_after=index < count,
        ))
        cursor += length
    return StrategyOption(name, tuple(stints), count - 1)


def plan_strategy(race: RaceInputs) -> StrategySummary:
    """Devuelve dos distribuciones con el MISMO número mínimo teórico de paradas.

    Supone que cada stint puede comenzar con presupuestos completos proporcionados
    por el usuario y que hay reabastecimiento suficiente en cada parada. No estima
    pit loss, neumático ideal, fuel ratio ni otras reglas de carrera.
    """
    race.validated()
    total = race.race_laps + race.formation_laps + race.safety_laps
    fuel_limit = _whole_laps(
        _decimal("fuel_stint_budget_l", race.fuel_stint_budget_l) - _decimal("fuel_reserve_l", race.fuel_reserve_l),
        _decimal("fuel_l_per_lap", race.fuel_l_per_lap),
    )
    caps: dict[str, int] = {"fuel": fuel_limit}
    if race.nrg_pct_per_lap is not None:
        caps["nrg"] = _whole_laps(
            _decimal("nrg_stint_budget_pct", race.nrg_stint_budget_pct) - _decimal("nrg_reserve_pct", race.nrg_reserve_pct),
            _decimal("nrg_pct_per_lap", race.nrg_pct_per_lap),
        )
    if race.tyre_stint_limit_laps is not None:
        caps["tyres_manual"] = race.tyre_stint_limit_laps
    max_laps = min(caps.values())
    if max_laps < 1:
        raise ValueError("Ningun recurso permite una vuelta completa.")
    reasons = tuple(k for k, limit in caps.items() if limit == max_laps)
    # Claves estables: las cadenas ES/EN pertenecen a la UI, no al motor.
    assumptions = (
        "manual_stint_budget",
        "equivalent_laps_not_official",
        "pit_rules_unverified",
        "tyre_limit_manual",
        "no_pit_menu_or_pace",
    )
    fuel_rate = _decimal("fuel_l_per_lap", race.fuel_l_per_lap)
    nrg_rate = None if race.nrg_pct_per_lap is None else _decimal("nrg_pct_per_lap", race.nrg_pct_per_lap)
    # Fallar ANTES de construir las listas de stints si el resultado no cabe
    # en el contrato float. Ninguna salida de la API debe contener NaN/Inf.
    min_fuel = _finite_float("min_fuel_l", fuel_rate * total)
    min_nrg = None if nrg_rate is None else _finite_float("min_nrg_pct_sum", nrg_rate * total)
    _finite_float("fuel_por_stint", fuel_rate * min(max_laps, total) + _decimal("fuel_reserve_l", race.fuel_reserve_l))
    return StrategySummary(
        total_budgeted_laps=total,
        min_fuel_l=min_fuel,
        min_nrg_pct_sum=min_nrg,
        max_stint_laps=max_laps,
        limiting_resources=reasons,
        options=(
            _stints(race, name="long_first", max_laps=max_laps, total=total),
            _stints(race, name="balanced", max_laps=max_laps, total=total),
        ),
        assumptions=assumptions,
    )


def estimate_laps_from_duration(duration_s: float, average_lap_s: float, *, safety_laps: int = 1) -> int:
    """Estimación orientativa ceil(duración/vuelta media) + margen explícito.

    No emula reglas de fin de carrera ni anticipa safety car/lluvia.
    """
    seconds = _decimal("duration_s", duration_s, positive=True)
    lap = _decimal("average_lap_s", average_lap_s, positive=True)
    _finite_float("duration_s", seconds, positive=True)
    _finite_float("average_lap_s", lap, positive=True)
    extra = _count("safety_laps", safety_laps)
    if seconds > lap * (MAX_LAPS - extra):
        raise ValueError("Estimacion demasiado grande.")
    estimated = int((seconds / lap).to_integral_value(rounding=ROUND_CEILING)) + extra
    return estimated


def what_if(race: RaceInputs, *, fuel_saving_pct: float = 0, nrg_saving_pct: float = 0) -> StrategySummary:
    """Escenario hipotético de reducción del consumo; no predice si es alcanzable.

    Los ahorros de combustible y NRG son INDEPENDIENTES y deben ser establecidos
    por la persona usuaria, no inferidos uno a partir del otro.
    """
    fuel_saving = _decimal("fuel_saving_pct", fuel_saving_pct)
    nrg_saving = _decimal("nrg_saving_pct", nrg_saving_pct)
    if fuel_saving > 50 or nrg_saving > 50:
        raise ValueError("Los escenarios de ahorro estan limitados a 0..50%, sin extrapolaciones extremas.")
    if race.nrg_pct_per_lap is None and nrg_saving != 0:
        raise ValueError("No se puede estimar ahorro NRG sin contrato NRG.")
    race.validated()
    modified = replace(
        race,
        fuel_l_per_lap=_finite_float("fuel_l_per_lap", _decimal("fuel_l_per_lap", race.fuel_l_per_lap) * (1 - fuel_saving / 100), positive=True),
        nrg_pct_per_lap=(None if race.nrg_pct_per_lap is None else _finite_float(
            "nrg_pct_per_lap", _decimal("nrg_pct_per_lap", race.nrg_pct_per_lap) * (1 - nrg_saving / 100), positive=True)),
    )
    result = plan_strategy(modified)
    return replace(result, assumptions=result.assumptions + (
        "manual_savings_unverified",
    ))

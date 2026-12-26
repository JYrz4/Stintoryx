"""Variabilidad DESCRIPTIVA de vueltas del historial F3A, no telemetría LMU.

Una vuelta marcada ``verified_complete`` es una afirmación del adaptador que la
aportó; este módulo NO verifica su autenticidad física. Nunca reconstruye tiempos
ni asume que los registros presentes describen una carrera completa.
"""
from __future__ import annotations

from dataclasses import dataclass
from statistics import median, pstdev
from typing import Iterable

from stintoryx.sessions.models import LapRecord, Session
from stintoryx.sessions.reports import LapSummary, summarize_laps


@dataclass(frozen=True)
class LapVariability:
    """Resultado para una única sesión, con cobertura y selección auditables.

    ``record_number_gaps`` identifica solamente números *sin registro* entre el
    mínimo y máximo presente: NO demuestra que esas vueltas se condujeran.
    Un ``trend_delta_seconds`` positivo equivale a mediana más lenta al final
    del tramo elegido; no implica una causa ni un deterioro físico del piloto.
    """
    session_id: str | None
    session: Session | None
    lap_summary: LapSummary
    included_lap_numbers: tuple[int, ...]
    excluded_lap_numbers: tuple[int, ...]
    record_number_gaps: tuple[tuple[int, int], ...]
    population_stddev_s: float | None
    median_absolute_deviation_s: float | None
    spread_s: float | None
    trend_lap_numbers: tuple[int, ...]
    first_half_median_s: float | None
    second_half_median_s: float | None
    trend_delta_seconds: float | None
    warning_codes: tuple[str, ...]


def _record_gaps(numbers: tuple[int, ...]) -> tuple[tuple[int, int], ...]:
    return tuple((a + 1, b - 1) for a, b in zip(numbers, numbers[1:]) if b > a + 1)


def _longest_complete_run(complete: tuple[LapRecord, ...]) -> tuple[LapRecord, ...]:
    """Mayor tramo consecutivo, empate decidido por inicio más temprano."""
    best: tuple[LapRecord, ...] = ()
    current: list[LapRecord] = []
    for lap in complete:
        if current and lap.lap_number != current[-1].lap_number + 1:
            if len(current) > len(best):
                best = tuple(current)
            current = []
        current.append(lap)
    if len(current) > len(best):
        best = tuple(current)
    return best


def analyze_lap_variability(
    laps: Iterable[LapRecord], *, session: Session | None = None
) -> LapVariability:
    """Analiza LapRecord validados; no lee/escribe SQLite ni datos LIVE.

    La dispersión utiliza únicamente vueltas marcadas completas. Requiere >=2
    tiempos para comunicar variabilidad. La comparación de medianas exige >=4
    completas *consecutivas*; si existen varios tramos, utiliza exclusivamente
    el más largo (empate: el que empieza antes) y deja sus números visibles.

    División del tramo: primera mitad = floor(n/2) vueltas; segunda = resto.
    Nunca extrapola resultados a vueltas no registradas ni verifica el origen.
    """
    if session is not None and not isinstance(session, Session):
        raise TypeError("Expected Session metadata or None")
    items = tuple(laps)
    # Reutilización del contrato de F3A: tipos, sesión única, números únicos,
    # tiempos elegibles y cobertura. No duplicar su lógica de selección.
    basic = summarize_laps(items)
    if session is not None and any(lap.session_id != session.session_id for lap in items):
        raise ValueError("Session metadata does not match lap records")
    sid = items[0].session_id if items else (session.session_id if session else None)
    ordered = tuple(sorted(items, key=lambda lap: lap.lap_number))
    complete = tuple(lap for lap in ordered if lap.status == "verified_complete")
    included = tuple(lap.lap_number for lap in complete)
    excluded = tuple(lap.lap_number for lap in ordered if lap.status != "verified_complete")
    gaps = _record_gaps(tuple(lap.lap_number for lap in ordered))
    warnings = ["source_not_independently_verified"]
    if session is None:
        warnings.append("session_identity_not_provided")
    if excluded:
        warnings.append("non_complete_laps_excluded")
    if gaps:
        warnings.append("record_number_gaps")
    values = [float(lap.duration_s) for lap in complete]
    if len(values) < 2:
        population_stddev = mad = spread = None
        warnings.append("insufficient_complete_laps_for_variability")
    else:
        population_stddev = float(pstdev(values))
        mad = float(median(abs(value - float(basic.median_seconds)) for value in values))
        spread = float(basic.worst_seconds - basic.best_seconds)
    run = _longest_complete_run(complete)
    if len(run) < 4:
        trend_numbers: tuple[int, ...] = ()
        first = second = delta = None
        warnings.append("no_four_contiguous_complete_laps")
    else:
        trend_numbers = tuple(lap.lap_number for lap in run)
        cut = len(run) // 2
        first = float(median(float(lap.duration_s) for lap in run[:cut]))
        second = float(median(float(lap.duration_s) for lap in run[cut:]))
        delta = second - first
        if len(run) < len(complete):
            warnings.append("trend_uses_contiguous_subset")
    return LapVariability(
        session_id=sid,
        session=session,
        lap_summary=basic,
        included_lap_numbers=included,
        excluded_lap_numbers=excluded,
        record_number_gaps=gaps,
        population_stddev_s=population_stddev,
        median_absolute_deviation_s=mad,
        spread_s=spread,
        trend_lap_numbers=trend_numbers,
        first_half_median_s=first,
        second_half_median_s=second,
        trend_delta_seconds=delta,
        warning_codes=tuple(warnings),
    )

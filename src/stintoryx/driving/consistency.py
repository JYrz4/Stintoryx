"""Comparación DESCRIPTIVA de vueltas completas sobre datos verificados.

Sin SQL, LMU, voces, diagnóstico deportivo ni clasificación de curvas.
El importador externo certifica límites de vuelta, reloj, unidades y origen de
la distancia: las banderas True NO son una validación independiente.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Any, Sequence

from .engine import DrivingPolicy, analyze_driving, _validated

_MAX_LAPS = 12


def _finite_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return isfinite(value)
    except (TypeError, ValueError, OverflowError):
        return False


@dataclass(frozen=True)
class ConsistencyPolicy:
    max_start_offset_difference_m: float = 3.0
    max_lap_span_difference_m: float = 10.0
    brake_match_tolerance_m: float = 35.0

    def __post_init__(self) -> None:
        fields = (
            self.max_start_offset_difference_m,
            self.max_lap_span_difference_m,
            self.brake_match_tolerance_m,
        )
        if not all(_finite_number(v) and v > 0 for v in fields):
            raise ValueError("Tolerancias de consistencia inválidas.")


@dataclass(frozen=True)
class LapPedalSummary:
    lap_index: int  # Orden de entrada; no es un identificador de vuelta de LMU.
    observed_span_s: float
    covered_duration_s: float
    distance_span_m: float
    brake_event_count: int
    acceleration_event_count: int
    observed_coasting_s: float


@dataclass(frozen=True)
class MatchedBrakingZone:
    reference_event_index: int
    reference_start_m: float
    start_distances_m: tuple[float, ...]
    start_distance_spread_m: float
    peak_brake_spread_0_1: float
    minimum_speed_spread_mps: float
    release_duration_spread_s: float | None
    throttle_delay_spread_s: float | None


@dataclass(frozen=True)
class LapConsistencyReport:
    car_id: str
    circuit_id: str
    laps: tuple[LapPedalSummary, ...]
    observed_span_min_s: float
    observed_span_max_s: float
    observed_span_spread_s: float
    distance_span_spread_m: float
    matched_braking_zones: tuple[MatchedBrakingZone, ...]
    unmatched_reference_events: tuple[int, ...]
    warnings: tuple[str, ...]


def _spread(values: Sequence[float]) -> float:
    return max(values) - min(values)


def _optional_spread(values: list[float | None]) -> float | None:
    if any(v is None for v in values):
        return None
    # No se interpreta None como cero: dato incompleto significa sin comparación.
    present = [v for v in values if v is not None]
    return _spread(present)


def analyze_lap_consistency(
    traces: Sequence[Any],
    *,
    contract_verified: bool,
    boundaries_verified: bool,
    distance_origin_verified: bool,
    driving_policy: DrivingPolicy | None = None,
    consistency_policy: ConsistencyPolicy | None = None,
) -> LapConsistencyReport:
    """Agrupa eventos de frenada por DISTANCIA entre vueltas comparables.

    Las tres verificaciones True son compromisos del ADAPTADOR, no verificaciones
    propias. Ninguna métrica prueba mejores frenadas, trazada o setup.
    """
    if (contract_verified is not True or boundaries_verified is not True
            or distance_origin_verified is not True):
        raise ValueError("Se requieren reloj/unidades, límites y origen de vuelta verificados.")
    if not isinstance(traces, (list, tuple)) or not 2 <= len(traces) <= _MAX_LAPS:
        raise ValueError("Se necesitan entre 2 y 12 vueltas verificadas.")
    dp = driving_policy if driving_policy is not None else DrivingPolicy()
    cp = consistency_policy if consistency_policy is not None else ConsistencyPolicy()
    if not isinstance(dp, DrivingPolicy) or not isinstance(cp, ConsistencyPolicy):
        raise TypeError("Políticas de comparación inválidas.")

    first_car = first_circuit = None
    starts: list[float] = []
    ends: list[float] = []
    reports = []
    laps: list[LapPedalSummary] = []
    for index, trace in enumerate(traces):
        if getattr(trace, "complete_lap_verified", None) is not True:
            raise ValueError("No se pueden comparar segmentos sin vuelta completa verificada.")
        points = _validated(trace, True)
        if first_car is None:
            first_car, first_circuit = trace.car_id, trace.circuit_id
        if trace.car_id != first_car or trace.circuit_id != first_circuit:
            raise ValueError("Coche y circuito deben coincidir entre vueltas.")
        if any(b.time_s - a.time_s > dp.maximum_sample_gap_s
               for a, b in zip(points, points[1:])):
            raise ValueError("Hueco temporal: comparación de vueltas no fiable.")
        starts.append(points[0].distance_m)
        ends.append(points[-1].distance_m - points[0].distance_m)
        report = analyze_driving(trace, contract_verified=True, policy=dp)
        reports.append(report)
        laps.append(LapPedalSummary(
            lap_index=index,
            observed_span_s=report.sampled_span_s,
            covered_duration_s=report.covered_duration_s,
            distance_span_m=report.distance_span_m,
            brake_event_count=len(report.brake_events),
            acceleration_event_count=len(report.acceleration_events),
            observed_coasting_s=report.observed_coasting_s,
        ))
    if _spread(starts) > cp.max_start_offset_difference_m:
        raise ValueError("Los orígenes de distancia no coinciden.")
    if _spread(ends) > cp.max_lap_span_difference_m:
        raise ValueError("Los recorridos de vuelta no son comparables.")

    # Emparejamiento CONSERVADOR: un evento de referencia sólo entra si en
    # cada vuelta existe exactamente un candidato en la ventana de distancia.
    # Si dos eventos son ambiguos no se fuerzan como si fueran la misma curva.
    used: list[set[int]] = [set() for _ in reports]
    matched: list[MatchedBrakingZone] = []
    unmatched: list[int] = []
    for ref_index, ref in enumerate(reports[0].brake_events):
        # Si las ventanas de coincidencia de DOS frenadas de referencia
        # se solapan, ni siquiera una pareja aparentemente única es fiable.
        if any(other_index != ref_index
               and abs(other.start_m - ref.start_m) <= 2 * cp.brake_match_tolerance_m
               for other_index, other in enumerate(reports[0].brake_events)):
            unmatched.append(ref_index)
            continue
        candidates: list[tuple[int, ...]] = [(ref_index,)]
        for other in reports[1:]:
            hits = tuple(j for j, ev in enumerate(other.brake_events)
                         if abs(ev.start_m - ref.start_m) <= cp.brake_match_tolerance_m)
            candidates.append(hits)
        if (any(len(c) != 1 for c in candidates)
                or any(candidates[lap][0] in used[lap]
                       for lap in range(1, len(candidates)))):
            unmatched.append(ref_index)
            continue
        events = [r.brake_events[c[0]] for r, c in zip(reports, candidates)]
        for lap_idx, c in enumerate(candidates):
            used[lap_idx].add(c[0])
        start_vals = tuple(e.start_m for e in events)
        matched.append(MatchedBrakingZone(
            reference_event_index=ref_index,
            reference_start_m=ref.start_m,
            start_distances_m=start_vals,
            start_distance_spread_m=_spread(start_vals),
            peak_brake_spread_0_1=_spread([e.peak_brake_0_1 for e in events]),
            minimum_speed_spread_mps=_spread([e.minimum_speed_mps for e in events]),
            release_duration_spread_s=_optional_spread([e.release_after_peak_s for e in events]),
            throttle_delay_spread_s=_optional_spread([e.throttle_reapplication_delay_s for e in events]),
        ))

    observations = [l.observed_span_s for l in laps]
    warnings = [
        "Dispersiones descriptivas, no errores de conducción ni recomendaciones de reglaje.",
        "Los eventos son zonas de pedal; no identifican por sí solos curvas o trazadas.",
        "La duración observada depende de límites verificados por un adaptador externo; no es tiempo oficial de LMU.",
    ]
    if unmatched or any(len(r.brake_events) != len(reports[0].brake_events) for r in reports):
        warnings.append("Hay eventos sin pareja inequívoca: no se comparan como si fueran la misma frenada.")
    if not matched:
        warnings.append("No se han encontrado zonas de frenada inequívocamente comparables.")
    return LapConsistencyReport(
        car_id=first_car, circuit_id=first_circuit,
        laps=tuple(laps),
        observed_span_min_s=min(observations),
        observed_span_max_s=max(observations),
        observed_span_spread_s=_spread(observations),
        distance_span_spread_m=_spread(ends),
        matched_braking_zones=tuple(matched),
        unmatched_reference_events=tuple(unmatched),
        warnings=tuple(warnings),
    )

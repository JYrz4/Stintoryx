"""Resumen para UI de los motores existentes V4/V5, SIN reimplementarlos.

Si faltan garantías del adaptador, devuelve un estado no disponible;
nunca establece verificaciones por defecto. NO genera consejos de pilotaje.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Any, Sequence

from .consistency import analyze_lap_consistency
from .engine import analyze_driving


@dataclass(frozen=True)
class AnalysisUnavailable:
    reason_code: str


@dataclass(frozen=True)
class DrivingOverview:
    car_id: str
    circuit_id: str
    marked_complete: bool
    sample_count: int
    covered_duration_s: float
    brake_events: int
    acceleration_events: int
    observed_coasting_s: float
    observed_coasting_share: float | None
    observed_pedal_overlap_s: float
    warning_codes: tuple[str, ...]


@dataclass(frozen=True)
class ConsistencyOverview:
    car_id: str
    circuit_id: str
    lap_count: int
    observed_span_spread_s: float
    comparable_braking_zones: int
    unmatched_reference_braking_zones: int
    greatest_brake_start_spread_m: float | None
    warning_codes: tuple[str, ...]


def _safe_finite(*values: float) -> None:
    if not all(isfinite(value) for value in values):
        raise ValueError("Cálculo derivado fuera de rango representable.")


def summarize_driving(trace: Any, *, contract_verified: bool) -> DrivingOverview | AnalysisUnavailable:
    if contract_verified is not True:
        return AnalysisUnavailable("clock_or_units_unverified")
    report = analyze_driving(trace, contract_verified=True)
    overlap_s = sum(event.pedal_overlap_s for event in report.brake_events)
    _safe_finite(report.covered_duration_s, report.observed_coasting_s, overlap_s)
    if report.covered_duration_s < 0 or report.observed_coasting_s < 0 or overlap_s < 0:
        raise ValueError("Duraciones incoherentes.")
    if report.covered_duration_s and report.observed_coasting_s > report.covered_duration_s + 1e-6:
        raise ValueError("Coasting supera duración cubierta.")
    share = report.observed_coasting_s / report.covered_duration_s if report.covered_duration_s > 0 else None
    codes = ["descriptive_not_causal", "not_official_lap_time"]
    if not report.complete_lap_verified:
        codes.append("partial_trace")
    if report.covered_duration_s < report.sampled_span_s - 1e-6:
        codes.append("sampling_gaps")
    return DrivingOverview(
        car_id=report.car_id, circuit_id=report.circuit_id,
        marked_complete=report.complete_lap_verified,
        sample_count=report.sample_count,
        covered_duration_s=report.covered_duration_s,
        brake_events=len(report.brake_events),
        acceleration_events=len(report.acceleration_events),
        observed_coasting_s=report.observed_coasting_s,
        observed_coasting_share=share,
        observed_pedal_overlap_s=overlap_s,
        warning_codes=tuple(codes),
    )


def summarize_braking_consistency(
    traces: Sequence[Any], *, contract_verified: bool,
    boundaries_verified: bool, distance_origin_verified: bool, consistency_policy: Any = None,
) -> ConsistencyOverview | AnalysisUnavailable:
    if contract_verified is not True:
        return AnalysisUnavailable("clock_or_units_unverified")
    if boundaries_verified is not True:
        return AnalysisUnavailable("lap_boundaries_unverified")
    if distance_origin_verified is not True:
        return AnalysisUnavailable("distance_origin_unverified")
    report = analyze_lap_consistency(
        traces, contract_verified=True, boundaries_verified=True,
        distance_origin_verified=True, consistency_policy=consistency_policy,
    )
    values = [z.start_distance_spread_m for z in report.matched_braking_zones]
    greatest = max(values) if values else None
    _safe_finite(report.observed_span_spread_s, *(values))
    return ConsistencyOverview(
        car_id=report.car_id, circuit_id=report.circuit_id,
        lap_count=len(report.laps),
        observed_span_spread_s=report.observed_span_spread_s,
        comparable_braking_zones=len(values),
        unmatched_reference_braking_zones=len(report.unmatched_reference_events),
        greatest_brake_start_spread_m=greatest,
        warning_codes=("descriptive_not_causal", "not_official_lap_time"),
    )

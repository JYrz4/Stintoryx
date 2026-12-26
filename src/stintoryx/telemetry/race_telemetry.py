"""Análisis matemático de trazas NORMALIZADAS, independiente de LMU/DuckDB.

NO interpreta automáticamente unidades, códigos de setups, integridad de vueltas o
relación entre canales del simulador. La capa de importación debe comprobarlos.
No contiene escrituras ni acceso a los archivos del juego.
"""
# Adapted from the user-provided LMU analysis V2 kit. Pure calculations only.
# No native importer: channel alignment and lap boundaries must be verified first.
from __future__ import annotations

from dataclasses import asdict, dataclass
import bisect
import math
from typing import Sequence

_MAX_SAMPLES = 250_000


@dataclass(frozen=True, slots=True)
class Sample:
    time_s: float
    distance_m: float
    speed_mps: float
    brake_0_1: float
    throttle_0_1: float


@dataclass(frozen=True, slots=True)
class LapTrace:
    car_id: str
    circuit_id: str
    samples: tuple[Sample, ...]
    # Solo indicar True después de validar inicio/fin de vuelta en datos REALES.
    complete_lap_verified: bool = False


@dataclass(frozen=True, slots=True)
class BrakeZone:
    start_distance_m: float
    end_distance_m: float
    duration_s: float
    peak_brake_0_1: float
    minimum_speed_mps: float


@dataclass(frozen=True, slots=True)
class LapSummary:
    car_id: str
    circuit_id: str
    samples: int
    sampled_duration_s: float  # NO es tiempo oficial de vuelta
    distance_span_m: float
    minimum_speed_mps: float
    maximum_speed_mps: float
    average_brake_0_1: float
    average_throttle_0_1: float
    braking_time_share_0_1: float
    brake_zones: tuple[BrakeZone, ...]
    complete_lap_verified: bool
    warnings: tuple[str, ...]

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class DeltaPoint:
    progress_percent: float
    delta_time_s: float  # candidato - base, NEGATIVO si candidato va delante
    speed_delta_mps: float  # candidato - base


@dataclass(frozen=True, slots=True)
class LapComparison:
    car_id: str
    circuit_id: str
    candidate_minus_reference_s: float
    delta_points: tuple[DeltaPoint, ...]
    warnings: tuple[str, ...]

    def to_dict(self) -> dict:
        return asdict(self)


def _finite_number(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def validate_trace(trace: LapTrace) -> None:
    """Valida contrato de unidades explícitas y orden, nunca el esquema LMU."""
    if not isinstance(trace, LapTrace):
        raise TypeError('Se esperaba LapTrace.')
    if not isinstance(trace.car_id, str) or not trace.car_id.strip():
        raise ValueError('Se necesita una identidad de coche no vacía.')
    if not isinstance(trace.circuit_id, str) or not trace.circuit_id.strip():
        raise ValueError('Se necesita identidad de circuito no vacía.')
    if not isinstance(trace.complete_lap_verified, bool):
        raise ValueError('complete_lap_verified debe ser booleano.')
    points = trace.samples
    if not isinstance(points, tuple):
        raise ValueError('Las muestras deben ser una tupla inmutable.')
    if len(points) < 2 or len(points) > _MAX_SAMPLES:
        raise ValueError('Se necesitan entre 2 y 250000 muestras.')
    prev_t = prev_d = None
    for index, point in enumerate(points):
        if not isinstance(point, Sample):
            raise TypeError('Cada muestra debe ser Sample.')
        values = (point.time_s, point.distance_m, point.speed_mps, point.brake_0_1, point.throttle_0_1)
        if any(not _finite_number(n) for n in values):
            raise ValueError(f'Muestra {index}: número no finito o ausente.')
        if point.speed_mps < 0:
            raise ValueError(f'Muestra {index}: velocidad negativa.')
        if not 0 <= point.brake_0_1 <= 1 or not 0 <= point.throttle_0_1 <= 1:
            raise ValueError(f'Muestra {index}: freno/acelerador fuera de rango 0..1.')
        if point.distance_m < 0:
            raise ValueError(f'Muestra {index}: distancia negativa.')
        if prev_t is not None and point.time_s <= prev_t:
            raise ValueError(f'Muestra {index}: tiempo no estrictamente creciente.')
        if prev_d is not None and point.distance_m < prev_d:
            raise ValueError(f'Muestra {index}: distancia retrocede; ¿mezcla de vueltas?')
        prev_t, prev_d = point.time_s, point.distance_m
    if points[-1].distance_m <= points[0].distance_m:
        raise ValueError('No hay progreso de distancia medible.')
    if not _finite_number(points[-1].time_s - points[0].time_s):
        raise ValueError('Duración no representable.')


def _brake_zones(points: Sequence[Sample], threshold: float, minimum_duration_s: float) -> tuple[BrakeZone, ...]:
    active_start: int | None = None
    zones: list[BrakeZone] = []

    def close(start: int, end: int) -> None:
        # Incluye el punto activo final, no extrapola hasta la muestra inactiva.
        first, last = points[start], points[end]
        elapsed = last.time_s - first.time_s
        if elapsed >= minimum_duration_s:
            window = points[start:end + 1]
            zones.append(BrakeZone(
                start_distance_m=first.distance_m,
                end_distance_m=last.distance_m,
                duration_s=elapsed,
                peak_brake_0_1=max(s.brake_0_1 for s in window),
                minimum_speed_mps=min(s.speed_mps for s in window),
            ))

    for i, point in enumerate(points):
        if point.brake_0_1 >= threshold:
            if active_start is None:
                active_start = i
        elif active_start is not None:
            close(active_start, i - 1)
            active_start = None
    if active_start is not None:
        close(active_start, len(points) - 1)
    return tuple(zones)


def analyze_lap(trace: LapTrace, *, brake_threshold: float = 0.15,
                minimum_brake_duration_s: float = 0.20) -> LapSummary:
    """Resume *segmento muestreado*. No afirma que sea una vuelta válida/completa."""
    validate_trace(trace)
    if not _finite_number(brake_threshold) or not 0 < brake_threshold <= 1:
        raise ValueError('Umbral de freno inválido.')
    if not _finite_number(minimum_brake_duration_s) or minimum_brake_duration_s < 0:
        raise ValueError('Duración mínima inválida.')
    points = trace.samples
    total_s = points[-1].time_s - points[0].time_s
    brake_integral = throttle_integral = braking_s = 0.0
    for a, b in zip(points, points[1:]):
        dt = b.time_s - a.time_s
        avg_brake = (a.brake_0_1 + b.brake_0_1) / 2
        brake_integral += avg_brake * dt
        throttle_integral += (a.throttle_0_1 + b.throttle_0_1) * dt / 2
        # Estimación por intervalos; no es tiempo exacto de pedal si varía entre muestras.
        if avg_brake >= brake_threshold:
            braking_s += dt
    warnings = []
    if not trace.complete_lap_verified:
        warnings.append('Duración muestreada, NO tiempo oficial de vuelta: vuelta completa no verificada.')
    warnings.append('Los umbrales de frenada detectan uso de pedal; no identifican curvas ni problemas de setup.')
    return LapSummary(
        car_id=trace.car_id, circuit_id=trace.circuit_id,
        samples=len(points), sampled_duration_s=total_s,
        distance_span_m=points[-1].distance_m - points[0].distance_m,
        minimum_speed_mps=min(p.speed_mps for p in points),
        maximum_speed_mps=max(p.speed_mps for p in points),
        average_brake_0_1=brake_integral / total_s,
        average_throttle_0_1=throttle_integral / total_s,
        braking_time_share_0_1=braking_s / total_s,
        brake_zones=_brake_zones(points, brake_threshold, minimum_brake_duration_s),
        complete_lap_verified=trace.complete_lap_verified,
        warnings=tuple(warnings),
    )


def _interpolate_at_distance(points: Sequence[Sample], distance: float) -> tuple[float, float]:
    """Interpolación lineal, sin extrapolar. Distancias iguales por pausa permitidas."""
    distances = [p.distance_m for p in points]
    if distance < distances[0] or distance > distances[-1]:
        raise ValueError('Punto fuera de la distancia muestreada.')
    if distance == distances[-1]:
        p = points[-1]
        return p.time_s, p.speed_mps
    idx = bisect.bisect_left(distances, distance)
    if idx == 0:
        p = points[0]
        return p.time_s, p.speed_mps
    if idx >= len(points):
        p = points[-1]
        return p.time_s, p.speed_mps
    a, b = points[idx - 1], points[idx]
    if b.distance_m == a.distance_m:
        # Si ambos son idénticos en distancia, utilizar primer instante representable.
        return b.time_s, b.speed_mps
    fraction = (distance - a.distance_m) / (b.distance_m - a.distance_m)
    return (a.time_s + (b.time_s - a.time_s) * fraction,
            a.speed_mps + (b.speed_mps - a.speed_mps) * fraction)


def compare_laps(reference: LapTrace, candidate: LapTrace, *, points: int = 21) -> LapComparison:
    """Delta por % distancia solo para dos vueltas completas y contexto validado.

    No verifica calidad de conducción ni inferencias de setup. Fuera de la misma
    pista/coche o con corte de vueltas dispar, RECHAZA comparar.
    """
    validate_trace(reference)
    validate_trace(candidate)
    if not (reference.complete_lap_verified and candidate.complete_lap_verified):
        raise ValueError('Solo comparar vueltas completas previamente verificadas.')
    if (reference.car_id, reference.circuit_id) != (candidate.car_id, candidate.circuit_id):
        raise ValueError('El coche y el circuito deben coincidir exactamente.')
    if not isinstance(points, int) or isinstance(points, bool) or not 2 <= points <= 201:
        raise ValueError('Número de puntos inválido.')
    base = reference.samples
    cand = candidate.samples
    ref_span = base[-1].distance_m - base[0].distance_m
    can_span = cand[-1].distance_m - cand[0].distance_m
    if abs(ref_span - can_span) / max(ref_span, can_span) > 0.02:
        raise ValueError('Distancias de vuelta incompatibles (>2% de diferencia).')
    if abs(base[0].distance_m - cand[0].distance_m) > max(10.0, 0.01 * max(ref_span, can_span)):
        raise ValueError('Distintos puntos de inicio; delta por distancia no fiable.')
    results: list[DeltaPoint] = []
    for i in range(points):
        f = i / (points - 1)
        ref_time, ref_speed = _interpolate_at_distance(base, base[0].distance_m + ref_span * f)
        can_time, can_speed = _interpolate_at_distance(cand, cand[0].distance_m + can_span * f)
        results.append(DeltaPoint(
            progress_percent=100.0 * f,
            delta_time_s=(can_time - cand[0].time_s) - (ref_time - base[0].time_s),
            speed_delta_mps=can_speed - ref_speed,
        ))
    return LapComparison(
        car_id=reference.car_id, circuit_id=reference.circuit_id,
        candidate_minus_reference_s=(cand[-1].time_s - cand[0].time_s)
                                    - (base[-1].time_s - base[0].time_s),
        delta_points=tuple(results),
        warnings=(
            'Delta por distancia normalizada: no sustituye sincronización GPS ni validación de pista.',
            'La identidad coche/circuito y la integridad de vuelta deben ser verificadas por el importador.',
            'Diferencia de tiempo observada no demuestra causalidad de un ajuste.',
        ),
    )

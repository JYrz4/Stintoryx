"""Análisis DESCRIPTIVO de freno/acelerador sobre una traza normalizada.

No lee LMU; exige garantía explícita del adaptador sobre unidades y reloj
común. Compatible por atributos con Sample/LapTrace del núcleo de telemetría
existente, sin copiar ni sustituir su cálculo de vueltas. Un evento NO equivale
necesariamente a una curva, un error o trail braking correcto.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Any

_MAX_SAMPLES = 250_000


def _number(v: Any) -> bool:
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return False
    try:
        return isfinite(v)
    except (OverflowError, ValueError, TypeError):
        return False


@dataclass(frozen=True)
class DrivingPolicy:
    brake_on: float = 0.15
    brake_off: float = 0.10
    throttle_on: float = 0.20
    throttle_off: float = 0.10
    minimum_event_s: float = 0.20
    maximum_sample_gap_s: float = 0.50
    release_drop: float = 0.20
    release_noise_tolerance: float = 0.05
    coast_pedal_max: float = 0.05

    def __post_init__(self) -> None:
        values = (self.brake_on, self.brake_off, self.throttle_on,
                  self.throttle_off, self.minimum_event_s,
                  self.maximum_sample_gap_s, self.release_drop,
                  self.release_noise_tolerance, self.coast_pedal_max)
        if not all(_number(v) for v in values):
            raise ValueError("Política de análisis no válida.")
        if not (0 <= self.brake_off < self.brake_on <= 1
                and 0 <= self.throttle_off < self.throttle_on <= 1
                and 0 <= self.coast_pedal_max <= 1
                and 0 < self.release_drop <= 1
                and 0 <= self.release_noise_tolerance <= 1
                and self.minimum_event_s >= 0
                and self.maximum_sample_gap_s > 0):
            raise ValueError("Límites de política no válidos.")


@dataclass(frozen=True)
class BrakeEvent:
    start_s: float
    end_s: float
    start_m: float
    end_m: float
    peak_brake_0_1: float
    minimum_speed_mps: float
    release_after_peak_s: float | None
    pedal_overlap_s: float
    throttle_reapplication_delay_s: float | None


@dataclass(frozen=True)
class AccelerationEvent:
    start_s: float
    end_s: float
    start_m: float
    end_m: float
    peak_throttle_0_1: float
    speed_change_mps: float  # Sólo diferencia observada, NO ganancia causal


@dataclass(frozen=True)
class DrivingReport:
    car_id: str
    circuit_id: str
    sample_count: int
    sampled_span_s: float
    covered_duration_s: float
    distance_span_m: float
    complete_lap_verified: bool
    brake_events: tuple[BrakeEvent, ...]
    acceleration_events: tuple[AccelerationEvent, ...]
    observed_coasting_s: float
    warnings: tuple[str, ...]


def _validated(trace: Any, contract_verified: bool) -> tuple[Any, ...]:
    if contract_verified is not True:
        raise ValueError("Faltan unidades y alineación temporal verificadas por el adaptador.")
    if (not isinstance(getattr(trace, "car_id", None), str)
            or not trace.car_id.strip()
            or not isinstance(getattr(trace, "circuit_id", None), str)
            or not trace.circuit_id.strip()):
        raise ValueError("Falta identidad de coche o circuito.")
    if type(getattr(trace, "complete_lap_verified", None)) is not bool:
        raise ValueError("Estado de vuelta no válido.")
    points = getattr(trace, "samples", None)
    if not isinstance(points, (tuple, list)):
        raise ValueError("Muestras normalizadas: se requiere una secuencia acotada.")
    if not 2 <= len(points) <= _MAX_SAMPLES:
        raise ValueError("Número de muestras fuera de límites.")
    prev_t = prev_d = None
    for p in points:
        try:
            t, d, v, b, a = p.time_s, p.distance_m, p.speed_mps, p.brake_0_1, p.throttle_0_1
        except AttributeError:
            raise ValueError("Contrato de muestra incompleto.") from None
        if (not all(_number(n) for n in (t, d, v, b, a))
                or d < 0 or v < 0 or not 0 <= b <= 1 or not 0 <= a <= 1):
            raise ValueError("Muestra normalizada no válida.")
        if prev_t is not None and (t <= prev_t or d < prev_d):
            raise ValueError("Tiempo o distancia no ordenados.")
        prev_t, prev_d = t, d
    if points[-1].distance_m <= points[0].distance_m:
        raise ValueError("Segmento sin avance de distancia.")
    return points


def _event_ranges(points: tuple[Any, ...], field: str, on: float, off: float,
                  policy: DrivingPolicy) -> list[tuple[int, int]]:
    start: int | None = None
    end: int | None = None
    ranges: list[tuple[int, int]] = []

    def close() -> None:
        nonlocal start, end
        if (start is not None and end is not None
                and points[end].time_s - points[start].time_s + 1e-9 >= policy.minimum_event_s):
            ranges.append((start, end))
        start = end = None

    for i, p in enumerate(points):
        if i and p.time_s - points[i - 1].time_s > policy.maximum_sample_gap_s:
            close()  # jamás unir eventos a través de un hueco temporal
        value = getattr(p, field)
        if start is None:
            if value >= on:
                start = end = i
        elif value >= off:
            end = i
        else:
            close()
    close()
    return ranges


def _release_duration(points: tuple[Any, ...], start: int, end: int,
                      policy: DrivingPolicy) -> float | None:
    window = points[start:end+1]
    peak = max(p.brake_0_1 for p in window)
    peak_idx = next(i for i, p in enumerate(window) if p.brake_0_1 == peak)
    tail = window[peak_idx:]
    if len(tail) < 3 or peak - tail[-1].brake_0_1 < policy.release_drop:
        return None
    if any(b.brake_0_1 > a.brake_0_1 + policy.release_noise_tolerance
           for a, b in zip(tail, tail[1:])):
        return None  # reaplicación del freno: no afirmar liberación continua
    return tail[-1].time_s - tail[0].time_s


def analyze_driving(trace: Any, *, contract_verified: bool,
                    policy: DrivingPolicy | None = None) -> DrivingReport:
    """Métricas prudentes de pedales; `contract_verified` proviene del importador.

    Requiere reloj común entre velocidad, freno, acelerador y distancia. La
    mera frecuencia por canal de LMU o el orden de filas NO constituyen prueba.
    """
    p = policy if policy is not None else DrivingPolicy()
    if not isinstance(p, DrivingPolicy):
        raise TypeError("Se requiere DrivingPolicy.")
    points = _validated(trace, contract_verified)
    gaps = [i for i in range(1, len(points))
            if points[i].time_s-points[i-1].time_s > p.maximum_sample_gap_s]
    covered_s = sum(b.time_s - a.time_s for a, b in zip(points, points[1:])
                    if b.time_s-a.time_s <= p.maximum_sample_gap_s)
    brakes = _event_ranges(points, "brake_0_1", p.brake_on, p.brake_off, p)
    throttles = _event_ranges(points, "throttle_0_1", p.throttle_on, p.throttle_off, p)
    # El siguiente inicio de acelerador alcanzable sin hueco temporal (O(n)).
    next_throttle: list[int | None] = [None] * len(points)
    for i in range(len(points)-1, -1, -1):
        if points[i].throttle_0_1 >= p.throttle_on:
            next_throttle[i] = i
        elif (i+1 < len(points) and
              points[i+1].time_s-points[i].time_s <= p.maximum_sample_gap_s):
            next_throttle[i] = next_throttle[i+1]
    brake_events: list[BrakeEvent] = []
    for s, e in brakes:
        window = points[s:e+1]
        overlap = sum(b.time_s-a.time_s for a, b in zip(window, window[1:])
                      if b.time_s-a.time_s <= p.maximum_sample_gap_s
                      and a.throttle_0_1 >= p.throttle_on
                      and b.throttle_0_1 >= p.throttle_on)
        if points[e].throttle_0_1 >= p.throttle_on:
            delay: float | None = 0.0
        else:
            next_idx = next_throttle[e]
            delay = points[next_idx].time_s-points[e].time_s if next_idx is not None else None
        brake_events.append(BrakeEvent(
            start_s=points[s].time_s, end_s=points[e].time_s,
            start_m=points[s].distance_m, end_m=points[e].distance_m,
            peak_brake_0_1=max(x.brake_0_1 for x in window),
            minimum_speed_mps=min(x.speed_mps for x in window),
            release_after_peak_s=_release_duration(points, s, e, p),
            pedal_overlap_s=overlap,
            throttle_reapplication_delay_s=delay))
    accel_events = tuple(AccelerationEvent(
        start_s=points[s].time_s, end_s=points[e].time_s,
        start_m=points[s].distance_m, end_m=points[e].distance_m,
        peak_throttle_0_1=max(x.throttle_0_1 for x in points[s:e+1]),
        speed_change_mps=points[e].speed_mps-points[s].speed_mps)
        for s, e in throttles)
    coast_s = sum(b.time_s-a.time_s for a, b in zip(points, points[1:])
                  if b.time_s-a.time_s <= p.maximum_sample_gap_s
                  and a.brake_0_1 <= p.coast_pedal_max
                  and b.brake_0_1 <= p.coast_pedal_max
                  and a.throttle_0_1 <= p.coast_pedal_max
                  and b.throttle_0_1 <= p.coast_pedal_max)
    warnings = ["Uso de pedales medido; no se infiere error de pilotaje, causa de reglaje ni punto de giro."]
    if not trace.complete_lap_verified:
        warnings.append("Segmento parcial/no verificado: su duración NO es tiempo de vuelta.")
    if gaps:
        warnings.append("Hay huecos temporales: las duraciones y eventos omiten esos intervalos.")
    warnings.append("La liberación del freno tras el pico no acredita por sí sola trail braking.")
    return DrivingReport(
        car_id=trace.car_id, circuit_id=trace.circuit_id,
        sample_count=len(points), sampled_span_s=points[-1].time_s-points[0].time_s,
        covered_duration_s=covered_s,
        distance_span_m=points[-1].distance_m-points[0].distance_m,
        complete_lap_verified=trace.complete_lap_verified,
        brake_events=tuple(brake_events), acceleration_events=accel_events,
        observed_coasting_s=coast_s, warnings=tuple(warnings))

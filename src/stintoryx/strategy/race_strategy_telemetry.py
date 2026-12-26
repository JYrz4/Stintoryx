"""STRATEGY-TELEMETRY-01: representative pace for the strategy from D1-verified LMU laps.

No Qt and no DuckDB: works on the RealSessionInfo that the read-only catalog reader
(stintoryx.sessions.race_catalog_async) already returns, so D1/D2 stay the only parsers.

- MEASURED: official LMU lap times of complete, D1-verified laps with a unique identity.
- CALCULATED: their median (robust to one slow lap; it is not the best lap).
- Applied as the strategy's average lap it is an ESTIMATE of race pace, never a prediction.
- STRATEGY-RELIABILITY-02: fuel (L) and Virtual Energy (%) per lap are CALCULATED by the D1
  reader from the MEASURED level at the start and end of the same laps (no refuel, gap or rise);
  their medians are offered separately and are never converted into each other. Without that
  evidence they stay NOT AVAILABLE.
"""
from __future__ import annotations

import math
import statistics
from collections import Counter
from dataclasses import dataclass

MIN_LAPS = 2        # fewer usable laps: no pace is proposed
SMALL_SAMPLE = 5    # below this the sample is flagged as small
EXCLUSION_REASONS = ("partial", "ambiguous", "not_verified", "no_official_time", "duplicate_identity")


@dataclass(frozen=True)
class TelemetryPace:
    status: str                              # 'ready' | 'insufficient' | 'session_rejected'
    reason: str | None                       # session status code when rejected
    circuit: str
    layout: str
    car: str
    car_class: str
    session_type: str
    session_date: str
    file_name: str
    file_sha256: str
    lap_times: tuple[tuple[int, float], ...]  # MEASURED (lap number, official time s)
    lap_uids: tuple[str, ...]
    excluded: tuple[tuple[str, int], ...]     # (reason, count), only reasons that occurred
    median_s: float | None                    # CALCULATED, None unless status == 'ready'
    best_s: float | None
    worst_s: float | None
    warnings: tuple[str, ...]
    fuel: "ResourceUse"                       # litres per lap (Fuel Level)
    energy: "ResourceUse"                     # % of LMU Virtual Energy per lap; never litres


@dataclass(frozen=True)
class ResourceUse:
    status: str                               # 'ready' | 'not_available'
    per_lap: tuple[tuple[int, float], ...]    # CALCULATED (lap number, level drop)
    median: float | None
    reasons: tuple[tuple[str, int], ...]      # why the other usable laps have no value


NO_RESOURCE = ResourceUse("not_available", (), None, ())


def _resource(laps, value_attr: str, status_attr: str) -> ResourceUse:
    values = [(l.lap_number, getattr(l, value_attr)) for l in laps if getattr(l, status_attr) == "ok"
              and isinstance(getattr(l, value_attr), (int, float)) and getattr(l, value_attr) > 0]
    reasons = Counter(getattr(l, status_attr) for l in laps if getattr(l, status_attr) != "ok")
    ready = len(values) >= MIN_LAPS
    return ResourceUse("ready" if ready else "not_available", tuple(values),
                       statistics.median(v for _, v in values) if ready else None,
                       tuple(sorted(reasons.items())))


def _official_time(lap) -> float | None:
    t = lap.recorded_lap_time_s
    if lap.time_source != "lmu_lap_time" or isinstance(t, bool) or not isinstance(t, (int, float)):
        return None
    return float(t) if math.isfinite(t) and t > 0 else None


def _exclusion(lap) -> str | None:
    if not lap.complete_lap_verified:
        return "partial"
    if lap.verification_status == "ambiguous":
        return "ambiguous"
    if lap.verification_status != "verified":
        return "not_verified"
    return None if _official_time(lap) is not None else "no_official_time"


def pace_from_session(session, plan_circuit: str = "") -> TelemetryPace:
    """Pace of one catalog session; every lap left out is counted with its reason."""
    identity = dict(circuit=session.circuit_id, layout=session.track_layout, car=session.car_name,
                    car_class=session.car_class, session_type=session.session_type,
                    session_date=session.session_date, file_name=session.file_name,
                    file_sha256=session.file_sha256)
    if session.data_status != "VERIFIED_READY":
        return TelemetryPace("session_rejected", session.data_status.lower(), **identity, lap_times=(),
                             lap_uids=(), excluded=(), median_s=None, best_s=None, worst_s=None, warnings=(),
                             fuel=NO_RESOURCE, energy=NO_RESOURCE)
    excluded = Counter()
    candidates = []
    for lap in session.laps:
        reason = _exclusion(lap)
        if reason:
            excluded[reason] += 1
        else:
            candidates.append(lap)
    # A lap number or lap_uid seen twice cannot be attributed: drop every copy.
    uids = Counter(l.lap_uid for l in candidates)
    numbers = Counter(l.lap_number for l in candidates)
    used = [l for l in candidates if uids[l.lap_uid] == 1 and numbers[l.lap_number] == 1 and l.lap_uid]
    if len(used) < len(candidates):
        excluded["duplicate_identity"] += len(candidates) - len(used)
    times = [_official_time(l) for l in used]
    warnings = []
    if session.session_type != "Race":
        warnings.append("non_race_session")
    if MIN_LAPS <= len(used) < SMALL_SAMPLE:
        warnings.append("small_sample")
    if plan_circuit.strip() and plan_circuit.strip().casefold() != session.circuit_id.strip().casefold():
        warnings.append("circuit_differs")
    ready = len(used) >= MIN_LAPS
    return TelemetryPace(
        "ready" if ready else "insufficient", None, **identity,
        lap_times=tuple((l.lap_number, t) for l, t in zip(used, times)),
        lap_uids=tuple(l.lap_uid for l in used),
        excluded=tuple((r, excluded[r]) for r in EXCLUSION_REASONS if excluded[r]),
        median_s=statistics.median(times) if ready else None,
        best_s=min(times) if times else None, worst_s=max(times) if times else None,
        warnings=tuple(warnings),
        fuel=_resource(used, "fuel_used_l", "fuel_status"),
        energy=_resource(used, "energy_used_pct", "energy_status"))


def manual_delta(value: float | None, manual_text: str) -> float | None:
    """Calculated median minus the manual value; None when either is missing or invalid."""
    try:
        manual = float(manual_text.strip().replace(",", "."))
    except (AttributeError, ValueError):
        return None
    if value is None or not math.isfinite(manual) or manual <= 0:
        return None
    return value - manual

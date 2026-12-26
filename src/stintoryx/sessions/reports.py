"""Resumenes descriptivos de sesiones almacenadas, sin suponer telemetria LIVE.

Este modulo no lee LMU ni inspecciona la identidad del usuario. Solo resume
registros que HistoryStore ya valida. `verified_complete` describe la etiqueta
del registro: la autenticidad fisica la debe acreditar el adaptador de origen.
"""
from __future__ import annotations

from dataclasses import dataclass
from statistics import median
from typing import Literal

from .history import HistoryStore
from .models import LapRecord, Session, validate_id

Coverage = Literal["no_records", "all_records_marked_complete", "mixed_records", "no_complete_records"]


@dataclass(frozen=True)
class LapSummary:
    recorded: int
    marked_complete: int
    partial: int
    unverified: int
    first_number: int | None
    last_number: int | None
    best_seconds: float | None
    best_lap_number: int | None
    average_seconds: float | None
    median_seconds: float | None
    worst_seconds: float | None
    coverage: Coverage


@dataclass(frozen=True)
class SessionSummary:
    session: Session
    laps: LapSummary
    notes_count: int
    setup_trials_count: int
    sources_count: int
    source_kinds: tuple[str, ...]


def summarize_laps(laps: tuple[LapRecord, ...] | list[LapRecord]) -> LapSummary:
    """Summarize *recorded* laps, never inferred missing laps or race duration.

    No laptime is inferred for partial/unverified records. A record marked as
    verified by a source must still be checked against its original evidence.
    """
    items = tuple(laps)
    if any(not isinstance(lap, LapRecord) for lap in items):
        raise TypeError("Expected validated LapRecord objects")
    if len({lap.session_id for lap in items}) > 1:
        raise ValueError("Mixed session IDs")
    if len({lap.lap_number for lap in items}) != len(items):
        raise ValueError("Duplicate lap numbers")
    complete = [lap for lap in items if lap.status == "verified_complete"]
    partial = sum(lap.status == "partial" for lap in items)
    unverified = sum(lap.status == "unverified" for lap in items)
    if not items:
        coverage: Coverage = "no_records"
    elif len(complete) == len(items):
        coverage = "all_records_marked_complete"
    elif complete:
        coverage = "mixed_records"
    else:
        coverage = "no_complete_records"
    times = [float(lap.duration_s) for lap in complete]
    best = min(complete, key=lambda lap: (float(lap.duration_s), lap.lap_number)) if complete else None
    return LapSummary(
        recorded=len(items),
        marked_complete=len(complete),
        partial=partial,
        unverified=unverified,
        first_number=min((lap.lap_number for lap in items), default=None),
        last_number=max((lap.lap_number for lap in items), default=None),
        best_seconds=float(best.duration_s) if best else None,
        best_lap_number=best.lap_number if best else None,
        average_seconds=(sum(times) / len(times)) if times else None,
        median_seconds=float(median(times)) if times else None,
        worst_seconds=max(times) if times else None,
        coverage=coverage,
    )


def summarize_session(store: HistoryStore, session_id: str) -> SessionSummary | None:
    """Return known session metadata and counts, or None when not found."""
    if not isinstance(store, HistoryStore):
        raise TypeError("Expected HistoryStore")
    validate_id(session_id)
    session = store.get_session(session_id)
    if session is None:
        return None
    laps = store.list_laps(session_id)
    sources = store.list_sources(session_id)
    return SessionSummary(
        session=session,
        laps=summarize_laps(laps),
        notes_count=len(store.list_notes(session_id)),
        setup_trials_count=len(store.list_trials(session_id)),
        sources_count=len(sources),
        source_kinds=tuple(sorted({src.kind for src in sources})),
    )


def recent_summaries(store: HistoryStore, *, limit: int = 25) -> tuple[SessionSummary, ...]:
    """Return recent sessions in the order defined by HistoryStore.

    This is intentionally bounded and read-only; it does not create sports
    sessions from foreground game processes or infer missing timestamps.
    """
    if not isinstance(store, HistoryStore):
        raise TypeError("Expected HistoryStore")
    sessions = store.list_sessions(limit=limit)
    summaries = tuple(summarize_session(store, x.session_id) for x in sessions)
    return tuple(s for s in summaries if s is not None)

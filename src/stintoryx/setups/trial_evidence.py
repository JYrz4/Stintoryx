"""Fase 5: evidencia DESCRIPTIVA de ensayos manuales de reglajes.

Reutiliza review_trial (V6) y summarize_laps (F3A). No lee LMU/SVM,
no modifica setups y no interpreta las diferencias como causalidad.
Los estados de verificación provienen del adaptador, no de este módulo.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Literal

from stintoryx.sessions.models import LapRecord, Session, SetupTrial
from stintoryx.sessions.reports import LapSummary, summarize_laps
from .engine import TrialReview, review_trial

ObservedDirection = Literal[
    "lower_recorded_median", "higher_recorded_median", "equal_recorded_median"
]


@dataclass(frozen=True)
class TrialEvidence:
    trial: SetupTrial
    review: TrialReview
    baseline: LapSummary
    candidate: LapSummary
    comparison_available: bool
    median_delta_seconds: float | None
    median_delta_percent: float | None
    direction: ObservedDirection | None
    warning_codes: tuple[str, ...]


def _checked_laps(records: tuple[LapRecord, ...] | list[LapRecord], session: Session) -> LapSummary:
    """Rechaza mezclas e IDs erróneos antes de resumir registros."""
    if not isinstance(records, (tuple, list)):
        raise TypeError("Se requieren registros de vueltas en una secuencia.")
    if any(not isinstance(lap, LapRecord) for lap in records):
        raise TypeError("Solo se aceptan LapRecord validados.")
    if any(lap.session_id != session.session_id for lap in records):
        raise ValueError("Una vuelta pertenece a otra sesión.")
    return summarize_laps(records)


def assess_trial(
    trial: SetupTrial,
    baseline_session: Session,
    candidate_session: Session,
    baseline_laps: tuple[LapRecord, ...] | list[LapRecord],
    candidate_laps: tuple[LapRecord, ...] | list[LapRecord],
    *,
    conditions_comparable: bool,
) -> TrialEvidence:
    """Compara registros declarados completos solo si review_trial lo permite.

    El delta es mediana candidata menos mediana base. Un delta negativo
    describe un tiempo registrado inferior, NO un efecto causal del setup.
    """
    if not isinstance(trial, SetupTrial) or not isinstance(baseline_session, Session) or not isinstance(candidate_session, Session):
        raise TypeError("Se requieren entidades validadas de ensayo y sesión.")
    base = _checked_laps(baseline_laps, baseline_session)
    candidate = _checked_laps(candidate_laps, candidate_session)
    assessment = review_trial(
        trial, baseline_session, candidate_session,
        baseline_verified_laps=base.marked_complete,
        candidate_verified_laps=candidate.marked_complete,
        conditions_comparable=conditions_comparable,
    )
    warnings: list[str] = ["source_verification_external", "non_causal_observation"]
    if base.coverage != "all_records_marked_complete" or candidate.coverage != "all_records_marked_complete":
        warnings.append("incomplete_lap_coverage")
    if any(
        s.first_number is not None and s.last_number is not None and
        s.last_number - s.first_number + 1 != s.recorded
        for s in (base, candidate)
    ):
        warnings.append("missing_recorded_lap_numbers")
    if trial.decision != "undecided":
        warnings.append("preexisting_user_decision_not_evaluated")
    if not assessment.comparable:
        warnings.append("comparison_blocked")
        return TrialEvidence(trial, assessment, base, candidate, False, None, None, None, tuple(warnings))

    # review_trial exige >=2 laps declaradas completas por sesión; el resumen
    # garantiza que su mediana es finita y positiva cuando hay datos.
    if base.median_seconds is None or candidate.median_seconds is None:
        raise ValueError("Las medianas de vueltas completas no están disponibles.")
    delta = candidate.median_seconds - base.median_seconds
    # Valores de LapRecord son finitos, pero el porcentaje puede desbordar
    # cuando la mediana base es subnormal. Nunca exportar inf a una futura UI.
    try:
        percent = 100.0 * (delta / base.median_seconds)
    except OverflowError:
        percent = math.inf
    if not math.isfinite(percent):
        percent = None
        warnings.append("relative_delta_unrepresentable")
    direction: ObservedDirection = (
        "lower_recorded_median" if delta < 0 else
        "higher_recorded_median" if delta > 0 else
        "equal_recorded_median"
    )
    return TrialEvidence(trial, assessment, base, candidate, True, delta, percent, direction, tuple(warnings))

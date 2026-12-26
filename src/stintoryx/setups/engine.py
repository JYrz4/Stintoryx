"""Descriptive trial review extracted from the supplied F5A engine.

No setup prescription or diagnostic knowledge engine is integrated.
"""
from dataclasses import dataclass
from stintoryx.sessions.models import Session, SetupTrial

@dataclass(frozen=True)
class TrialReview:
    trial_id: str
    comparable: bool
    controlled_candidate: bool
    blockers: tuple[str, ...]
    cautions: tuple[str, ...]


def review_trial(
    trial: SetupTrial, baseline: Session, candidate: Session,
    *, baseline_verified_laps: int, candidate_verified_laps: int,
    conditions_comparable: bool,
) -> TrialReview:
    """Reutiliza SetupTrial de V3; solo admite una comparación DESCRIPTIVA.

    No infiere causalidad aunque el cambio sea único. Las cifras de vueltas
    deben venir del historial validado (no se obtienen de SVM/comentarios).
    """
    if not isinstance(trial, SetupTrial) or not isinstance(baseline, Session) or not isinstance(candidate, Session):
        raise TypeError("Se requieren entidades de sesión y ensayo verificadas.")
    if type(conditions_comparable) is not bool:
        raise ValueError("Estado de condiciones no válido.")
    for n in (baseline_verified_laps, candidate_verified_laps):
        if type(n) is not int or n < 0 or n > 10000:
            raise ValueError("Número de vueltas verificadas no válido.")
    blockers = []
    if trial.session_id != candidate.session_id:
        blockers.append("El ensayo no está vinculado a la sesión candidata.")
    if baseline.session_id == candidate.session_id:
        blockers.append("Se necesitan sesiones distintas para la comparación entre sesiones.")
    if (not baseline.car.label or not candidate.car.label
            or baseline.car.origin not in ("internal", "user")
            or candidate.car.origin not in ("internal", "user")
            or baseline.car.label.casefold() != candidate.car.label.casefold()):
        blockers.append("Identidad de coche no comparable/confirmada.")
    if (not baseline.track.label or not candidate.track.label
            or baseline.track.origin not in ("internal", "user")
            or candidate.track.origin not in ("internal", "user")
            or baseline.track.label.casefold() != candidate.track.label.casefold()):
        blockers.append("Identidad de circuito no comparable/confirmada.")
    if not conditions_comparable:
        blockers.append("Condiciones comparables no acreditadas.")
    if baseline_verified_laps < 2 or candidate_verified_laps < 2:
        blockers.append("Se requieren al menos dos vueltas completas verificadas por sesión.")
    if not trial.diff_verified:
        blockers.append("Diferencias internas del setup no verificadas.")
    if not trial.changed_internal_keys:
        blockers.append("Sin ningún parámetro interno cambiado que evaluar.")
    if len(trial.changed_internal_keys) > 1:
        blockers.append("Cambio múltiple: no es un ensayo de una sola variable.")
    comparable = not blockers
    cautions = (
        "La comparabilidad no demuestra causalidad: puede haber temperatura, tráfico, ritmo o aprendizaje.",
        "No hay recomendación de conservar/revertir sin resultado y feedback revisados.",
        "El nombre del parámetro no equivale a una escala ni unidad verificada de LMU.",
    )
    return TrialReview(trial.trial_id, comparable, comparable and trial.controlled_single_change,
                       tuple(blockers), cautions)

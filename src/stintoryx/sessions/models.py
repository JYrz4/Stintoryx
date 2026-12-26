"""Identidad y registro mínimo de sesiones LMU (sin leer archivos del juego).

Los estados de procedencia son declaraciones del ADAPTADOR, no inferencias de
este módulo. Los nombres de archivo nunca prueban coche ni circuito.
"""
from __future__ import annotations

import math
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

Origin = Literal["internal", "user", "folder", "unknown"]
SessionKind = Literal["practice", "qualifying", "race", "test", "unknown"]
SourceKind = Literal["svm", "duckdb", "xml", "live", "manual"]
LapStatus = Literal["unverified", "partial", "verified_complete"]
NoteKind = Literal["symptom", "feedback", "observation", "result"]
Decision = Literal["undecided", "keep", "revert"]

_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9:_-]{7,127}\Z", re.ASCII)
_PARAM_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9_.:-]{0,119}\Z", re.ASCII)
_ORIGINS = {"internal", "user", "folder", "unknown"}
_SESSION_KINDS = {"practice", "qualifying", "race", "test", "unknown"}
_SOURCE_KINDS = {"svm", "duckdb", "xml", "live", "manual"}
_LAP_STATES = {"unverified", "partial", "verified_complete"}
_NOTE_KINDS = {"symptom", "feedback", "observation", "result"}
_DECISIONS = {"undecided", "keep", "revert"}


class ModelError(ValueError):
    """Dato incorrecto; nunca contiene rutas ni contenidos de archivos privados."""


def new_id() -> str:
    return str(uuid.uuid4())


def validate_id(value: str) -> str:
    if not isinstance(value, str):
        raise ModelError("Identificador de sesión no válido.")
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError):
        raise ModelError("Identificador de sesión no válido.") from None
    if str(parsed) != value:
        raise ModelError("Identificador de sesión no válido.")
    return value


def _text(value: str, label: str, *, max_len: int = 180) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > max_len:
        raise ModelError(f"{label}: texto no válido.")
    if any(ord(c) < 32 for c in value):
        raise ModelError(f"{label}: contiene caracteres de control.")
    return value.strip()


def _instant(value: str | None, label: str) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 48:
        raise ModelError(f"{label}: fecha no válida.")
    try:
        instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ModelError(f"{label}: fecha no válida.") from None
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise ModelError(f"{label}: requiere zona horaria.")
    return instant.astimezone(timezone.utc)


def validate_source_key(key: str) -> str:
    """ID opaco del adaptador: evita guardar rutas absolutas en la BBDD."""
    if not isinstance(key, str) or not _ID_PATTERN.fullmatch(key):
        raise ModelError("Identificador de fuente no válido.")
    return key


@dataclass(frozen=True)
class Identity:
    label: str | None = None
    origin: Origin = "unknown"

    def __post_init__(self) -> None:
        if self.origin not in _ORIGINS:
            raise ModelError("Procedencia no reconocida.")
        if self.origin == "unknown":
            if self.label is not None:
                raise ModelError("Una identidad desconocida no puede llevar etiqueta verificada.")
        else:
            _text(self.label, "Identidad")


@dataclass(frozen=True)
class Session:
    session_id: str
    car: Identity = Identity()
    track: Identity = Identity()
    kind: SessionKind = "unknown"
    started_at: str | None = None
    ended_at: str | None = None

    def __post_init__(self) -> None:
        validate_id(self.session_id)
        if not isinstance(self.car, Identity) or not isinstance(self.track, Identity):
            raise ModelError("Identidad de coche/circuito no válida.")
        if self.kind not in _SESSION_KINDS:
            raise ModelError("Tipo de sesión no reconocido.")
        start = _instant(self.started_at, "Inicio")
        end = _instant(self.ended_at, "Fin")
        if end and not start:
            raise ModelError("El fin de sesión requiere un inicio.")
        if end and start and end < start:
            raise ModelError("El fin precede al inicio de sesión.")
        # Guardar fechas UTC canónicas: las ISO con offsets distintos no se
        # ordenan temporalmente si se comparan como texto en SQLite.
        if start is not None:
            object.__setattr__(self, "started_at", start.isoformat())
        if end is not None:
            object.__setattr__(self, "ended_at", end.isoformat())


@dataclass(frozen=True)
class SourceRef:
    session_id: str
    source_key: str
    kind: SourceKind

    def __post_init__(self) -> None:
        validate_id(self.session_id)
        validate_source_key(self.source_key)
        if self.kind not in _SOURCE_KINDS:
            raise ModelError("Tipo de fuente no reconocido.")


@dataclass(frozen=True)
class LapRecord:
    session_id: str
    lap_number: int
    status: LapStatus = "unverified"
    duration_s: float | None = None

    def __post_init__(self) -> None:
        validate_id(self.session_id)
        if isinstance(self.lap_number, bool) or not isinstance(self.lap_number, int) or not 1 <= self.lap_number <= 10000:
            raise ModelError("Número de vuelta no válido.")
        if self.status not in _LAP_STATES:
            raise ModelError("Estado de vuelta no reconocido.")
        if self.status == "verified_complete":
            if (isinstance(self.duration_s, bool) or not isinstance(self.duration_s, (int, float))
                or not math.isfinite(self.duration_s) or not 0 < self.duration_s <= 86400):
                raise ModelError("Una vuelta completa verificada requiere duración positiva y finita.")
        elif self.duration_s is not None:
            raise ModelError("No atribuir tiempos a vueltas no verificadas.")


@dataclass(frozen=True)
class Note:
    note_id: str
    session_id: str
    kind: NoteKind
    message: str

    def __post_init__(self) -> None:
        validate_id(self.note_id)
        validate_id(self.session_id)
        if self.kind not in _NOTE_KINDS:
            raise ModelError("Tipo de anotación no reconocido.")
        _text(self.message, "Anotación", max_len=2000)


@dataclass(frozen=True)
class SetupTrial:
    trial_id: str
    session_id: str
    changed_internal_keys: tuple[str, ...]
    diff_verified: bool
    symptom: str
    result: str
    decision: Decision = "undecided"

    def __post_init__(self) -> None:
        validate_id(self.trial_id)
        validate_id(self.session_id)
        if not isinstance(self.changed_internal_keys, tuple) or len(self.changed_internal_keys) > 64:
            raise ModelError("Lista de cambios no válida.")
        if any(not isinstance(p, str) or not _PARAM_PATTERN.fullmatch(p) for p in self.changed_internal_keys):
            raise ModelError("Nombre de parámetro no válido.")
        if len(set(self.changed_internal_keys)) != len(self.changed_internal_keys):
            raise ModelError("No repetir parámetros.")
        if type(self.diff_verified) is not bool:
            raise ModelError("Verificación no válida.")
        _text(self.symptom, "Síntoma", max_len=1000)
        _text(self.result, "Resultado", max_len=1000)
        if self.decision not in _DECISIONS:
            raise ModelError("Decisión no válida.")

    @property
    def controlled_single_change(self) -> bool:
        """Solo candidato a prueba univariable, NO demostración causal."""
        return self.diff_verified and len(self.changed_internal_keys) == 1

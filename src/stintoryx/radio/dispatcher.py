"""Árbitro determinista de comunicaciones para Stintoryx Race Engineer.

Consume EVENTOS con procedencia verificada por un adaptador externo, no LMU_Data.
No crea voces, widgets, archivos, hilos, conexiones ni colas de reproducción.
Un ciclo produce COMO MÁXIMO una decisión. Todo lo descartado queda descartado:
los avisos antiguos nunca se reproducen después como si aún fueran actuales.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from re import fullmatch
from typing import Literal


RadioSource = Literal["safety", "traffic", "multiclass", "strategy", "coaching"]
_KIND_RANK = {"safety": 0, "traffic": 1, "multiclass": 2, "strategy": 3, "coaching": 4}
_PRIORITY_CEILINGS = {"safety": 100, "traffic": 90, "multiclass": 60, "strategy": 60, "coaching": 30}
_CODE_PATTERN = r"[a-z][a-z0-9_]{0,63}"


def _number(name: str, value: float, *, minimum: float | None = None) -> None:
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not isfinite(value) or (minimum is not None and value < minimum)):
        raise ValueError(f"{name} inválido")


@dataclass(frozen=True)
class RadioCandidate:
    """Aviso calculado por otro motor sobre hechos validados, nunca datos crudos.

    event_id: identidad opaca ESTABLE del evento para reintentos del mismo evento.
    Eventos distintos deben usar IDs diferentes, incluso si comparten `code`.
    """
    event_id: str
    code: str
    source: RadioSource
    priority: int  # 0..100; al empatar se prioriza la clase de evento
    issued_at_s: float  # reloj monotónico, mismo origen que RadioFrame
    message_es: str
    message_en: str
    verified: bool
    ttl_s: float = 2.0


@dataclass(frozen=True)
class RadioFrame:
    timestamp_s: float
    session_id: str
    source_verified: bool
    driving: bool
    in_pit_lane: bool
    messages: tuple[RadioCandidate, ...] = ()


@dataclass(frozen=True)
class RadioPolicy:
    enabled: bool = True
    voice_enabled: bool = True
    display_enabled: bool = True
    allow_coaching_while_driving: bool = False
    minimum_gap_s: float = 2.0
    urgent_gap_s: float = 0.35
    urgent_priority: int = 90
    max_frame_gap_s: float = 3.0
    max_messages_per_frame: int = 32
    max_text_length: int = 180
    max_ttl_s: float = 5.0
    memory_duration_s: float = 60.0

    def __post_init__(self) -> None:
        for key in ("enabled", "voice_enabled", "display_enabled", "allow_coaching_while_driving"):
            if not isinstance(getattr(self, key), bool):
                raise ValueError(f"{key} inválido")
        for key, minimum in (("minimum_gap_s", 0), ("urgent_gap_s", 0),
                             ("max_frame_gap_s", 0), ("max_ttl_s", 0),
                             ("memory_duration_s", 0)):
            _number(key, getattr(self, key), minimum=minimum)
        if (self.minimum_gap_s <= 0 or self.urgent_gap_s <= 0
                or self.max_frame_gap_s <= 0 or self.max_ttl_s <= 0
                or self.memory_duration_s < self.max_ttl_s
                or self.urgent_gap_s > self.minimum_gap_s):
            raise ValueError("Duraciones incompatibles")
        for key, low, high in (("urgent_priority", 0, 100),
                               ("max_messages_per_frame", 1, 128),
                               ("max_text_length", 1, 500)):
            value = getattr(self, key)
            if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                raise ValueError(f"{key} inválido")


@dataclass(frozen=True)
class RadioDecision:
    """Texto elegible; consumidor responsable de reproducir/renderizar de verdad."""
    code: str
    source: RadioSource
    priority: int
    event_id: str
    timestamp_s: float
    message_es: str
    message_en: str
    speak: bool
    display: bool


class RadioDispatcher:
    """Una única salida lógica para spotter, seguridad, estrategia y formación.

    Nunca mantiene cola diferida. Todas las entradas se validan ANTES de tocar
    estado, y los cambios de sesión o discontinuidades invalidan la memoria.
    """
    def __init__(self, policy: RadioPolicy | None = None):
        self.policy = policy if policy is not None else RadioPolicy()
        self.reset()

    def reset(self) -> None:
        self._session: str | None = None
        self._last_frame_s: float | None = None
        self._last_output_s: float | None = None
        self._last_urgent_s: float | None = None
        self._emitted_ids: dict[str, float] = {}

    def _validate(self, frame: RadioFrame) -> None:
        if not isinstance(frame, RadioFrame):
            raise TypeError("RadioFrame requerido")
        _number("timestamp_s", frame.timestamp_s, minimum=0)
        if (not isinstance(frame.session_id, str) or not 1 <= len(frame.session_id) <= 128
                or not frame.session_id.strip() or any(ord(c) < 32 for c in frame.session_id)):
            raise ValueError("session_id inválido")
        for key in ("source_verified", "driving", "in_pit_lane"):
            if not isinstance(getattr(frame, key), bool):
                raise ValueError("Contexto inválido")
        if (not isinstance(frame.messages, tuple)
                or len(frame.messages) > self.policy.max_messages_per_frame):
            raise ValueError("Cantidad de mensajes inválida")
        for msg in frame.messages:
            if not isinstance(msg, RadioCandidate):
                raise ValueError("Mensaje inválido")
            if (not isinstance(msg.event_id, str) or not 1 <= len(msg.event_id) <= 128
                    or not msg.event_id.strip() or any(ord(c) < 32 for c in msg.event_id)):
                raise ValueError("Identidad de evento inválida")
            if not isinstance(msg.code, str) or fullmatch(_CODE_PATTERN, msg.code) is None:
                raise ValueError("Código inválido")
            if not isinstance(msg.source, str) or msg.source not in _KIND_RANK:
                raise ValueError("Tipo de fuente inválido")
            if (isinstance(msg.priority, bool) or not isinstance(msg.priority, int)
                    or not 0 <= msg.priority <= _PRIORITY_CEILINGS[msg.source]):
                raise ValueError("Prioridad inválida")
            _number("issued_at_s", msg.issued_at_s, minimum=0)
            _number("ttl_s", msg.ttl_s, minimum=0)
            if not 0 < msg.ttl_s <= self.policy.max_ttl_s:
                raise ValueError("Caducidad inválida")
            if not isinstance(msg.verified, bool):
                raise ValueError("Flag de verificación inválido")
            for key in ("message_es", "message_en"):
                value = getattr(msg, key)
                if (not isinstance(value, str) or not value.strip()
                    or len(value) > self.policy.max_text_length
                    or any(ord(c) < 32 for c in value)):
                    raise ValueError("Texto inválido")

    def process(self, frame: RadioFrame) -> RadioDecision | None:
        self._validate(frame)
        p, now = self.policy, frame.timestamp_s
        if (not p.enabled or not frame.source_verified or not frame.driving
                or (not p.voice_enabled and not p.display_enabled)):
            self.reset()
            return None
        if frame.session_id != self._session:
            self.reset()
            self._session = frame.session_id
        elif self._last_frame_s is not None:
            if now <= self._last_frame_s:
                return None  # no consumir duplicados ni tiempo antiguo
            if now - self._last_frame_s > p.max_frame_gap_s:
                self.reset()
                self._session = frame.session_id
        self._last_frame_s = now
        # Cota de memoria, sin conservar mensajes o datos personales.
        self._emitted_ids = {eid: time for eid, time in self._emitted_ids.items()
                             if now - time <= p.memory_duration_s}
        valid = []
        for msg in frame.messages:
            if not msg.verified or msg.event_id in self._emitted_ids:
                continue
            age = now - msg.issued_at_s
            if age < 0 or age >= msg.ttl_s:
                continue  # no entregamos mensajes futuros ni antiguos
            if frame.in_pit_lane and msg.source != "safety":
                continue
            if msg.source == "coaching" and not p.allow_coaching_while_driving:
                continue
            valid.append(msg)
        if not valid:
            return None
        # Prioridad total determinista e independiente del orden de llegada.
        valid.sort(key=lambda m: (-m.priority, _KIND_RANK[m.source], -m.issued_at_s, m.event_id))
        winner = valid[0]
        urgent = winner.source in ("safety", "traffic") and winner.priority >= p.urgent_priority
        if self._last_output_s is not None:
            delta = now - self._last_output_s
            if urgent:
                if self._last_urgent_s is not None and now - self._last_urgent_s < p.urgent_gap_s:
                    return None
            elif delta < p.minimum_gap_s:
                return None
        self._emitted_ids[winner.event_id] = now
        self._last_output_s = now
        if urgent:
            self._last_urgent_s = now
        return RadioDecision(code=winner.code, source=winner.source,
                             priority=winner.priority, event_id=winner.event_id,
                             timestamp_s=now, message_es=winner.message_es,
                             message_en=winner.message_en,
                             speak=p.voice_enabled, display=p.display_enabled)

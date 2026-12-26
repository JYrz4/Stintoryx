"""Stintoryx — core/app_state.py

AppState: fuente central de verdad para el estado de la aplicación.

Filosofía:
- La UI NO mantiene estado independiente incompatible con AppState.
- Cualquier cambio de estado pasa por AppState.update_*().
- AppState publica eventos en el EventBus cuando cambia.
- La UI se suscribe a esos eventos (vía QtEventBridge, NO directamente,
  para thread safety) y actualiza sus widgets en respuesta.

Eventos publicados:
- "state.changed"             : payload = dict con todos los campos (snapshot).
- "state.core_state"          : payload = (old_value, new_value).
- "state.core_message"        : payload = (old_value, new_value).
- "state.active_task"         : payload = (old_value, new_value).
- "state.gaming_mode"         : payload = (old_value, new_value).
- "state.voice_enabled"       : payload = (old_value, new_value).
- "state.ai_status"           : payload = (old_value, new_value).
- "state.hardware_status"     : payload = (old_value, new_value).
- "state.last_error"          : payload = (old_value, new_value).

El evento "state.changed" se publica después de cualquier cambio específico,
así que un suscriptor puede escuchar solo "state.changed" para refrescar toda
la UI, o eventos específicos para refrescar solo un widget.

Diseño:
- Sin Qt ni dependencias externas.
- Thread-safe via RLock (reentrant; permite que un callback de EventBus
  modifique AppState sin deadlock, porque publish es síncrono y corre
  en el mismo thread).
- Defaults razonables para arrancar la app sin configurar nada.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Optional

from .event_bus import EventBus


# Valores por defecto — reflejan el estado de un JARVIS recién arrancado
# sin configurar providers ni hardware.
_DEFAULT_CORE_STATE = "idle"
_DEFAULT_CORE_MESSAGE = "System ready"
_DEFAULT_ACTIVE_TASK: Optional[str] = None
_DEFAULT_GAMING_MODE = False
_DEFAULT_VOICE_ENABLED = False
_DEFAULT_AI_STATUS = "not_configured"
_DEFAULT_HARDWARE_STATUS = "simulated/offline"
_DEFAULT_LAST_ERROR: Optional[str] = None


@dataclass
class AppState:
    """Estado central de JARVIS.

    No modificar campos directamente; usar update_*() para que se publiquen
    eventos. Acceder directamente es válido para lectura.

    Thread-safe: usa RLock interno para garantizar atomicidad de
    _set_field (read-modify-publish), snapshot() y reset_to_defaults().
    """

    core_state: str = _DEFAULT_CORE_STATE
    core_message: str = _DEFAULT_CORE_MESSAGE
    active_task: Optional[str] = _DEFAULT_ACTIVE_TASK
    gaming_mode: bool = _DEFAULT_GAMING_MODE
    voice_enabled: bool = _DEFAULT_VOICE_ENABLED
    ai_status: str = _DEFAULT_AI_STATUS
    hardware_status: str = _DEFAULT_HARDWARE_STATUS
    last_error: Optional[str] = _DEFAULT_LAST_ERROR

    # EventBus se inicializa en __post_init__ para no requerirlo como arg.
    _event_bus: EventBus = field(default_factory=EventBus, repr=False, compare=False)
    # Lock reentrant para thread safety. RLock permite reentrancy del mismo
    # thread (un callback de EventBus puede modificar AppState sin deadlock).
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False, compare=False)

    def __post_init__(self) -> None:
        # Si alguien creó AppState() sin pasar event_bus, creamos uno interno.
        # Pero lo normal es pasar el mismo bus que usa el resto de la app.
        if self._event_bus is None:
            self._event_bus = EventBus()

    # ------------------------------------------------------------------
    # Wiring
    # ------------------------------------------------------------------
    @property
    def event_bus(self) -> EventBus:
        return self._event_bus

    @event_bus.setter
    def event_bus(self, bus: EventBus) -> None:
        """Permite inyectar el EventBus después de la construcción."""
        with self._lock:
            self._event_bus = bus

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _set_field(self, field_name: str, new_value: Any) -> bool:
        """Actualiza un campo y publica eventos específicos + state.changed.

        Devuelve True si el valor cambió (y se publicaron eventos),
        False si el valor era igual (no se publican eventos).

        Atómico bajo _lock: read-old, set-new, publish. RLock reentrant
        para que un callback de EventBus (que corre en el mismo thread que
        publish) pueda llamar a otro update_*() sin deadlock.
        """
        with self._lock:
            old_value = getattr(self, field_name)
            if old_value == new_value:
                return False
            # Setattr directo al campo (no al _event_bus ni al _lock).
            object.__setattr__(self, field_name, new_value)
            # Snapshot bajo lock para que sea consistente con el cambio.
            snapshot = self._snapshot_locked()
            # Publicar dentro del lock: si un callback modifica AppState,
            # el RLock permite la reentrada. La publicación de EventBus usa
            # su propio lock, no se anida con _lock de AppState.
            self._event_bus.publish(f"state.{field_name}", (old_value, new_value))
            self._event_bus.publish("state.changed", snapshot)
            return True

    def snapshot(self) -> dict:
        """Devuelve un dict con todos los campos (copia para evitar mutación externa)."""
        with self._lock:
            return self._snapshot_locked()

    def _snapshot_locked(self) -> dict:
        """snapshot asumiendo que el llamador ya tiene el lock."""
        return {
            "core_state": self.core_state,
            "core_message": self.core_message,
            "active_task": self.active_task,
            "gaming_mode": self.gaming_mode,
            "voice_enabled": self.voice_enabled,
            "ai_status": self.ai_status,
            "hardware_status": self.hardware_status,
            "last_error": self.last_error,
        }

    # ------------------------------------------------------------------
    # Updates específicos
    # ------------------------------------------------------------------
    def update_core_state(self, value: str) -> bool:
        """Actualiza core_state (e.g. 'idle' -> 'processing')."""
        return self._set_field("core_state", value)

    def update_core_message(self, value: str) -> bool:
        return self._set_field("core_message", value)

    def update_active_task(self, value: Optional[str]) -> bool:
        return self._set_field("active_task", value)

    def update_gaming_mode(self, value: bool) -> bool:
        return self._set_field("gaming_mode", value)

    def update_voice_enabled(self, value: bool) -> bool:
        return self._set_field("voice_enabled", value)

    def update_ai_status(self, value: str) -> bool:
        return self._set_field("ai_status", value)

    def update_hardware_status(self, value: str) -> bool:
        return self._set_field("hardware_status", value)

    def update_last_error(self, value: Optional[str]) -> bool:
        return self._set_field("last_error", value)

    # ------------------------------------------------------------------
    # Reset
    # ------------------------------------------------------------------
    def reset_to_defaults(self) -> None:
        """Resets todos los campos a sus defaults. Publica state.changed al final."""
        with self._lock:
            self.core_state = _DEFAULT_CORE_STATE
            self.core_message = _DEFAULT_CORE_MESSAGE
            self.active_task = _DEFAULT_ACTIVE_TASK
            self.gaming_mode = _DEFAULT_GAMING_MODE
            self.voice_enabled = _DEFAULT_VOICE_ENABLED
            self.ai_status = _DEFAULT_AI_STATUS
            self.hardware_status = _DEFAULT_HARDWARE_STATUS
            self.last_error = _DEFAULT_LAST_ERROR
            snapshot = self._snapshot_locked()
        # Publicar fuera del lock para que callbacks puedan leer AppState
        # sin necesidad de adquirir el lock (aunque podrían; el RLock es reentrant).
        self._event_bus.publish("state.changed", snapshot)

"""Stintoryx — ui/event_bridge.py

QtEventBridge: puente thread-safe entre EventBus y widgets Qt.

Arquitectura:

    Worker / Core thread
           │
           ▼
        EventBus           (thread-safe, RLock reentrant)
           │
           ▼
   QtEventBridge._on_*    (callback síncrono; puede correr en cualquier thread)
           │
           ▼  emit() Qt Signal
   Qt event queue         (Qt decide: DirectConnection si mismo thread,
           │                QueuedConnection si thread distinto)
           ▼
      UI thread
           │
           ▼
       Widget slot

Sin este puente, un callback de EventBus que se ejecute desde un worker
thread modificaría directamente widgets Qt → undefined behavior, crashes,
o warnings de Qt sobre uso cross-thread de QObjects.

Con este puente, Qt marshaling automático garantiza que el slot del widget
se ejecuta siempre en el UI thread.

El bridge debe crearse en el UI thread (después de QApplication) para que
su thread affinity sea correcta. Si un worker thread emite la señal, Qt
ve que el receptor (widget) vive en el UI thread y usa QueuedConnection.

Señales expuestas (explicit, no genéricas):
- state_changed = Signal(object)   payload = dict snapshot
- jarvis_response = Signal(object)  payload = {"text": str}
- user_command = Signal(object)    payload = {"text": str}
- telemetry_updated = Signal(object)  payload = TelemetrySnapshot
- telemetry_status = Signal(object)   payload = {"enabled": bool}
- activity_appended = Signal(object)  payload = ActivityEntry
- activity_cleared = Signal()
- diagnostic_started = Signal()
- diagnostic_completed = Signal(object)  payload = DiagnosticReport
- diagnostic_failed = Signal(object)     payload = {"error": str}

Si en el futuro se necesitan más eventos, añadir señales explícitas aquí.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Signal

if TYPE_CHECKING:
    from stintoryx.core.event_bus import EventBus


class QtEventBridge(QObject):
    """Puente entre EventBus (thread-safe Python) y Qt Signals (UI thread).

    El bridge se crea en el UI thread. Se subscribe a eventos del EventBus.
    Cuando un callback de EventBus dispara (potencialmente desde un worker
    thread), emite la señal Qt correspondiente. Qt decide la conexión:
    - DirectConnection si el receptor vive en el mismo thread que el emisor
      (caso normal cuando todo es síncrono en UI thread).
    - QueuedConnection si el receptor vive en otro thread (caso worker).
    En ambos casos, el slot del receptor corre en el thread correcto.
    """

    # Señales Qt (declaradas a nivel de clase — requisito de PySide6).
    # payload es siempre `object` para máxima flexibilidad.
    state_changed = Signal(object)
    jarvis_response = Signal(object)
    user_command = Signal(object)
    telemetry_updated = Signal(object)
    telemetry_status = Signal(object)
    activity_appended = Signal(object)
    activity_cleared = Signal()
    diagnostic_started = Signal()
    diagnostic_completed = Signal(object)
    diagnostic_failed = Signal(object)
    # #011-A Game Assistant context events.
    game_session_started = Signal(object)
    game_session_ended = Signal(object)
    game_session_updated = Signal(object)
    game_active_changed = Signal(object)
    game_current_changed = Signal(object)
    game_settings_changed = Signal(object)
    # #011-B Live Vision events. Frame bytes only appear in the explicit
    # manual_capture_ready event; status events contain metadata only.
    vision_status_changed = Signal(object)
    vision_enabled_changed = Signal(object)
    vision_manual_capture_ready = Signal(object)

    def __init__(self, event_bus: "EventBus", parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._bus = event_bus
        # Suscribirse a eventos. Los callbacks corren en el thread que
        # llama a publish(); pueden ser UI thread o worker thread.
        self._bus.subscribe("state.changed", self._on_state_changed)
        self._bus.subscribe("jarvis.response", self._on_jarvis_response)
        self._bus.subscribe("user.command", self._on_user_command)
        self._bus.subscribe("telemetry.updated", self._on_telemetry_updated)
        self._bus.subscribe("telemetry.status", self._on_telemetry_status)
        self._bus.subscribe("activity.appended", self._on_activity_appended)
        self._bus.subscribe("activity.cleared", self._on_activity_cleared)
        self._bus.subscribe("diagnostic.started", self._on_diagnostic_started)
        self._bus.subscribe("diagnostic.completed", self._on_diagnostic_completed)
        self._bus.subscribe("diagnostic.failed", self._on_diagnostic_failed)
        self._bus.subscribe("game.session_started", self._on_game_session_started)
        self._bus.subscribe("game.session_ended", self._on_game_session_ended)
        self._bus.subscribe("game.session_updated", self._on_game_session_updated)
        self._bus.subscribe("game.active_changed", self._on_game_active_changed)
        self._bus.subscribe("game.current_changed", self._on_game_current_changed)
        self._bus.subscribe("game.settings_changed", self._on_game_settings_changed)
        self._bus.subscribe("vision.status_changed", self._on_vision_status_changed)
        self._bus.subscribe("vision.enabled_changed", self._on_vision_enabled_changed)
        self._bus.subscribe("vision.manual_capture_ready", self._on_vision_manual_capture_ready)

    # ------------------------------------------------------------------
    # EventBus callbacks (cualquier thread) → emiten Qt Signals
    # ------------------------------------------------------------------
    def _on_state_changed(self, payload) -> None:
        self.state_changed.emit(payload)

    def _on_jarvis_response(self, payload) -> None:
        self.jarvis_response.emit(payload)

    def _on_user_command(self, payload) -> None:
        self.user_command.emit(payload)

    def _on_telemetry_updated(self, payload) -> None:
        self.telemetry_updated.emit(payload)

    def _on_telemetry_status(self, payload) -> None:
        self.telemetry_status.emit(payload)

    def _on_activity_appended(self, payload) -> None:
        self.activity_appended.emit(payload)

    def _on_activity_cleared(self, _payload) -> None:
        self.activity_cleared.emit()

    def _on_diagnostic_started(self, _payload) -> None:
        self.diagnostic_started.emit()

    def _on_diagnostic_completed(self, payload) -> None:
        self.diagnostic_completed.emit(payload)

    def _on_diagnostic_failed(self, payload) -> None:
        self.diagnostic_failed.emit(payload)

    def _on_game_session_started(self, payload) -> None:
        self.game_session_started.emit(payload)

    def _on_game_session_ended(self, payload) -> None:
        self.game_session_ended.emit(payload)

    def _on_game_session_updated(self, payload) -> None:
        self.game_session_updated.emit(payload)

    def _on_game_active_changed(self, payload) -> None:
        self.game_active_changed.emit(payload)

    def _on_game_current_changed(self, payload) -> None:
        self.game_current_changed.emit(payload)

    def _on_game_settings_changed(self, payload) -> None:
        self.game_settings_changed.emit(payload)

    def _on_vision_status_changed(self, payload) -> None:
        self.vision_status_changed.emit(payload)

    def _on_vision_enabled_changed(self, payload) -> None:
        self.vision_enabled_changed.emit(payload)

    def _on_vision_manual_capture_ready(self, payload) -> None:
        self.vision_manual_capture_ready.emit(payload)

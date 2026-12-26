"""Stintoryx — core/event_bus.py

EventBus ligero, desacoplado, thread-safe.

Uso:
    bus = EventBus()
    bus.subscribe("user.command", my_callback)
    bus.publish("user.command", {"text": "hola jarvis"})

Diseño:
- Sin dependencias externas (no Qt, no asyncio).
- Thread-safe via RLock (reentrant; callbacks pueden publicar eventos sin deadlock).
- Múltiples suscriptores por evento, orden de suscripción conservado.
- Si un callback lanza, se loguea y se continúa con el siguiente (no rompe la cadena).
- publish() es síncrono: los callbacks se ejecutan en el thread que llama a publish.

Para comunicación UI ↔ CORE, el patrón recomendado es:
- Lógica de CORE publica eventos en el EventBus.
- UI se suscribe a esos eventos y usa QMetaObject.invokeMethod / QTimer.singleShot(0, ...)
  para marshal de vuelta al thread de Qt si es necesario.

No usar este EventBus para tráfico masivo; está pensado para eventos discretos
de control y estado.
"""

from __future__ import annotations

import logging
import threading
from collections import defaultdict
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


class EventBus:
    """EventBus pub/sub ligero, thread-safe."""

    def __init__(self) -> None:
        # event_name -> list of callbacks (orden de suscripción conservado)
        self._subscribers: Dict[str, List[Callable[[Any], None]]] = defaultdict(list)
        # RLock: reentrant para que un callback pueda publish sin deadlock.
        self._lock = threading.RLock()
        # Stats para diagnóstico / tests.
        self._publish_count: int = 0
        self._last_event: Optional[str] = None

    # ------------------------------------------------------------------
    # API pública
    # ------------------------------------------------------------------
    def subscribe(self, event_name: str, callback: Callable[[Any], None]) -> None:
        """Suscribe `callback` a `event_name`. Idempotente: no añade duplicados."""
        if not callable(callback):
            raise TypeError(f"callback must be callable, got {type(callback)!r}")
        with self._lock:
            subs = self._subscribers[event_name]
            if callback in subs:
                logger.debug("subscribe: %r already subscribed to %r", callback, event_name)
                return
            subs.append(callback)
            logger.debug("subscribe: %r -> %r (total: %d)", event_name, callback, len(subs))

    def unsubscribe(self, event_name: str, callback: Callable[[Any], None]) -> bool:
        """Desuscribe `callback` de `event_name`. Devuelve True si estaba suscrito."""
        with self._lock:
            subs = self._subscribers[event_name]
            if callback not in subs:
                return False
            subs.remove(callback)
            logger.debug("unsubscribe: %r from %r (remaining: %d)", callback, event_name, len(subs))
            if not subs:
                # Limpieza: evitar acúmulo de claves vacías.
                del self._subscribers[event_name]
            return True

    def publish(self, event_name: str, payload: Any = None) -> None:
        """Publica `event_name` con `payload` (cualquier objeto, incluyendo None).

        Ejecuta los callbacks síncronamente en el thread actual. Si un callback
        lanza, se loguea y se continúa con el siguiente.
        """
        # Snapshot de la lista bajo lock para no iterar sobre la estructura
        # compartida si un callback suscribe/desuscribe durante la iteración.
        with self._lock:
            subs = list(self._subscribers.get(event_name, []))
            self._publish_count += 1
            self._last_event = event_name

        for callback in subs:
            try:
                callback(payload)
            except Exception as exc:
                # Callback repr and exception text can contain event payloads.
                logger.error(
                    "Event callback failed (event=%s, error_type=%s); continuing with next",
                    event_name, type(exc).__name__,
                )

    # ------------------------------------------------------------------
    # Diagnóstico (para tests / logs; no usar en hot path)
    # ------------------------------------------------------------------
    def subscriber_count(self, event_name: str) -> int:
        with self._lock:
            return len(self._subscribers.get(event_name, []))

    @property
    def publish_count(self) -> int:
        with self._lock:
            return self._publish_count

    @property
    def last_event(self) -> Optional[str]:
        with self._lock:
            return self._last_event

    def clear(self) -> None:
        """Vacía todos los suscriptores. Útil para tests."""
        with self._lock:
            self._subscribers.clear()
            self._publish_count = 0
            self._last_event = None

"""Smoke test de AppState concurrente.

Verifica que AppState con su RLock interno soporta updates desde
múltiples threads sin:
- excepciones;
- snapshots inválidos (campos ausentes o None espúrios);
- deadlock del EventBus (RLock reentrant + EventBus RLock).

No verificamos un valor final concreto porque hay carreras intencionadas
entre threads. Solo garantizamos que el sistema NO se rompe.
"""

from __future__ import annotations

import sys
import os
import threading
import random

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from stintoryx.core.event_bus import EventBus
from stintoryx.core.app_state import AppState


def test_concurrent_updates_no_exceptions():
    """Múltiples threads haciendo update_*() no rompen nada."""
    bus = EventBus()
    state = AppState(_event_bus=bus)

    # Subscriber que recibe state.changed y lee el snapshot (para forzar
    # concurrencia de lectura/escritura).
    snapshots_received: list[dict] = []
    snapshots_lock = threading.Lock()

    def on_state_changed(payload):
        if isinstance(payload, dict):
            with snapshots_lock:
                snapshots_received.append(payload)

    bus.subscribe("state.changed", on_state_changed)

    exceptions: list[Exception] = []

    def worker(seed: int):
        rng = random.Random(seed)
        try:
            for _ in range(50):
                # Leer snapshot (escritura concurrente)
                _ = state.snapshot()
                # Updates aleatorios a distintos campos
                choice = rng.randint(0, 4)
                if choice == 0:
                    state.update_core_state(rng.choice(["idle", "processing", "executing"]))
                elif choice == 1:
                    state.update_gaming_mode(rng.choice([True, False]))
                elif choice == 2:
                    state.update_ai_status(rng.choice(["online", "offline", "not_configured"]))
                elif choice == 3:
                    state.update_active_task(rng.choice([None, "build", "deploy", "test"]))
                else:
                    state.update_last_error(rng.choice([None, "disk full", "timeout", "ok"]))
        except Exception as e:
            exceptions.append(e)

    N_THREADS = 8
    threads = [threading.Thread(target=worker, args=(i,)) for i in range(N_THREADS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10.0)

    # No excepciones
    assert exceptions == [], f"excepciones en workers: {exceptions}"
    # Al menos algunos snapshots fueron recibidos (state.changed publicado)
    assert len(snapshots_received) > 0, "no se recibieron snapshots"
    print(f"  OK — {N_THREADS} threads × 50 updates = {N_THREADS * 50} ops, 0 excepciones")


def test_snapshot_always_valid_schema():
    """Bajo concurrencia, snapshot() siempre devuelve los 8 campos con tipos correctos."""
    bus = EventBus()
    state = AppState(_event_bus=bus)

    invalid_snapshots: list[str] = []
    invalid_lock = threading.Lock()

    EXPECTED_FIELDS = {
        "core_state", "core_message", "active_task", "gaming_mode",
        "voice_enabled", "ai_status", "hardware_status", "last_error",
    }

    def reader():
        for _ in range(100):
            snap = state.snapshot()
            # Verificar que tiene exactamente los 8 campos esperados
            if set(snap.keys()) != EXPECTED_FIELDS:
                with invalid_lock:
                    invalid_snapshots.append(f"keys wrong: {set(snap.keys())}")
                continue
            # Verificar tipos básicos
            if not isinstance(snap["core_state"], str):
                with invalid_lock:
                    invalid_snapshots.append(f"core_state not str: {snap['core_state']!r}")
            if not isinstance(snap["gaming_mode"], bool):
                with invalid_lock:
                    invalid_snapshots.append(f"gaming_mode not bool: {snap['gaming_mode']!r}")

    def writer():
        for i in range(100):
            state.update_core_state(f"state_{i}")
            state.update_gaming_mode(i % 2 == 0)

    N_READERS = 4
    N_WRITERS = 2
    threads = []
    for _ in range(N_READERS):
        threads.append(threading.Thread(target=reader))
    for _ in range(N_WRITERS):
        threads.append(threading.Thread(target=writer))

    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10.0)

    assert invalid_snapshots == [], \
        f"snapshots inválidos: {invalid_snapshots[:5]}"
    print(f"  OK — {N_READERS} readers + {N_WRITERS} writers concurrentes, snapshots siempre válidos")


def test_no_deadlock_with_reentrant_publish():
    """Un callback de EventBus que modifica AppState (mismo thread) no deadlock."""
    bus = EventBus()
    state = AppState(_event_bus=bus)

    done = threading.Event()

    def callback(payload):
        # Desde dentro del callback, modificar AppState.
        # Esto causa reentrancy: publish() -> callback -> update_*() ->
        #   _set_field (toma _lock, reentrant) -> publish() -> callback...
        state.update_active_task(f"derived-{payload}")

    bus.subscribe("state.core_state", callback)

    def trigger():
        state.update_core_state("processing")
        done.set()

    t = threading.Thread(target=trigger)
    t.start()
    # Si hay deadlock, este join timeoutea
    t.join(timeout=5.0)
    assert done.is_set(), "deadlock: thread no terminó en 5s"
    assert state.core_state == "processing"
    print("  OK — reentrant publish + AppState update sin deadlock")


if __name__ == "__main__":
    print("=== AppState Concurrent tests ===")
    test_concurrent_updates_no_exceptions()
    test_snapshot_always_valid_schema()
    test_no_deadlock_with_reentrant_publish()
    print("\nTodos los tests de AppState concurrente pasaron.")

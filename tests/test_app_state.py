"""Tests para core/app_state.py — independientes de Qt."""

from __future__ import annotations

import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from stintoryx.core.app_state import AppState
from stintoryx.core.event_bus import EventBus


def test_default_state():
    """AppState recién creado tiene todos los defaults."""
    state = AppState()
    assert state.core_state == "idle"
    assert state.core_message == "System ready"
    assert state.active_task is None
    assert state.gaming_mode is False
    assert state.voice_enabled is False
    assert state.ai_status == "not_configured"
    assert state.hardware_status == "simulated/offline"
    assert state.last_error is None
    print("  OK — defaults correctos")


def test_injected_event_bus():
    """AppState usa el EventBus inyectado, no uno propio."""
    bus = EventBus()
    state = AppState(_event_bus=bus)
    assert state.event_bus is bus
    print("  OK — EventBus inyectado")


def test_state_update_publishes_events():
    """update_core_state publica eventos específicos y state.changed."""
    bus = EventBus()
    state = AppState(_event_bus=bus)
    specific_events = []
    changed_events = []
    bus.subscribe("state.core_state", lambda p: specific_events.append(p))
    bus.subscribe("state.changed", lambda p: changed_events.append(p))

    changed = state.update_core_state("processing")
    assert changed is True
    assert len(specific_events) == 1
    assert specific_events[0] == ("idle", "processing")
    assert len(changed_events) == 1
    assert changed_events[0]["core_state"] == "processing"
    print("  OK — update publica eventos")


def test_no_change_no_event():
    """update con valor igual no publica eventos."""
    bus = EventBus()
    state = AppState(_event_bus=bus)
    received = []
    bus.subscribe("state.core_state", lambda p: received.append(p))
    bus.subscribe("state.changed", lambda p: received.append(p))

    changed = state.update_core_state("idle")  # igual al default
    assert changed is False
    assert received == [], f"no debería publicar: {received}"
    print("  OK — sin cambio no publica")


def test_gaming_mode_update():
    """Toggle de gaming_mode publica con old/new."""
    bus = EventBus()
    state = AppState(_event_bus=bus)
    events = []
    bus.subscribe("state.gaming_mode", lambda p: events.append(p))
    bus.subscribe("state.changed", lambda p: events.append(("changed", p["gaming_mode"])))

    state.update_gaming_mode(True)
    assert events[0] == (False, True)
    assert events[1] == ("changed", True)
    assert state.gaming_mode is True

    state.update_gaming_mode(False)
    assert state.gaming_mode is False
    print("  OK — gaming_mode toggle")


def test_snapshot_is_copy():
    """snapshot() devuelve una copia; mutar no afecta AppState."""
    state = AppState()
    snap = state.snapshot()
    snap["core_state"] = "MUTATED"
    snap["gaming_mode"] = "MUTATED"
    # AppState no debe verse afectado
    assert state.core_state == "idle"
    assert state.gaming_mode is False
    print("  OK — snapshot es copia")


def test_all_update_methods():
    """Cada update_* publica su evento específico."""
    bus = EventBus()
    state = AppState(_event_bus=bus)
    received = {"core_state": [], "core_message": [], "active_task": [],
                "gaming_mode": [], "voice_enabled": [], "ai_status": [],
                "hardware_status": [], "last_error": []}
    for name in received.keys():
        bus.subscribe(f"state.{name}", lambda p, n=name: received[n].append(p))

    state.update_core_state("executing")
    state.update_core_message("Trabajando")
    state.update_active_task("build")
    state.update_gaming_mode(True)
    state.update_voice_enabled(True)
    state.update_ai_status("online")
    state.update_hardware_status("connected")
    state.update_last_error("disk full")

    assert state.core_state == "executing"
    assert state.core_message == "Trabajando"
    assert state.active_task == "build"
    assert state.gaming_mode is True
    assert state.voice_enabled is True
    assert state.ai_status == "online"
    assert state.hardware_status == "connected"
    assert state.last_error == "disk full"

    # Cada lista debe tener 1 evento (old, new)
    for name, events in received.items():
        assert len(events) == 1, f"{name}: esperado 1 evento, got {len(events)}"
        old, new = events[0]
        assert new == getattr(state, name), f"{name}: payload inconsistent"
    print("  OK — todos los update_* publican")


def test_reset_to_defaults():
    """reset_to_defaults restaura todos los campos y publica state.changed."""
    bus = EventBus()
    state = AppState(_event_bus=bus)
    state.update_core_state("executing")
    state.update_gaming_mode(True)

    changed_events = []
    bus.subscribe("state.changed", lambda p: changed_events.append(p))

    state.reset_to_defaults()

    assert state.core_state == "idle"
    assert state.gaming_mode is False
    assert state.last_error is None
    # reset publica al menos un state.changed
    assert len(changed_events) >= 1
    print("  OK — reset_to_defaults")


if __name__ == "__main__":
    print("=== AppState tests ===")
    test_default_state()
    test_injected_event_bus()
    test_state_update_publishes_events()
    test_no_change_no_event()
    test_gaming_mode_update()
    test_snapshot_is_copy()
    test_all_update_methods()
    test_reset_to_defaults()
    print("\nTodos los tests de AppState pasaron.")

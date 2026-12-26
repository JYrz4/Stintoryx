"""Tests for the telemetry_enabled master switch (Task #009-B3a hardening).

Validates:
- telemetry_enabled=False → sampler is NEVER called, no telemetry.updated.
- Enabling telemetry via update_settings() resumes sampling; telemetry.updated
  appears.
- Disabling telemetry again stops further sampling (sampler count stops growing).
- `telemetry.status` event is published with payload {"enabled": bool} on
  transitions.

Uses a fake sampler + threading.Event for synchronization. A short sleep
(0.15s) is acceptable because the service uses Event.wait(timeout=1s).
"""

from __future__ import annotations

import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from stintoryx.core.event_bus import EventBus
from stintoryx.core.app_state import AppState
from stintoryx.system.telemetry import TelemetrySnapshot
from stintoryx.system.telemetry_service import TelemetryService
from stintoryx.core.settings_service import SettingsService


def _make_snapshot() -> TelemetrySnapshot:
    return TelemetrySnapshot(
        timestamp=time.time(),
        cpu_percent=12.0,
        ram_used_gb=8.0, ram_total_gb=16.0, ram_percent=50.0,
        disk_used_gb=400.0, disk_total_gb=1000.0, disk_percent=40.0,
        network_down_bps=1000.0, network_up_bps=200.0,
        uptime_seconds=3600.0,
    )


class FakeSettings:
    """Minimal Settings-like object backed by an in-memory dict.

    Bypasses disk persistence; lets tests control telemetry_enabled without
    touching the filesystem.
    """

    def __init__(self, **overrides) -> None:
        self._data = {
            "gaming_mode": False,
            "telemetry_enabled": True,
            "telemetry_interval_normal_ms": 1000,
            "telemetry_interval_gaming_ms": 5000,
            "gpu_telemetry_enabled": True,
            "minimize_to_tray": False,
            "start_minimized": False,
            "voice_enabled": False,
            "hardware_simulator_enabled": False,
        }
        self._data.update(overrides)

    def get(self, key, default=None):
        return self._data.get(key, default)

    def set(self, key, value) -> None:
        self._data[key] = value


def test_telemetry_disabled_no_sampling():
    """When telemetry_enabled=False at start, sampler is never called."""
    bus = EventBus()
    state = AppState(_event_bus=bus)
    settings = FakeSettings(telemetry_enabled=False)

    sampler_calls = [0]

    def fake_sampler():
        sampler_calls[0] += 1
        return _make_snapshot()

    received = []
    status_events = []
    bus.subscribe("telemetry.updated", lambda p: received.append(p))
    bus.subscribe("telemetry.status", lambda p: status_events.append(p))

    svc = TelemetryService(bus, state, sampler=fake_sampler, settings=settings)
    svc.start()

    # Give the worker plenty of time to (not) sample.
    time.sleep(0.35)
    svc.shutdown()

    assert sampler_calls[0] == 0, f"sampler should not be called when disabled, got {sampler_calls[0]}"
    assert len(received) == 0, f"no telemetry.updated expected when disabled, got {len(received)}"
    # Initial status event is published at start (enabled=False).
    assert len(status_events) >= 1
    last = status_events[-1]
    assert isinstance(last, dict)
    assert last.get("enabled") is False
    print("  OK — telemetry_enabled=False: no sampling, no telemetry.updated")


def test_telemetry_enabled_starts_sampling():
    """Disabling initially, then enabling via update_settings() resumes sampling."""
    bus = EventBus()
    state = AppState(_event_bus=bus)
    settings = FakeSettings(telemetry_enabled=False)

    sampler_calls = [0]

    def fake_sampler():
        sampler_calls[0] += 1
        return _make_snapshot()

    received = []
    status_events = []
    bus.subscribe("telemetry.updated", lambda p: received.append(p))
    bus.subscribe("telemetry.status", lambda p: status_events.append(p))

    svc = TelemetryService(bus, state, sampler=fake_sampler, settings=settings)
    svc.start()
    time.sleep(0.2)
    # Confirm disabled state.
    assert sampler_calls[0] == 0

    # Enable via update_settings.
    settings.set("telemetry_enabled", True)
    svc.update_settings(settings)
    # Short sleep acceptable here: the worker uses Event.wait(timeout=1s).
    time.sleep(0.15)
    svc.shutdown()

    assert sampler_calls[0] >= 1, f"sampler should be called after enable, got {sampler_calls[0]}"
    assert len(received) >= 1, "telemetry.updated should appear after enabling"
    # Verify the status event was published with enabled=True.
    enabled_events = [e for e in status_events if isinstance(e, dict) and e.get("enabled") is True]
    assert len(enabled_events) >= 1, f"no telemetry.status enabled=True event: {status_events}"
    print("  OK — enabling telemetry via update_settings resumes sampling")


def test_telemetry_disabled_stops_growth():
    """After disabling telemetry again, sampler count stops growing."""
    bus = EventBus()
    state = AppState(_event_bus=bus)
    # Start enabled so we get a baseline count.
    settings = FakeSettings(telemetry_enabled=True)

    sampler_calls = [0]

    def fake_sampler():
        sampler_calls[0] += 1
        return _make_snapshot()

    received = []
    status_events = []
    bus.subscribe("telemetry.updated", lambda p: received.append(p))
    bus.subscribe("telemetry.status", lambda p: status_events.append(p))

    svc = TelemetryService(bus, state, sampler=fake_sampler, settings=settings)
    svc.start()
    # Let it sample at least once.
    time.sleep(0.15)
    count_before_disable = sampler_calls[0]
    assert count_before_disable >= 1, "sampler should run when enabled"

    # Disable.
    settings.set("telemetry_enabled", False)
    svc.update_settings(settings)
    time.sleep(0.3)
    count_after_disable = sampler_calls[0]
    svc.shutdown()

    # Count should not have grown meaningfully after disable.
    # (Allow 0 to tolerate the worker having just woken up once before
    # observing the _enabled=False flag.)
    assert count_after_disable - count_before_disable <= 1, (
        f"sampler kept growing after disable: before={count_before_disable}, "
        f"after={count_after_disable}"
    )
    # Verify telemetry.status with enabled=False was published.
    disabled_events = [e for e in status_events
                       if isinstance(e, dict) and e.get("enabled") is False]
    assert len(disabled_events) >= 1, f"no telemetry.status enabled=False event: {status_events}"
    print("  OK — disabling telemetry stops further sampling")


def test_telemetry_status_event_payload_shape():
    """telemetry.status payload is exactly {"enabled": bool}."""
    bus = EventBus()
    state = AppState(_event_bus=bus)
    settings = FakeSettings(telemetry_enabled=True)

    status_events = []
    bus.subscribe("telemetry.status", lambda p: status_events.append(p))

    svc = TelemetryService(bus, state, sampler=lambda: _make_snapshot(), settings=settings)
    svc.start()
    # Initial publish.
    time.sleep(0.05)
    settings.set("telemetry_enabled", False)
    svc.update_settings(settings)
    time.sleep(0.05)
    svc.shutdown()

    assert len(status_events) >= 2, f"expected at least 2 status events, got {status_events}"
    for evt in status_events:
        assert isinstance(evt, dict), f"status payload must be dict, got {type(evt)}"
        assert "enabled" in evt, f"status payload must contain 'enabled' key: {evt}"
        assert isinstance(evt["enabled"], bool), f"enabled must be bool: {evt}"
    print("  OK — telemetry.status payload shape is {'enabled': bool}")


def test_telemetry_disabled_does_not_call_nvidia_smi():
    """When telemetry is disabled, GPU provider (nvidia-smi) is never invoked.

    We can't easily monkeypatch nvidia-smi itself here, but we can confirm
    the default_sampler path is bypassed entirely when no custom sampler is
    provided AND telemetry_enabled=False. We do that by patching
    stintoryx.system.telemetry_service.sample_gpu to detect calls.
    """
    import stintoryx.system.telemetry_service as ts

    calls = {"gpu": 0}

    def fake_sample_gpu():
        calls["gpu"] += 1
        return {
            "gpu_percent": 50.0,
            "gpu_memory_used_mb": 1000.0,
            "gpu_memory_total_mb": 8000.0,
            "gpu_temperature_c": 45.0,
        }

    original = ts.sample_gpu
    ts.sample_gpu = fake_sample_gpu
    try:
        bus = EventBus()
        state = AppState(_event_bus=bus)
        settings = FakeSettings(telemetry_enabled=False)

        received = []
        bus.subscribe("telemetry.updated", lambda p: received.append(p))

        # No custom sampler → default_sampler path (which calls sample_gpu).
        svc = TelemetryService(bus, state, sampler=None, settings=settings)
        svc.start()
        time.sleep(0.35)
        svc.shutdown()

        assert calls["gpu"] == 0, (
            f"sample_gpu (nvidia-smi) should NOT be called when telemetry is disabled, "
            f"got {calls['gpu']} calls"
        )
        assert len(received) == 0, "no telemetry.updated expected when disabled"
        print("  OK — telemetry disabled: nvidia-smi never called")
    finally:
        ts.sample_gpu = original


if __name__ == "__main__":
    print("=== Telemetry Enable/Disable tests ===")
    test_telemetry_disabled_no_sampling()
    test_telemetry_enabled_starts_sampling()
    test_telemetry_disabled_stops_growth()
    test_telemetry_status_event_payload_shape()
    test_telemetry_disabled_does_not_call_nvidia_smi()
    print("\nTodos los tests de Telemetry Enable pasaron.")

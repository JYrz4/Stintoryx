"""Tests para core/telemetry.py + core/telemetry_service.py.

Usa fakes/samplers inyectables; NO depende del PC real.
"""

from __future__ import annotations

import sys
import os
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from stintoryx.core.event_bus import EventBus
from stintoryx.core.app_state import AppState
from stintoryx.system.telemetry import TelemetrySnapshot
from stintoryx.system.telemetry_service import TelemetryService, INTERVAL_NORMAL_MS, INTERVAL_GAMING_MS, format_uptime, format_bps
from stintoryx.system.gpu_provider import reset_cache


def _make_snapshot(cpu=8.0, ram_used=21.4, ram_total=63.7, gpu=None) -> TelemetrySnapshot:
    """Crea un snapshot de prueba."""
    return TelemetrySnapshot(
        timestamp=time.time(),
        cpu_percent=cpu,
        ram_used_gb=ram_used, ram_total_gb=ram_total, ram_percent=round(ram_used/ram_total*100,1),
        disk_used_gb=812.0, disk_total_gb=1863.0, disk_percent=44.0,
        network_down_bps=3000.0, network_up_bps=500.0,
        uptime_seconds=3600.0,
        gpu_percent=gpu,
        gpu_memory_used_mb=1200 if gpu else None,
        gpu_memory_total_mb=32000 if gpu else None,
        gpu_temperature_c=45.0 if gpu else None,
    )


# --- TelemetrySnapshot tests ---

def test_snapshot_to_dict():
    snap = _make_snapshot()
    d = snap.to_dict()
    assert d["cpu_percent"] == 8.0
    assert d["ram_used_gb"] == 21.4
    assert d["gpu_percent"] is None  # no GPU
    print("  OK — snapshot.to_dict()")

def test_snapshot_gpu_available():
    snap_no_gpu = _make_snapshot(gpu=None)
    assert snap_no_gpu.gpu_available is False
    snap_gpu = _make_snapshot(gpu=12.0)
    assert snap_gpu.gpu_available is True
    print("  OK — gpu_available property")

def test_snapshot_empty():
    snap = TelemetrySnapshot.empty()
    assert snap.cpu_percent == 0.0
    assert snap.ram_total_gb == 0.0
    assert snap.gpu_percent is None
    print("  OK — snapshot.empty()")

def test_format_uptime():
    assert format_uptime(0) == "—"
    assert format_uptime(30) == "30s"
    assert format_uptime(90) == "1m 30s"
    assert format_uptime(3600) == "1h 0m"
    assert format_uptime(13320) == "3h 42m"
    print("  OK — format_uptime")

def test_format_bps():
    assert "B/s" in format_bps(500)
    assert "KB/s" in format_bps(50000)
    assert "MB/s" in format_bps(5000000)
    print("  OK — format_bps")


# --- TelemetryService tests ---

def test_telemetry_service_publishes_snapshot():
    """El servicio publica telemetry.updated con el snapshot del sampler."""
    bus = EventBus()
    state = AppState(_event_bus=bus)
    snapshots = [_make_snapshot(cpu=10.0), _make_snapshot(cpu=20.0)]
    call_count = [0]

    def fake_sampler():
        idx = min(call_count[0], len(snapshots) - 1)
        call_count[0] += 1
        return snapshots[idx]

    received = []
    bus.subscribe("telemetry.updated", lambda p: received.append(p))

    svc = TelemetryService(bus, state, sampler=fake_sampler)
    svc.start()
    time.sleep(0.15)  # dejar que tome al menos 1 muestra
    svc.shutdown()

    assert len(received) >= 1, "no se recibió telemetry.updated"
    assert received[0].cpu_percent in (10.0, 20.0)
    print("  OK — telemetry.updated publicado")

def test_telemetry_service_gaming_mode_changes_interval():
    """Gaming Mode cambia el intervalo de sampling."""
    bus = EventBus()
    state = AppState(_event_bus=bus)

    sampler_calls = []
    def fake_sampler():
        sampler_calls.append(time.time())
        return _make_snapshot()

    received = []
    bus.subscribe("telemetry.updated", lambda p: received.append(p))

    svc = TelemetryService(bus, state, sampler=fake_sampler)
    # Intervalo inicial: 1000ms (normal)
    assert svc._current_interval_ms == INTERVAL_NORMAL_MS

    svc.start()
    time.sleep(0.15)  # 1 muestra

    # Activar Gaming Mode
    state.update_gaming_mode(True)
    time.sleep(0.1)
    # Intervalo debe ser ahora 5000ms
    assert svc._current_interval_ms == INTERVAL_GAMING_MS
    svc.shutdown()
    print("  OK — gaming mode cambia intervalo a 5s")

def test_telemetry_service_shutdown_stops_worker():
    """shutdown() detiene el worker thread."""
    bus = EventBus()
    state = AppState(_event_bus=bus)

    def fake_sampler():
        return _make_snapshot()

    svc = TelemetryService(bus, state, sampler=fake_sampler)
    svc.start()
    assert svc._thread is not None
    assert svc._thread.is_alive()
    svc.shutdown()
    assert svc._thread is None
    print("  OK — shutdown detiene worker")

def test_telemetry_service_sampler_exception_no_crash():
    """Si el sampler lanza excepción, el servicio no muere."""
    bus = EventBus()
    state = AppState(_event_bus=bus)

    call_count = [0]
    def crashy_sampler():
        call_count[0] += 1
        if call_count[0] == 1:
            raise RuntimeError("sampler crash")
        return _make_snapshot()

    received = []
    bus.subscribe("telemetry.updated", lambda p: received.append(p))

    svc = TelemetryService(bus, state, sampler=crashy_sampler)
    svc.start()
    time.sleep(1.2)  # esperar al menos 2 muestras (1ª falla, 2ª OK)
    svc.shutdown()
    # Debe haber sobrevivido y publicado al menos 1 snapshot (la 2ª)
    assert len(received) >= 1, "service should survive sampler exception"
    print("  OK — sampler exception no mata el servicio")

def test_telemetry_service_partial_gpu_unavailable():
    """GPU=None en snapshot: se publica sin error."""
    bus = EventBus()
    state = AppState(_event_bus=bus)

    def fake_sampler():
        return _make_snapshot(gpu=None)

    received = []
    bus.subscribe("telemetry.updated", lambda p: received.append(p))

    svc = TelemetryService(bus, state, sampler=fake_sampler)
    svc.start()
    time.sleep(0.15)
    svc.shutdown()

    assert len(received) >= 1
    assert received[0].gpu_percent is None
    assert received[0].gpu_available is False
    print("  OK — GPU=None no causa error")

def test_telemetry_does_not_use_appstate():
    """telemetry.updated NO dispara state.changed (separación de streams)."""
    bus = EventBus()
    state = AppState(_event_bus=bus)

    state_changes = []
    bus.subscribe("state.changed", lambda p: state_changes.append(p))

    telemetry_events = []
    bus.subscribe("telemetry.updated", lambda p: telemetry_events.append(p))

    def fake_sampler():
        return _make_snapshot()

    svc = TelemetryService(bus, state, sampler=fake_sampler)
    svc.start()
    time.sleep(0.15)
    svc.shutdown()

    assert len(telemetry_events) >= 1, "telemetry should be published"
    assert len(state_changes) == 0, "telemetry should NOT trigger state.changed"
    print("  OK — telemetría NO contamina AppState")


if __name__ == "__main__":
    print("=== Telemetry tests ===")
    test_snapshot_to_dict()
    test_snapshot_gpu_available()
    test_snapshot_empty()
    test_format_uptime()
    test_format_bps()
    test_telemetry_service_publishes_snapshot()
    test_telemetry_service_gaming_mode_changes_interval()
    test_telemetry_service_shutdown_stops_worker()
    test_telemetry_service_sampler_exception_no_crash()
    test_telemetry_service_partial_gpu_unavailable()
    test_telemetry_does_not_use_appstate()
    print("\nTodos los tests de Telemetry pasaron.")

"""Stintoryx — core/telemetry_service.py

TelemetryService: recoge métricas del sistema periódicamente en background.

Fixes #009-B3:
- Wake: un solo _wake_event para shutdown + interval change (no dos events separados).
- GPU cadence: nvidia-smi se ejecuta cada ~2s normal, ~5s gaming (no cada 1s).
- Settings integration: intervalos y gpu_telemetry_enabled configurables.

Fixes #009-B3a (hardening):
- telemetry_enabled controls sampling: when False, the worker skips
  CPU/RAM/GPU sampling entirely (no nvidia-smi calls) and just waits
  on _wake_event.
- state changes (enabled True/False) are published as `telemetry.status`
  with payload {"enabled": bool}.
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from typing import TYPE_CHECKING, Callable, Optional

from .telemetry import TelemetrySnapshot
from .gpu_provider import sample_gpu

if TYPE_CHECKING:
    from stintoryx.core.event_bus import EventBus
    from stintoryx.core.app_state import AppState
    from stintoryx.core.settings_service import SettingsService

logger = logging.getLogger(__name__)

INTERVAL_NORMAL_MS = 1000
INTERVAL_GAMING_MS = 5000
GPU_INTERVAL_NORMAL_MS = 2000
GPU_INTERVAL_GAMING_MS = 5000

SamplerFunc = Callable[[], TelemetrySnapshot]


def default_sampler(
    prev_net_down: Optional[float] = None,
    prev_net_up: Optional[float] = None,
    prev_timestamp: Optional[float] = None,
    gpu_enabled: bool = True,
    last_gpu_sample: Optional[float] = None,
    last_gpu_time: Optional[float] = None,
    gpu_interval_s: float = 2.0,
) -> tuple:
    """Sampler por defecto usando psutil.

    Returns: (snapshot, cur_net_down, cur_net_up, now, gpu_data_dict)
    gpu_data_dict puede be None if GPU not sampled this round.
    """
    try:
        import psutil
    except ImportError:
        snap = TelemetrySnapshot.empty()
        snap.timestamp = time.time()
        return snap, 0.0, 0.0, snap.timestamp, None

    now = time.time()
    cpu_percent = psutil.cpu_percent(interval=None)
    vm = psutil.virtual_memory()
    ram_used_gb = vm.used / (1024 ** 3)
    ram_total_gb = vm.total / (1024 ** 3)
    ram_percent = vm.percent

    if sys.platform.startswith("win"):
        disk_root = "C:\\"
    else:
        disk_root = "/"
    try:
        du = psutil.disk_usage(disk_root)
        disk_used_gb = du.used / (1024 ** 3)
        disk_total_gb = du.total / (1024 ** 3)
        disk_percent = du.percent
    except (PermissionError, OSError):
        disk_used_gb = disk_total_gb = disk_percent = 0.0

    net = psutil.net_io_counters()
    cur_net_down = net.bytes_recv
    cur_net_up = net.bytes_sent
    if prev_net_down is not None and prev_timestamp is not None:
        dt = now - prev_timestamp
        if dt > 0:
            down_bps = max(0.0, (cur_net_down - prev_net_down) / dt)
            up_bps = max(0.0, (cur_net_up - prev_net_up) / dt)
        else:
            down_bps = up_bps = 0.0
    else:
        down_bps = up_bps = 0.0

    try:
        boot_time = psutil.boot_time()
        uptime = now - boot_time
    except Exception:
        uptime = 0.0

    # GPU: solo samplear si ha pasado suficiente tiempo
    gpu_data = None
    if gpu_enabled:
        should_sample_gpu = (
            last_gpu_time is None or
            (now - last_gpu_time) >= gpu_interval_s
        )
        if should_sample_gpu:
            gpu_data = sample_gpu()

    snap = TelemetrySnapshot(
        timestamp=now,
        cpu_percent=round(cpu_percent, 1),
        ram_used_gb=round(ram_used_gb, 1),
        ram_total_gb=round(ram_total_gb, 1),
        ram_percent=round(ram_percent, 1),
        disk_used_gb=round(disk_used_gb, 1),
        disk_total_gb=round(disk_total_gb, 1),
        disk_percent=round(disk_percent, 1),
        network_down_bps=round(down_bps, 0),
        network_up_bps=round(up_bps, 0),
        uptime_seconds=round(uptime, 0),
    )

    return snap, cur_net_down, cur_net_up, now, gpu_data


def format_uptime(seconds: float) -> str:
    if seconds <= 0:
        return "—"
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    if h > 0:
        return f"{h}h {m}m"
    if m > 0:
        return f"{m}m {s}s"
    return f"{s}s"


def format_bps(bps: float) -> str:
    if bps < 1024:
        return f"{bps:.0f} B/s"
    if bps < 1024 * 1024:
        return f"{bps / 1024:.1f} KB/s"
    return f"{bps / (1024 * 1024):.1f} MB/s"


class TelemetryService:
    """Servicio de telemetría periódica en background thread."""

    def __init__(
        self,
        event_bus: "EventBus",
        app_state: "AppState",
        sampler: Optional[SamplerFunc] = None,
        settings: Optional["SettingsService"] = None,
    ) -> None:
        self._bus = event_bus
        self._state = app_state
        self._sampler = sampler
        self._settings = settings
        self._thread: Optional[threading.Thread] = None
        # Fix #009-B3: un solo wake event para shutdown + interval change.
        self._wake_event = threading.Event()
        self._shutdown = False
        self._lock = threading.Lock()

        # Intervalos (de settings o defaults)
        self._interval_normal_ms = INTERVAL_NORMAL_MS
        self._interval_gaming_ms = INTERVAL_GAMING_MS
        self._gpu_enabled = True
        self._current_interval_ms = self._interval_normal_ms

        # Sampling master switch (telemetry_enabled). When False, the
        # worker does not sample CPU/RAM/GPU at all and does NOT call
        # nvidia-smi.
        self._enabled: bool = True

        # GPU cache
        self._last_gpu_data: Optional[dict] = None
        self._last_gpu_time: Optional[float] = None

        self._bus.subscribe("state.gaming_mode", self._on_gaming_mode_changed)

    def start(self) -> None:
        if self._thread is not None:
            return
        # Cargar settings iniciales si disponibles
        if self._settings:
            self._interval_normal_ms = self._settings.get("telemetry_interval_normal_ms", INTERVAL_NORMAL_MS)
            self._interval_gaming_ms = self._settings.get("telemetry_interval_gaming_ms", INTERVAL_GAMING_MS)
            self._gpu_enabled = self._settings.get("gpu_telemetry_enabled", True)
            self._enabled = bool(self._settings.get("telemetry_enabled", True))
        self._current_interval_ms = self._interval_normal_ms
        self._thread = threading.Thread(target=self._run, name="jarvis-telemetry", daemon=True)
        self._thread.start()
        logger.info("TelemetryService started (interval=%dms, gpu=%s, enabled=%s)",
                    self._current_interval_ms, self._gpu_enabled, self._enabled)
        # Publish initial status so subscribers know whether sampling is on.
        self._publish_status(self._enabled)

    def shutdown(self) -> None:
        if self._shutdown:
            return
        self._shutdown = True
        self._wake_event.set()  # despertar inmediatamente
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None
        logger.info("TelemetryService shut down")

    def _on_gaming_mode_changed(self, payload) -> None:
        """Cuando gaming_mode cambia, despertar para adoptar nuevo intervalo."""
        if isinstance(payload, tuple) and len(payload) == 2:
            _old, new = payload
            new_interval = self._interval_gaming_ms if new else self._interval_normal_ms
            with self._lock:
                self._current_interval_ms = new_interval
            self._wake_event.set()  # despertar al worker
            logger.info("Telemetry interval: %dms (gaming=%s)", new_interval, new)

    def update_settings(self, settings: "SettingsService") -> None:
        """Actualiza intervalos y gpu_enabled desde settings. Live, sin restart.

        Also handles the telemetry_enabled master switch:
        - If telemetry_enabled transitions to False: set _enabled=False,
          wake the worker (so it stops sampling immediately).
        - If telemetry_enabled transitions to True: set _enabled=True,
          wake the worker (so it resumes sampling immediately).
        - Publishes `telemetry.status` with {"enabled": bool} when state changes.
        """
        with self._lock:
            self._interval_normal_ms = settings.get("telemetry_interval_normal_ms", INTERVAL_NORMAL_MS)
            self._interval_gaming_ms = settings.get("telemetry_interval_gaming_ms", INTERVAL_GAMING_MS)
            self._gpu_enabled = settings.get("gpu_telemetry_enabled", True)
            new_enabled = bool(settings.get("telemetry_enabled", True))
            changed = (new_enabled != self._enabled)
            self._enabled = new_enabled
            # Recalcular intervalo actual según gaming mode
            if self._state.gaming_mode:
                self._current_interval_ms = self._interval_gaming_ms
            else:
                self._current_interval_ms = self._interval_normal_ms
        # Despertar al worker para adoptar la nueva configuración
        # (cambia intervalo, GPU toggle, o enabled state).
        self._wake_event.set()
        if changed:
            self._publish_status(self._enabled)
        logger.info("Telemetry settings updated: normal=%dms, gaming=%dms, gpu=%s, enabled=%s",
                     self._interval_normal_ms, self._interval_gaming_ms,
                     self._gpu_enabled, self._enabled)

    def _run(self) -> None:
        """Loop principal del worker thread.

        When telemetry is disabled (self._enabled is False), the worker
        does NOT call the sampler, psutil, or nvidia-smi. It just waits
        on _wake_event (with a timeout) until telemetry is re-enabled or
        the service shuts down. This minimizes CPU and avoids spawning
        nvidia-smi subprocesses when sampling is off.
        """
        prev_net_down: Optional[float] = None
        prev_net_up: Optional[float] = None
        prev_timestamp: Optional[float] = None

        while not self._shutdown:
            try:
                if not self._enabled:
                    # Sampling disabled — skip CPU/RAM/GPU calls entirely.
                    # Just wait for a wake (re-enable or shutdown).
                    snap = None
                elif self._sampler is not None:
                    snap = self._sampler()
                    cur_net_down = cur_net_up = 0.0
                    now = snap.timestamp
                    gpu_data = None
                else:
                    # GPU interval: 2s normal, 5s gaming
                    gpu_interval = GPU_INTERVAL_GAMING_MS / 1000 if self._state.gaming_mode else GPU_INTERVAL_NORMAL_MS / 1000
                    snap, cur_net_down, cur_net_up, now, gpu_data = default_sampler(
                        prev_net_down, prev_net_up, prev_timestamp,
                        gpu_enabled=self._gpu_enabled,
                        last_gpu_sample=None,
                        last_gpu_time=self._last_gpu_time,
                        gpu_interval_s=gpu_interval,
                    )
                    prev_net_down = cur_net_down
                    prev_net_up = cur_net_up
                    prev_timestamp = now

                    # Usar GPU cache o sample fresco
                    if gpu_data is not None:
                        self._last_gpu_data = gpu_data
                        self._last_gpu_time = now
                    cached_gpu = self._last_gpu_data

                    if cached_gpu:
                        snap.gpu_percent = cached_gpu.get("gpu_percent")
                        snap.gpu_memory_used_mb = cached_gpu.get("gpu_memory_used_mb")
                        snap.gpu_memory_total_mb = cached_gpu.get("gpu_memory_total_mb")
                        snap.gpu_temperature_c = cached_gpu.get("gpu_temperature_c")
                        snap.gpu_extra = cached_gpu.get("gpu_extra")

                if snap is not None and not self._shutdown:
                    self._bus.publish("telemetry.updated", snap)

            except Exception:
                logger.exception("Telemetry sampler error — continuing")

            # Esperar hasta la próxima muestra o hasta wake (shutdown/interval change).
            with self._lock:
                interval_s = self._current_interval_ms / 1000.0
            woke = self._wake_event.wait(timeout=interval_s)
            if woke:
                if self._shutdown:
                    break
                self._wake_event.clear()  # consumir el wake (interval change)

    def _publish_status(self, enabled: bool) -> None:
        """Publish telemetry.status event with the new enabled state.

        Subscribers (ActivityService, QtEventBridge) react to this to
        reflect the sampling on/off state in the UI and activity log.
        """
        self._bus.publish("telemetry.status", {"enabled": bool(enabled)})
        logger.info("Telemetry status: enabled=%s", enabled)

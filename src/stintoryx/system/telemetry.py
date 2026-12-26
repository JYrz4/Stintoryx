"""Stintoryx — core/telemetry.py

TelemetrySnapshot: dataclass con métricas del sistema en un instante.

NO es parte de AppState. La telemetría tiene su propio stream de eventos
(`telemetry.updated`) separado de `state.changed`. Esto evita flooding
de AppState cada segundo.

Diseño:
- Plain dataclass, sin Qt ni dependencias externas.
- Campos GPU son Optional: None si no hay GPU disponible.
- `to_dict()` para EventBus payload y para logging.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass
class TelemetrySnapshot:
    """Snapshot de métricas del sistema en un instante."""

    timestamp: float

    # CPU
    cpu_percent: float

    # RAM
    ram_used_gb: float
    ram_total_gb: float
    ram_percent: float

    # Disk
    disk_used_gb: float
    disk_total_gb: float
    disk_percent: float

    # Network (bytes per second, calculado entre muestras)
    network_down_bps: float
    network_up_bps: float

    # Uptime
    uptime_seconds: float

    # GPU (opcional — None si no disponible)
    gpu_percent: Optional[float] = None
    gpu_memory_used_mb: Optional[float] = None
    gpu_memory_total_mb: Optional[float] = None
    gpu_temperature_c: Optional[float] = None
    gpu_extra: Optional[dict] = None          # GAMING-01: clock_mhz, clock_max_mhz, power_w, power_limit_w, throttle, pstate

    def to_dict(self) -> dict:
        """Convierte a dict para payload de EventBus."""
        return {
            "timestamp": self.timestamp,
            "cpu_percent": self.cpu_percent,
            "ram_used_gb": self.ram_used_gb,
            "ram_total_gb": self.ram_total_gb,
            "ram_percent": self.ram_percent,
            "disk_used_gb": self.disk_used_gb,
            "disk_total_gb": self.disk_total_gb,
            "disk_percent": self.disk_percent,
            "network_down_bps": self.network_down_bps,
            "network_up_bps": self.network_up_bps,
            "uptime_seconds": self.uptime_seconds,
            "gpu_percent": self.gpu_percent,
            "gpu_memory_used_mb": self.gpu_memory_used_mb,
            "gpu_memory_total_mb": self.gpu_memory_total_mb,
            "gpu_temperature_c": self.gpu_temperature_c,
            "gpu_extra": self.gpu_extra,
        }

    @property
    def gpu_available(self) -> bool:
        """True si algún campo GPU tiene valor."""
        return self.gpu_percent is not None

    @staticmethod
    def empty() -> "TelemetrySnapshot":
        """Snapshot vacío para el primer sample (antes de tener datos)."""
        return TelemetrySnapshot(
            timestamp=0.0,
            cpu_percent=0.0,
            ram_used_gb=0.0, ram_total_gb=0.0, ram_percent=0.0,
            disk_used_gb=0.0, disk_total_gb=0.0, disk_percent=0.0,
            network_down_bps=0.0, network_up_bps=0.0,
            uptime_seconds=0.0,
        )

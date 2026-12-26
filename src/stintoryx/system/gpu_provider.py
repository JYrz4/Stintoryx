"""Stintoryx — core/gpu_provider.py

GpuTelemetryProvider: provee métricas GPU opcionales.

Estrategia:
1. Intentar nvidia-smi (subprocess, JSON output).
2. Si no disponible o falla: devolver None en todos los campos.
3. NO fallar JARVIS si GPU no está disponible.

nvidia-smi es relativamente barato (~30-50ms). Se ejecuta a la cadencia
del TelemetryService (1s o 5s en Gaming Mode). No se ejecuta más frecuentemente.

NO usar dependencias externas (pynvml, etc.). nvidia-smi está disponible
en cualquier sistema con drivers NVIDIA.
"""

from __future__ import annotations

import logging
import subprocess
import sys
from typing import Optional

from stintoryx.core.paths import system_tool

logger = logging.getLogger(__name__)


# Cache: si nvidia-smi no se encuentra, no intentar de nuevo cada segundo.
_nvidia_smi_path: Optional[str] = None
_nvidia_smi_checked = False


def _find_nvidia_smi() -> Optional[str]:
    """Encuentra el ejecutable nvidia-smi. Cachea el resultado."""
    global _nvidia_smi_path, _nvidia_smi_checked
    if _nvidia_smi_checked:
        return _nvidia_smi_path
    _nvidia_smi_checked = True
    _nvidia_smi_path = system_tool("nvidia-smi.exe")
    if _nvidia_smi_path is None:
        logger.debug("nvidia-smi no encontrado en System32 — GPU telemetry disabled")
    else:
        logger.debug("nvidia-smi encontrado: %s", _nvidia_smi_path)
    return _nvidia_smi_path


_EXTRA_FIELDS = ("clock_mhz", "clock_max_mhz", "power_w", "power_limit_w", "throttle", "pstate")
_EXTRA_QUERY = "clocks.gr,clocks.max.gr,power.draw,power.limit,clocks_throttle_reasons.active,pstate"
# nvidia-smi throttle-reason bits (clocks_throttle_reasons.active), the ones that mean the GPU is being HELD BACK
THROTTLE_BITS = {0x4: "power_cap", 0x8: "hw_slowdown", 0x20: "sw_thermal", 0x40: "hw_thermal",
                 0x80: "hw_power_brake"}
# 0x1 idle and 0x2 application clocks setting, 0x10 sync boost, 0x100 display clock: not a performance limit


def parse_extra(parts) -> Optional[dict]:
    """The extra fields; any '[N/A]' or unparsable value is None, never guessed."""
    if len(parts) < len(_EXTRA_FIELDS):
        return None
    out = {}
    for key, raw in zip(_EXTRA_FIELDS, parts):
        raw = raw.strip()
        if key == "pstate":
            out[key] = raw if raw.startswith("P") else None
        elif key == "throttle":
            try:
                out[key] = int(raw, 16)
            except ValueError:
                out[key] = None
        else:
            try:
                out[key] = float(raw)
            except ValueError:
                out[key] = None
    return out


def throttle_reasons(mask) -> list:
    """Names of the bits in `mask` that hold the GPU back (power cap, thermal, HW slowdown)."""
    if not mask:
        return []
    return [name for bit, name in THROTTLE_BITS.items() if mask & bit]


def sample_gpu() -> dict:
    """Obtiene métricas GPU vía nvidia-smi.

    Returns:
        dict con keys: gpu_percent, gpu_memory_used_mb, gpu_memory_total_mb,
        gpu_temperature_c. Todos None si no disponible.
    """
    result = {
        "gpu_percent": None,
        "gpu_memory_used_mb": None,
        "gpu_memory_total_mb": None,
        "gpu_temperature_c": None,
        "gpu_extra": None,        # GAMING-01: clocks, power and throttle reasons, from the SAME nvidia-smi call
    }

    smi_path = _find_nvidia_smi()
    if smi_path is None:
        return result

    try:
        # Query ligero: utilization.gpu, memory.used, memory.total, temperature.gpu
        # Formato CSV sin header para parseo simple.
        proc = subprocess.run(
            [smi_path, "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu," + _EXTRA_QUERY,
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5.0,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform.startswith("win") else 0,
        )
        if proc.returncode != 0:
            logger.debug("nvidia-smi returned %d: %s", proc.returncode, proc.stderr.strip())
            return result

        # Salida: "12, 1234, 8192, 45"
        line = proc.stdout.strip().split("\n")[0].strip()
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 4:
            result["gpu_percent"] = float(parts[0])
            result["gpu_memory_used_mb"] = float(parts[1])
            result["gpu_memory_total_mb"] = float(parts[2])
            result["gpu_temperature_c"] = float(parts[3])
            result["gpu_extra"] = parse_extra(parts[4:])
    except FileNotFoundError:
        pass  # nvidia-smi desapareció entre runs
    except (subprocess.TimeoutExpired, ValueError, IndexError) as e:
        logger.debug("nvidia-smi parse failed: %s", e)
    except Exception as e:
        logger.debug("nvidia-smi unexpected error: %s", e)

    return result


def reset_cache() -> None:
    """Resetea el cache de nvidia-smi. Útil para tests."""
    global _nvidia_smi_path, _nvidia_smi_checked
    _nvidia_smi_path = None
    _nvidia_smi_checked = False

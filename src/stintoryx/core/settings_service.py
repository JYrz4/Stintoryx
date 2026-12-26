"""Stintoryx — core/settings_service.py

SettingsService: persistencia de configuración en config/settings.json.

- Carga/salva JSON.
- Defaults seguros.
- Validación de intervalos.
- Robustez: si JSON corrupto, usa defaults (no crash).
- AUD-01: un archivo existente que no se puede leer (BOM aceptado; JSON inválido o
  truncado, raíz no objeto, error de E/S) queda PROTEGIDO: defaults solo en memoria y
  ninguna escritura posterior (SettingsSaveError) hasta que el archivo vuelva a ser
  válido; cada intento de guardado lo relee, así que una corrección del usuario se
  recupera sin reiniciar. Las claves desconocidas se conservan al guardar.
- Thread-safe via RLock.
- NO almacena secretos/API keys.
"""

from __future__ import annotations

from stintoryx.core.paths import USER_DIR
import json
import logging
import threading
from pathlib import Path
from typing import Any, Dict, Optional

from stintoryx.core.json_store import update_json, write_json
from stintoryx.i18n import SUPPORTED_LANGUAGES

logger = logging.getLogger(__name__)

_SETTINGS_PATH = USER_DIR / 'config' / "settings.json"

# Defaults seguros
_DEFAULTS: Dict[str, Any] = {
    "gaming_mode": False,
    "telemetry_enabled": True,
    "telemetry_interval_normal_ms": 5000,   # Stintoryx: only LMU sessions are recorded
    "telemetry_interval_gaming_ms": 5000,
    "gpu_telemetry_enabled": True,
    "minimize_to_tray": False,
    "start_minimized": False,
    "voice_enabled": False,
    "hardware_simulator_enabled": False,
    # Interface language (ui/i18n.py); UI only, unrelated to AI reply language.
    "ui_language": "es-ES",
    # D2: LMU recording folders the user explicitly authorized for watching (consent record).
    "race_catalog_folders": [],
    # FILES-01: manual LMU install (empty = Steam detection) and last folder per kind.
    "lmu_install_path": "",
    "lmu_last_folders": {},
    # RACE-ENGINEER-03: the detected LMU Telemetry folder was authorized once (removing it is respected).
    "race_catalog_lmu_auto_watch": False,
    # Stintoryx: PC performance while LMU runs (stintoryx.system.pc_monitor) and the first-start welcome was shown.
    "pc_monitor_enabled": True,
    "stintoryx_welcomed": False,
}

# Consent records survive "reset to defaults": revoking them is an explicit, separate action.
_CONSENT_KEYS = frozenset({"race_catalog_folders"})
MAX_CATALOG_FOLDERS = 16

# Interface languages accepted for "ui_language" (from the Qt-free i18n package).
SUPPORTED_UI_LANGUAGES = SUPPORTED_LANGUAGES

# Límites de validación
MIN_INTERVAL_MS = 250
MAX_INTERVAL_MS = 60000


class SettingsSaveError(OSError):
    """The requested settings were not persisted; the last snapshot is retained."""


class SettingsService:
    """Persistencia de configuración."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self._path = path or _SETTINGS_PATH
        self._lock = threading.RLock()
        self._data: Dict[str, Any] = dict(_DEFAULTS)
        self._extra: Dict[str, Any] = {}   # unknown keys from disk, written back untouched
        self._load_error: Optional[str] = None
        self._load()

    @property
    def load_error(self) -> Optional[str]:
        """None, or why the existing file is protected (invalid_json, invalid_root, unreadable)."""
        with self._lock:
            return self._load_error

    def _read_file(self) -> Optional[Dict[str, Any]]:
        """The JSON object on disk, None if there is no file. Raises ValueError/OSError if unusable."""
        if not self._path.exists():
            return None
        with open(self._path, "r", encoding="utf-8-sig") as f:  # BOM written by some editors
            loaded = json.load(f)
        if not isinstance(loaded, dict):
            raise ValueError("Settings root must be an object")
        return loaded

    def _load(self) -> None:
        """Carga settings.json. Sin archivo: crea defaults. Archivo inválido: defaults en memoria y archivo protegido."""
        with self._lock:
            try:
                loaded = self._read_file()
            except (ValueError, UnicodeError, OSError, RecursionError) as e:
                # NO borrar ni sobrescribir el archivo: queda protegido hasta que vuelva a ser válido.
                self._load_error = "unreadable" if isinstance(e, OSError) else (
                    "invalid_root" if type(e) is ValueError else "invalid_json")
                self._data, self._extra = dict(_DEFAULTS), {}
                logger.warning("Settings file unusable (%s) — defaults in memory, file protected from writes",
                               self._load_error)
                return
            self._load_error = None
            if loaded is None:
                logger.info("Settings file not found — using defaults")
                self._save(dict(_DEFAULTS))  # Crear archivo con defaults
                return
            # Merge: claves conocidas validadas; las desconocidas se conservan aparte para escribirlas tal cual.
            self._data = {key: self._validate(key, loaded[key]) if key in loaded else value
                          for key, value in _DEFAULTS.items()}
            self._extra = {key: value for key, value in loaded.items() if key not in _DEFAULTS}
            logger.info("Settings loaded from %s", self._path)

    def _writable(self) -> None:
        """Raise SettingsSaveError while the on-disk file is protected; re-read it first (user may have fixed it)."""
        if self._load_error is not None:
            self._load()
            if self._load_error is not None:
                raise SettingsSaveError("Settings file is invalid; it was not overwritten.")

    def _save(self, candidate: Optional[Dict[str, Any]] = None, *, full: bool = False) -> None:
        """Commit memory only after the atomic disk write succeeds.

        D2: only the keys this instance changed are merged into the CURRENT file (read-modify-
        write under the shared json_store lock), so several services over one settings.json
        never undo each other's values; unknown keys on disk are kept as they are.
        """
        with self._lock:
            if self._load_error is not None:  # never write over a file we could not read
                raise SettingsSaveError("Settings file is invalid; it was not overwritten.")
            data = self._data if candidate is None else candidate
            first = not self._path.exists()
            delta = dict(data) if full or first else {k: v for k, v in data.items() if self._data.get(k) != v}
            try:
                if first:
                    write_json(self._path, {**self._extra, **delta})
                elif delta:
                    update_json(self._path, lambda disk: disk.update(delta))  # refuses a damaged file
            except Exception as e:
                logger.error("Settings save failed (error_type=%s)", type(e).__name__)
                raise SettingsSaveError("Settings could not be saved.") from None
            self._data = dict(data)
            logger.debug("Settings saved")

    def _validate(self, key: str, value: Any) -> Any:
        """Valida un valor antes de aceptarlo.

        Strict boolean validation: non-bool values are REJECTED and the
        default is used instead. This prevents truthy strings like "false"
        or integers like 1 from being silently coerced to True.

        Intervals remain int-validated with clamping to [MIN, MAX].
        """
        if key in ("telemetry_interval_normal_ms", "telemetry_interval_gaming_ms"):
            try:
                v = int(value)
                return max(MIN_INTERVAL_MS, min(MAX_INTERVAL_MS, v))
            except (TypeError, ValueError):
                return _DEFAULTS[key]
        if key == "race_catalog_folders":
            if (isinstance(value, list) and len(value) <= MAX_CATALOG_FOLDERS
                    and all(isinstance(v, str) and 0 < len(v) <= 1024 for v in value)):
                return list(dict.fromkeys(value))
            logger.warning("Setting %r rejected an invalid folder list — using default", key)
            return []
        if key == "lmu_install_path":
            return value if isinstance(value, str) and len(value) <= 1024 else ""
        if key == "lmu_last_folders":
            if isinstance(value, dict) and all(k in ("telemetry", "setups") and isinstance(v, str)
                                               and 0 < len(v) <= 1024 for k, v in value.items()):
                return dict(value)
            return {}
        if key == "ui_language":
            if isinstance(value, str) and value in SUPPORTED_UI_LANGUAGES:
                return value
            logger.warning(
                "Setting %r rejected unsupported value %r — using default",
                key, value,
            )
            return _DEFAULTS[key]
        if key in ("gaming_mode", "telemetry_enabled", "gpu_telemetry_enabled",
                    "minimize_to_tray", "start_minimized", "voice_enabled",
                    "hardware_simulator_enabled", "race_catalog_lmu_auto_watch"):
            # Strict: only accept real Python bools. Anything else (string,
            # int, None, dict) falls back to the default value.
            if not isinstance(value, bool):
                logger.warning(
                    "Setting %r rejected non-bool value %r — using default",
                    key, value,
                )
                return _DEFAULTS[key]
            return value
        return value

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            value = self._data.get(key, default)
            return list(value) if isinstance(value, list) else value  # callers never alias state

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            if key not in _DEFAULTS:
                logger.warning("Unknown setting key: %r", key)
                return
            self._writable()
            validated = self._validate(key, value)
            if self._data.get(key) == validated:
                return
            candidate = dict(self._data)
            candidate[key] = validated
            self._save(candidate)

    def get_all(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._data)

    def update(self, updates: Dict[str, Any]) -> None:
        """Actualiza múltiples settings a la vez."""
        with self._lock:
            self._writable()
            candidate = dict(self._data)
            for key, value in updates.items():
                if key in _DEFAULTS:
                    validated = self._validate(key, value)
                    candidate[key] = validated
            self._save(candidate)

    def reset_to_defaults(self) -> None:
        with self._lock:
            self._writable()  # a protected file is repaired by the user, never replaced from here
            kept = {k: self._data[k] for k in _CONSENT_KEYS if k in self._data}
            self._save({**_DEFAULTS, **kept}, full=True)

    @property
    def defaults(self) -> Dict[str, Any]:
        return dict(_DEFAULTS)

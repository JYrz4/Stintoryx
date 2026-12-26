"""Tests para core/settings_service.py.

NO toca el settings.json real del proyecto. Usa tempfile para un path
aislado por test.

Cobertura:
- Defaults (claves y valores)
- load desde archivo existente válido
- save persiste a disco
- missing file → usa defaults + crea archivo
- corrupt JSON → usa defaults (no crash, no borra el archivo corrupto)
- validation intervals: clamp a [250, 60000]
- gaming_mode persistence (set + reload)
- get_all / update / reset_to_defaults
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from stintoryx.core.settings_service import (
    SettingsService, MIN_INTERVAL_MS, MAX_INTERVAL_MS,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _tmp_settings_path() -> Path:
    """Crea un archivo settings.json temporal limpio y devuelve su path."""
    fd, p = tempfile.mkstemp(suffix=".json", prefix="jarvis-test-")
    os.close(fd)
    return Path(p)


def _tmp_dir() -> Path:
    """Crea un directorio temporal y devuelve un path para settings.json."""
    d = tempfile.mkdtemp(prefix="jarvis-test-")
    return Path(d) / "settings.json"


# ---------------------------------------------------------------------------
# Defaults tests
# ---------------------------------------------------------------------------

def test_defaults_present():
    """El servicio arranca con todos los defaults conocidos."""
    p = _tmp_settings_path()
    try:
        # Borrar el archivo para forzar defaults
        if p.exists():
            p.unlink()
        svc = SettingsService(path=p)
        d = svc.defaults
        for key in ("gaming_mode", "telemetry_enabled",
                    "telemetry_interval_normal_ms",
                    "telemetry_interval_gaming_ms", "gpu_telemetry_enabled",
                    "minimize_to_tray", "start_minimized", "voice_enabled",
                    "hardware_simulator_enabled"):
            assert key in d, f"missing default key: {key}"
        # Valores esperados
        assert d["gaming_mode"] is False
        assert d["telemetry_enabled"] is True
        assert d["telemetry_interval_normal_ms"] == 5000
        assert d["telemetry_interval_gaming_ms"] == 5000
        assert d["gpu_telemetry_enabled"] is True
        assert d["minimize_to_tray"] is False
        assert d["start_minimized"] is False
        assert d["voice_enabled"] is False
        assert d["hardware_simulator_enabled"] is False
        print("  OK — defaults presentes")
    finally:
        if p.exists():
            p.unlink()


def test_get_returns_defaults_when_file_missing():
    """Si el archivo no existe, get() devuelve defaults."""
    p = _tmp_settings_path()
    try:
        if p.exists():
            p.unlink()
        svc = SettingsService(path=p)
        assert svc.get("gaming_mode") is False
        assert svc.get("telemetry_enabled") is True
        assert svc.get("telemetry_interval_normal_ms") == 5000
        assert svc.get("nonexistent_key", "fallback") == "fallback"
        print("  OK — get() devuelve defaults cuando file missing")
    finally:
        if p.exists():
            p.unlink()


def test_missing_file_creates_file_with_defaults():
    """Si el archivo no existe, se crea uno con defaults."""
    p = _tmp_settings_path()
    try:
        if p.exists():
            p.unlink()
        SettingsService(path=p)
        assert p.exists(), "settings.json should have been created"
        # El archivo debe contener defaults
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        assert data["gaming_mode"] is False
        assert data["telemetry_interval_normal_ms"] == 5000
        print("  OK — archivo de defaults creado")
    finally:
        if p.exists():
            p.unlink()


# ---------------------------------------------------------------------------
# Load tests
# ---------------------------------------------------------------------------

def test_load_from_existing_valid_file():
    """Carga correctamente desde un archivo válido."""
    p = _tmp_settings_path()
    try:
        # Pre-escribir settings custom
        with open(p, "w", encoding="utf-8") as f:
            json.dump({
                "gaming_mode": True,
                "telemetry_enabled": False,
                "telemetry_interval_normal_ms": 2000,
                "telemetry_interval_gaming_ms": 10000,
                "gpu_telemetry_enabled": False,
                "minimize_to_tray": True,
                "start_minimized": False,
                "voice_enabled": True,
                "hardware_simulator_enabled": True,
            }, f)
        svc = SettingsService(path=p)
        assert svc.get("gaming_mode") is True
        assert svc.get("telemetry_enabled") is False
        assert svc.get("telemetry_interval_normal_ms") == 2000
        assert svc.get("telemetry_interval_gaming_ms") == 10000
        assert svc.get("gpu_telemetry_enabled") is False
        assert svc.get("minimize_to_tray") is True
        assert svc.get("voice_enabled") is True
        assert svc.get("hardware_simulator_enabled") is True
        print("  OK — carga desde archivo válido")
    finally:
        if p.exists():
            p.unlink()


def test_load_ignores_unknown_keys():
    """Claves desconocidas en el JSON se ignoran (no se cargan)."""
    p = _tmp_settings_path()
    try:
        with open(p, "w", encoding="utf-8") as f:
            json.dump({
                "gaming_mode": True,
                "unknown_key": "should_be_ignored",
                "another_unknown": 42,
            }, f)
        svc = SettingsService(path=p)
        assert svc.get("gaming_mode") is True
        # get con default=None devuelve None para claves no registradas
        assert svc.get("unknown_key") is None
        assert svc.get("another_unknown") is None
        print("  OK — claves desconocidas ignoradas")
    finally:
        if p.exists():
            p.unlink()


# ---------------------------------------------------------------------------
# Save tests
# ---------------------------------------------------------------------------

def test_set_persists_to_disk():
    """set() guarda el nuevo valor en disco."""
    p = _tmp_settings_path()
    try:
        if p.exists():
            p.unlink()
        svc = SettingsService(path=p)
        svc.set("gaming_mode", True)
        # Recargar: el nuevo SettingsService debe ver el valor guardado
        svc2 = SettingsService(path=p)
        assert svc2.get("gaming_mode") is True
        print("  OK — set() persiste a disco")
    finally:
        if p.exists():
            p.unlink()


def test_set_unknown_key_does_nothing():
    """set() con clave desconocida es no-op (con warning)."""
    p = _tmp_settings_path()
    try:
        if p.exists():
            p.unlink()
        svc = SettingsService(path=p)
        # Capturar log via logging para verificar warning, o simplemente
        # verificar que el valor no se guarda
        svc.set("unknown_key", "value")
        # Recargar
        svc2 = SettingsService(path=p)
        assert svc2.get("unknown_key") is None
        print("  OK — set() con clave desconocida es no-op")
    finally:
        if p.exists():
            p.unlink()


def test_set_skips_save_when_value_unchanged():
    """Si el valor no cambia, no se escribe en disco (optimización)."""
    p = _tmp_settings_path()
    try:
        if p.exists():
            p.unlink()
        svc = SettingsService(path=p)
        # mtime del archivo
        mtime_before = p.stat().st_mtime
        # Esperar un poco para que mtime pueda cambiar
        import time as _t
        _t.sleep(0.05)
        # set con mismo valor → no escribe
        svc.set("gaming_mode", False)  # default es False
        mtime_after = p.stat().st_mtime
        assert mtime_before == mtime_after, "should not write when value unchanged"
        print("  OK — set() no escribe si valor igual")
    finally:
        if p.exists():
            p.unlink()


# ---------------------------------------------------------------------------
# Corrupt JSON tests
# ---------------------------------------------------------------------------

def test_corrupt_json_uses_defaults():
    """JSON corrupto: usa defaults, NO crash, NO borra el archivo."""
    p = _tmp_settings_path()
    try:
        # Pre-escribir JSON corrupto
        with open(p, "w", encoding="utf-8") as f:
            f.write("{ this is not valid json,,,")
        svc = SettingsService(path=p)
        # Defaults cargados
        assert svc.get("gaming_mode") is False
        assert svc.get("telemetry_enabled") is True
        assert svc.get("telemetry_interval_normal_ms") == 5000
        # El archivo corrupto sigue existiendo (no se borró)
        assert p.exists()
        # Y sigue siendo corrupto (no se sobreescribió con defaults)
        with open(p, "r", encoding="utf-8") as f:
            content = f.read()
        assert "this is not valid json" in content
        print("  OK — JSON corrupto: usa defaults, no crash")
    finally:
        if p.exists():
            p.unlink()


def test_corrupt_json_partial_keys_ignored():
    """JSON con claves correctas pero valores inválidos: usa defaults.

    Fix #009-B3a: strict boolean validation. Non-bool values are now
    REJECTED (not coerced). So "true_string" (str) → default False,
    NOT True.
    """
    p = _tmp_settings_path()
    try:
        with open(p, "w", encoding="utf-8") as f:
            json.dump({
                # Intervalos con valores inválidos (string en vez de int)
                "telemetry_interval_normal_ms": "not_a_number",
                # Boolean como string → previously bool("true_string")=True,
                # now strict rejection → default (False).
                "gaming_mode": "true_string",
            }, f)
        svc = SettingsService(path=p)
        # La validación debe rechazar y usar defaults
        assert svc.get("telemetry_interval_normal_ms") == 5000  # default
        # Strict validation: "true_string" is not a bool → use default False.
        assert svc.get("gaming_mode") is False
        print("  OK — valores inválidos validados a defaults (strict bool)")
    finally:
        if p.exists():
            p.unlink()


def test_strict_bool_rejects_string_false():
    """"gaming_mode": "false" (string) → default False, not True.

    Previously bool("false") returned True (truthy string). Strict
    validation now rejects non-bool values entirely.
    """
    p = _tmp_settings_path()
    try:
        if p.exists():
            p.unlink()
        svc = SettingsService(path=p)
        svc.set("gaming_mode", "false")
        # Strict: string rejected → default False
        assert svc.get("gaming_mode") is False
        print("  OK — strict bool: \"false\" string → default False")
    finally:
        if p.exists():
            p.unlink()


def test_strict_bool_rejects_int_one():
    """"telemetry_enabled": 1 (int) → default True, not True-via-coercion.

    Strict: only real Python bools accepted.
    """
    p = _tmp_settings_path()
    try:
        if p.exists():
            p.unlink()
        svc = SettingsService(path=p)
        svc.set("telemetry_enabled", 1)
        # Strict: int rejected → default True (because default IS True)
        assert svc.get("telemetry_enabled") is True
        assert isinstance(svc.get("telemetry_enabled"), bool)
        print("  OK — strict bool: int 1 → default True (real bool)")
    finally:
        if p.exists():
            p.unlink()


def test_strict_bool_rejects_none():
    """"gpu_telemetry_enabled": None → default True.

    Strict: only real Python bools accepted.
    """
    p = _tmp_settings_path()
    try:
        if p.exists():
            p.unlink()
        svc = SettingsService(path=p)
        svc.set("gpu_telemetry_enabled", None)
        # Strict: None rejected → default True
        assert svc.get("gpu_telemetry_enabled") is True
        assert isinstance(svc.get("gpu_telemetry_enabled"), bool)
        print("  OK — strict bool: None → default True (real bool)")
    finally:
        if p.exists():
            p.unlink()


def test_strict_bool_accepts_real_json_booleans():
    """Real JSON booleans (parsed to Python bool by json) are accepted."""
    p = _tmp_settings_path()
    try:
        with open(p, "w", encoding="utf-8") as f:
            json.dump({
                "gaming_mode": True,
                "telemetry_enabled": False,
                "gpu_telemetry_enabled": True,
            }, f)
        svc = SettingsService(path=p)
        assert svc.get("gaming_mode") is True
        assert svc.get("telemetry_enabled") is False
        assert svc.get("gpu_telemetry_enabled") is True
        # All values must be real Python bools
        assert isinstance(svc.get("gaming_mode"), bool)
        assert isinstance(svc.get("telemetry_enabled"), bool)
        assert isinstance(svc.get("gpu_telemetry_enabled"), bool)
        print("  OK — real JSON booleans accepted")
    finally:
        if p.exists():
            p.unlink()


# ---------------------------------------------------------------------------
# Validation tests
# ---------------------------------------------------------------------------

def test_interval_clamped_to_min():
    """Intervalos por debajo de MIN_INTERVAL_MS se clamp a MIN."""
    p = _tmp_settings_path()
    try:
        if p.exists():
            p.unlink()
        svc = SettingsService(path=p)
        svc.set("telemetry_interval_normal_ms", 50)  # < 250
        assert svc.get("telemetry_interval_normal_ms") == MIN_INTERVAL_MS
        print(f"  OK — interval clamped to MIN ({MIN_INTERVAL_MS})")
    finally:
        if p.exists():
            p.unlink()


def test_interval_clamped_to_max():
    """Intervalos por encima de MAX_INTERVAL_MS se clamp a MAX."""
    p = _tmp_settings_path()
    try:
        if p.exists():
            p.unlink()
        svc = SettingsService(path=p)
        svc.set("telemetry_interval_gaming_ms", 999999)  # > 60000
        assert svc.get("telemetry_interval_gaming_ms") == MAX_INTERVAL_MS
        print(f"  OK — interval clamped to MAX ({MAX_INTERVAL_MS})")
    finally:
        if p.exists():
            p.unlink()


def test_interval_valid_unchanged():
    """Intervalos dentro del rango se aceptan sin cambios."""
    p = _tmp_settings_path()
    try:
        if p.exists():
            p.unlink()
        svc = SettingsService(path=p)
        svc.set("telemetry_interval_normal_ms", 500)
        assert svc.get("telemetry_interval_normal_ms") == 500
        svc.set("telemetry_interval_gaming_ms", 30000)
        assert svc.get("telemetry_interval_gaming_ms") == 30000
        print("  OK — interval válido aceptado sin cambios")
    finally:
        if p.exists():
            p.unlink()


def test_interval_loaded_from_disk_is_clamped():
    """Si el archivo trae un valor fuera de rango, se clamp al cargar."""
    p = _tmp_settings_path()
    try:
        with open(p, "w", encoding="utf-8") as f:
            json.dump({
                "telemetry_interval_normal_ms": 10,  # < MIN
                "telemetry_interval_gaming_ms": 999999,  # > MAX
            }, f)
        svc = SettingsService(path=p)
        assert svc.get("telemetry_interval_normal_ms") == MIN_INTERVAL_MS
        assert svc.get("telemetry_interval_gaming_ms") == MAX_INTERVAL_MS
        print("  OK — interval cargado se clamp al validar")
    finally:
        if p.exists():
            p.unlink()


# ---------------------------------------------------------------------------
# gaming_mode persistence tests
# ---------------------------------------------------------------------------

def test_gaming_mode_persistence():
    """gaming_mode se persiste y se recarga correctamente."""
    p = _tmp_settings_path()
    try:
        if p.exists():
            p.unlink()
        svc = SettingsService(path=p)
        assert svc.get("gaming_mode") is False
        svc.set("gaming_mode", True)
        # Recargar
        svc2 = SettingsService(path=p)
        assert svc2.get("gaming_mode") is True
        # Toggle off
        svc2.set("gaming_mode", False)
        svc3 = SettingsService(path=p)
        assert svc3.get("gaming_mode") is False
        print("  OK — gaming_mode persiste y recarga")
    finally:
        if p.exists():
            p.unlink()


# ---------------------------------------------------------------------------
# get_all / update / reset tests
# ---------------------------------------------------------------------------

def test_get_all_returns_copy():
    """get_all() devuelve una copia del estado interno."""
    p = _tmp_settings_path()
    try:
        if p.exists():
            p.unlink()
        svc = SettingsService(path=p)
        d1 = svc.get_all()
        d2 = svc.get_all()
        assert d1 is not d2
        assert d1 == d2
        # Mutar la copia no afecta al servicio
        d1["gaming_mode"] = "MUTATED"
        assert svc.get("gaming_mode") is False
        print("  OK — get_all() devuelve copia")
    finally:
        if p.exists():
            p.unlink()


def test_update_multiple_keys():
    """update() actualiza múltiples claves a la vez y persiste."""
    p = _tmp_settings_path()
    try:
        if p.exists():
            p.unlink()
        svc = SettingsService(path=p)
        svc.update({
            "gaming_mode": True,
            "telemetry_interval_normal_ms": 750,
            "voice_enabled": True,
        })
        assert svc.get("gaming_mode") is True
        assert svc.get("telemetry_interval_normal_ms") == 750
        assert svc.get("voice_enabled") is True
        # Persistido
        svc2 = SettingsService(path=p)
        assert svc2.get("gaming_mode") is True
        assert svc2.get("telemetry_interval_normal_ms") == 750
        assert svc2.get("voice_enabled") is True
        print("  OK — update() múltiples claves")
    finally:
        if p.exists():
            p.unlink()


def test_reset_to_defaults():
    """reset_to_defaults restaura todos los valores y persiste."""
    p = _tmp_settings_path()
    try:
        if p.exists():
            p.unlink()
        svc = SettingsService(path=p)
        svc.set("gaming_mode", True)
        svc.set("voice_enabled", True)
        svc.set("telemetry_interval_normal_ms", 5000)
        # Reset
        svc.reset_to_defaults()
        assert svc.get("gaming_mode") is False
        assert svc.get("voice_enabled") is False
        assert svc.get("telemetry_interval_normal_ms") == 5000
        # Persistido
        svc2 = SettingsService(path=p)
        assert svc2.get("gaming_mode") is False
        assert svc2.get("voice_enabled") is False
        assert svc2.get("telemetry_interval_normal_ms") == 5000
        print("  OK — reset_to_defaults()")
    finally:
        if p.exists():
            p.unlink()


# ---------------------------------------------------------------------------
# Thread safety smoke test
# ---------------------------------------------------------------------------

def test_concurrent_get_set_no_crash():
    """Concurrent reads + writes no crashean (RLock debe prevenir races)."""
    p = _tmp_settings_path()
    try:
        if p.exists():
            p.unlink()
        svc = SettingsService(path=p)
        errors = []

        def writer():
            try:
                for i in range(50):
                    svc.set("gaming_mode", bool(i % 2))
            except Exception as e:
                errors.append(e)

        def reader():
            try:
                for _ in range(50):
                    svc.get("gaming_mode")
                    svc.get_all()
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=writer) for _ in range(3)]
        threads += [threading.Thread(target=reader) for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        assert not errors, f"concurrent errors: {errors}"
        # Último set debe haber persistido un bool
        assert svc.get("gaming_mode") in (True, False)
        print("  OK — concurrent get/set no crashea")
    finally:
        if p.exists():
            p.unlink()


# ---------------------------------------------------------------------------
# AUD-01: an unreadable settings.json is never overwritten
# ---------------------------------------------------------------------------

_USER = {"gaming_mode": False, "telemetry_interval_normal_ms": 2500, "start_minimized": True,
         "ui_language": "en-US", "gpu_telemetry_enabled": False}


def test_aud01_bom_file_is_read_and_unknown_keys_survive_a_save():
    """A UTF-8 BOM (Notepad and other editors) is valid input; unknown keys are written back."""
    p = _tmp_dir()
    p.write_bytes(b"\xef\xbb\xbf" + json.dumps({**_USER, "future_key": {"a": 1}}).encode("utf-8"))
    svc = SettingsService(path=p)
    assert svc.load_error is None
    assert {k: svc.get(k) for k in _USER} == _USER
    assert svc.get("future_key") is None and "future_key" not in svc.get_all()  # not a known setting
    svc.set("gaming_mode", True)
    on_disk = json.loads(p.read_text(encoding="utf-8-sig"))
    assert {k: on_disk[k] for k in _USER} == {**_USER, "gaming_mode": True}
    assert on_disk["future_key"] == {"a": 1}


def test_aud01_invalid_files_are_protected_from_every_write():
    """Truncated JSON, wrong root or garbage: defaults in memory, the original bytes never change."""
    from stintoryx.core.settings_service import SettingsSaveError
    for raw, reason in ((json.dumps(_USER)[:-12].encode(), "invalid_json"),
                        (b"", "invalid_json"),
                        (b"\xff\xfe\x00garbage", "invalid_json"),
                        (b"[1, 2, 3]", "invalid_root")):
        p = _tmp_dir()
        p.write_bytes(raw)
        svc = SettingsService(path=p)
        assert svc.load_error == reason
        assert svc.get("telemetry_interval_normal_ms") == 5000  # defaults in memory only
        for action in (lambda: svc.set("gaming_mode", True),   # what the launcher does on game detection
                       lambda: svc.update({"start_minimized": True}),
                       lambda: svc.reset_to_defaults()):
            try:
                action()
            except SettingsSaveError:
                pass
            else:
                raise AssertionError("a protected settings file accepted a write")
        assert p.read_bytes() == raw, f"{reason}: original file was modified"
        assert svc.get("gaming_mode") is False  # memory is not committed either


def test_aud01_launcher_gaming_mode_sync_never_overwrites_a_protected_file():
    """The automatic path (game detected -> settings.set) reports the failure instead of writing."""
    from stintoryx.core.settings_service import SettingsSaveError
    p = _tmp_dir()
    raw = json.dumps(_USER)[:-5].encode()
    p.write_bytes(raw)
    svc = SettingsService(path=p)
    reported = []
    try:
        svc.set("gaming_mode", True)
    except SettingsSaveError:
        reported.append("settings.save_failed")  # launcher._sync_gaming_mode_to_settings -> last_error
    assert reported and p.read_bytes() == raw


def test_aud01_user_repair_is_picked_up_without_restart():
    """Once the user fixes the file, the next save re-reads it and keeps the user's values."""
    from stintoryx.core.settings_service import SettingsSaveError
    p = _tmp_dir()
    p.write_text("{ broken", encoding="utf-8")
    svc = SettingsService(path=p)
    try:
        svc.set("gaming_mode", True)
    except SettingsSaveError:
        pass
    p.write_text(json.dumps({**_USER, "future_key": 7}), encoding="utf-8")  # user repaired it
    svc.set("gaming_mode", True)
    assert svc.load_error is None
    assert {k: svc.get(k) for k in _USER} == {**_USER, "gaming_mode": True}
    on_disk = json.loads(p.read_text(encoding="utf-8"))
    assert {k: on_disk[k] for k in _USER} == {**_USER, "gaming_mode": True} and on_disk["future_key"] == 7


def test_aud01_first_run_and_valid_save_still_work():
    p = _tmp_dir()
    svc = SettingsService(path=p)              # no file: created with defaults
    assert svc.load_error is None and json.loads(p.read_text(encoding="utf-8"))["ui_language"] == "es-ES"
    svc.update({"ui_language": "en-US", "telemetry_interval_gaming_ms": 8000})
    again = SettingsService(path=p)
    assert again.get("ui_language") == "en-US" and again.get("telemetry_interval_gaming_ms") == 8000


# ---------------------------------------------------------------------------
# D2: watched-folder consent; two services over one file never undo each other
# ---------------------------------------------------------------------------

def test_d2_two_instances_merge_only_their_own_changes():
    p = _tmp_dir()
    app = SettingsService(path=p)            # the launcher's instance
    engineer = SettingsService(path=p)       # Race Engineer's instance (loaded at the same time)
    engineer.set("race_catalog_folders", [r"D:\LMU\Telemetry"])
    app.set("ui_language", "en-US")          # its stale race_catalog_folders must not be written
    app.update({"gaming_mode": True})
    on_disk = json.loads(p.read_text(encoding="utf-8"))
    assert on_disk["race_catalog_folders"] == [r"D:\LMU\Telemetry"]
    assert on_disk["ui_language"] == "en-US" and on_disk["gaming_mode"] is True
    assert SettingsService(path=p).get("race_catalog_folders") == [r"D:\LMU\Telemetry"]


def test_d2_folder_consent_is_validated_copied_and_kept_on_reset():
    p = _tmp_dir()
    svc = SettingsService(path=p)
    assert svc.get("race_catalog_folders") == []
    svc.set("race_catalog_folders", ["A", "A", "B"])
    folders = svc.get("race_catalog_folders")
    assert folders == ["A", "B"]
    folders.append("C")                                  # callers get a copy
    assert svc.get("race_catalog_folders") == ["A", "B"]
    for bad in ("A", [1], [""], ["x"] * 17):
        svc.set("race_catalog_folders", bad)
        assert svc.get("race_catalog_folders") == []
        svc.set("race_catalog_folders", ["A", "B"])
    svc.set("gaming_mode", True)
    svc.reset_to_defaults()                              # preferences reset, consent kept
    assert svc.get("gaming_mode") is False and svc.get("race_catalog_folders") == ["A", "B"]
    assert SettingsService(path=p).get("race_catalog_folders") == ["A", "B"]


def test_d2_file_damaged_after_load_is_not_overwritten():
    from stintoryx.core.settings_service import SettingsSaveError
    p = _tmp_dir()
    svc = SettingsService(path=p)
    p.write_text("{ damaged later", encoding="utf-8")
    try:
        svc.set("race_catalog_folders", ["A"])
    except SettingsSaveError:
        pass
    else:
        raise AssertionError("a damaged settings file accepted a write")
    assert p.read_text(encoding="utf-8") == "{ damaged later" and svc.get("race_catalog_folders") == []


# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print("=== Settings tests ===")
    test_defaults_present()
    test_get_returns_defaults_when_file_missing()
    test_missing_file_creates_file_with_defaults()
    test_load_from_existing_valid_file()
    test_load_ignores_unknown_keys()
    test_set_persists_to_disk()
    test_set_unknown_key_does_nothing()
    test_set_skips_save_when_value_unchanged()
    test_corrupt_json_uses_defaults()
    test_corrupt_json_partial_keys_ignored()
    test_interval_clamped_to_min()
    test_interval_clamped_to_max()
    test_interval_valid_unchanged()
    test_interval_loaded_from_disk_is_clamped()
    test_gaming_mode_persistence()
    test_get_all_returns_copy()
    test_update_multiple_keys()
    test_reset_to_defaults()
    test_concurrent_get_set_no_crash()
    test_strict_bool_rejects_string_false()
    test_strict_bool_rejects_int_one()
    test_strict_bool_rejects_none()
    test_strict_bool_accepts_real_json_booleans()
    print("\nTodos los tests de Settings pasaron.")

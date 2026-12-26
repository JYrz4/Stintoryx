"""Capture Studio from its native window and synthetic fixture readers."""
from __future__ import annotations

import argparse
from pathlib import Path
import json
import os
import sys
from tempfile import mkdtemp
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]
BUILD = ROOT / "build"
BUILD.mkdir(exist_ok=True)
PROFILE = Path(mkdtemp(prefix="signature-capture-", dir=BUILD))
os.environ["STINTORYX_HOME"] = str(PROFILE)
os.environ["STINTORYX_NO_WELCOME"] = "1"
sys.dont_write_bytecode = True

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from stintoryx.core.settings_service import SettingsService
from stintoryx.ui.studio.window import StudioWindow
from tests.test_race_duckdb import _build_lmu_multirate_recording
from tests.test_engineer_intelligence import partial_db
from tests.test_race_engineer_session import SVM
from stintoryx.sessions.race_catalog import inspect_real_session
from tests.test_stintoryx_studio import wait_for


def capture(window, filename):
    QTest.qWait(65)
    window.context.setText("DEMO  /  DATOS SINTÉTICOS" if window.data.phase != "empty" else "PERFIL DE PRUEBA")
    if window.page == "home" and window.data.phase != "empty":
        window.home.source.setText("DEMO  /  DATOS SINTÉTICOS")
    if not window.grab().save(str(filename)):
        raise RuntimeError(f"No se guardó {filename.name}")


def prepare_fixture(folder):
    folder.mkdir(parents=True, exist_ok=True)
    rec = folder / "DEMO-telemetria-sarthe.duckdb"
    if not rec.exists():
        _build_lmu_multirate_recording(rec)
        import duckdb
        with duckdb.connect(str(rec)) as connection:
            connection.execute("UPDATE metadata SET value = ? WHERE key = 'TrackName'", ["Circuit de la Sarthe"])
            connection.execute("UPDATE metadata SET value = ? WHERE key = 'DriverName'", ["Piloto DEMO"])
    a, b = folder / "DEMO-base.svm", folder / "DEMO-candidate.svm"
    a.write_text(SVM, encoding="utf-8")
    b.write_text(SVM.replace("RWSetting=8//P9", "RWSetting=9//P10"), encoding="utf-8")
    short_a, short_b = (folder / name for name in ("DEMO-corta-A.duckdb", "DEMO-corta-B.duckdb"))
    if not short_a.exists():
        partial_db(short_a)
    if not short_b.exists():
        partial_db(short_b, shift=.5)
    return rec, a, b, short_a, short_b


def populate(window, fixture):
    rec, a, b, short_a, short_b = fixture
    window.race.load_setup(a)
    window.race.load_setup(b, candidate=True)
    window.race._telemetry.load_file(rec)
    wait_for(lambda: window.data and window.data.laps and window.analysis.names, timeout=18)
    window.analysis.scrub.setValue(5250)
    window.navigate("engineer")
    session = window.race._session
    session._driver.setText("Piloto DEMO")
    session._feel.setPlainText("Quiero probar la rotación en curvas lentas. Subvira en la entrada.")
    session.interpret()
    window.race._v3.diagnose()
    for key, value in {"race_laps": "25", "fuel_l_per_lap": "3", "fuel_stint_budget_l": "50",
                       "fuel_reserve_l": "5"}.items():
        window.race._strategy._fields[key].setText(value)
    window.race._strategy._calculate_button.click()
    indexed = [inspect_real_session(path) for path in (rec, short_a, short_b)]
    window.race.history_panel._apply_catalog(indexed)
    window.race.history_panel.set_base_context(None, ())


def capture_engineering(window, folder, fixture):
    window.navigate("engineer")
    session, v3 = window.race._session, window.race._v3
    window.bridge.open_advanced()
    session.show_advanced(v3._recs)
    capture(window, folder / "Studio-ingeniero-propuestas.png")
    v3.prepare()
    if v3.to_session():
        legs = [inspect_real_session(path).to_dict() for path in fixture[-2:]]
        window.race._coach_page.short_tests.set_sessions(legs)
        v3.refresh()
        for leg, recording in zip(("A", "B"), legs):
            combo = v3._legs[leg]
            combo.setCurrentIndex(combo.findData(recording["file_sha256"]))
        v3.evaluate()
        wait_for(lambda: v3.measured is not None, timeout=15)
        window.bridge.open_advanced()
        session.show_advanced(v3._studio_maneuvers if v3._studio_maneuvers.rows else v3._btn_aba)
        capture(window, folder / "Studio-ingeniero-comparacion.png")
    window.race._cycle._conversation_toggle.setChecked(True)
    window.race._cycle.ask("¿Cuál es el siguiente paso?")
    window.race._engineer_scroll.verticalScrollBar().setValue(0)
    capture(window, folder / "Studio-ingeniero-conversacion.png")
    window.race._cycle._conversation_toggle.setChecked(False)
    window.race._open_engineer_page("memory")
    capture(window, folder / "Studio-ingeniero-memoria.png")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("studies", "studio"))
    parser.add_argument("--dpi125", action="store_true", help="Write a separate 125 percent review set")
    args = parser.parse_args()
    app = QApplication([])
    app.setStyle("Fusion")
    folder = ROOT / "Releases" / "Capturas" / "Studio-Signature"
    if args.dpi125:
        folder /= "DPI125"
    folder.mkdir(parents=True, exist_ok=True)
    fixture = prepare_fixture(ROOT / "build" / "signature-fixture")
    settings = SettingsService(PROFILE / "config" / "settings.json")
    settings.set("ui_language", "es-ES")
    settings.set("pc_monitor_enabled", False)
    modes = ("signature", "engineering", "atelier") if args.mode == "studies" else (None,)
    metrics = []
    for study in modes:
        start = perf_counter()
        window = StudioWindow(settings, study=study)
        window.setAttribute(Qt.WA_DontShowOnScreen, True)
        window.resize(1536, 930)
        window.show()
        app.processEvents()
        opened_ms = round((perf_counter() - start) * 1000, 1)
        try:
            window.change_theme("apex")
            window.change_density("comfortable")
            window.change_scale("normal")
            window.change_look("theme")
            window.change_motion(False)
            if not study:
                capture(window, folder / "Studio-inicio-vacio.png")
                window.navigate("telemetry")
                capture(window, folder / "Studio-telemetria-vacia.png")
            started = perf_counter()
            populate(window, fixture)
            record_ms = round((perf_counter() - started) * 1000, 1)
            targets = ("home", "engineer", "telemetry") if study else (
                "home", "engineer", "telemetry", "garage", "strategy", "coach", "history", "radio", "pc", "settings")
            for target in targets:
                window.navigate(target)
                capture(window, folder / f"{study or 'Studio'}-{target}.png")
            if not study:
                capture_engineering(window, folder, fixture)
                window.navigate("coach")
                window.race._coach_page.show_section("drills")
                capture(window, folder / "Studio-entrenador-ejercicios.png")
                window.navigate("history")
                history = window.race.history_panel
                history._set_load_state("loading", done=1, total=3)
                capture(window, folder / "Studio-historial-carga.png")
                history._set_load_state("failed", reason="DEMO")
                capture(window, folder / "Studio-historial-error.png")
                history._set_load_state("loaded")
                window.navigate("telemetry")
                window.analysis.main_plot.grab()
                start = perf_counter()
                for n in range(0, 10000, 167):
                    window.analysis.scrub.setValue(n)
                    window.analysis.main_plot.grab()
                metrics.append({"startup_ms": opened_ms, "full_fixture_run_ms": record_ms,
                                "cursor_frames": 60, "main_graph_60_cursor_frames_ms": round((perf_counter() - start) * 1000, 1),
                                "dpi": window.devicePixelRatioF(), "width": window.width(), "height": window.height()})
                window.resize(1024, 768)
                window.change_density("compact")
                window.change_scale("large")
                for page in ("home", "engineer", "telemetry", "strategy"):
                    window.navigate(page)
                    capture(window, folder / f"Studio-compacta-{page}.png")
                window.resize(1536, 930)
                window.change_scale("normal")
                for theme in ("carbon", "endurance", "silverstone"):
                    window.change_theme(theme)
                    window.navigate("telemetry")
                    capture(window, folder / f"Studio-{theme}.png")
        finally:
            window.close()
            window.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    if metrics:
        (folder / "rendimiento.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    print(f"{args.mode}: {len(tuple(folder.glob('*.png')))} capturas en {folder}", flush=True)


if __name__ == "__main__":
    main()

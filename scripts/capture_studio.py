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

from scripts import demo_lap
from stintoryx.core.settings_service import SettingsService
from stintoryx.ui.studio.window import StudioWindow
from tests.test_engineer_intelligence import partial_db
from tests.test_race_engineer_session import SVM
from stintoryx.sessions.race_catalog import inspect_real_session
from tests.test_stintoryx_studio import wait_for


def capture(window, filename):
    QTest.qWait(65)
    window.demo.setVisible(window.data.phase != "empty")            # every recording here is synthetic
    if not window.grab().save(str(filename)):
        raise RuntimeError(f"No se guardó {filename.name}")


def prepare_fixture(folder):
    folder.mkdir(parents=True, exist_ok=True)
    rec = folder / "DEMO-vueltas-sarthe.duckdb"
    if not rec.exists():
        demo_lap.build(rec)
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
    wait_for(lambda: window.data and window.data.laps and window.analysis.time.names, timeout=18)
    window.analysis.time.scrub.setValue(5250)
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
    window.navigate("engineer")
    window.engineer.say("¿Cuál es el siguiente paso?")
    capture(window, folder / "Studio-ingeniero-conversacion.png")
    window.race._open_engineer_page("memory")
    capture(window, folder / "Studio-ingeniero-memoria.png")


def season():
    """Six synthetic sessions at La Sarthe and one elsewhere, in the catalogue's own index."""
    files = {}
    for n, (date, base) in enumerate((("2026-11-08", 225.1), ("2026-11-15", 224.6), ("2026-11-22", 224.2), ("2026-12-03", 224.4),
                                      ("2026-12-14", 223.9), ("2026-12-21", 223.8), ("2026-12-27", 97.2))):
        here = n < 6
        laps = [{"lap_number": k + 2, "lap_uid": f"s{n}:{k}", "recorded_lap_time_s": round(base + d, 3),
                 "complete_lap_verified": True, "verification_status": "verified", "time_source": "lmu_lap_time"}
                for k, d in enumerate((.9, .2, 0, .5, -.4, .3, 1.7, .1))]
        files[f"C:/DEMO/sesion-{n}.duckdb"] = {"session": {
            "file_sha256": f"{n:064x}", "file_name": f"DEMO-{n}.duckdb", "file_path": f"C:/DEMO/sesion-{n}.duckdb",
            "car_name": "DEMO GT3", "car_class": "Hyper", "circuit_id": "Circuit de la Sarthe" if here else "Spa-Francorchamps",
            "track_layout": "Circuit de la Sarthe" if here else "Spa-Francorchamps", "session_type": "Race" if n % 3 == 2 else "Practice",
            "session_date": f"{date}T18_00_00Z", "raw_metadata": {"WeatherConditions": "Clear"}, "laps": laps,
            "complete_lap_count": len(laps), "synthetic": False}}
    return files


def capture_home(window, folder, recording):
    def shot(name, size=(1440, 900)):
        window.resize(*size)
        QTest.qWait(420)                                            # stage and map redraw once the size settles
        capture(window, folder / f"{name}.png")
        shut = window.home_area.verticalScrollBar()
        if shut.maximum():
            shut.setValue(shut.maximum())
            capture(window, folder / f"{name}-abajo.png")
            shut.setValue(0)
    shot("Inicio-sin-datos")
    shot("Inicio-sin-datos-940x660", (940, 660))
    page = window.race._coach_page
    page.index_path.parent.mkdir(parents=True, exist_ok=True)
    kept = page.index_path.read_text(encoding="utf-8") if page.index_path.exists() else None
    page.index_path.write_text(json.dumps({"files": season()}), encoding="utf-8")
    window.refresh()
    shot("Inicio-catalogo")
    window.race._telemetry.load_file(recording)
    wait_for(lambda: window.data.laps and window.home.track.posts, timeout=18)
    shot("Inicio-grabacion-suelta")
    files = season()
    sample = next(iter(files.values()))["session"]                  # the demo recording as the latest of those sessions
    laps = [dict(sample["laps"][0], lap_number=n, lap_uid=f"x:{n}", recorded_lap_time_s=t) for n, t in window.data.laps]
    files[str(recording)] = {"session": dict(sample, file_path=str(recording), file_sha256="f" * 64, laps=laps,
                                             session_date="2026-12-29T18_00_00Z")}
    page.index_path.write_text(json.dumps({"files": files}), encoding="utf-8")
    window.refresh()
    for name, size in (("Inicio", (1440, 900)), ("Inicio-940x660", (940, 660)), ("Inicio-1920x1080", (1920, 1080)),
                       ("Inicio-3440x1440", (3440, 1440)), ("Inicio-1280x720", (1280, 720))):
        shot(name, size)
    window.change_density("compact")
    shot("Inicio-compacta")
    window.change_density("comfortable")
    window.change_scale("large")
    shot("Inicio-texto-amplio")
    window.change_scale("normal")
    for theme in ("noche", "dia", "carbon"):
        window.change_theme(theme)
        shot(f"Inicio-{theme}")
    window.change_theme("glass")
    if kept is None:
        page.index_path.unlink()
    else:
        page.index_path.write_text(kept, encoding="utf-8")


def capture_telemetry(window, folder, recording):
    """Telemetry and Circuit at every size, alone, compared and at one zone."""
    def shot(name, size=(1600, 960)):
        window.resize(*size)
        QTest.qWait(200)
        capture(window, folder / f"{name}.png")
    page = window.analysis
    window.race._telemetry.load_file(recording)
    wait_for(lambda: window.data.laps and page.pair and page.map.posts, timeout=18)
    window.show_page("telemetry", "lanes")
    sizes = (("1920x1080", (1920, 1080)), ("4K-150", (2560, 1440)), ("3440x1440", (3440, 1440)), ("1280x720", (1280, 720)),
             ("940x660", (940, 660)))
    for view, name in (("lanes", "Trazas"), ("map", "Circuito")):
        window.show_page("telemetry", view)
        page.view.whole()
        page.view.hover_cursor(page.view.total * .37)
        for words, size in sizes:
            shot(f"{name}-{words}", size)
        page.view.study(page.pair.zones.stretches[0])
        if view == "map":
            page.map.approach(page.view.zone)
        page.view.hover_cursor(page.view.zone.peak_m)
        for words, size in sizes[:1] + sizes[2:3]:
            shot(f"{name}-zona-{words}", size)
    page.map.whole()
    page.view.whole()
    page.colours.group.button(1).click()
    page.layer_boxes["Brake Pos"].setChecked(True)
    page.layer_boxes["Throttle Pos"].setChecked(True)
    shot("Circuito-velocidad-pedales")
    page.pick_compared(0)
    shot("Circuito-una-vuelta")
    window.show_page("telemetry", "lanes")
    shot("Trazas-una-vuelta")
    window.show_page("telemetry", "time")
    shot("Por-tiempo")
    page.focus(page.lap_keys[1].number, page.lap_keys[0].number)
    window.show_page("telemetry", "lanes")
    window.change_rail(True)
    shot("Trazas-menu-plegado")
    window.change_rail(False)
    for theme in ("noche", "dia", "carbon"):
        window.change_theme(theme)
        shot(f"Trazas-{theme}")
    window.show_page("telemetry", "map")
    shot("Circuito-carbon")
    window.change_theme("dia")
    shot("Circuito-dia")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("studies", "studio", "home", "telemetry"))
    parser.add_argument("--dpi125", action="store_true", help="Write a separate 125 percent review set")
    args = parser.parse_args()
    app = QApplication([])
    app.setStyle("Fusion")
    folder = ROOT / "Releases" / "Capturas" / "B03.2"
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
            window.change_theme("glass")
            window.change_density("comfortable")
            window.change_scale("normal")
            window.change_look("theme")
            window.change_motion(False)
            if args.mode == "home":
                capture_home(window, folder, fixture[0])
                continue
            if args.mode == "telemetry":
                capture_telemetry(window, folder, fixture[0])
                continue
            if not study:
                capture(window, folder / "Studio-inicio-vacio.png")
                window.navigate("telemetry")
                capture(window, folder / "Studio-telemetria-vacia.png")
            started = perf_counter()
            populate(window, fixture)
            record_ms = round((perf_counter() - started) * 1000, 1)
            targets = ("home", "engineer", "telemetry") if study else (
                "home", "engineer", "telemetry", "garage", "strategy", "coach", "history", "overlay", "radio", "pc", "settings")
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
                window.analysis.time.main_plot.grab()
                start = perf_counter()
                for n in range(0, 10000, 167):
                    window.analysis.time.scrub.setValue(n)
                    window.analysis.time.main_plot.grab()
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
                for theme in ("noche", "dia", "apex", "carbon", "endurance", "silverstone"):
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

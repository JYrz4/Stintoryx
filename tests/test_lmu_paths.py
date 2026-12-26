"""FILES-01: LMU folder detection, manual fallback, persistence and the History quick access."""
from __future__ import annotations

import pytest

from stintoryx.core.lmu_paths import LmuFolders, install_root
from stintoryx.core.settings_service import SettingsService


def fake_lmu(root, recordings=2):
    (root / "UserData" / "Telemetry").mkdir(parents=True)
    (root / "UserData" / "player" / "Settings" / "Fuji").mkdir(parents=True)
    for i in range(recordings):
        (root / "UserData" / "Telemetry" / f"Fuji_P_{i}.duckdb").write_bytes(b"")
    (root / "UserData" / "player" / "Settings" / "Fuji" / "a.svm").write_text("x")
    return root


def test_steam_detection_folders_counts_and_missing(tmp_path):
    lmu = fake_lmu(tmp_path / "Le Mans Ultimate")
    install = LmuFolders(None, detect_steam=lambda: lmu).install()
    assert (install.source, install.count("telemetry"), install.count("setups")) == ("steam", 2, 1)
    assert install.folder("telemetry") == lmu / "UserData" / "Telemetry"
    none = LmuFolders(None, detect_steam=lambda: None)
    assert none.install().source == "none" and none.start_dir("telemetry") == ""


def test_manual_choice_persists_falls_back_and_remembers_last_folder(tmp_path):
    settings = SettingsService(tmp_path / "settings.json")
    steam = fake_lmu(tmp_path / "steam" / "LMU")
    manual = fake_lmu(tmp_path / "other" / "LMU", recordings=0)
    folders = LmuFolders(settings, detect_steam=lambda: steam)
    assert not folders.choose_install(tmp_path)                        # not an LMU install
    assert folders.choose_install(manual / "UserData" / "Telemetry")   # a folder inside it is enough
    again = LmuFolders(SettingsService(tmp_path / "settings.json"), detect_steam=lambda: steam)
    assert again.install().root == manual and again.install().count("telemetry") == 0
    track = manual / "UserData" / "player" / "Settings" / "Fuji"
    again.remember("setups", track / "a.svm")
    assert LmuFolders(SettingsService(tmp_path / "settings.json"), lambda: None).start_dir("setups") == str(track)
    # the manual install moved away: Steam takes over and the change is reported
    import shutil
    shutil.rmtree(tmp_path / "other")
    moved = LmuFolders(SettingsService(tmp_path / "settings.json"), detect_steam=lambda: steam).install()
    assert (moved.root, moved.source, moved.manual_missing) == (steam, "steam", True)
    assert LmuFolders(settings, lambda: steam).start_dir("setups") == str(steam / "UserData" / "player" / "Settings")
    assert install_root(tmp_path) is None


def test_settings_reject_bad_lmu_values(tmp_path):
    settings = SettingsService(tmp_path / "settings.json")
    settings.set("lmu_last_folders", {"evil": "x"})
    settings.set("lmu_install_path", 5)
    assert settings.get("lmu_last_folders") == {} and settings.get("lmu_install_path") == ""


def test_history_quick_access_loads_detected_recordings(tmp_path, qapp):
    from stintoryx.sessions import HistoryStore
    from stintoryx.ui.widgets.race_history_panel import RaceHistoryPanel
    lmu = fake_lmu(tmp_path / "LMU")
    panel = RaceHistoryPanel(HistoryStore(tmp_path / "journal.json"))
    assert not panel._btn_lmu_recordings.isEnabled()                    # no LmuFolders: manual only
    panel.set_lmu_folders(LmuFolders(None, detect_steam=lambda: lmu))
    assert panel._btn_lmu_recordings.isEnabled() and "2" in panel._lmu_status.text()
    assert panel.open_lmu_recordings() and panel._custom_folder == (lmu / "UserData" / "Telemetry").resolve()
    panel._reader.cancel(silent=True)                                   # the scan itself is CatalogReader's job
    panel.set_lmu_folders(LmuFolders(None, detect_steam=lambda: None))
    assert not panel._btn_lmu_recordings.isEnabled() and not panel.open_lmu_recordings()
    assert not panel.locate_lmu(tmp_path)


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])

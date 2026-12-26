"""D2: folder watcher and History integration (tmp folders; fake reader except one real end-to-end)."""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QEvent, QObject, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402


def _app():
    return QApplication.instance() or QApplication([])


def recording(folder: Path, name: str, age_s: float = 60.0, data: bytes = b"DUCK") -> Path:
    path = folder / name
    path.write_bytes(data)
    stamp = time.time() - age_s
    os.utime(path, (stamp, stamp))
    return path


def session_dict(path: Path, status="VERIFIED_READY") -> dict:
    from stintoryx.sessions.race_catalog import RealSessionInfo
    return RealSessionInfo(path.stem, str(path.resolve()), path.name, 4, "f" * 64, "Fuji Speedway", "GP",
                           "Synthetic GT3", "GT3", "Practice", "2026-11-10", 100.0, 0, 0, [],
                           status, "ok").to_dict()


class FakeReader(QObject):
    """Records scan requests; the test answers them like the reader process would."""
    finished = Signal(int, object)
    failed = Signal(int, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.requests = []

    def start(self, payload, item_count=1):
        self.requests.append(payload)
        return len(self.requests)

    def cancel(self, silent=False):
        pass

    def answer(self, status="VERIFIED_READY"):
        rid = len(self.requests)
        items = [{"type": "session", "session": session_dict(Path(f), status)} for f in self.requests[-1]["files"]]
        self.finished.emit(rid, items)


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "Telemetry"
    root.mkdir()
    return root


def settings(tmp_path):
    from stintoryx.core.settings_service import SettingsService
    return SettingsService(tmp_path / "settings.json")


def make_watcher(tmp_path, reader):
    from stintoryx.ui.widgets.race_catalog_watcher import CatalogWatcher
    _app()
    watcher = CatalogWatcher(settings(tmp_path), tmp_path / "race_catalog_index.json", reader=reader)
    seen = {"sessions": [], "new": [], "states": []}
    watcher.sessions_changed.connect(lambda s: seen.__setitem__("sessions", s))
    watcher.new_sessions.connect(lambda s: seen["new"].append([x.file_name for x in s]))
    watcher.state_changed.connect(lambda state, d: seen["states"].append(state))
    return watcher, seen


def test_baseline_is_silent_then_new_recordings_are_announced(tmp_path, folder):
    reader = FakeReader()
    recording(folder, "Fuji_P_old.duckdb")
    watcher, seen = make_watcher(tmp_path, reader)
    watcher.start()
    watcher.add_folder(folder)
    assert reader.requests[-1]["files"] == [str((folder / "Fuji_P_old.duckdb").resolve())]
    assert reader.requests[-1]["directory"] is None                    # only the listed files
    reader.answer()
    assert [s.file_name for s in seen["sessions"]] == ["Fuji_P_old.duckdb"]
    assert seen["new"] == []                                           # first indexing: no notice
    recording(folder, "Fuji_R_new.duckdb")
    watcher.refresh()
    reader.answer()
    assert seen["new"] == [["Fuji_R_new.duckdb"]]
    assert {s.file_name for s in seen["sessions"]} == {"Fuji_P_old.duckdb", "Fuji_R_new.duckdb"}
    recording(folder, "Broken.duckdb")
    watcher.refresh()
    reader.answer(status="DATA_ERROR")
    assert seen["new"] == [["Fuji_R_new.duckdb"]]                      # unreadable files are not announced
    watcher.stop()


def test_recording_in_progress_waits_and_reader_failure_keeps_the_index(tmp_path, folder):
    reader = FakeReader()
    watcher, seen = make_watcher(tmp_path, reader)
    watcher.start()
    watcher.add_folder(folder)
    live = recording(folder, "Sebring_R_live.duckdb", age_s=0.5)
    watcher.refresh()
    assert seen["states"][-1] == "pending" and len(reader.requests) == 0
    stamp = time.time() - 60
    os.utime(live, (stamp, stamp))
    watcher.refresh()
    reader.failed.emit(len(reader.requests), "timeout")
    assert "error" in seen["states"]
    assert watcher.index.files == {}                                   # nothing cached from a failed read
    watcher.refresh()                                                  # retried
    reader.answer()
    assert list(watcher.index.files) == [str(live.resolve())]
    watcher.stop()


def test_consent_lives_in_settings_and_survives_a_damaged_index(tmp_path, folder):
    import json
    reader = FakeReader()
    recording(folder, "a.duckdb")
    watcher, _ = make_watcher(tmp_path, reader)
    watcher.start()
    watcher.add_folder(folder)
    reader.answer()
    on_disk = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert on_disk["race_catalog_folders"] == [str(folder.resolve())]
    watcher.stop()
    (tmp_path / "race_catalog_index.json").write_text("{not json", encoding="utf-8")   # cache damaged
    reader = FakeReader()
    watcher, seen = make_watcher(tmp_path, reader)
    watcher.start()
    assert seen["states"][0] == "recovered"
    assert watcher.recovered_to.read_text(encoding="utf-8") == "{not json"
    assert watcher.folders() == [str(folder.resolve())]                 # authorization not lost
    assert reader.requests[-1]["files"] == [str((folder / "a.duckdb").resolve())]   # rebuilt from it
    watcher.stop()


def test_unwritable_settings_never_watch_an_unrecorded_folder(tmp_path, folder):
    from stintoryx.sessions.race_catalog_index import CatalogIndexError
    (tmp_path / "settings.json").write_text("{ protected", encoding="utf-8")
    watcher, _ = make_watcher(tmp_path, FakeReader())
    with pytest.raises(CatalogIndexError) as exc:
        watcher.add_folder(folder)
    assert exc.value.code == "settings_failed" and watcher.folders() == []
    assert (tmp_path / "settings.json").read_text(encoding="utf-8") == "{ protected"
    watcher.stop()


def test_history_panel_lists_watched_sessions_and_never_opens_them(tmp_path, folder, monkeypatch):
    from stintoryx.sessions import HistoryStore
    from stintoryx.ui.widgets import race_catalog_watcher
    from stintoryx.ui.widgets.race_history_panel import RaceHistoryPanel
    _app()
    readers = []
    monkeypatch.setattr(race_catalog_watcher, "CatalogReader",
                        lambda parent=None: readers.append(FakeReader(parent)) or readers[-1])
    panel = RaceHistoryPanel(HistoryStore(tmp_path / "journal.json"), index_path=tmp_path / "index.json",
                             settings=settings(tmp_path))
    opened = []
    panel.analyze_requested.connect(opened.append)
    try:
        assert not panel._watch_box.isHidden()
        idle = panel._catalog_status.text()
        assert not panel.authorize_folder(tmp_path / "missing")
        assert "no existe" in panel._watch_status.text() or "does not exist" in panel._watch_status.text()
        recording(folder, "Fuji_P_1.duckdb")
        assert panel.authorize_folder(folder)
        assert panel._watch_folders.currentData() == str(folder.resolve())
        readers[0].answer()
        assert [s.file_name for s in panel._real_sessions] == ["Fuji_P_1.duckdb"]
        assert panel._new_sessions_label.isHidden()
        # The idle line no longer claims "no recordings selected" while folders are watched.
        assert panel._catalog_status.text() != idle and "(1)" in panel._catalog_status.text()
        recording(folder, "Fuji_R_2.duckdb")
        panel._watcher.refresh()
        readers[0].answer()
        assert not panel._new_sessions_label.isHidden() and "Fuji_R_2.duckdb" in panel._new_sessions_label.text()
        panel._show_new_sessions()
        assert panel._selected_real_session.file_name == "Fuji_R_2.duckdb"
        assert panel._new_sessions_label.isHidden() and opened == []    # selected, never opened
        panel._remove_watched_folder()
        assert panel._real_sessions == [] and panel._watch_folders.currentData() is None
        assert panel._catalog_status.text() == idle
    finally:
        panel.close()
        panel.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_real_reader_process_indexes_a_synthetic_recording(tmp_path, folder):
    pytest.importorskip("duckdb")
    from tests.test_race_duckdb import _build_lmu_multirate_recording
    from stintoryx.ui.widgets.race_catalog_watcher import CatalogWatcher
    app = _app()
    path = _build_lmu_multirate_recording(folder / "Fuji_SYNTHETIC.duckdb")
    stamp = time.time() - 60
    os.utime(path, (stamp, stamp))
    before = path.read_bytes()
    watcher = CatalogWatcher(settings(tmp_path), tmp_path / "index.json")
    got = []
    watcher.sessions_changed.connect(lambda s: got.append(s))
    watcher.start()
    watcher.add_folder(folder)
    deadline = time.time() + 60
    while time.time() < deadline and not (got and got[-1]):
        app.processEvents()
        time.sleep(0.02)
    watcher.stop()
    (session,) = got[-1]
    assert session.data_status == "VERIFIED_READY" and session.complete_lap_count == 2
    assert all(lap.lap_uid.startswith(session.file_sha256 + ":") for lap in session.laps)
    assert path.read_bytes() == before                                 # read-only

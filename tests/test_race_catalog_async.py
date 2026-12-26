"""RE-UX-02 A: catalog reads happen in a read-only reader process, never in the Qt thread."""
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _wait(app, predicate, seconds=20):
    end = time.monotonic() + seconds
    while not predicate() and time.monotonic() < end:
        app.processEvents()
        time.sleep(.01)
    assert predicate()


def _recording(tmp_path, name='fuji.duckdb', **kwargs):
    pytest.importorskip('duckdb')
    from tests.test_race_duckdb import _build_lmu_multirate_recording
    return _build_lmu_multirate_recording(tmp_path / name, float_noise=True, **kwargs)


def _blocking_qprocess(monkeypatch):
    """Reader process that never answers: a read that is still running."""
    from PySide6.QtCore import QProcess
    from stintoryx.ui.widgets import race_catalog_worker as worker

    class Blocked(QProcess):
        def setArguments(self, args):
            super().setArguments(['-B', '-c', 'import time; time.sleep(60)'])
    monkeypatch.setattr(worker, 'QProcess', Blocked)


def _run_reader(request):
    out = subprocess.run([sys.executable, '-B', '-m', 'stintoryx.sessions.race_catalog_async'], cwd=ROOT,
                         input=json.dumps(request) + '\n', capture_output=True, text=True, timeout=60)
    return [json.loads(line) for line in out.stdout.splitlines() if line.strip()]


def test_reader_process_protocol_scan_and_laps_without_pii(tmp_path):
    path = _recording(tmp_path)
    corrupt = tmp_path / 'corrupt.duckdb'
    corrupt.write_bytes(b'NOT A DUCKDB FILE')
    before = path.read_bytes()
    items = _run_reader({'mode': 'scan', 'files': [str(path), str(corrupt)], 'directory': None,
                         'language': 'en-US'})
    assert items[0] == {'type': 'progress', 'done': 0, 'total': 2} and items[-1] == {'type': 'done'}
    sessions = [i['session'] for i in items if i['type'] == 'session']
    assert [s['data_status'] for s in sessions] == ['VERIFIED_READY', 'DATA_ERROR']
    assert sessions[0]['circuit_id'] == 'Fuji Speedway' and sessions[0]['complete_lap_count'] == 2
    assert 'PRIVATE_PILOT_NAME' not in json.dumps(items)
    sha = sessions[0]['file_sha256']
    # D1: requests name the segment by its lap_uid (catalog uid without the '<sha>:' prefix).
    complete = [lap['lap_uid'][len(sha) + 1:] for lap in sessions[0]['laps'] if lap['complete_lap_verified']]
    laps = _run_reader({'mode': 'laps', 'language': 'en-US', 'requests': [
        {'path': str(path), 'lap_uid': complete[0], 'sha256': sha},
        {'path': str(path), 'lap_uid': 'complete_lap:999:0-1', 'sha256': sha},
        {'path': str(path), 'lap_uid': complete[0], 'sha256': '0' * 64}]})
    results = [i for i in laps if i['type'] == 'lap']
    assert results[0]['lap']['complete_lap_verified'] and len(results[0]['lap']['samples']) >= 2
    assert results[0]['lap']['lap_uid'] == complete[0]
    assert results[1]['error'] == 'lap_missing' and results[2]['error'] == 'file_changed'
    assert path.read_bytes() == before


def test_reader_kills_previous_request_and_never_delivers_it(tmp_path):
    from stintoryx.ui.widgets.race_catalog_worker import CatalogReader
    import psutil
    app = _app()
    path = _recording(tmp_path)
    reader = CatalogReader()
    done, failed = [], []
    reader.finished.connect(lambda rid, items: done.append(rid))
    reader.failed.connect(lambda rid, reason: failed.append((rid, reason)))
    try:
        first = reader.start({'mode': 'scan', 'files': [str(path)], 'language': 'es-ES'})
        pid = reader.process_id() or None
        second = reader.start({'mode': 'scan', 'files': [str(path)], 'language': 'es-ES'})
        assert second == first + 1
        if pid:
            assert not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
        _wait(app, lambda: not reader.running)
        assert done == [second] and failed == []
    finally:
        reader.cancel(silent=True)


def test_history_panel_stays_responsive_cancels_and_retries(tmp_path, monkeypatch):
    from PySide6.QtCore import QTimer, QCoreApplication, QEvent
    from stintoryx.sessions import HistoryStore
    from stintoryx.ui.widgets.race_history_panel import RaceHistoryPanel
    import psutil
    app = _app()
    path = _recording(tmp_path)
    panel = RaceHistoryPanel(HistoryStore(tmp_path / 'journal.json'))
    try:
        # 1. Real read, previous data confirmed.
        panel._custom_files = [path]
        panel._refresh_real_catalog()
        assert panel.catalog_loading and panel._real_sessions == []  # returned without blocking
        _wait(app, lambda: not panel.catalog_loading)
        assert [s.circuit_id for s in panel._real_sessions] == ['Fuji Speedway']
        assert panel._catalog_status.property('state') == 'loaded'
        # 2. A read that never ends: the event loop keeps running and the old catalog stays.
        _blocking_qprocess(monkeypatch)
        panel._refresh_real_catalog()
        pid = panel._reader.process_id()
        ticks = []
        QTimer.singleShot(0, lambda: ticks.append('event loop alive'))
        _wait(app, lambda: ticks)
        assert panel.catalog_loading and panel._btn_cancel_scan.isVisibleTo(panel)
        panel._manual_toggle_btn.click()  # UI interaction while the read is running
        assert panel._manual_container.isVisibleTo(panel)
        assert [s.circuit_id for s in panel._real_sessions] == ['Fuji Speedway']
        # 3. Cancel: process gone, data kept, retry offered.
        panel._btn_cancel_scan.click()
        assert not panel.catalog_loading and not psutil.pid_exists(pid)
        assert panel._catalog_status.property('state') == 'cancelled'
        assert panel._btn_retry_scan.isVisibleTo(panel) and len(panel._real_sessions) == 1
        # 4. Failure (reader crashes) keeps data; retry recovers.
        monkeypatch.undo()
        monkeypatch.setattr('stintoryx.ui.widgets.race_catalog_worker.CatalogReader.MODULE', 'core.no_such_reader')
        panel._btn_retry_scan.click()
        _wait(app, lambda: not panel.catalog_loading)
        assert panel._catalog_status.property('state') == 'failed' and len(panel._real_sessions) == 1
        monkeypatch.undo()
        panel._btn_retry_scan.click()
        _wait(app, lambda: not panel.catalog_loading)
        assert panel._catalog_status.property('state') == 'loaded'
    finally:
        panel._reader.cancel(silent=True)
        panel.close()
        panel.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_stale_results_out_of_order_are_discarded(tmp_path):
    from PySide6.QtCore import QCoreApplication, QEvent
    from stintoryx.sessions import HistoryStore
    from stintoryx.ui.widgets.race_history_panel import RaceHistoryPanel
    app = _app()
    a = _recording(tmp_path, 'a.duckdb')
    b = _recording(tmp_path, 'b.duckdb', include_metadata=False)
    panel = RaceHistoryPanel(HistoryStore(tmp_path / 'journal.json'))
    try:
        panel._custom_files = [a]
        panel._refresh_real_catalog()
        first = panel._catalog_request
        panel._custom_files = [b]  # quick reselection before the first read finishes
        panel._refresh_real_catalog()
        _wait(app, lambda: not panel.catalog_loading)
        assert [s.file_name for s in panel._real_sessions] == ['b.duckdb']
        # An older result arriving late (out of order) cannot overwrite the current selection.
        stale = {'type': 'session', 'session': dict(panel._real_sessions[0].to_dict(), file_name='a.duckdb')}
        panel._on_catalog_loaded(first, [stale])
        assert [s.file_name for s in panel._real_sessions] == ['b.duckdb']
    finally:
        panel._reader.cancel(silent=True)
        panel.close()
        panel.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_closing_window_during_read_kills_reader_without_late_updates(tmp_path, monkeypatch):
    from PySide6.QtCore import QCoreApplication, QEvent
    from shiboken6 import isValid
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    import psutil
    app = _app()
    _blocking_qprocess(monkeypatch)
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    panel = view._session_panel
    panel._custom_files = [tmp_path / 'never_read.duckdb']
    panel._custom_files[0].write_bytes(b'x')
    panel._refresh_real_catalog()
    pid = panel._reader.process_id()
    assert pid and panel.catalog_loading
    view.close()
    view.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    app.processEvents()
    assert not isValid(panel)
    _wait(app, lambda: _process_terminated(pid), 5)


def test_empty_selection_reads_nothing(tmp_path):
    from PySide6.QtCore import QCoreApplication, QEvent
    from stintoryx.sessions import HistoryStore
    from stintoryx.ui.widgets.race_history_panel import RaceHistoryPanel
    _app()
    panel = RaceHistoryPanel(HistoryStore(tmp_path / 'journal.json'))
    try:
        panel._refresh_real_catalog()
        assert not panel.catalog_loading and panel._real_sessions == []
        assert panel._catalog_status.property('state') == 'idle'
    finally:
        panel.close()
        panel.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def _process_terminated(pid):
    import psutil
    try:
        return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True


def test_termination_probe_handles_exit_during_status(monkeypatch):
    import psutil
    class Gone:
        def status(self): raise psutil.NoSuchProcess(123)
    monkeypatch.setattr(psutil, "Process", lambda pid: Gone())
    assert _process_terminated(123)

"""LOAD-UX-01: long recordings reach the window in small pieces, with the same result (SYNTHETIC recordings)."""
import copy
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
duckdb = pytest.importorskip('duckdb')
from stintoryx.telemetry import race_duckdb as reader  # noqa: E402
from stintoryx.tracks import race_spatial_track as spatial_track  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
RESULT = {'channels': [{'name': 'Ground Speed', 'status': 'ok', 'points': [[0, 1.5]]}],
          'driving_analysis': {'status': 'ready', 'laps': [{'lap_number': n, 'samples': [[n, 1.0]]} for n in range(9)]},
          'timeline': {'status': 'ready', 'reference': {'t0': 1.0},
                       'channels': [{'name': 'a', 'times': [k / 10 for k in range(40_000)], 'values': [1.25] * 40_000},
                                    {'name': 'b', 'status': 'not_alignable'}],
                       'events': [{'name': 'Gear', 'times': [], 'values': []}],
                       'spatial': {'status': 'ready', 'latitude': [0.5, None], 'longitude': [0.25, None], 'times': None}}}


def _output(result):
    return bytearray(''.join(line + '\n' for line in reader.stream_lines(copy.deepcopy(result))).encode())


def test_the_stream_rebuilds_exactly_the_same_result_in_short_lines():
    data = _output(RESULT)
    assert reader.assemble(data) == RESULT
    assert max(len(line) for line in data.split(b'\n')) < 1_000_000                  # no long parse holds the GIL
    assert reader.assemble(bytearray(json.dumps(RESULT).encode())) == RESULT         # one document still works
    assert reader.assemble(b'{"error": "read_failed"}') == {'error': 'read_failed'}


def test_an_incomplete_or_cancelled_stream_is_never_shown():
    lines = bytes(_output(RESULT)).splitlines(keepends=True)
    with pytest.raises(ValueError, match='incomplete_output'):
        reader.assemble(bytearray(b''.join(lines[:-1])))
    with pytest.raises(ValueError):
        reader.assemble(bytearray(lines[0] + lines[1][:40]))
    with pytest.raises(InterruptedError):
        reader.assemble(_output(RESULT), should_stop=lambda: True)


def _recording(path, ticks=6_000):
    with duckdb.connect(str(path)) as c:
        c.execute('CREATE TABLE channelsList(channelName VARCHAR, frequency INTEGER, unit VARCHAR)')
        c.execute("INSERT INTO channelsList VALUES ('GPS Time', 100, 's'), ('Ground Speed', 100, 'km/h')")
        c.execute(f'CREATE TABLE "GPS Time" AS SELECT 1000 + i / 100.0 AS value FROM range({ticks}) t(i)')
        c.execute(f'CREATE TABLE "Ground Speed" AS SELECT (i % 300)::DOUBLE AS value FROM range({ticks}) t(i)')
    return path


def test_the_reader_process_gives_the_same_result_in_both_modes(tmp_path):
    path = _recording(tmp_path / 'r.duckdb')
    run = lambda request: subprocess.run([sys.executable, '-B', '-m', 'stintoryx.telemetry.race_duckdb'], capture_output=True, cwd=ROOT,
                                         input=json.dumps(request).encode() + b'\n', timeout=120).stdout
    plain, streamed = run({'path': str(path)}), run({'path': str(path), 'stream': True})
    assert streamed.startswith(b'{"type": "skeleton"') and reader.assemble(bytearray(streamed)) == json.loads(plain)
    missing = run({'path': str(tmp_path / 'missing.duckdb'), 'stream': True})
    assert reader.assemble(bytearray(missing)) == {'error': 'read_failed'}


def test_the_track_is_built_once_per_recording(monkeypatch):
    calls = []
    real = spatial_track.build_track
    monkeypatch.setattr(spatial_track, 'build_track', lambda s: calls.append(1) or real(s))
    data = {'status': 'unavailable', 'reason_code': 'absent'}
    first = spatial_track.cached_track(data)
    assert spatial_track.cached_track(data) is first and len(calls) == 1
    assert spatial_track.cached_track(None)['reason_code'] == 'no_data'


def _view(monkeypatch):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from stintoryx.ui.widgets.race_telemetry import TelemetryPreview
    monkeypatch.setattr(TelemetryPreview, 'ASYNC_BYTES', 0)
    return app, TelemetryPreview()


def _wait(app, condition, seconds=60):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.002)
    assert condition()


def _idle(view):
    return view._process is None and view._job is None and view._steps is None


def test_background_load_shows_the_recording_with_progress(tmp_path, monkeypatch):
    from stintoryx.ui.i18n import tr
    app, view = _view(monkeypatch)
    stages = set()
    view.load_file(_recording(tmp_path / 'r.duckdb'))
    assert view._cancel_load.isHidden() is False and not view._open.isEnabled()
    def watch():
        stages.add(view._status.text())
        return _idle(view)
    _wait(app, watch)
    assert tr('race.telemetry.stage_prepare') in stages and view._timeline.series
    assert view._is_synced and view._status.text() == tr('race.telemetry.loaded_synced', name='r.duckdb')
    assert view._open.isEnabled() and view._cancel_load.isHidden()


def test_cancel_and_a_newer_request_leave_nothing_of_the_old_load(tmp_path, monkeypatch):
    from stintoryx.ui.i18n import tr
    app, view = _view(monkeypatch)
    path = _recording(tmp_path / 'r.duckdb')
    view.load_file(path)
    _wait(app, lambda: view._job is not None or view._steps is not None)
    job = view._job
    view._cancel_load.click()
    assert _idle(view) and view._open.isEnabled() and view._status.text() == tr('race.telemetry.cancelled')
    if job is not None:
        assert job['cancel'] is True
    for _ in range(50):
        app.processEvents()
        time.sleep(0.002)
    assert not view._timeline.series and view._status.text() == tr('race.telemetry.cancelled')

    other = _recording(tmp_path / 'other.duckdb', 3_000)
    view.load_file(path)
    _wait(app, lambda: view._job is not None or view._steps is not None)
    view.load_file(other)
    _wait(app, lambda: _idle(view))
    assert view._status.text() == tr('race.telemetry.loaded_synced', name='other.duckdb')
    assert len(view._timeline.series[0].times) == 3_000


def test_a_broken_output_fails_cleanly_in_the_background(monkeypatch):
    from stintoryx.ui.i18n import tr
    app, view = _view(monkeypatch)
    view._open.setEnabled(False)
    view._prepare_in_background(bytearray(b'{"type": "skeleton", "result": {}}\n'))
    _wait(app, lambda: _idle(view))
    assert view._status.text() == tr('race.telemetry.read_failed') and view._open.isEnabled()

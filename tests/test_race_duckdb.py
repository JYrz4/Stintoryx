"""Synthetic databases only. Optional native-reader integration tests."""

from tests.recordings import SARTHE
import io
import json
import sys
import time
from types import SimpleNamespace

import pytest
from stintoryx.telemetry import race_duckdb as reader


def test_d1_overlapping_clock_origins_and_lap_time_assignment(tmp_path):
    path = _build_lmu_multirate_recording(tmp_path / 'clock_overlap.duckdb')
    edit(path, 'UPDATE "GPS Time" SET value=value-998.9375')
    edit(path, 'DELETE FROM "Lap"')
    edit(path, 'INSERT INTO "Lap" VALUES (1.0625,0),(3.02,1),(8.02,2),(13.02,3)')
    edit(path, 'DELETE FROM "Lap Time"')
    # The first positive value belongs to the partial out-lap, not the first full lap.
    edit(path, 'INSERT INTO "Lap Time" VALUES (3.02,97),(8.02,5),(13.02,5)')
    analysis = reader.read_preview(path)['driving_analysis']
    full = [lap for lap in analysis['laps'] if lap['complete_lap_verified']]
    assert [lap['lap_number'] for lap in full] == [1, 2]
    assert full[0]['gps_start_s'] == pytest.approx(3.0625)
    assert [lap['recorded_lap_time_s'] for lap in full] == [5, 5]


def test_d1_lap_time_is_not_assigned_by_list_position(tmp_path):
    path = _build_lmu_multirate_recording(tmp_path / 'time_events.duckdb')
    edit(path, 'INSERT INTO "Lap Time" VALUES (1000,99)')
    edit(path, 'DELETE FROM "Lap Time" WHERE ts=1007')
    laps = [lap for lap in reader.read_preview(path)['driving_analysis']['laps']
            if lap['lap_number'] in (1, 2)]
    # D1: lap 1 lost its own Lap Time -> bounded by crossings but NOT verified.
    assert [(lap['verification_status'], lap['complete_lap_verified']) for lap in laps] == [
        ('plausible', False), ('verified', True)]
    assert laps[0]['recorded_lap_time_s'] is None and laps[0]['time_source'] == 'gps_time'
    assert laps[1]['recorded_lap_time_s'] == 5 and laps[1]['time_source'] == 'lmu_lap_time'


def test_d1_lap_dist_drop_alone_never_verifies_a_lap(tmp_path):
    path = _build_lmu_multirate_recording(tmp_path / 'no_lap_time.duckdb')
    edit(path, 'DELETE FROM "Lap Time"')
    analysis = reader.read_preview(path)['driving_analysis']
    assert analysis['complete_lap_count'] == 0 and analysis['distance_negative_steps'] >= 2
    assert {lap['lap_number']: lap['verification_status'] for lap in analysis['laps']}[1] == 'plausible'
    assert all(not lap['complete_lap_verified'] for lap in analysis['laps'])


def test_d1_verified_laps_are_never_truncated_and_uids_are_stable(tmp_path, monkeypatch):
    path = _build_lmu_multirate_recording(tmp_path / 'cap.duckdb')
    monkeypatch.setattr(reader, '_MAX_SERIALIZED_LAPS', 0)   # cap applies to non-verified segments only
    first = reader.read_preview(path)['driving_analysis']
    assert first['complete_lap_count'] == 2 and len(first['laps']) == 2
    assert all(lap['verification_status'] == 'verified' for lap in first['laps'])
    assert first['omitted_segment_count'] >= 1
    again = reader.read_preview(path)['driving_analysis']
    uids = [lap['lap_uid'] for lap in first['laps']]
    assert uids == [lap['lap_uid'] for lap in again['laps']]
    start_ms = int(round(first['laps'][0]['gps_start_s'] * 1000))
    assert uids[0].startswith('complete_lap:1:' + str(start_ms) + '-')


@pytest.mark.parametrize('case', ['relative', 'duplicate', 'ambiguous', 'reversal', 'duration_conflict'])
def test_d1_boundary_evidence_and_discontinuities(tmp_path, case):
    path = _build_lmu_multirate_recording(tmp_path / (case + '.duckdb'))
    if case == 'relative':
        edit(path, 'UPDATE "Lap" SET ts=ts-1000')
        edit(path, 'UPDATE "Lap Time" SET ts=ts-1000')
    elif case == 'duplicate':
        edit(path, 'UPDATE "Lap" SET value=1 WHERE value=2')
    elif case == 'ambiguous':
        edit(path, 'UPDATE "GPS Time" SET value=value-999')
        edit(path, 'DELETE FROM "Lap"')
        edit(path, 'INSERT INTO "Lap" VALUES (3,1),(8,2)')
    elif case == 'reversal':
        edit(path, 'UPDATE "Lap Dist" SET value=value-45 WHERE rowid=40')
    else:
        edit(path, 'UPDATE "Lap Time" SET value=19 WHERE ts=1007')
    result = reader.read_preview(path)['driving_analysis']
    if case == 'relative':
        assert result['event_clock'] == 'relative'
        assert result['complete_lap_count'] == 2
    elif case in ('duplicate', 'ambiguous'):
        assert result['complete_lap_count'] == 0
        assert all(lap['verification_status'] != 'verified' for lap in result['laps'])
    else:
        assert not result['laps'][1]['complete_lap_verified']
        assert result['laps'][1]['verification_status'] == 'ambiguous'
        assert result['laps'][2]['complete_lap_verified']
    assert len({lap['lap_uid'] for lap in result['laps']}) == len(result['laps'])


@pytest.fixture
def recording(tmp_path):
    duckdb = pytest.importorskip('duckdb')
    path = tmp_path / 'synthetic.duckdb'
    with duckdb.connect(str(path)) as c:
        c.execute('CREATE TABLE channelsList(channelName VARCHAR, frequency INTEGER, unit VARCHAR)')
        for name, unit in reader.CHANNELS:
            c.execute('INSERT INTO channelsList VALUES (?, ?, ?)', [name, 100 if unit == 'km/h' else 50, unit])
            c.execute(f'CREATE TABLE "{name}"(value FLOAT)')
            c.executemany(f'INSERT INTO "{name}" VALUES (?)', [(0,), (20,), (80,), (0,)])
    return path


def edit(path, sql):
    import duckdb
    with duckdb.connect(str(path)) as c:
        c.execute(sql)


def test_native_readonly_and_channels(recording):
    before = recording.read_bytes()
    report = reader.read_preview(recording)
    assert recording.read_bytes() == before
    assert [c['unit'] for c in report['channels']] == ['km/h', '%', '%']
    for c in report['channels']:
        assert c['status'] == 'ok' and c['count'] == 4
        assert c['points'] == [[0, 0], [1, 20], [2, 80], [3, 0]]
        assert c['maximum'] == 80
    assert str(recording) not in json.dumps(report)
    assert not recording.with_suffix('.duckdb.wal').exists()
    recording.rename(recording.with_name('released.duckdb'))


@pytest.mark.parametrize('sql,status', [
    ('DROP TABLE "Ground Speed"', 'absent'),
    ('DELETE FROM "Ground Speed"', 'empty'),
    ("UPDATE channelsList SET unit='unknown' WHERE channelName='Ground Speed'", 'metadata'),
    ("UPDATE channelsList SET frequency=0 WHERE channelName='Ground Speed'", 'metadata'),
    ("INSERT INTO channelsList VALUES ('Ground Speed',100,'km/h')", 'metadata'),
    ('UPDATE "Ground Speed" SET value=NULL', 'invalid_values'),
    ("UPDATE \"Ground Speed\" SET value='nan'", 'invalid_values'),
    ('UPDATE "Ground Speed" SET value=-1', 'invalid_values'),
])
def test_bad_channel_does_not_invent_values(recording, sql, status):
    edit(recording, sql)
    before = recording.read_bytes()
    report = reader.read_preview(recording)
    assert report['channels'][0]['status'] == status
    assert report['channels'][1]['status'] == 'ok'
    assert recording.read_bytes() == before


def test_percent_not_clamped_or_guessed(recording):
    edit(recording, 'UPDATE "Brake Pos" SET value=101')
    assert reader.read_preview(recording)['channels'][1]['status'] == 'invalid_values'


def test_view_not_executed(recording):
    edit(recording, 'DROP TABLE "Ground Speed"; CREATE VIEW "Ground Speed" AS SELECT 42 AS value')
    assert reader.read_preview(recording)['channels'][0]['status'] == 'absent'


def test_limits_and_extrema(recording, monkeypatch):
    monkeypatch.setattr(reader, 'MAX_SAMPLES', 3)
    assert all(c['status'] == 'limit' for c in reader.read_preview(recording)['channels'])
    values = [0] * 10000
    values[537] = 299
    points = reader._points(values)
    assert [537, 299] in points and points[0] == [0, 0] and points[-1] == [9999, 0]
    assert len(points) <= 1602


@pytest.mark.parametrize('data', [b'', b'not a database'])
def test_empty_corrupt_fail_without_writes(tmp_path, data):
    path = tmp_path / 'bad.duckdb'
    path.write_bytes(data)
    with pytest.raises(Exception):
        reader.read_preview(path)
    assert path.read_bytes() == data


def test_sanitized_boundary(monkeypatch):
    for exception, expected in [(RuntimeError('SYNTHETIC_PRIVATE SQL path'), 'read_failed'),
                                (ImportError('SYNTHETIC_PRIVATE'), 'missing_dependency')]:
        def fail(*a):
            raise exception
        output = io.StringIO()
        monkeypatch.setattr(reader, 'read_preview', fail)
        monkeypatch.setattr(sys, 'stdin', io.StringIO('{"path":"synthetic.duckdb"}\n'))
        monkeypatch.setattr(sys, 'stdout', output)
        reader.main()
        assert json.loads(output.getvalue()) == {'error': expected}
        assert 'SYNTHETIC_PRIVATE' not in output.getvalue()


def test_closes_connection_after_query_error(recording, monkeypatch):
    import duckdb
    closed = []
    class FailingConnection:
        def execute(self, *args):
            raise RuntimeError('synthetic')
        def close(self):
            closed.append(True)
    def connect(path, **kwargs):
        assert kwargs['read_only'] is True
        assert kwargs['config']['enable_external_access'] == 'false'
        return FailingConnection()
    monkeypatch.setitem(sys.modules, 'duckdb', SimpleNamespace(connect=connect))
    with pytest.raises(RuntimeError):
        reader.read_preview(recording)
    assert closed == [True]


def wait_for(app, predicate):
    deadline = time.monotonic() + 10
    while not predicate() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.01)
    assert predicate(), 'Subprocess did not finish within external test deadline'


@pytest.mark.parametrize('language', ['es-ES', 'en-US'])
def test_ui_real_subprocess_and_close(recording, language):
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QCoreApplication, QEvent
    from stintoryx.ui.i18n import set_current_language, current_language
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    from stintoryx.ui.widgets.race_telemetry import ChannelPlot
    app = QApplication.instance() or QApplication([])
    old_language = current_language()
    set_current_language(language)
    view = RaceEngineerView(journal_path=recording.parent / 'journal.json')
    page = view._telemetry
    try:
        view.resize(1000, 800)
        view.show()
        view._pages.setCurrentWidget(view._telemetry_page)   # STINT-01: Telemetría = Vueltas | Stint
        page.load_file(recording)
        assert page._process is not None and not page._open.isEnabled()
        wait_for(app, lambda: page._process is None)
        assert len(page.findChildren(ChannelPlot)) == 3
        assert 'race.telemetry.' not in page._status.text()
        assert recording.name in page._status.text()
        assert str(recording.parent) not in page._status.text()
        assert not view._save.isEnabled() and view._base is None
        assert not view._journal.exists()
        page.load_file(recording)
        wait_for(app, lambda: page._process is None)
        assert len(page.findChildren(ChannelPlot)) == 3
        page.load_file(recording.with_name('missing.duckdb'))
        wait_for(app, lambda: page._process is None)
        assert page._plots.count() == 0
        assert page._open.isEnabled()
        page.load_file(recording)
        process = page._process
        view.close()
        assert page._process is None and process.processId() == 0
    finally:
        page.stop()
        view.close()
        view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        set_current_language(old_language)


def test_timeout_reaps_blocked_reader(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QProcess, QCoreApplication, QEvent
    import psutil
    from stintoryx.ui.widgets import race_telemetry as ui
    class BlockedProcess(QProcess):
        def setArguments(self, args):
            super().setArguments(['-B', '-c', 'import time; time.sleep(60)'])
    monkeypatch.setattr(ui, 'QProcess', BlockedProcess)
    app = QApplication.instance() or QApplication([])
    page = ui.TelemetryPreview()
    try:
        page.load_file(tmp_path / 'synthetic.duckdb')
        wait_for(app, lambda: page._process.state() == QProcess.Running)
        pid = page._process.processId()
        page._timer.start(10)
        wait_for(app, lambda: page._process is None)
        assert not psutil.pid_exists(pid)
        assert page._open.isEnabled() and page._plots.count() == 0
    finally:
        page.stop()
        page.close()
        page.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_cursor_picks_nearest_retained_envelope_point():
    from stintoryx.ui.widgets.race_telemetry import _closest_envelope_sample as pick
    points = [[0, 0], [5, 0], [6, 100], [9, 0]]
    indices = tuple(i for i, _ in points)
    args = (points, indices, 10, 100, 900, 100)
    assert pick(*args, 0, 100) == [0, 0]
    assert pick(*args, 900, 100) == [9, 0]
    assert pick(*args, 525, 0) == [6, 100]  # adjacent min/max: Y disambiguates the spike
    assert pick(*args, 525, 100) == [5, 0]
    assert pick([[0, 5]], (0,), 1, 5, 100, 100, 50, 50) == [0, 5]
    assert pick([], (), 0, 1, 1, 1, 0, 0) is None
    assert pick(points, indices, 10, 0, 900, 100, 0, 0) is None
    assert pick(points, indices, 10, 100, 0, 100, 0, 0) is None


@pytest.mark.parametrize('language, label', [('es-ES', 'Índice de muestra'), ('en-US', 'Sample index')])
def test_cursor_tooltip_and_removal_lifecycle(language, label):
    from PySide6.QtWidgets import QApplication, QToolTip
    from PySide6.QtCore import QCoreApplication, QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from stintoryx.ui.i18n import set_current_language, current_language
    from stintoryx.ui.widgets.race_telemetry import ChannelPlot
    app = QApplication.instance() or QApplication([])
    old_language = current_language()
    set_current_language(language)
    plot = ChannelPlot({'name': 'Speed', 'unit': 'km/h', 'count': 4, 'maximum': 80.0,
                        'points': [[0, 0], [1, 20], [2, 80], [3, 0]]})

    def move(x, y):
        pos = QPointF(x, y)
        plot.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, pos, plot.mapToGlobal(pos),
                                        Qt.NoButton, Qt.NoButton, Qt.NoModifier))
    try:
        plot.resize(400, 200)
        plot.show()
        app.processEvents()
        box = plot._chart_box()
        move(box.center().x(), box.top())
        assert plot._hover == (2, 80)
        assert QToolTip.text().startswith('Speed: 80.000 km/h') and f'{label}: 2' in QToolTip.text()
        move(box.left() - 5, box.center().y())
        assert plot._hover is None
        move(box.right(), box.bottom())
        assert plot._hover == (3, 0)
        QApplication.sendEvent(plot, QEvent(QEvent.Leave))
        assert plot._hover is None
        move(box.center().x(), box.top())
        plot.hide()  # tab switch: no Leave guaranteed, cursor must not reappear on show
        assert plot._hover is None
        plot.show()
        app.processEvents()
        assert plot._hover is None
    finally:
        QToolTip.hideText()
        plot.close()
        plot.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        set_current_language(old_language)


# DATA-02D (ported from LAB; synthetic builder + optional real Sarthe sample, read-only)
def _build_lmu_multirate_recording(
    path,
    *,
    include_lap_dist: bool = True,
    include_gps_time: bool = True,
    include_metadata: bool = True,
    corrupt_duration: bool = False,
    nonmonotonic_time: bool = False,
    float_noise: bool = False,
):
    """Build a synthetic LMU DuckDB with realistic 100/50/50/10/100 Hz channels."""
    import duckdb

    # 3 segments across 12.0 seconds (121 grid steps at 10 Hz):
    # - Grid steps 0..19 (t=0.0..1.9s): Out-lap approach to S/F (dist 4400 -> 4552m)
    # - Grid steps 20..69 (t=2.0..6.9s): Complete Lap 1 (dist 0 -> 1960m)
    #   * Braking zone 1 at grid steps 30..38 (d=400..720m), release, coast, accel at 41..55
    # - Grid steps 70..120 (t=7.0..12.0s): Complete Lap 2 (dist 0 -> 2000m)
    #   * Braking zone 1 starts 8m later (grid step 80 -> d=408..728m), accel at 91..105
    grid_n = 121  # 12.0 seconds at 10 Hz
    dist_10hz = []
    speed_grid = []
    brake_grid = []
    throttle_grid = []

    for g in range(grid_n):
        if g < 20:
            d = 4400.0 + g * 8.0
            v_kmh = 180.0
            b_pct = 0.0
            a_pct = 85.0
        elif g < 70:
            lg = g - 20
            d = lg * 40.0
            if 10 <= lg <= 18:
                # Braking with progressive release and slight trail-throttle overlap at lg==18
                peak = 90.0 if lg <= 14 else max(15.0, 90.0 - (lg - 14) * 18.0)
                b_pct = peak
                a_pct = 25.0 if 16 <= lg <= 18 else 0.0
                v_kmh = max(85.0, 220.0 - (lg - 10) * 16.0)
            elif 19 <= lg <= 20:
                # Pure coasting phase
                b_pct = 0.0
                a_pct = 0.0
                v_kmh = 84.0
            elif 21 <= lg <= 35:
                # Acceleration phase
                b_pct = 0.0
                a_pct = min(100.0, 35.0 + (lg - 21) * 6.0)
                v_kmh = 88.0 + (lg - 21) * 9.0
            else:
                b_pct = 0.0
                a_pct = 80.0 if lg < 10 else 75.0
                v_kmh = 220.0
        else:
            lg = g - 70
            # Slight +8m shift on Lap 2 braking start
            d = lg * 40.0 + (8.0 if lg >= 10 else 0.0)
            if 10 <= lg <= 18:
                peak = 86.0 if lg <= 14 else max(12.0, 86.0 - (lg - 14) * 17.0)
                b_pct = peak
                a_pct = 0.0
                v_kmh = max(88.0, 220.0 - (lg - 10) * 15.0)
            elif 19 <= lg <= 20:
                b_pct = 0.0
                a_pct = 0.0
                v_kmh = 87.0
            elif 21 <= lg <= 35:
                b_pct = 0.0
                a_pct = min(100.0, 40.0 + (lg - 21) * 6.0)
                v_kmh = 90.0 + (lg - 21) * 9.2
            else:
                b_pct = 0.0
                a_pct = 80.0
                v_kmh = 222.0

        dist_10hz.append(d)
        speed_grid.append(v_kmh)
        brake_grid.append(b_pct)
        throttle_grid.append(a_pct)

    # Upsample to native LMU frequencies (100 Hz speed/time, 50 Hz brake/throttle, 10 Hz dist)
    speed_100hz = []
    time_100hz = []
    brake_50hz = []
    throttle_50hz = []

    for i in range((grid_n - 1) * 10 + 1):
        g_idx = i // 10
        speed_100hz.append(speed_grid[g_idx])
        time_100hz.append(1000.0 + i * 0.01)

    for i in range((grid_n - 1) * 5 + 1):
        g_idx = i // 5
        brake_50hz.append(brake_grid[g_idx])
        throttle_50hz.append(throttle_grid[g_idx])

    if float_noise:
        # Sub-millipoint float32 noise common in real LMU exports
        brake_50hz[0] = -0.0004
        throttle_50hz[120] = 100.0004
        speed_100hz[0] = -0.0002

    if corrupt_duration:
        # Truncate Brake Pos so its duration disagrees with Ground Speed / GPS Time
        brake_50hz = brake_50hz[:100]

    if nonmonotonic_time:
        time_100hz[50] = time_100hz[40] - 0.5

    with duckdb.connect(str(path)) as c:
        c.execute('CREATE TABLE channelsList(channelName VARCHAR, frequency INTEGER, unit VARCHAR)')
        c.execute("INSERT INTO channelsList VALUES ('Ground Speed', 100, 'km/h')")
        c.execute("INSERT INTO channelsList VALUES ('Brake Pos', 50, '%')")
        c.execute("INSERT INTO channelsList VALUES ('Throttle Pos', 50, '%')")
        if include_lap_dist:
            c.execute("INSERT INTO channelsList VALUES ('Lap Dist', 10, 'm')")
        if include_gps_time:
            c.execute("INSERT INTO channelsList VALUES ('GPS Time', 100, 's')")

        c.execute('CREATE TABLE "Ground Speed"(value FLOAT)')
        c.executemany('INSERT INTO "Ground Speed" VALUES (?)', [(v,) for v in speed_100hz])

        c.execute('CREATE TABLE "Brake Pos"(value FLOAT)')
        c.executemany('INSERT INTO "Brake Pos" VALUES (?)', [(v,) for v in brake_50hz])

        c.execute('CREATE TABLE "Throttle Pos"(value FLOAT)')
        c.executemany('INSERT INTO "Throttle Pos" VALUES (?)', [(v,) for v in throttle_50hz])

        if include_lap_dist:
            c.execute('CREATE TABLE "Lap Dist"(value FLOAT)')
            c.executemany('INSERT INTO "Lap Dist" VALUES (?)', [(v,) for v in dist_10hz])

        if include_gps_time:
            c.execute('CREATE TABLE "GPS Time"(value FLOAT)')
            c.executemany('INSERT INTO "GPS Time" VALUES (?)', [(v,) for v in time_100hz])

        # Event tables: Lap & Lap Time
        c.execute('CREATE TABLE "Lap"(ts DOUBLE, value INTEGER)')
        c.executemany(
            'INSERT INTO "Lap" VALUES (?, ?)',
            [(1000.0, 0), (1002.0, 1), (1007.0, 2), (1012.0, 3)],
        )
        c.execute('CREATE TABLE "Lap Time"(ts DOUBLE, value DOUBLE)')
        c.executemany(
            'INSERT INTO "Lap Time" VALUES (?, ?)',
            [(1002.0, 0.0), (1007.0, 5.0), (1012.0, 5.0)],
        )

        if include_metadata:
            c.execute('CREATE TABLE metadata(key VARCHAR, value VARCHAR)')
            c.executemany(
                'INSERT INTO metadata VALUES (?, ?)',
                [
                    ('VehicleName', 'McLaren 720S LMGT3 Evo'),
                    ('TrackName', 'Fuji Speedway'),
                    ('Session', 'Practice 1'),
                    ('DriverName', 'PRIVATE_PILOT_NAME_DO_NOT_EXPORT'),
                ],
            )
    return path


def test_data02d_timeline_contract_on_multirate_recording(tmp_path):
    pytest.importorskip('duckdb')
    import duckdb

    path = _build_lmu_multirate_recording(tmp_path / 'timeline_synth.duckdb', float_noise=True)

    # Add Gear event table and Engine RPM / Steering Pos continuous channels
    with duckdb.connect(str(path)) as c:
        c.execute("INSERT INTO channelsList VALUES ('Engine RPM', 100, 'RPM')")
        c.execute("INSERT INTO channelsList VALUES ('Steering Pos', 100, '%')")
        c.execute('CREATE TABLE "Engine RPM"(value FLOAT)')
        c.executemany('INSERT INTO "Engine RPM" VALUES (?)', [(3500.0 + i * 2.0,) for i in range(1201)])
        c.execute('CREATE TABLE "Steering Pos"(value FLOAT)')
        c.executemany('INSERT INTO "Steering Pos" VALUES (?)', [(0.5,) for _ in range(1201)])

        c.execute('CREATE TABLE "Gear"(ts DOUBLE, value TINYINT)')
        c.executemany(
            'INSERT INTO "Gear" VALUES (?, ?)',
            [(1000.0, 0), (1001.5, 1), (1004.0, 2), (1008.0, 3)],
        )

    report = reader.read_preview(path)
    tl = report.get('timeline')
    assert tl is not None
    assert tl['status'] == 'ready'
    assert tl['reason_code'] == 'reference_continuous'

    # Reference check
    ref = tl['reference']
    assert ref['name'] == 'GPS Time'
    assert ref['hz'] == 100
    assert ref['continuity'] == 'continuous'
    assert ref['irregular_steps'] == 0
    assert ref['time_basis'] == 'measured'

    # Channels check: continuous series reconstructed by rate with phase uncertainty
    channels_by_name = {ch['name']: ch for ch in tl['channels']}
    for expected_ch, expected_hz, expected_phase in [
        ('Ground Speed', 100, 0.01),
        ('Throttle Pos', 50, 0.02),
        ('Brake Pos', 50, 0.02),
        ('Engine RPM', 100, 0.01),
        ('Steering Pos', 100, 0.01),
        ('Lap Dist', 10, 0.1),
    ]:
        ch = channels_by_name[expected_ch]
        assert ch['status'] == 'reconstructed'
        assert ch['hz'] == expected_hz
        assert ch['phase_uncertainty_s'] == pytest.approx(expected_phase, abs=1e-6)
        assert ch['time_basis'] == 'reference_tick_by_rate'
        assert len(ch['times']) == len(ch['values'])
        assert len(ch['times']) > 0
        # No timestamps invented: every time matches a measured GPS Time tick
        assert ch['times'][0] == ref['t0']

    # Events check: discrete series with own timestamp
    events_by_name = {ev['name']: ev for ev in tl['events']}
    gear = events_by_name['Gear']
    assert gear['status'] == 'measured'
    assert gear['time_basis'] == 'own_timestamp'
    assert gear['times'] == [1000.0, 1001.5, 1004.0, 1008.0]
    assert gear['values'] == [0, 1, 2, 3]


def test_data02d_timeline_discontinuous_reference_blocks_alignment(tmp_path):
    pytest.importorskip('duckdb')
    import duckdb

    path = _build_lmu_multirate_recording(tmp_path / 'discontinuous.duckdb')

    # Introduce a 0.5s jump in GPS Time
    with duckdb.connect(str(path)) as c:
        rows = [r[0] for r in c.execute('SELECT value FROM "GPS Time" ORDER BY rowid').fetchall()]
        rows[100] += 0.50
        c.execute('DROP TABLE "GPS Time"')
        c.execute('CREATE TABLE "GPS Time"(value FLOAT)')
        c.executemany('INSERT INTO "GPS Time" VALUES (?)', [(v,) for v in rows])

    report = reader.read_preview(path)
    tl = report.get('timeline')
    assert tl is not None
    assert tl['status'] == 'unavailable'
    assert tl['reason_code'] == 'reference_discontinuous'
    assert tl['reference']['continuity'] == 'discontinuous'
    assert tl['reference']['irregular_steps'] > 0
    # Channels must not be aligned to an irregular clock
    for ch in tl['channels']:
        assert ch['status'] == 'not_alignable'
        assert ch['reason_code'] == 'reference_discontinuous'


def test_data02d_timeline_on_real_sarthe_recording_if_present():
    """Verify temporal contract on the authorized Sarthe recording with SHA check."""
    import hashlib
    from pathlib import Path

    sarthe_path = SARTHE
    if not sarthe_path.is_file():
        pytest.skip('Real Sarthe recording not present in _real_samples')

    sha_before = hashlib.sha256(sarthe_path.read_bytes()).hexdigest()
    try:
        report = reader.read_preview(sarthe_path)
        tl = report.get('timeline')
        assert tl is not None
        assert tl['status'] == 'ready'
        assert tl['reason_code'] == 'reference_continuous'

        ref = tl['reference']
        assert ref['hz'] == 100
        assert ref['count'] == 9634
        assert ref['continuity'] == 'continuous'
        assert ref['irregular_steps'] == 0
        assert ref['time_basis'] == 'measured'

        channels_by_name = {ch['name']: ch for ch in tl['channels']}
        assert channels_by_name['Ground Speed']['status'] == 'reconstructed'
        assert channels_by_name['Throttle Pos']['status'] == 'reconstructed'
        assert channels_by_name['Brake Pos']['status'] == 'reconstructed'
        assert channels_by_name['Engine RPM']['status'] == 'reconstructed'
        assert channels_by_name['Steering Pos']['status'] == 'reconstructed'
        assert channels_by_name['Lap Dist']['status'] == 'reconstructed'

        events_by_name = {ev['name']: ev for ev in tl['events']}
        assert events_by_name['Gear']['status'] == 'measured'
        assert len(events_by_name['Gear']['times']) == 22
    finally:
        sha_after = hashlib.sha256(sarthe_path.read_bytes()).hexdigest()
        assert sha_before == sha_after, 'Original DuckDB file must not be modified'


# IDENT-01 (ported from LAB)
def test_ident01_metadata_car_name_and_class_present(tmp_path):
    """IDENT-01: Verify extraction of CarName (with colons) and CarClass without inference."""
    import duckdb

    db_path = tmp_path / "ident_car.duckdb"
    conn = duckdb.connect(str(db_path))
    conn.execute("CREATE TABLE metadata(key VARCHAR, value VARCHAR)")
    conn.executemany(
        "INSERT INTO metadata VALUES (?, ?)",
        [
            ("CarName", "Peugeot TotalEnergies 2026 #94:LM"),
            ("CarClass", "Hyper"),
            ("TrackName", "Circuit de la Sarthe"),
            ("SessionType", "Practice"),
        ],
    )
    conn.close()

    conn = duckdb.connect(str(db_path), read_only=True)
    try:
        tables = [r[0] for r in conn.execute("SHOW TABLES").fetchall()]
        table_columns = {}
        for t in tables:
            cols = conn.execute(f'DESCRIBE "{t}"').fetchall()
            table_columns[t] = [{"name": c[0], "type": c[1]} for c in cols]

        meta = reader._extract_session_metadata(conn, tables, table_columns)
        # Full exact values without inferring dorsal or variant
        assert meta["car_name"] == "Peugeot TotalEnergies 2026 #94:LM"
        assert meta["car_class"] == "Hyper"
        assert meta["car_id"] == "Peugeot TotalEnergies 2026 #94:LM"
        assert meta["car_origin"] == "VERIFIED"
        assert meta["circuit_id"] == "Circuit de la Sarthe"
        assert meta["circuit_origin"] == "VERIFIED"
        assert meta["session_type"] == "Practice"
    finally:
        conn.close()


def test_ident01_metadata_car_absent_or_invalid(tmp_path):
    """IDENT-01: Verify NOT_AVAILABLE when car metadata is absent, and rejection of path traversals."""
    import duckdb

    # 1. Absent metadata
    empty_db = tmp_path / "empty_meta.duckdb"
    conn = duckdb.connect(str(empty_db))
    conn.execute("CREATE TABLE not_metadata(col INTEGER)")
    conn.close()

    conn = duckdb.connect(str(empty_db), read_only=True)
    try:
        tables = [r[0] for r in conn.execute("SHOW TABLES").fetchall()]
        table_columns = {t: [{"name": "col", "type": "INTEGER"}] for t in tables}
        meta = reader._extract_session_metadata(conn, tables, table_columns)
        assert meta["car_name"] is None
        assert meta["car_class"] is None
        assert meta["car_id"] is None
        assert meta["car_origin"] == "NOT_AVAILABLE"
    finally:
        conn.close()

    # 2. Path traversals, drive roots, and control characters must be rejected
    for invalid in [
        r"C:\Windows\System32",
        "C:secret.txt",
        "/etc/shadow",
        r"..\..\malicious",
        "Car\nExploit",
        "Car\0NullByte",
    ]:
        assert reader._safe_meta_value(invalid) is None

    # Safe names with interior colons or numbers are valid
    assert reader._safe_meta_value("Peugeot TotalEnergies 2026 #94:LM") == "Peugeot TotalEnergies 2026 #94:LM"
    assert reader._safe_meta_value("Porsche 963 LMDh #5") == "Porsche 963 LMDh #5"
    assert reader._safe_meta_value("Hyper") == "Hyper"


def test_ident01_read_preview_exposes_declared_identity_without_pii(tmp_path):
    """HOST adaptation: column map from information_schema; driver name never crosses the boundary."""
    pytest.importorskip('duckdb')
    path = _build_lmu_multirate_recording(tmp_path / 'ident.duckdb')
    report = reader.read_preview(path)
    meta = report['session_metadata']
    assert meta['car_name'] == 'McLaren 720S LMGT3 Evo' and meta['car_origin'] == 'VERIFIED'
    assert meta['circuit_id'] == 'Fuji Speedway' and meta['session_type'] == 'Practice 1'
    assert 'PRIVATE_PILOT_NAME' not in json.dumps(report)
    no_meta = _build_lmu_multirate_recording(tmp_path / 'no_meta.duckdb', include_metadata=False)
    meta = reader.read_preview(no_meta)['session_metadata']
    assert meta['car_origin'] == meta['circuit_origin'] == 'NOT_AVAILABLE' and meta['car_name'] is None


# DATA-02B / DATA-02F reader tests (ported from LAB)
def test_data02b_multirate_lmu_duckdb_extracts_verified_laps_and_driving_analysis(tmp_path):
    pytest.importorskip('duckdb')
    import hashlib

    path = _build_lmu_multirate_recording(tmp_path / 'lmu_multirate.duckdb', float_noise=True)
    sha_before = hashlib.sha256(path.read_bytes()).hexdigest()

    report = reader.read_preview(path)
    sha_after = hashlib.sha256(path.read_bytes()).hexdigest()
    assert sha_before == sha_after

    # 1. Component E schema inspection & privacy filtering
    # HOST has no LAB schema inspector: only observed counts are reported, no inspector verdict.
    assert set(report['schema_summary']) == {'table_count', 'channel_count'}
    assert report['schema_summary']['table_count'] >= 8
    meta = report['session_metadata']
    assert meta['car_id'] == 'McLaren 720S LMGT3 Evo'
    assert meta['car_origin'] == 'VERIFIED'
    assert meta['circuit_id'] == 'Fuji Speedway'
    assert meta['circuit_origin'] == 'VERIFIED'
    assert meta['session_type'] == 'Practice 1'
    assert 'PRIVATE_PILOT_NAME_DO_NOT_EXPORT' not in json.dumps(report)

    # 2. Multi-rate harmonic alignment & lap segmentation
    da = report['driving_analysis']
    assert da['status'] == 'ready'
    assert da['contract_verified'] is True
    assert da['alignment_grid_hz'] == 10
    assert da['complete_lap_count'] == 2
    assert da['partial_segment_count'] == 1
    assert len(da['laps']) == 3

    # First segment is partial out-lap; segments 2 & 3 are verified complete laps
    assert da['laps'][0]['complete_lap_verified'] is False
    lap1 = da['laps'][1]
    lap2 = da['laps'][2]
    assert lap1['complete_lap_verified'] is True
    assert lap2['complete_lap_verified'] is True

    # 3. Single-lap driving metrics on Complete Lap 1
    ov1 = lap1['overview']
    assert ov1['status'] == 'ready'
    assert ov1['brake_events'] >= 1
    assert ov1['acceleration_events'] >= 1
    assert ov1['observed_coasting_s'] > 0.0
    assert ov1['observed_overlap_s'] > 0.0

    b_ev = lap1['brake_events'][0]
    assert b_ev['peak_brake'] == pytest.approx(0.90, rel=1e-2)
    assert b_ev['release_after_peak_s'] > 0.0
    assert b_ev['pedal_overlap_s'] > 0.0
    assert b_ev['throttle_reapplication_delay_s'] is not None
    assert b_ev['throttle_reapplication_delay_s'] >= 0.0

    a_ev = max(lap1['acceleration_events'], key=lambda e: e['speed_change_mps'])
    assert a_ev['peak_throttle'] >= 0.90
    assert a_ev['end_speed_mps'] > a_ev['start_speed_mps']

    # 4. Multi-lap consistency across the 2 verified complete laps
    cons = da['consistency']
    assert cons['status'] == 'ready'
    assert cons['lap_count'] == 2
    assert cons['comparable_braking_zones'] == 1
    assert cons['greatest_brake_start_spread_m'] == pytest.approx(8.0, abs=0.5)
    assert len(cons['matched_zones']) == 1
    assert cons['matched_zones'][0]['start_distance_spread_m'] == pytest.approx(8.0, abs=0.5)
    assert cons['lap_delta']['candidate_minus_reference_s'] is not None


def test_data02b_partial_recording_with_pit_reversal_extracts_monotonic_window(tmp_path):
    """Matches the Fuji #2/#3 real partial out-lap pattern with initial pit-box reversal."""
    duckdb = pytest.importorskip('duckdb')
    path = tmp_path / 'partial_fuji.duckdb'

    # 30 steps at 10 Hz: first 5 steps have slight reverse/pit jitter (120 -> 118m),
    # then 25 steps of clean forward driving (118 -> 618m) with one braking & accel zone.
    dist_10hz = [120.0, 119.5, 119.0, 118.5, 118.0] + [118.0 + i * 20.0 for i in range(1, 26)]
    grid_n = len(dist_10hz)
    speed_100hz = []
    time_100hz = []
    brake_50hz = []
    throttle_50hz = []

    for i in range((grid_n - 1) * 10 + 1):
        g = i // 10
        v = 0.0 if g < 5 else (110.0 if 12 <= g <= 16 else 165.0)
        speed_100hz.append(v)
        time_100hz.append(i * 0.01)

    for i in range((grid_n - 1) * 5 + 1):
        g = i // 5
        b = 75.0 if 12 <= g <= 16 else 0.0
        a = 80.0 if g >= 18 else (40.0 if 5 <= g < 12 else 0.0)
        brake_50hz.append(b)
        throttle_50hz.append(a)

    with duckdb.connect(str(path)) as c:
        c.execute('CREATE TABLE channelsList(channelName VARCHAR, frequency INTEGER, unit VARCHAR)')
        c.execute("INSERT INTO channelsList VALUES ('Ground Speed', 100, 'km/h')")
        c.execute("INSERT INTO channelsList VALUES ('Brake Pos', 50, '%')")
        c.execute("INSERT INTO channelsList VALUES ('Throttle Pos', 50, '%')")
        c.execute("INSERT INTO channelsList VALUES ('Lap Dist', 10, 'm')")
        c.execute("INSERT INTO channelsList VALUES ('GPS Time', 100, 's')")
        c.execute('CREATE TABLE "Ground Speed"(value FLOAT)')
        c.executemany('INSERT INTO "Ground Speed" VALUES (?)', [(v,) for v in speed_100hz])
        c.execute('CREATE TABLE "Brake Pos"(value FLOAT)')
        c.executemany('INSERT INTO "Brake Pos" VALUES (?)', [(v,) for v in brake_50hz])
        c.execute('CREATE TABLE "Throttle Pos"(value FLOAT)')
        c.executemany('INSERT INTO "Throttle Pos" VALUES (?)', [(v,) for v in throttle_50hz])
        c.execute('CREATE TABLE "Lap Dist"(value FLOAT)')
        c.executemany('INSERT INTO "Lap Dist" VALUES (?)', [(v,) for v in dist_10hz])
        c.execute('CREATE TABLE "GPS Time"(value FLOAT)')
        c.executemany('INSERT INTO "GPS Time" VALUES (?)', [(v,) for v in time_100hz])
        c.execute('CREATE TABLE "Lap"(ts DOUBLE, value INTEGER)')
        c.execute('INSERT INTO "Lap" VALUES (0.0, 0)')
        c.execute('CREATE TABLE "Lap Time"(ts DOUBLE, value DOUBLE)')

    report = reader.read_preview(path)
    da = report['driving_analysis']
    assert da['status'] == 'ready'
    assert da['complete_lap_count'] == 0
    assert da['partial_segment_count'] == 1
    seg = da['laps'][0]
    assert seg['complete_lap_verified'] is False
    assert seg['boundary_source'] == 'partial_monotonic_window'
    assert 'distance_reversals_excluded' in seg['warning_codes']
    assert 'partial_trace' in seg['warning_codes']
    assert da['consistency']['status'] == 'unavailable'
    assert da['consistency']['reason_code'] == 'lap_boundaries_unverified'


def test_data02b_stationary_recording_reports_no_distance_progress(tmp_path):
    """Matches the Fuji #1 stationary pit-box recording pattern."""
    duckdb = pytest.importorskip('duckdb')
    path = tmp_path / 'stationary.duckdb'
    with duckdb.connect(str(path)) as c:
        c.execute('CREATE TABLE channelsList(channelName VARCHAR, frequency INTEGER, unit VARCHAR)')
        c.execute("INSERT INTO channelsList VALUES ('Ground Speed', 100, 'km/h')")
        c.execute("INSERT INTO channelsList VALUES ('Brake Pos', 50, '%')")
        c.execute("INSERT INTO channelsList VALUES ('Throttle Pos', 50, '%')")
        c.execute("INSERT INTO channelsList VALUES ('Lap Dist', 10, 'm')")
        c.execute("INSERT INTO channelsList VALUES ('GPS Time', 100, 's')")
        for name, n in [('Ground Speed', 201), ('Brake Pos', 101), ('Throttle Pos', 101)]:
            c.execute(f'CREATE TABLE "{name}"(value FLOAT)')
            c.executemany(f'INSERT INTO "{name}" VALUES (?)', [(0.0,) for _ in range(n)])
        c.execute('CREATE TABLE "Lap Dist"(value FLOAT)')
        c.executemany('INSERT INTO "Lap Dist" VALUES (?)', [(245.0,) for _ in range(21)])
        c.execute('CREATE TABLE "GPS Time"(value FLOAT)')
        c.executemany('INSERT INTO "GPS Time" VALUES (?)', [(i * 0.01,) for i in range(201)])

    report = reader.read_preview(path)
    da = report['driving_analysis']
    assert da['status'] == 'unavailable'
    assert da['detail_code'] == 'no_distance_progress'


@pytest.mark.parametrize(
    'kwargs,expected_detail',
    [
        ({'include_lap_dist': False}, 'distance_channel_absent'),
        ({'include_gps_time': False}, 'time_reference_absent'),
        ({'corrupt_duration': True}, 'channel_duration_mismatch'),
        ({'nonmonotonic_time': True}, 'time_nonmonotonic'),
    ],
)
def test_data02b_rejects_incomplete_or_ambiguous_traces_with_explicit_reason(
    tmp_path, kwargs, expected_detail
):
    pytest.importorskip('duckdb')
    path = _build_lmu_multirate_recording(tmp_path / f'{expected_detail}.duckdb', **kwargs)
    report = reader.read_preview(path)
    da = report['driving_analysis']
    assert da['status'] == 'unavailable'
    assert da['detail_code'] == expected_detail



# ---------------------------------------------------------------------------
# DATA-02D: Temporal contract for synchronized timeline
# ---------------------------------------------------------------------------


def test_data02f_brake_events_classification(tmp_path):
    """DATA-02F: Quantitative classification of braking events (Dynamic vs Standstill)."""
    from pathlib import Path
    from types import SimpleNamespace
    from stintoryx.telemetry.race_telemetry import LapTrace, Sample

    # Synthetic samples for unit testing
    samples = (
        Sample(time_s=0.0, distance_m=10.0, speed_mps=0.2, brake_0_1=0.8, throttle_0_1=0.0),
        Sample(time_s=1.0, distance_m=10.5, speed_mps=0.1, brake_0_1=1.0, throttle_0_1=0.0),
        Sample(time_s=2.0, distance_m=10.5, speed_mps=0.0, brake_0_1=0.0, throttle_0_1=0.0),
        Sample(time_s=5.0, distance_m=100.0, speed_mps=50.0, brake_0_1=0.9, throttle_0_1=0.0),
        Sample(time_s=6.0, distance_m=130.0, speed_mps=20.0, brake_0_1=0.5, throttle_0_1=0.0),
    )
    trace = LapTrace("car", "trk", samples, False)

    # 1. Standstill event: speed < 1.5, min_speed < 1.5, delta_m <= 1.0
    ev_standstill = SimpleNamespace(
        start_s=0.0, end_s=2.0, start_m=10.0, end_m=10.5, minimum_speed_mps=0.0
    )
    assert reader._classify_brake_event(trace, ev_standstill) == "standstill"

    # 2. Dynamic event: delta_m > 1.0 and high speed
    ev_dynamic = SimpleNamespace(
        start_s=5.0, end_s=6.0, start_m=100.0, end_m=130.0, minimum_speed_mps=20.0
    )
    assert reader._classify_brake_event(trace, ev_dynamic) == "dynamic"

    # 3. Missing context / channels
    ev_undetermined = SimpleNamespace(
        start_s=0.0, end_s=1.0, start_m=None, end_m=None, minimum_speed_mps=None
    )
    assert reader._classify_brake_event(trace, ev_undetermined) == "undetermined"

    # 4. Verify on real Sarthe sample if present
    sarthe = Path("_real_samples/Circuit de la Sarthe_P_2026-11-08T20_15_27Z.duckdb")
    if sarthe.is_file():
        before_hash = reader._digest(sarthe)
        res = reader.read_preview(sarthe)
        assert reader._digest(sarthe) == before_hash

        da = res.get("driving_analysis")
        assert da and da.get("laps")
        lap = da["laps"][0]
        evs = lap.get("brake_events", [])
        assert len(evs) == 11, "Must retain all 11 original events"

        # Event #1: Pitlane standstill with 100% brake and 0.0m displacement
        ev1 = evs[0]
        assert ev1["start_s"] == 0.0
        assert ev1["event_class"] == "standstill"
        assert ev1["start_speed_mps"] is not None
        assert ev1["start_speed_mps"] < 1.5
        assert ev1["minimum_speed_mps"] < 1.5
        assert (ev1["end_m"] - ev1["start_m"]) <= 1.0

        # Events #2 to #11: Verified dynamic braking zones
        for ev in evs[1:]:
            assert ev["event_class"] == "dynamic"
            assert ev["start_speed_mps"] is not None
            assert ev["end_speed_mps"] is not None
            assert (ev["end_m"] - ev["start_m"]) > 1.0 or ev["minimum_speed_mps"] >= 1.5


def test_re_vis03_metadata_exposes_declared_layout_and_channel_catalog(tmp_path):
    """RE-VIS-03: minimal exposure of metadata already read; laps and timeline unchanged."""
    duckdb = pytest.importorskip('duckdb')
    path = _build_lmu_multirate_recording(tmp_path / 'vis.duckdb')
    before = reader.read_preview(path)
    meta = before['session_metadata']
    assert meta['track_layout'] is None and meta['layout_origin'] == 'NOT_AVAILABLE'
    names = {c['name'] for c in meta['channel_catalog']}
    assert {'Ground Speed', 'Brake Pos', 'Throttle Pos', 'GPS Time', 'Lap Dist'} <= names
    assert all(set(c) == {'name', 'hz', 'unit'} for c in meta['channel_catalog'])  # no values
    with duckdb.connect(str(path)) as c:
        c.execute("INSERT INTO metadata VALUES ('TrackLayout', 'GP (SYNTHETIC FIXTURE)')")
    after = reader.read_preview(path)
    assert after['session_metadata']['track_layout'] == 'GP (SYNTHETIC FIXTURE)'
    assert after['session_metadata']['layout_origin'] == 'VERIFIED'
    assert after['driving_analysis']['laps'] == before['driving_analysis']['laps']
    assert after['timeline'] == before['timeline']
    assert 'PRIVATE_PILOT_NAME' not in json.dumps(after)


# ---------------------------------------------------------------------------
# RE-TRACK-01: recorded positions (SYNTHETIC GPS tables added to the synthetic builder)
# ---------------------------------------------------------------------------
def _add_gps(path, *, count=121, hz=10, unit='deg', lon_count=None, values=None, nan_at=()):
    """Add GPS Latitude/Longitude tables: an arc of ~1.2 km near 60 N (SYNTHETIC, not a circuit)."""
    import math
    import duckdb
    r = 6_371_008.8
    if values is None:
        values = []
        for k in range(count):
            angle = math.pi * k / max(1, count - 1)
            x, y = 400.0 * math.cos(angle), 400.0 * math.sin(angle)
            values.append((60.0 + math.degrees(y / r), math.degrees(x / (r * math.cos(math.radians(60.0))))))
    lats = [None if k in nan_at else v[0] for k, v in enumerate(values)]
    lons = [v[1] for v in values][: lon_count or len(values)]
    with duckdb.connect(str(path)) as c:
        c.execute("INSERT INTO channelsList VALUES ('GPS Latitude', ?, ?)", [hz, unit])
        c.execute("INSERT INTO channelsList VALUES ('GPS Longitude', ?, 'deg')", [hz])
        c.execute('CREATE TABLE "GPS Latitude"(value DOUBLE)')
        c.execute('CREATE TABLE "GPS Longitude"(value DOUBLE)')
        c.executemany('INSERT INTO "GPS Latitude" VALUES (?)', [(float('nan') if v is None else v,) for v in lats])
        c.executemany('INSERT INTO "GPS Longitude" VALUES (?)', [(v,) for v in lons])
    return path


def test_re_track01_reader_spatial_block_and_time_link(tmp_path):
    pytest.importorskip('duckdb')
    absent = reader.read_preview(_build_lmu_multirate_recording(tmp_path / 'nogps.duckdb'))['timeline']['spatial']
    assert absent['status'] == 'unavailable' and absent['reason_code'] == 'absent'
    path = _add_gps(_build_lmu_multirate_recording(tmp_path / 'gps.duckdb'), nan_at=(60,))
    before = path.read_bytes()
    report = reader.read_preview(path)
    s = report['timeline']['spatial']
    assert s['status'] == 'ready' and s['hz'] == 10 and len(s['latitude']) == len(s['longitude']) == 121
    assert s['latitude'][60] is None  # non-finite kept as a gap, never filled
    assert s['time_basis'] == 'reference_tick_by_rate' and s['phase_uncertainty_s'] == 0.1
    ref = report['timeline']['reference']
    assert s['times'][0] == ref['t0'] and len(s['times']) == 121
    assert path.read_bytes() == before
    json.dumps(report, allow_nan=False)  # reader output stays strict JSON


@pytest.mark.parametrize('case, reason', [
    ('unit', 'metadata'), ('rate', 'rate_mismatch'), ('count', 'count_mismatch')])
def test_re_track01_reader_rejects_unpaired_or_misdeclared_positions(tmp_path, case, reason):
    pytest.importorskip('duckdb')
    path = _build_lmu_multirate_recording(tmp_path / f'{case}.duckdb')
    if case == 'unit':
        _add_gps(path, unit='m')
    elif case == 'rate':
        import duckdb
        _add_gps(path)
        with duckdb.connect(str(path)) as c:
            c.execute("UPDATE channelsList SET frequency=20 WHERE channelName='GPS Longitude'")
    else:
        _add_gps(path, lon_count=100)
    s = reader.read_preview(path)['timeline']['spatial']
    assert s['status'] == 'unavailable' and s['reason_code'] == reason and s['latitude'] == []


def test_re_track01_no_time_link_without_continuous_reference(tmp_path):
    pytest.importorskip('duckdb')
    path = _add_gps(_build_lmu_multirate_recording(tmp_path / 'jump.duckdb', nonmonotonic_time=True))
    report = reader.read_preview(path)
    s = report['timeline']['spatial']
    assert report['timeline']['reference'] is None or report['timeline']['reference']['continuity'] != 'continuous'
    assert s['status'] == 'ready' and s['times'] is None and s['time_reason'] == 'reference_unavailable'


# -- STRATEGY-RELIABILITY-02: Fuel Level (L) / Virtual Energy (%) per verified lap ----------------
def _add_level(path, name, unit, values, hz=20):
    import duckdb
    with duckdb.connect(str(path)) as c:
        c.execute('INSERT INTO channelsList VALUES (?, ?, ?)', [name, hz, unit])
        c.execute(f'CREATE TABLE "{name}"(value DOUBLE)')
        c.executemany(f'INSERT INTO "{name}" VALUES (?)', [(v,) for v in values])


def _verified_laps(path):
    laps = reader.read_preview(path)['driving_analysis']['laps']
    return [l for l in laps if l['verification_status'] == 'verified' and l['complete_lap_verified']]


def test_fuel_and_energy_use_per_verified_lap_from_the_measured_level(tmp_path):
    pytest.importorskip('duckdb')
    path = _build_lmu_multirate_recording(tmp_path / 'fuel.duckdb')
    _add_level(path, 'Fuel Level', 'L', [80.0 - 0.05 * k for k in range(241)])      # 1 L/s
    _add_level(path, 'Virtual Energy', '%', [100.0] * 241)                         # never drops
    laps = _verified_laps(path)
    assert laps
    for lap in laps:
        assert lap['fuel_status'] == 'ok'
        assert lap['fuel_used_l'] == pytest.approx(lap['gps_end_s'] - lap['gps_start_s'], abs=1e-4)
        assert (lap['energy_used_pct'], lap['energy_status']) == (None, 'no_decrease')
    others = [l for l in reader.read_preview(path)['driving_analysis']['laps'] if l not in laps]
    assert all(l['fuel_used_l'] is None and l['fuel_status'] == 'lap_not_verified' for l in others)


@pytest.mark.parametrize('unit, values, status', [
    ('gal', [80.0 - 0.05 * k for k in range(241)], 'metadata'),          # unit not credited
    ('L', [80.0 - 0.05 * k for k in range(120)], 'not_alignable'),       # does not cover the clock
    ('L', [80.0 - 0.05 * k for k in range(240)] + [-1.0], 'invalid_values'),   # negative level
    (None, None, 'absent'),
])
def test_fuel_channel_without_credit_gives_no_value(tmp_path, unit, values, status):
    pytest.importorskip('duckdb')
    path = _build_lmu_multirate_recording(tmp_path / 'fuel_bad.duckdb')
    if unit is not None:
        _add_level(path, 'Fuel Level', unit, values)
    for lap in _verified_laps(path):
        assert (lap['fuel_used_l'], lap['fuel_status']) == (None, status)


def test_a_refuel_inside_a_lap_discards_that_lap_only(tmp_path):
    pytest.importorskip('duckdb')
    path = _build_lmu_multirate_recording(tmp_path / 'refuel.duckdb')
    laps_before = _verified_laps(path)
    first = laps_before[0]
    import duckdb
    with duckdb.connect(str(path), read_only=True) as c:
        origin = c.execute('SELECT value FROM "GPS Time" ORDER BY rowid LIMIT 1').fetchone()[0]
    refuel_at = int(round(((first['gps_start_s'] + first['gps_end_s']) / 2 - origin) * 20))   # mid first lap
    values = [80.0 - 0.05 * k + (10.0 if k >= refuel_at else 0.0) for k in range(241)]
    _add_level(path, 'Fuel Level', 'L', values)
    statuses = [l['fuel_status'] for l in _verified_laps(path)]
    assert statuses[0] == 'level_increase' and set(statuses[1:]) == {'ok'}

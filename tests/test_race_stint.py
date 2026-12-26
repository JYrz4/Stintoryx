"""STINT-01: stint telemetry (full-resolution lap windows), sectors / theoretical lap, LMU XML results, UI."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.sessions import race_results as rr
from stintoryx.telemetry import race_stint as rs

ROOT = Path(__file__).resolve().parents[1]


def _stint_recording(path, pit=True):
    """The D1 synthetic recording (2 verified laps: GPS 1002-1007 and 1007-1012) + stint channels."""
    pytest.importorskip('duckdb')
    import duckdb
    from tests.test_race_duckdb import _build_lmu_multirate_recording
    _build_lmu_multirate_recording(path)
    n100, n10 = 1201, 121                      # 12 s at 100 Hz / 10 Hz, same span as GPS Time
    lap = lambda t: 1 if t < 7.0 else 2       # seconds from GPS start (1000.0)
    with duckdb.connect(str(path)) as c:
        def channel(name, hz, unit, rows, cols=4):
            c.execute('INSERT INTO channelsList VALUES (?, ?, ?)', [name, hz, unit])
            names = ['value'] if cols == 1 else [f'value{k}' for k in range(1, cols + 1)]
            c.execute(f'CREATE TABLE "{name}"({", ".join(n + " DOUBLE" for n in names)})')
            c.executemany(f'INSERT INTO "{name}" VALUES ({", ".join("?" * cols)})', rows)
        # tyre centre: lap 1 = 80/81/82/83 °C, lap 2 = 90/91/92/93 °C (wheel order FL FR RL RR)
        channel('TyresTempCentre', 100, 'C',
                [tuple((80 if lap(i / 100) == 1 else 90) + k for k in range(4)) for i in range(n100)])
        channel('TyresTempLeft', 100, 'C', [(70.0, 70.0, 70.0, 70.0)] * n100)
        channel('TyresTempRight', 100, 'C', [(60.0, 60.0, 60.0, 60.0)] * n100)
        channel('TyresPressure', 10, 'kPa', [(170.0, 171.0, 172.0, 173.0)] * n10)
        # wear remaining (100 = new) goes down 0.1 point per 10 Hz sample on every wheel
        channel('Tyres Wear', 10, '%', [tuple([100.0 - 0.1 * i] * 4) for i in range(n10)])
        # ride height: one sample at -0.002 m on the front-left during lap 2 (t = 9 s)
        channel('RideHeights', 100, 'm', [(-0.002 if i == 900 else 0.03, 0.03, 0.05, 0.05) for i in range(n100)])
        channel('FrontRideHeight', 100, 'mm', [(30.0,)] * n100, cols=1)               # wrong unit -> metadata
        channel('Fuel Level', 10, 'L', [(80.0 - 0.2 * i,) for i in range(n10)], cols=1)
        channel('Virtual Energy', 10, '%', [(100.0 - 0.5 * i,) for i in range(n10)], cols=1)
        channel('Regen Rate', 100, 'kW', [(150000.0 if i % 50 == 0 else 0.0,) for i in range(n100)], cols=1)
        channel('Engine Water Temp', 7, 'C', [(90.0,)] * 120, cols=1)                 # 17 s at 7 Hz -> not alignable
        c.execute('CREATE TABLE "Current Sector1"(ts DOUBLE, value DOUBLE)')
        c.executemany('INSERT INTO "Current Sector1" VALUES (?, ?)', [(1003.5, 1.5), (1008.4, 1.4)])
        c.execute('CREATE TABLE "Current Sector2"(ts DOUBLE, value DOUBLE)')
        c.executemany('INSERT INTO "Current Sector2" VALUES (?, ?)', [(1005.0, 3.0), (1010.2, 3.2)])   # S1+S2
        c.execute('CREATE TABLE "LastImpactMagnitude"(ts DOUBLE, value BOOLEAN)')
        c.executemany('INSERT INTO "LastImpactMagnitude" VALUES (?, ?)', [(1009.0, True), (1009.1, False)])
        c.execute('CREATE TABLE "TyresCompound"(ts DOUBLE, value1 INTEGER, value2 INTEGER, value3 INTEGER, value4 INTEGER)')
        c.execute('INSERT INTO "TyresCompound" VALUES (1000.0, 1, 1, 1, 1)')
        c.execute('CREATE TABLE "In Pits"(ts DOUBLE, value INTEGER)')
        # LMU writes these rows out of time order; lap 2 touches the pits only when `pit`
        rows = [(1011.0, 1), (1000.0, 0), (1011.5, 0)] if pit else [(1000.0, 0)]
        c.executemany('INSERT INTO "In Pits" VALUES (?, ?)', rows)
    return path


@pytest.fixture(scope='module')
def stint_file(tmp_path_factory):
    return _stint_recording(tmp_path_factory.mktemp('stint') / 'stint.duckdb')   # built once, only read


@pytest.fixture
def stint(stint_file):
    return rs.read_stint(stint_file)


def test_every_lap_is_aggregated_at_full_resolution_with_explicit_channel_states(stint):
    assert [lap['lap_number'] for lap in stint['laps']] == [1, 2] and len(stint['laps']) == 2
    l1, l2 = stint['laps']
    assert rs.wheel_value(l1, 'TyresTempCentre') == {'FL': 80.0, 'FR': 81.0, 'RL': 82.0, 'RR': 83.0}
    assert rs.wheel_value(l2, 'TyresTempCentre', 'max') == {'FL': 90.0, 'FR': 91.0, 'RL': 92.0, 'RR': 93.0}
    assert rs.wheel_value(l1, 'TyresPressure') == {'FL': 170.0, 'FR': 171.0, 'RL': 172.0, 'RR': 173.0}
    st = stint['channel_status']
    assert st['TyresTempCentre']['status'] == 'ok' and st['Brakes Temp']['status'] == 'absent'
    assert st['FrontRideHeight']['status'] == 'metadata' and st['FrontRideHeight']['declared_unit'] == 'mm'
    assert st['Engine Water Temp']['status'] == 'not_alignable' and st['Engine Water Temp']['hz'] == 7
    assert st['Regen Rate']['scale'] == 'unverified' and st['Tyres Wear']['scale'] == 'semantics_observed'
    assert set(st) == set(rs.CHANNELS)                       # nothing silently left out
    assert stint['identity']['circuit_id'] == 'Fuji Speedway'


def test_heights_impacts_wear_and_energy_are_observations_or_named_calculations(stint):
    l1, l2 = stint['laps']
    z1 = l1['channels']['RideHeights']['values'][0]['at_or_below_zero']
    z2 = l2['channels']['RideHeights']['values'][0]['at_or_below_zero']
    assert (z1, z2) == (0, 1) and l2['channels']['RideHeights']['values'][0]['min'] == -0.002
    assert (l1['impacts'], l2['impacts']) == (0, 1)
    wear = rs.wear_per_lap(l1)
    assert set(wear) == set(rs.WHEELS) and all(4.8 <= v <= 5.2 for v in wear.values())   # ~5 s x 1 %/s
    assert 9.6 <= rs.used(l1, 'Fuel Level') <= 10.4 and 24.0 <= rs.used(l1, 'Virtual Energy') <= 26.0
    assert l1['compound'] == ['1', '1', '1', '1']
    facts = {f['topic']: f for f in rs.engineer_facts(dict(stint, laps=[dict(l, pit=False) for l in stint['laps']]))}
    assert facts['ride_height_min']['label'] == 'measured' and facts['ride_height_min']['samples_at_or_below_zero'] == 1
    assert facts['tyre_temp']['label'] == 'calculated' and facts['impacts']['count'] == 1
    assert 'bottoming' not in json.dumps(facts)              # an observation, never a contact claim
    empty = [dict(l, pit=False, channels=dict(l['channels'], RideHeights={'n': 1, 'values': [
        {'min': None, 'at_or_below_zero': 0}] * 4})) for l in stint['laps']]
    facts = {f['topic']: f for f in rs.engineer_facts(dict(stint, laps=empty))}
    assert 'ride_height_min' not in facts and 'impacts' in facts   # no minimum -> no fact, never a crash


def test_sectors_theoretical_lap_reference_and_stints(stint):
    l1, l2 = stint['laps']
    assert l1['sectors'] == {'s1': 1.5, 's2': 1.5, 's3': 2.0, 'status': 'ok'}      # lap 5.0 s, S1+S2 = 3.0
    assert l2['sectors'] == {'s1': 1.4, 's2': 1.8, 's3': 1.8, 'status': 'ok'}      # lap 5.0 s, S1+S2 = 3.2
    assert l2['pit'] and not l1['pit']                       # unordered In Pits rows, sorted by time
    th = rs.theoretical([dict(l, pit=False) for l in stint['laps']])
    assert th['time_s'] == 4.7 and th['from'] == {'s1': 2, 's2': 1, 's3': 2}       # CALCULATED, not driven
    assert rs.theoretical(stint['laps'])['laps_used'] == 1   # a pit lap never feeds the theoretical lap
    d = rs.sector_deltas(l2, l1)
    assert d == {'s1': -0.1, 's2': 0.3, 's3': -0.2, 'lap': 0.0}
    assert stint['stints'] == [{'index': 1, 'laps': [l1['lap_uid']], 'count': 1}]
    assert rs.lap_sectors([(0, 2.0)], [(0, 1.5)], 5.0)['status'] == 'inconsistent'
    assert rs.lap_sectors([], [(0, 3.0)], 5.0)['status'] == 'missing'


def test_pit_events_out_of_order_and_contradictions():
    assert rs.pit_intervals([(5.0, 1), (1.0, 0), (6.0, 0)]) == {'intervals': [(5.0, 6.0)], 'status': 'ok'}
    assert rs.pit_intervals([(2.0, 1), (2.0, 0)])['status'] == 'contradictory'
    assert rs.pit_intervals([])['status'] == 'absent'


def test_long_recordings_are_no_longer_dropped_and_say_why_above_two_hours(stint_file, monkeypatch):
    from stintoryx.telemetry import race_duckdb
    # LONG-READ-01: 24 h at 100 Hz read in blocks; the window timeline stays at 2 h worth of samples
    assert race_duckdb.MAX_SAMPLES == 8_640_000 and race_duckdb.MAX_TIMELINE_SAMPLES == 720_000
    assert race_duckdb.MAX_BYTES == 2 * 1024 ** 3
    path = stint_file
    monkeypatch.setattr(race_duckdb, 'MAX_SAMPLES', 500)      # pretend this recording is longer than 24 h
    da = race_duckdb.read_preview(path, include_visual=False)['driving_analysis']
    assert da['status'] == 'unavailable' and da['detail_code'] == 'recording_too_long'   # explicit, not generic
    with pytest.raises(ValueError):
        rs.read_stint(path)


def test_asof_lap_aggregation_equals_the_range_join(stint_file):
    """LONG-READ-01: the ASOF path (ordered windows sharing boundary samples) == the original BETWEEN join."""
    import duckdb
    with duckdb.connect(str(stint_file), read_only=True) as c:
        n = c.execute('SELECT count(*) FROM "Ground Speed"').fetchone()[0]
        third = n // 3
        windows = [(0, 0, third), (1, third, 2 * third + 1), (2, 2 * third, n - 1)]   # 1 and 2 shared samples
        fast = rs._aggregate(c, 'Ground Speed', 1, windows)
        slow = rs._aggregate(c, 'Ground Speed', 1, [windows[2], windows[0], windows[1]])   # unordered -> BETWEEN
    assert fast == slow and fast[1]['n'] == third + 2


def test_reader_process_protocol_and_originals_untouched(stint_file, tmp_path):
    path = stint_file
    before = path.read_bytes()
    out = subprocess.run([sys.executable, '-B', '-m', 'stintoryx.telemetry.race_stint'], cwd=ROOT, capture_output=True, text=True,
                         input=json.dumps({'path': str(path)}) + '\n', timeout=120)
    items = [json.loads(line) for line in out.stdout.splitlines() if line.strip()]
    assert items[-1] == {'type': 'done'} and len(items[0]['result']['laps']) == 2
    assert path.read_bytes() == before
    out = subprocess.run([sys.executable, '-B', '-m', 'stintoryx.telemetry.race_stint'], cwd=ROOT, capture_output=True, text=True,
                         input=json.dumps({'path': str(tmp_path / 'missing.duckdb')}) + '\n', timeout=60)
    assert json.loads(out.stdout.splitlines()[0]) == {'type': 'error', 'reason': 'invalid_file'}


# -- LMU XML results ---------------------------------------------------------------------------------------
LMU_HEAD = '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE rF [\n<!ENTITY rFEnt "rFactor Entity">\n]>\n'
RESULT = LMU_HEAD + """<rFactorXML version="1.0"><RaceResults>
<TimeString>2026/11/13 17:16:05</TimeString><DateTime>1794586545</DateTime>
<TrackVenue>Algarve International Circuit</TrackVenue><TrackCourse>Algarve International Circuit</TrackCourse>
<Race><TimeString>2026/11/13 17:20:00</TimeString><Laps>0</Laps><Minutes>60</Minutes>
<Stream><Incident et="10">Piloto(0) reported contact (120.5) with Other(1)</Incident>
<Incident et="20">Other(1) reported contact (90.0) with Piloto(0)</Incident></Stream>
<Driver><Name>Piloto</Name><isPlayer>1</isPlayer><CarType>Oreca 07</CarType><CarClass>LMP2</CarClass>
<CarNumber>7</CarNumber><Position>3</Position><ClassPosition>2</ClassPosition><GridPos>1</GridPos><Laps>2</Laps>
<Pitstops>1</Pitstops><FinishStatus>Finished Normally</FinishStatus><BestLapTime>94.5</BestLapTime>
<Lap num="1" p="2" s1="20.1" s2="34.2" s3="41.0" fuel="0.9" fuelUsed="0.03">95.3</Lap>
<Lap num="2" p="3" s1="20.0" s2="34.0" s3="40.5">94.5</Lap></Driver>
<Driver><Name>Other</Name><isPlayer>0</isPlayer><CarType>Oreca 07</CarType><CarClass>LMP2</CarClass>
<Position>2</Position><ClassPosition>1</ClassPosition><Laps>2</Laps><FinishStatus>Finished Normally</FinishStatus>
<BestLapTime>94.0</BestLapTime></Driver>
</Race></RaceResults></rFactorXML>"""


def _write(path, text, encoding='utf-8'):
    path.write_bytes(text.encode(encoding))
    return path


def test_results_accept_only_lmus_inert_dtd_and_reject_any_other(tmp_path):
    ok = _write(tmp_path / 'a.xml', RESULT)
    crlf = _write(tmp_path / 'b.xml', RESULT.replace('\n', '\r\n'))
    laughs = _write(tmp_path / 'c.xml', '<?xml version="1.0"?>\n<!DOCTYPE lol [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]>'
                    '<rFactorXML><RaceResults>&b;</RaceResults></rFactorXML>')
    hidden = _write(tmp_path / 'd.xml', RESULT.replace('<Race>', '<!DOCTYPE x [<!ENTITY e SYSTEM "file:///c:/x">]><Race>'))
    broken = _write(tmp_path / 'e.xml', RESULT[:-40])
    other = _write(tmp_path / 'f.xml', '<?xml version="1.0"?><root/>')
    assert rr.parse(ok)['sessions'][0]['kind'] == 'Race' and rr.parse(crlf)['track'] == 'Algarve International Circuit'
    for path, reason in ((laughs, 'dtd_rejected'), (hidden, 'dtd_rejected'), (broken, 'malformed'),
                         (other, 'not_lmu_results')):
        with pytest.raises(ValueError) as err:
            rr.parse(path)
        assert str(err.value) == reason
    scan = rr.scan(tmp_path)
    assert len(scan['rows']) == 2 and scan['skipped'] == {'dtd_rejected': 2, 'malformed': 1, 'not_lmu_results': 1}


def test_results_rows_stats_and_detail(tmp_path):
    path = _write(tmp_path / 'r.xml', RESULT)
    row = rr.summary(rr.parse(path))[0]
    assert (row['class_position'], row['class_size'], row['best_lap_s'], row['pitstops']) == (2, 2, 94.5, 1)
    assert row['contacts'] == 1 and row['valid_laps'] == 2 and row['median_lap_s'] == 94.9
    s = rr.stats([row])[0]
    assert (s['finished'], s['dnf'], s['best_class_position'], s['sessions']) == (1, 0, 2, 1)
    d = rr.detail(path, 'Race')
    assert [lap['s1'] for lap in d['player']['laps']] == [20.1, 20.0]
    assert [x['name'] for x in d['class']] == ['Other', 'Piloto']
    out = subprocess.run([sys.executable, '-B', '-m', 'stintoryx.sessions.race_results'], cwd=ROOT, capture_output=True, text=True,
                         input=json.dumps({'mode': 'scan', 'directory': str(tmp_path)}) + '\n', timeout=60)
    assert json.loads(out.stdout.splitlines()[0])['scan']['rows'][0]['car'] == 'Oreca 07'


# -- UI ----------------------------------------------------------------------------------------------------
def _wait(app, cond, seconds=30):
    end = time.monotonic() + seconds
    while not cond() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    assert cond()


def test_stint_view_follows_telemetry_and_opens_a_lap_on_its_timeline(tmp_path):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    from stintoryx.ui.widgets.race_stint_texts import text
    path = _stint_recording(tmp_path / 'ui.duckdb', pit=False)
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    try:
        view.resize(1200, 900)
        assert view._pages.widget(2) is view._telemetry_page
        assert view._telemetry_page.stack.widget(0) is view._telemetry and view._telemetry_page.stack.widget(1) is view._stint
        view._telemetry.load_file(path)
        _wait(app, lambda: view._telemetry._process is None and view._stint.result is not None)
        stint = view._stint
        assert stint._table.rowCount() == 2 and stint._table.item(0, 0).text() == '1'
        assert text('summary.theoretical_na') not in stint._summary.text() and '0:04.700' in stint._summary.text()
        stint._view.setCurrentIndex(stint._view.findData('ride_zero'))
        assert stint._table.item(1, 9).text() == '1'              # FL of lap 2: one sample at <= 0 m
        assert 'RideHeights' in stint._summary.text()             # with the reference-plane caveat
        stint._ref.setCurrentIndex(stint._ref.findData(stint.result['laps'][1]['lap_uid']))
        assert stint._table.item(1, 5).text() == '+0.000'
        view._telemetry_page.stack.setCurrentIndex(1)
        stint._table.cellDoubleClicked.emit(1, 0)                 # lap 2 -> Telemetry, same lap list and cursor
        assert view._telemetry_page.stack.currentIndex() == 0
        entry = view._telemetry._lap_entries[view._telemetry._lap_combo.currentIndex()]
        assert entry.get('gps_span') and abs(entry['gps_span'][0] - stint.result['laps'][1]['gps_start_s']) < 0.02
        other = _stint_recording(tmp_path / 'other.duckdb', pit=False)   # Guided session picks another file
        stint.set_recording(other)
        _wait(app, lambda: not stint._reader.running and stint.result is not None)
        stint._table.cellDoubleClicked.emit(1, 0)                 # -> that recording is loaded, no foreign focus
        assert view._telemetry_path == str(other)
        _wait(app, lambda: view._telemetry._process is None)
        sha = stint.result['file_sha256']
        session = type('S', (), {'file_sha256': sha})()
        lines = view._session._stint_lines(session)
        assert any('kPa' in line for line in lines) and lines[-1] == view._session._stint_lines(session)[-1]
        assert view._session._stint_lines(type('S', (), {'file_sha256': 'other'})()) == [
            __import__('stintoryx.ui.widgets.race_coach_texts', fromlist=['text']).text('ses.stint.na')]
    finally:
        view.close()


def test_stint_read_can_be_cancelled_without_blocking(tmp_path, monkeypatch):
    from PySide6.QtCore import QProcess
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from stintoryx.ui.widgets import race_catalog_worker as worker
    from stintoryx.ui.widgets.race_stint_panel import RaceStintPanel
    from stintoryx.ui.widgets.race_stint_texts import text

    class Blocked(QProcess):
        def setArguments(self, args):
            super().setArguments(['-B', '-c', 'import time; time.sleep(60)'])
    monkeypatch.setattr(worker, 'QProcess', Blocked)
    panel = RaceStintPanel()
    started = time.monotonic()
    panel.set_recording(tmp_path / 'x.duckdb')
    assert time.monotonic() - started < 2 and panel._reader.running and panel._btn_cancel.isEnabled()
    panel._btn_cancel.click()
    app.processEvents()
    assert not panel._reader.running and panel.result is None and panel._status.text() == text('cancelled')


def test_history_has_results_and_reads_them_when_shown(tmp_path):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    _write(tmp_path / 'r.xml', RESULT)
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    try:
        history = view._session_panel
        assert len(history._subnav.buttons()) == 5 and history._views.widget(2) is history.results_panel
        assert history._views.widget(3) is history.log_panel and history._views.widget(4) is history.analysis_panel
        panel = history.results_panel
        panel.load(tmp_path)
        _wait(app, lambda: panel.scan_result is not None)
        assert panel._sessions.rowCount() == 1 and panel._stats.rowCount() == 1
        assert panel._sessions.item(0, 5).text().startswith('2')
        panel._sessions.selectRow(0)
        _wait(app, lambda: 'S1 20.100' in panel._detail.toPlainText())
    finally:
        view.close()

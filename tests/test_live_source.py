"""LIVE-SOURCE-01 L0-L4: layout, read-only access, normalizer, reader process, hub and live UI.

Nothing here opens the game's mapping: every mapping is private (Stintoryx-Test-<uuid>) and written by the test.
"""
import ast
import ctypes
import json
import mmap
import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx import live
from stintoryx.telemetry import race_stint as rs
from stintoryx.live import __main__ as reader
from stintoryx.live import layout as L
from stintoryx.live.hub import LiveHub
from stintoryx.live.state import Incompatible, LiveTracker, read_snapshot, standings
from stintoryx.live.synthetic import DemoRace, Writer, open_private
from stintoryx.live.win32_view import BufferView, Win32View, WIN32_CALLS

ROOT = Path(__file__).resolve().parents[1]
SDK = Path(r'F:\SteamLibrary\steamapps\common\Le Mans Ultimate\Support\SharedMemoryInterface')
windows = pytest.mark.skipif(sys.platform != 'win32', reason='Windows named mappings')


def _name():
    return live.TEST_MAPPING_PREFIX + uuid.uuid4().hex


def _layout(players=((7, True, 0),), active=(7,), realtime=True):
    data = L.SharedMemoryLayout()
    w = Writer(data)
    w.session(realtime=realtime)
    w.cars([{'slot': s, 'is_player': p, 'control': c, 'laps': 0} for s, p, c in players])
    w.telemetry(list(active), 7 if 7 in active else None)
    if 7 in active:
        w.player(7, elapsed=1.0, tyre_c=(80.0, 81.0, 82.0, 83.0))
    return data, w


# ------------------------------------------------------------------------------------------------- L0
def test_layout_is_the_abi_calculated_on_03_11():
    O, SD, TD = L.SharedMemoryObjectOut, L.SharedMemoryScoringData, L.SharedMemoryTelemetryData
    assert [ctypes.sizeof(x) for x in (L.TelemWheel, L.TelemInfo, L.ScoringInfo, L.VehicleScoringInfo)] == \
        [260, 1888, 548, 584]
    assert L.LAYOUT_SIZE == 324824 and O.telemetry.offset == 128464
    assert O.telemetry.offset + TD.telemInfo.offset == 128468 and SD.scoringStreamSize.offset == 552
    assert (L.TelemInfo.mElapsedTime.offset, L.TelemInfo.mLocalVel.offset, L.TelemInfo.mEngineRPM.offset) == (12, 184, 356)
    assert L.TelemWheel.mExpansion.offset + 18 == 260          # the LAB decoder stopped at mTemperature


def test_installed_sdk_headers_are_pinned(tmp_path):
    if not SDK.is_dir():
        pytest.skip('LMU SDK headers not installed here')
    if reader.check_headers(SDK) == 'abi_headers_changed':
        pytest.xfail('the installed LMU SDK headers are newer than the pinned ones: the live reader stays blocked')
    for name in L.HEADER_SHA256:
        (tmp_path / name).write_bytes((SDK / name).read_bytes())
    assert reader.check_headers(tmp_path) == 'ok'
    (tmp_path / 'InternalsPlugin.hpp').write_bytes(b'// changed by a game update')
    assert reader.check_headers(tmp_path) == 'abi_headers_changed'
    assert reader.check_headers(tmp_path / 'missing') == 'headers_missing'


def test_static_safety_no_network_no_writes_no_lock_no_events():
    banned = {'socket', 'http', 'urllib', 'requests', 'subprocess', 'asyncio', 'ssl'}
    for path in (ROOT / 'src' / 'stintoryx' / 'live').glob('*.py'):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or '']
                assert not any(n.split('.')[0] in banned for n in names), (path.name, names)
        src = path.read_text(encoding='utf-8')
        for word in ('LMU_SharedMemoryLock', 'OpenEvent', 'WaitForSingleObject', 'FILE_MAP_WRITE',
                     'FILE_MAP_ALL_ACCESS', 'CreateFileMapping', 'SetEvent'):
            assert word not in src, (path.name, word)
    view = (ROOT / 'src' / 'stintoryx' / 'live' / 'win32_view.py').read_text(encoding='utf-8')
    called = {n.attr for n in ast.walk(ast.parse(view)) if isinstance(n, ast.Attribute)
              and isinstance(n.value, ast.Attribute) and n.value.attr == '_api'}
    assert called <= set(WIN32_CALLS) and 'FILE_MAP_READ = 0x0004' in view


def test_game_mapping_refused_while_live_blocked():
    assert live.LIVE_BLOCKED is True
    with pytest.raises(ValueError, match='live_blocked'):
        reader.validate({'mapping': 'LMU_Data'})
    for bad in ({'mapping': 'Other'}, {'mapping': 'Stintoryx-Test-x', 'hz': 500}, {'mapping': 'Stintoryx-Test-x', 'hz': True}, None):
        with pytest.raises(ValueError):
            reader.validate(bad)
    with pytest.raises(ValueError):
        open_private('LMU_Data')                           # the producer writes only Stintoryx-Test-* mappings
    out = subprocess.run([sys.executable, '-B', '-m', 'stintoryx.live'], input='{"mapping": "LMU_Data"}\n',
                         capture_output=True, text=True, cwd=ROOT, timeout=60)
    line = json.loads(out.stdout.splitlines()[0])
    assert out.returncode == 2 and line['reason'] == 'live_blocked' and line['state'] == 'DISCONNECTED'


@windows
def test_win32_view_reads_a_private_mapping_without_changing_it():
    name = _name()
    with pytest.raises(OSError) as missing:
        Win32View(name)
    assert missing.value.errno == 2
    with mmap.mmap(-1, 8192, tagname=name) as producer:
        producer.write(b'SYNTHETIC_PRIVATE')
        before = producer[:]
        view = Win32View(name)
        assert view.size >= 8192 and view.copy(0, 17) == b'SYNTHETIC_PRIVATE'
        with pytest.raises(ValueError):
            view.copy(view.size - 1, 2)
        view.close()
        view.close()                                        # idempotent
        assert producer[:] == before


# ------------------------------------------------------------------------------------------------- L1
def test_player_identity_rules():
    cases = [(((7, True, 0), (9, True, 0)), (7, 9), 'CONFLICT', 'two_players'),
             (((7, True, 0),), (9,), 'CONFLICT', 'desynced'),
             (((7, True, 1),), (7,), 'MENU', 'player_not_in_control'),
             (((7, False, 0),), (7,), 'MENU', 'no_player')]
    for players, active, state, reason in cases:
        data, _ = _layout(players, active)
        out = LiveTracker().update(read_snapshot(BufferView(data)), 1)
        assert (out['status']['state'], out['status']['reason'], out['frame']) == (state, reason, None)
    data, w = _layout(((3, False, 1), (7, True, 0)), (3, 7))
    data.data.telemetry.playerVehicleIdx = 0                 # wrong hint: mID decides
    out = LiveTracker().update(read_snapshot(BufferView(data)), 1)
    assert out['status']['state'] == 'LIVE' and out['frame']['player_slot'] == 7
    assert [w_['temp_c'] for w_ in out['frame']['wheels']] == [80.0, 81.0, 82.0, 83.0]     # Kelvin -> Celsius
    data, _ = _layout(realtime=False)
    assert LiveTracker().update(read_snapshot(BufferView(data)), 1)['status']['reason'] == 'not_realtime'


def test_out_of_range_blocks_are_incompatible():
    data, _ = _layout()
    data.data.scoring.scoringInfo.mNumVehicles = 105
    with pytest.raises(Incompatible, match='vehicle_count'):
        read_snapshot(BufferView(data))
    data, _ = _layout()
    data.data.telemetry.activeVehicles = 200
    with pytest.raises(Incompatible, match='telemetry_count'):
        read_snapshot(BufferView(data))
    with pytest.raises(Incompatible, match='mapping_small'):
        read_snapshot(BufferView(bytearray(4096)))


def test_pause_stale_restart_and_torn_copies():
    data, w = _layout()
    view, tr = BufferView(data), LiveTracker()
    uid = tr.update(read_snapshot(view), 0)['status']['session_uid']
    assert tr.update(read_snapshot(view), int(2.5e9))['status']['state'] == 'PAUSED'     # ET frozen 2.5 s
    for k in range(1, 7):                                    # ET runs, the player's telemetry does not
        w.clock(float(k))
        out = tr.update(read_snapshot(view), int(2.5e9) + k)
    assert out['status']['state'] == 'STALE' and out['frame'] is not None
    w.clock(0.5)                                             # ET goes back: restart, new session id
    out = tr.update(read_snapshot(view), int(3e9))
    assert out['events'][0]['event'] == 'RESTART' and out['status']['session_uid'] != uid

    class Torn(BufferView):
        calls = 0

        def copy(self, offset, size):
            raw = super().copy(offset, size)
            if size == ctypes.sizeof(L.TelemInfo):
                Torn.calls += 1
                if Torn.calls % 2 == 0:
                    return raw[:-1] + b'\x01'                # the second copy differs: the game wrote meanwhile
            return raw
    out = LiveTracker().update(read_snapshot(Torn(data)), 1)
    assert out['frame'] is None and out['status']['torn'] == 1 and out['status']['coherence'] == 'unlocked_unverified'


def test_demo_race_laps_sectors_pits_flags_and_impact():
    data = L.SharedMemoryLayout()
    race, view, tr = DemoRace(Writer(data)), BufferView(data), LiveTracker()
    events = []
    for k in range(8 * 95 * 20):                             # 8 laps at 20 Hz
        race.step(k / 20)
        events += tr.update(read_snapshot(view), int(k / 20 * 1e9))['events']
    laps = [e['lap'] for e in events if e['event'] == 'LAP_COMPLETED']
    assert [l['lap_number'] for l in laps] == list(range(1, 8)) and not laps[0]['complete'] and tr.partial_laps == 1
    assert all(l['sectors']['status'] == 'ok' for l in laps) and laps[3]['lap_time_s'] == 95.3
    assert [l['pit'] for l in laps] == [False] * 6 + [True] and laps[4]['impacts'] == 1
    kinds = {e['event'] for e in events}
    assert {'SESSION_START', 'PIT_ENTER', 'PIT_STOP', 'PIT_EXIT', 'FLAG_CHANGE', 'IMPACT', 'SECTOR_COMPLETED'} <= kinds
    assert any(e['event'] == 'FLAG_CHANGE' and e['sector_flags'][1] for e in events)
    centre = laps[1]['channels']['TyresTempCentre']['values'][0]['avg']
    assert 70 < centre < 90                                  # Celsius, not Kelvin
    assert rs.theoretical([dict(l, pit=l['pit']) for l in laps if l['complete']])['time_s'] == 95.0


def test_lap_time_waits_for_lmus_value():
    data, w = _layout()
    view, tr = BufferView(data), LiveTracker()
    w.clock(1.0)
    tr.update(read_snapshot(view), int(1e9))
    w.cars([{'slot': 7, 'is_player': True, 'laps': 1, 'last': -1.0}])      # line crossed, time not yet written
    w.clock(1.1)
    assert not [e for e in tr.update(read_snapshot(view), int(1.1e9))['events'] if e['event'] == 'LAP_COMPLETED']
    w.cars([{'slot': 7, 'is_player': True, 'laps': 1, 'last': 101.5, 'last_s1': 30.0, 'last_s2': 65.0}])
    w.clock(1.3)
    lap = next(e['lap'] for e in tr.update(read_snapshot(view), int(1.3e9))['events'] if e['event'] == 'LAP_COMPLETED')
    assert lap['lap_time_s'] == 101.5 and lap['sectors'] == {'s1': 30.0, 's2': 35.0, 's3': 36.5, 'status': 'ok'}


# ------------------------------------------------------------------------------------------------- L2
def test_replay_oracle_matches_stint_01(tmp_path):
    from tests.live_replay import match, replay
    from tests.test_race_stint import _stint_recording
    stint, laps, tracker, _ = replay(_stint_recording(tmp_path / 'oracle.duckdb', pit=False), hz=100)
    pairs = match(stint, laps, 0.02)
    assert len(pairs) == 2 and all(b is not None for _a, b in pairs) and tracker.partial_laps == 1
    for a, b in pairs:
        assert b['lap_time_s'] == a['lap_time_s'] and b['sectors'] == a['sectors']
        for name in ('TyresTempCentre', 'TyresPressure', 'RideHeights'):
            for x, y in zip(a['channels'][name]['values'], b['channels'][name]['values']):
                assert abs(x['avg'] - y['avg']) <= 0.01 * abs(x['avg']) + 1e-6, name
        assert b['channels']['RideHeights']['values'][0]['at_or_below_zero'] == \
            a['channels']['RideHeights']['values'][0]['at_or_below_zero']
        # the offline window includes the boundary sample of both laps; live laps end just before it
        assert abs(rs.used(a, 'Fuel Level') - rs.used(b, 'Fuel Level')) <= 0.25


class _FailingView:
    size = L.LAYOUT_SIZE

    def copy(self, offset, size):
        raise OSError(6, 'win32')

    def close(self):
        pass


def test_reader_loop_waiting_disconnect_and_heartbeat(monkeypatch):
    monkeypatch.setattr(reader, 'RETRY_S', 0.01)
    lines = []
    request = reader.validate({'mapping': 'Stintoryx-Test-loop', 'hz': 100, 'max_seconds': 0.3})

    def never(_name):
        raise OSError(2, 'win32')
    reader.run(request, lines.append, view_factory=never)
    assert lines and {l['state'] for l in lines} == {'WAITING_GAME'}
    lines.clear()
    reader.run(request, lines.append, view_factory=lambda _n: _FailingView())
    assert 'DISCONNECTED' in {l['state'] for l in lines}


@windows
def test_reader_process_streams_a_private_mapping_and_notices_its_end(monkeypatch):
    name = _name()
    block, data = open_private(name)
    race, stop = DemoRace(Writer(data)), threading.Event()

    def produce():
        start = time.monotonic()
        while not stop.is_set():
            race.step((time.monotonic() - start) * 20)          # 20x faster: laps complete quickly
            stop.wait(0.005)
    thread = threading.Thread(target=produce, daemon=True)
    thread.start()
    try:
        out = subprocess.run([sys.executable, '-B', '-m', 'stintoryx.live'], capture_output=True, text=True, cwd=ROOT,
                             timeout=90, input=json.dumps({'mapping': name, 'hz': 50, 'max_seconds': 12}) + '\n')
    finally:
        stop.set()
        thread.join(2)
    items = [json.loads(line) for line in out.stdout.splitlines()]
    assert out.returncode == 0 and all(i['contract'] == live.CONTRACT for i in items) and items[-1]['type'] == 'done'
    kinds = {i['type'] for i in items}
    assert {'status', 'frame', 'standings', 'event'} <= kinds
    frames = [i for i in items if i['type'] == 'frame']
    assert len(frames) > 100 and len({i['session_uid'] for i in frames}) == 1
    assert any(i.get('event') == 'LAP_COMPLETED' for i in items)
    assert max(len(json.dumps(i)) for i in items) < 64 * 1024
    # the producer has gone: an idle reader releases its view and then reports the loss
    monkeypatch.setattr(reader, 'RELEASE_IDLE_S', 0.2)
    monkeypatch.setattr(reader, 'RETRY_S', 0.05)
    data.data.scoring.scoringInfo.mInRealtime = False
    race = data = None
    lines, done = [], threading.Event()
    req = reader.validate({'mapping': name, 'hz': 50, 'max_seconds': 3})
    t = threading.Thread(target=lambda: (reader.run(req, lines.append), done.set()), daemon=True)
    t.start()
    time.sleep(0.5)
    block.close()
    done.wait(10)
    states = [l['state'] for l in lines if l['type'] == 'status']
    assert 'MENU' in states and states[-1] == 'DISCONNECTED'


# ------------------------------------------------------------------------------------------------- L3
def _hub_from_demo(laps=4):
    data = L.SharedMemoryLayout()
    race, view, tr, hub = DemoRace(Writer(data)), BufferView(data), LiveTracker(), LiveHub()
    for k in range(int(laps * 95 * 10) + 30):
        race.step(k / 10)
        snap = read_snapshot(view)
        out = tr.update(snap, int(k / 10 * 1e9))
        uid = out['status']['session_uid']
        if k % 2 == 0 and out['frame']:          # standings at 5 Hz, as the reader sends them
            hub.ingest({'type': 'standings', 'cars': standings(snap), 'session_uid': uid,
                        'capture_ns': int(k / 10 * 1e9), 'contract': live.CONTRACT})
        for e in out['events']:
            hub.ingest(dict(e, type='event', session_uid=uid, capture_ns=int(k / 10 * 1e9), contract=live.CONTRACT))
        if out['frame']:
            hub.ingest({'type': 'frame', 'state': out['status']['state'], 'frame': out['frame'], 'session_uid': uid,
                        'capture_ns': int(k / 10 * 1e9), 'contract': live.CONTRACT})
    hub.ingest({'type': 'status', 'state': 'LIVE', 'reason': '', 'contract': live.CONTRACT})
    return hub


def test_hub_feeds_stint_strategy_and_radio_without_new_systems():
    from stintoryx.strategy.race_strategy_telemetry import pace_from_session
    from stintoryx.radio.dispatcher import RadioDispatcher, RadioPolicy
    assert LiveHub().ingest({'type': 'frame', 'frame': {}}) is None              # no contract tag: refused
    hub = _hub_from_demo(laps=4)
    result = hub.stint_result()
    assert result['live'] and [l['lap_number'] for l in result['laps']] == [2, 3, 4]
    facts = {f['topic']: f for f in rs.engineer_facts(result)}
    assert facts['tyre_temp']['label'] == 'calculated' and rs.theoretical(result['laps'])['time_s'] == 95.0
    assert result['channel_status']['Tyres Wear']['scale'] == 'semantics_observed'   # as recordings (G3)
    pace = pace_from_session(hub.strategy_session())
    assert pace.status == 'ready' and pace.median_s == 95.0 and pace.fuel.status == 'ready'
    # LIVE-STRATEGY-01: VE per lap in % (G3) and the range from the latest MEASURED levels (demo: 3.1 L and
    # 7 % per lap, 1-0.07*laps VE left)
    assert pace.energy.status == 'ready' and abs(pace.energy.median - 7.0) < 0.05
    s = hub.live_strategy()
    f = hub.frame['frame']
    assert s['status'] == 'ready' and abs(s['fuel_per_lap'] - 3.1) < 0.05
    assert s['limit'] == min(('fuel', f['fuel_l'] / s['fuel_per_lap']), ('ve', f['ve'] * 100 / s['ve_per_lap']),
                             key=lambda x: x[1])[0]
    assert s['last_lap'] == f['lap'] + int(s['laps_left']) and s['stop_needed'] == (s['laps_left'] < s['session_laps'])
    closed = hub.laps[-1]['lap_number']
    hub.frame['frame'] = dict(f, lap=closed - 1)            # real LMU: the lap event beats scoring's counter (5 Hz)
    assert hub.live_strategy()['last_lap'] == closed + int(s['laps_left'])
    hub.frame['frame'] = dict(f, max_laps=f['lap'] + 3)                    # a 3-laps-to-go lap-limited session
    s3 = hub.live_strategy()
    assert s3['session_laps'] == 3 and s3['stop_needed'] is False
    hub.frame['frame'] = f
    assert hub.live_strategy() is not s and hub._pace_key == (hub.session_uid, len(hub.laps), hub.laps[-1]['lap_uid'])
    hub.ingest({'type': 'event', 'event': 'FLAG_CHANGE', 'yellow_state': 1, 'sector_flags': [0, 1, 0], 'blue': False,
                'capture_ns': int(379.0e9), 'session_uid': hub.session_uid, 'contract': live.CONTRACT})
    hub.frame['frame']['speed_mps'], hub.frame['frame']['in_pits'] = 60.0, False
    decision = RadioDispatcher(RadioPolicy(voice_enabled=False)).process(hub.radio_frame(380.0))
    assert decision.code == 'yellow_flag' and decision.display and not decision.speak
    assert decision.message_en == 'Yellow flag.'


# ------------------------------------------------------------------------------------------------- L4
def _wait(app, cond, seconds=30):
    end = time.monotonic() + seconds
    while not cond() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    assert cond()


@windows
def test_live_tab_demo_runs_without_the_game_and_feeds_stint_and_strategy(tmp_path):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    try:
        page = view._telemetry_page
        assert page.stack.widget(2) is view._live and not view._live._btn_game.isEnabled()
        hub = _hub_from_demo(laps=3)
        view._live.stint_changed.emit(hub.stint_result())
        view._live.strategy_session_changed.emit(hub.strategy_session())
        assert view._stint.result['live'] and view._stint._table.rowCount() == 2
        focused = []
        view._stint.focus_lap.connect(lambda *a: focused.append(a))
        view._stint._table.cellDoubleClicked.emit(0, 0)
        assert focused == []                                   # a live lap has no recording to open
        assert view._strategy._tele_session.file_name == 'LIVE'
        panel = view._live
        page.stack.setCurrentIndex(2)
        panel.start_demo()
        _wait(app, lambda: panel.hub.frame is not None and (panel.hub.status or {}).get('state') == 'LIVE', 40)
        worst, last = 0.0, time.perf_counter()
        end = last + 3
        while time.perf_counter() < end:                        # the Qt thread stays responsive at 30 Hz
            app.processEvents()
            now = time.perf_counter()
            worst, last = max(worst, now - last), now
            time.sleep(0.002)
        assert worst < 0.1, worst
        assert panel._table.rowCount() == 4 and panel.dashboard._lines['FL'].text()
        panel.open_window()
        assert panel.window.isVisible()
        pids = (panel._client.process_id(), panel._producer.process_id())
        assert all(pids)
        panel.stop()
        assert not panel._client.running and not panel._producer.running
    finally:
        view.close()
        if view._live.window is not None:
            view._live.window.close()


# ------------------------------------------------------------------------------------------------- fixes 1-6
def test_fix2_stint_view_without_values_shows_dashes():
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from stintoryx.ui.widgets.race_stint_panel import RaceStintPanel
    result = _hub_from_demo(laps=3).stint_result()
    for lap in result['laps']:
        lap['channels'].pop('TyresTempCentre')            # no value of this view on any lap
    panel = RaceStintPanel()
    panel.set_live(result)
    panel._view.setCurrentIndex(panel._view.findData('temp_centre'))
    assert panel._table.rowCount() == 2 and panel._table.item(0, 9).text() == '—'


def test_fix4_live_blocked_holds_in_run_and_in_the_view(monkeypatch):
    lines, opened = [], []
    reads = reader.run({'mapping': 'LMU_Data', 'hz': 50, 'frame_hz': 30, 'standings_hz': 5, 'max_seconds': 1,
                        'headers_dir': None, 'stall_s': 5}, lines.append, view_factory=lambda n: opened.append(n))
    assert reads == 0 and opened == [] and lines[0]['reason'] == 'live_blocked'
    monkeypatch.setattr(ctypes, 'WinDLL', lambda *a, **k: pytest.fail('Win32 reached'), raising=False)
    with pytest.raises(PermissionError):
        Win32View('LMU_Data')


def test_fix6_outbox_drops_old_frames_bounds_events_and_detects_a_stalled_consumer():
    gate, written = threading.Event(), []

    def write(item):
        gate.wait()
        written.append(item)
    box = reader.Outbox(write, stall_s=0.3, max_events=5)
    box.put({'type': 'status', 'state': 'LIVE'})                # taken by the writer, which then blocks
    time.sleep(0.05)
    for k in range(50):
        box.put({'type': 'frame', 'sequence': k})
    for k in range(8):
        box.put({'type': 'event', 'event': 'X', 'n': k})
    assert box.dropped_frames == 49 and box.dropped_events == 3
    time.sleep(0.4)
    with pytest.raises(reader.ConsumerStalled):
        box.put({'type': 'frame', 'sequence': 99})
    gate.set()
    box.close(2)
    assert [i['n'] for i in written if i['type'] == 'event'] == [3, 4, 5, 6, 7]       # order kept, oldest dropped
    assert [i['sequence'] for i in written if i['type'] == 'frame'] == [49]            # only the newest frame


@windows
def test_fix6_reader_leaves_when_nexo_stops_reading_or_goes_away():
    name = _name()
    block, data = open_private(name)
    race, stop = DemoRace(Writer(data)), threading.Event()

    def produce():
        k = 0
        while not stop.is_set():
            race.step(k / 50)
            k += 1
            stop.wait(0.004)
    thread = threading.Thread(target=produce, daemon=True)
    thread.start()
    try:
        request = (json.dumps({'mapping': name, 'hz': 50, 'max_seconds': 60, 'stall_s': 1}) + '\n').encode()
        # 1) consumer stops reading: the pipe fills and the reader exits with STALL_EXIT_CODE instead of blocking
        stalled = subprocess.Popen([sys.executable, '-B', '-m', 'stintoryx.live'], cwd=ROOT, stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        stalled.stdin.write(request)
        stalled.stdin.close()
        assert stalled.wait(30) == reader.STALL_EXIT_CODE
        stalled.stdout.close()
        # 2) consumer goes away (its end of the pipe closes): the reader ends on its own
        gone = subprocess.Popen([sys.executable, '-B', '-m', 'stintoryx.live'], cwd=ROOT, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        gone.stdin.write(request)
        gone.stdin.close()
        assert gone.stdout.readline()
        gone.stdout.close()
        assert gone.wait(15) == 0
    finally:
        stop.set()
        thread.join(2)
        race = data = None
        block.close()


@windows
def test_fix5_producer_ends_when_nexo_dies_unexpectedly():
    psutil = pytest.importorskip('psutil')
    parent_code = (
        "import json,subprocess,sys,time\n"
        "p=subprocess.Popen([sys.executable,'-B','-m','stintoryx.live.synthetic'],stdin=subprocess.PIPE)\n"
        "p.stdin.write((json.dumps({'mapping':sys.argv[1],'max_seconds':600})+'\\n').encode());p.stdin.flush()\n"
        "print(p.pid,flush=True);time.sleep(600)\n")
    parent = subprocess.Popen([sys.executable, '-B', '-c', parent_code, _name()], cwd=ROOT, stdout=subprocess.PIPE,
                              text=True)
    child = int(parent.stdout.readline())
    time.sleep(0.5)
    assert psutil.pid_exists(child)
    parent.kill()                                            # NEXO "crashes": nobody kills the producer
    parent.wait(10)
    end = time.monotonic() + 10
    while time.monotonic() < end and psutil.pid_exists(child):
        time.sleep(0.1)
    assert not psutil.pid_exists(child)


@windows
def test_fix3_demo_is_marked_everywhere_including_derived_views(tmp_path):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    from stintoryx.ui.widgets.race_live_texts import text as live_text
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    try:
        panel = view._live
        panel.source = 'demo'                                 # what start_demo sets; the data carry evidence too
        data = L.SharedMemoryLayout()
        race, bview, tr = DemoRace(Writer(data)), BufferView(data), LiveTracker()
        base = {}
        for k in range(int(3 * 95 * 10) + 30):
            race.step(k / 10)
            out = tr.update(read_snapshot(bview), int(k / 10 * 1e9))
            base = {'contract': live.CONTRACT, 'evidence': 'synthetic', 'capture_ns': int(k / 10 * 1e9),
                    'session_uid': out['status']['session_uid']}
            for e in out['events']:
                panel._on_item(dict(e, type='event', **base))
            if out['frame']:
                panel._on_item(dict(base, type='frame', state='LIVE', frame=out['frame']))
        panel.hub.ingest(dict(base, type='status', state='LIVE', reason=''))
        panel.show()
        panel._render()
        panel.open_window()
        app.processEvents()
        assert panel.hub.evidence == 'synthetic' and not panel.dashboard.banner.isHidden()
        assert not panel.window.dashboard.banner.isHidden() and 'DEMO' in panel.window.windowTitle().upper()
        assert view._stint.result['file'] == live_text('demo_file')
        assert view._stint._status.text().startswith(live_text('demo_file'))
        assert view._stint._summary.text().splitlines()[0] == live_text('demo_file')
        assert view._strategy._tele_session.file_name == live_text('demo_file')
        assert live_text('demo_file') in view._strategy._tele_info.text()
        panel.source, panel.hub.evidence = None, 'game'
        panel._render()
        assert panel.dashboard.banner.isHidden()                # a real source would not carry the banner
    finally:
        view.close()
        if view._live.window is not None:
            view._live.window.close()

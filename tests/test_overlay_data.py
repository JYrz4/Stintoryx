"""Input overlay without a window: preferences, history, sampler and the read-only LMU source (test mappings only)."""
from __future__ import annotations

import ast
import json
import math
import mmap
import threading
import time
import uuid

import pytest

from stintoryx.live import GAME_MAPPING
from stintoryx.live.layout import LAYOUT_SIZE, SharedMemoryObjectOut
from stintoryx.overlay import lmu_source
from stintoryx.overlay.config import OverlayConfig, clamp_geometry_to_screens, load_config, save_config
from stintoryx.overlay.demo import DemoSource
from stintoryx.overlay.history import InputHistory
from stintoryx.overlay.lmu_source import LmuInputSource
from stintoryx.overlay.refresh import RefreshGate
from stintoryx.overlay.samples import InputOrigin, InputSample, InputSampler, Reading, SamplerStatus, SourceState


# ---- preferences
def test_defaults_are_the_approved_ones(tmp_path):
    config = load_config(tmp_path / 'missing.json')
    assert (config.visual_style, config.performance_profile, config.capture_hz, config.adaptive_refresh) == \
        ('motorsport_premium', 'light', 100, True)


@pytest.mark.parametrize('text', ['', '[]', '{"x": NaN, "width": Infinity, "bg_alpha": "a", "visual_style": 3}',
                                  '{"width": true, "history_seconds": null, "toggle_hotkey": []}', '[' * 100000],
                         ids=('empty', 'list', 'non-finite', 'wrong types', 'too deep'))
def test_a_damaged_file_gives_valid_preferences(tmp_path, text):
    path = tmp_path / 'overlay.json'
    path.write_text(text, encoding='utf-8')
    assert load_config(path) == OverlayConfig()


def test_preferences_round_trip_and_never_hold_the_authorization(tmp_path):
    path = tmp_path / 'overlay.json'
    config = OverlayConfig(x=-1900, y=40, visual_style='minimal_pro', window_opacity=0.5, history_seconds=15)
    save_config(config, path)
    assert load_config(path) == config
    assert not any('lmu' in key or 'auth' in key or 'source' in key for key in json.loads(path.read_text('utf-8')))


def test_a_window_out_of_every_screen_comes_back():
    main, left = (0, 0, 1920, 1080), (-1920, 0, 1920, 1080)
    assert clamp_geometry_to_screens((-1900, 40, 470, 128), [main, left], main) == (-1900, 40, 470, 128)
    assert clamp_geometry_to_screens((-1900, 40, 470, 128), [main], main) == (725, 904, 470, 128)
    assert clamp_geometry_to_screens((None, None, 470, 128), [main], main) == (725, 904, 470, 128)


# ---- history and refresh
def test_history_returns_only_what_is_new_across_the_wrap():
    history = InputHistory(8)
    for i in range(11):
        history.append(i, i / 10, None)
    first, oldest, times, throttle, brake = history.read_since(9)
    assert (first, oldest, list(times), list(throttle)) == (9, 3, [9.0, 10.0], [0.9, 1.0])
    assert all(math.isnan(b) for b in brake)
    assert list(history.read_since(0)[2]) == [float(i) for i in range(3, 11)]
    history.clear()
    assert history.read_since(0)[:2] == (11, 11) and len(history.read_since(0)[2]) == 0


def test_refresh_skips_only_identical_pictures():
    gate = RefreshGate()
    gate.configure(enabled=True, active_hz=30, steady_hz=15)

    def frames(status, start, scrolling=True):
        return sum(gate.should_render(start + i / 60, status, scrolling=scrolling) for i in range(60))

    still = SamplerStatus(SourceState.CONNECTED, 'ok', InputSample(0.5, 0, 0, 0))
    assert frames(still, 0) >= 14
    lost = SamplerStatus(SourceState.DISCONNECTED, 'x')
    assert 4 <= frames(lost, 10) <= 7                      # the last inputs are still scrolling out
    assert frames(lost, 20, scrolling=False) == 0
    assert gate.should_render(30, SamplerStatus(SourceState.PAUSED, 'x'), scrolling=False)     # the label changed
    moving = [SamplerStatus(SourceState.CONNECTED, 'ok', InputSample(i / 60, 0, 0, 0)) for i in range(60)]
    assert sum(gate.should_render(40 + i / 60, s) for i, s in enumerate(moving)) >= 29


# ---- sampler
class Script:
    """A source that plays the given readings, then the last one for ever."""

    def __init__(self, *readings):
        self.readings, self.calls = list(readings), []

    def start(self):
        self.calls.append('start')

    def stop(self):
        self.calls.append('stop')

    def read(self, now):
        reading = self.readings.pop(0) if len(self.readings) > 1 else self.readings[0]
        if isinstance(reading, Exception):
            raise reading
        return reading


def _live(throttle=0.5, **kw):
    return Reading(SourceState.CONNECTED, sample=InputSample(throttle, 0.0, None, 0.0, InputOrigin.LMU_RECEIVED), **kw)


def _throttle(history):
    return ['gap' if math.isnan(v) else v for v in history.read_since(0)[3]]


def test_signal_loss_leaves_one_gap_and_no_current_values():
    history = InputHistory()
    sampler = InputSampler(Script(_live(0.1), Reading(SourceState.PAUSED, 'p'), Reading(SourceState.PAUSED, 'p'),
                                  _live(0.2), OSError(), _live(0.3)), history)
    states = [sampler.poll_once(i / 100) for i in range(6)]
    assert [s.state.value for s in states] == ['connected', 'paused', 'paused', 'connected', 'disconnected', 'connected']
    assert states[1].sample is None and states[4].sample is None
    assert _throttle(history) == [0.1, 'gap', 0.2, 'gap', 0.3]


def test_frozen_data_becomes_stale_and_a_new_session_breaks_the_line():
    history = InputHistory()
    waiting = Reading(SourceState.CONNECTED, 'awaiting_tick')
    sampler = InputSampler(Script(_live(0.1), waiting, waiting, _live(0.2), _live(0.3, session_reset=True)), history)
    assert sampler.poll_once(0.0).sample is not None
    assert sampler.poll_once(0.1).state == SourceState.CONNECTED
    assert sampler.poll_once(0.5).state == SourceState.STALE
    sampler.poll_once(0.6)
    sampler.poll_once(0.7)
    assert _throttle(history) == [0.1, 'gap', 0.2, 'gap', 0.3]


def test_the_source_is_only_released_after_the_thread_stopped():
    """Closing the mapping during a read would end the process, so no read may overlap a stop."""
    class Watched(DemoSource):
        reading = closed = False
        overlap = []

        def read(self, now):
            self.reading = True
            self.overlap.append(self.closed)
            time.sleep(0.002)
            self.reading = False
            return super().read(now)

        def stop(self):
            self.overlap.append(self.reading)
            self.closed = True

    sampler = InputSampler(Watched(), InputHistory())
    sampler.start()
    for _ in range(15):
        time.sleep(0.012)
        sampler.set_source(Watched())
    sampler.stop()
    assert len(Watched.overlap) > 15 and not any(Watched.overlap)
    assert not any(t.name == 'overlay-sampler' for t in threading.enumerate())


def test_capture_runs_near_100_hz():
    sampler = InputSampler(DemoSource(), InputHistory())
    sampler.start()
    time.sleep(1.0)
    hz = sampler.source_hz()
    sampler.stop()
    assert 80 <= hz <= 101


# ---- LMU source, on test mappings
@pytest.fixture
def game():
    name = f'Stintoryx-Test-Overlay-{uuid.uuid4().hex}'
    block = mmap.mmap(-1, LAYOUT_SIZE, tagname=name)
    data = SharedMemoryObjectOut.from_buffer(block)
    info = data.scoring.scoringInfo
    info.mInRealtime, info.mNumVehicles, info.mTrackName = True, 60, b'Le Mans'
    data.telemetry.activeVehicles, data.telemetry.playerHasVehicle = 60, True
    for i in range(60):
        car, telemetry = data.scoring.vehScoringInfo[i], data.telemetry.telemInfo[59 - i]
        car.mID = telemetry.mID = 1000 + i
        car.mControl, car.mVehicleName = 1, b'AI'
    car = data.scoring.vehScoringInfo[42]
    car.mIsPlayer, car.mControl, car.mVehicleName = True, 0, b'Toyota GR010'
    source = LmuInputSource(name)

    def drive(elapsed, throttle=0.0, brake=0.0, steering=0.0, clutch=0.0, slot=59 - 42):
        t = data.telemetry.telemInfo[slot]
        t.mElapsedTime = elapsed
        t.mUnfilteredThrottle, t.mUnfilteredBrake = throttle, brake
        t.mUnfilteredSteering, t.mUnfilteredClutch = steering, clutch
        t.mFilteredThrottle = throttle / 2

    yield data, source, drive
    source.stop()


def test_reads_the_player_among_sixty_cars(game):
    data, source, drive = game
    drive(10.0, 0.8, 0.1, -0.3, 1.0)
    sample = source.read(0.0).sample
    assert (sample.throttle, sample.brake, sample.steering, sample.clutch) == (0.8, 0.1, -0.3, 1.0)
    assert (sample.vehicle, sample.track, sample.origin) == ('Toyota GR010', 'Le Mans', InputOrigin.LMU_RECEIVED)
    assert source.read(0.01).sample is None                 # the same instant is not a new sample
    source.channel_mode = 'processed'
    drive(10.02, 0.8)
    assert source.read(0.02).sample.throttle == 0.4


def test_follows_the_player_when_slots_move_and_never_shows_another_car(game):
    data, source, drive = game
    drive(10.0, 0.8)
    assert source.read(0.0).sample.throttle == 0.8
    cars, telemetry = data.scoring.vehScoringInfo, data.telemetry.telemInfo
    telemetry[59 - 42].mID, telemetry[3].mID = telemetry[3].mID, telemetry[59 - 42].mID
    drive(10.01, 0.1)                                       # now another car's slot
    drive(10.01, 0.6, slot=3)
    seen = [source.read(0.01 * i) for i in range(1, 4)]
    assert [r.sample.throttle for r in seen if r.sample] == [0.6]
    assert not any(r.session_reset for r in seen)
    cars[42].mControl = 1                                   # the AI takes the car
    drive(10.05, 0.9, slot=3)
    assert source.read(0.05).state == SourceState.WAITING
    cars[42].mControl, cars[41].mIsPlayer = 0, True         # two players: ambiguous, so none
    assert source.read(0.06).state == SourceState.WAITING


def test_session_changes_reset_the_line(game):
    data, source, drive = game
    drive(100.0)
    assert not source.read(0.0).session_reset
    drive(3.0)
    assert source.read(0.01).session_reset
    data.scoring.scoringInfo.mInRealtime = False
    assert source.read(0.02).state == SourceState.PAUSED
    data.scoring.scoringInfo.mInRealtime, data.scoring.scoringInfo.mTrackName = True, b'Spa'
    drive(50.0)
    assert source.read(0.03).session_reset
    drive(50.01)
    assert not source.read(0.04).session_reset


def test_bad_values_are_dropped_or_bounded(game):
    data, source, drive = game
    drive(1.0, math.nan, 7.0, -9.0)
    sample = source.read(0.0).sample
    assert (sample.throttle, sample.brake, sample.steering) == (None, 1.0, -1.0)
    drive(math.nan)
    assert source.read(0.01).state == SourceState.INCOMPATIBLE
    data.scoring.scoringInfo.mNumVehicles = 5000
    assert source.read(0.02).state == SourceState.INCOMPATIBLE
    assert source._view is None


def test_a_copy_torn_by_the_game_is_not_shown(game, monkeypatch):
    data, source, drive = game
    drive(1.0, 0.2)
    source.read(0.0)
    copy, step = source._view.copy, iter(range(1, 100))

    def racing(offset, size):
        if size == lmu_source._HOT:
            drive(1.0 + next(step) / 100, 0.9)
        return copy(offset, size)

    monkeypatch.setattr(source._view, 'copy', racing)
    reading = source.read(0.01)
    assert reading.sample is None and source.torn == 1


def test_idle_or_frozen_games_are_released_and_old_data_is_not_fresh_again(game):
    data, source, drive = game
    drive(1.0, 0.5)
    assert source.read(0.0).sample
    assert source.read(1.0).sample is None and source._view is not None
    assert source.read(2.1).state == SourceState.STALE and source._view is None
    assert source.read(2.2).sample is None                  # reopened: still the same frozen instant
    drive(1.5, 0.7)
    assert source.read(2.3).sample.throttle == 0.7
    data.scoring.scoringInfo.mInRealtime = False
    source.read(3.0)
    source.read(8.1)
    assert source._view is None


class NoMapping:
    opened = []

    def __init__(self, name):
        self.opened.append(name)
        raise OSError(2, 'not found')


@pytest.fixture
def mapping(monkeypatch):
    NoMapping.opened = []
    monkeypatch.setattr(lmu_source, 'ReadOnlyMapping', NoMapping)
    return NoMapping.opened


@pytest.mark.parametrize('granted', [False, None, 1, 'yes'])
def test_lmu_is_never_opened_without_the_authorization(mapping, monkeypatch, granted):
    monkeypatch.setattr(lmu_source, 'check_headers', lambda _folder: 'ok')
    source = LmuInputSource(authorized=granted, headers_dir='x')
    assert [source.read(t).state for t in (0, 10)] == [SourceState.BLOCKED] * 2 and mapping == []


@pytest.mark.parametrize('name', ['LMU_Data ', 'lmu_data', 'Global\\LMU_Data', 'Stintoryx-Test-', 'Other'])
def test_other_mappings_are_refused(mapping, name):
    assert LmuInputSource(name, authorized=True).read(0).state == SourceState.BLOCKED and mapping == []


def test_headers_are_checked_before_every_open_but_not_on_every_tick(mapping, monkeypatch, tmp_path):
    checks = []
    monkeypatch.setattr(lmu_source, 'check_headers', lambda folder: checks.append(folder) or 'ok')
    source = LmuInputSource(authorized=True, headers_dir='sdk')
    assert all(source.read(i / 100).state == SourceState.WAITING for i in range(300))
    assert mapping == [GAME_MAPPING] * 3 and len(checks) == 3
    monkeypatch.setattr(lmu_source, 'check_headers', lambda folder: 'abi_headers_changed')
    assert source.read(10).state == SourceState.INCOMPATIBLE and len(mapping) == 3


def test_unknown_or_missing_headers_are_refused(tmp_path):
    assert lmu_source.check_headers(None) == 'headers_missing'
    assert lmu_source.check_headers(tmp_path) == 'headers_missing'
    for name in lmu_source.AUDITED_HEADERS:
        (tmp_path / name).write_text('changed')
    assert lmu_source.check_headers(tmp_path) == 'abi_headers_changed'


def test_the_overlay_does_not_open_the_general_live_system():
    from stintoryx import live
    from stintoryx.live.win32_view import Win32View
    assert live.LIVE_BLOCKED is True and live.APP_SESSION_GRANTS is False
    with pytest.raises(PermissionError):
        Win32View(GAME_MAPPING)
    # ReadOnlyMapping has no gate of its own: only the overlay's source may use it
    from pathlib import Path
    root = Path(live.__file__).parents[1]
    users = {p.relative_to(root).as_posix() for p in root.rglob('*.py')
             if any(isinstance(n, (ast.Name, ast.alias)) and getattr(n, 'id', getattr(n, 'name', '')) == 'ReadOnlyMapping'
                    for n in ast.walk(ast.parse(p.read_text(encoding='utf-8-sig'))))}
    assert users == {'live/win32_view.py', 'overlay/lmu_source.py'}

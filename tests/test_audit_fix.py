"""AUDIT-FIX-01: regressions of the defects found by the independent audits. Synthetic data only: no test opens LMU,
and every process that starts the launcher proves its isolation first."""
import json
import math
import os
import random
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.engineering import race_ai_engineer as ai
from stintoryx.engineering import race_engineer_coach as coach
from stintoryx.engineering import race_engineer_session as ses
from stintoryx.live import layout as L
from stintoryx.live.state import LiveTracker, read_snapshot
from stintoryx.live.synthetic import Writer
from stintoryx.live.win32_view import BufferView
from stintoryx.setups.race_engineer import read_setup, read_trials
from tests.test_race_engineer_session import SVM

ROOT = Path(__file__).resolve().parents[1]
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def setups(tmp_path):
    a, b = tmp_path / 'base.svm', tmp_path / 'other.svm'
    a.write_text(SVM, encoding='utf-8')
    b.write_text(SVM.replace('RWSetting=8//P9', 'RWSetting=7//P8'), encoding='utf-8')
    return read_setup(a), read_setup(b)


def _planned(setup, folder, driver='Jon'):
    log, journal = folder / 'sessions.json', folder / 'trials.json'
    parsed = ses.parse_sensations('Subvira en la entrada')
    chosen = ses.package(ses.propose(parsed['items'], setup, coach.validate_profile({})))
    record = ses.save_plan(ses.context(driver, setup), setup, 'race', 'seco', 'Subvira en la entrada', parsed, chosen,
                           ses.plan(chosen, parsed['items'], 'race'), log)
    return record, log, journal


def _wait(qapp, condition, seconds=10):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(.01)
    qapp.processEvents()
    assert condition()


def _view(tmp_path, driver='Jon'):
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    view.load_setup(tmp_path / 'base.svm')
    view._session._driver.setText(driver)
    view._session.refresh_setup()
    return view


def _shown(widget):
    return widget.toPlainText() if hasattr(widget, 'toPlainText') else widget.text()


def _plan_on_page(page):
    page._feel.setPlainText('Subvira en la entrada')
    page.interpret()
    page.plan_test()
    assert page.pending is not None


# ------------------------------------------------------------------------------- B: journal idempotency
def _fail_session_save(monkeypatch):
    def fail(path, change):
        raise OSError('synthetic failure after the journal row was written')
    monkeypatch.setattr(ses, '_update', fail)


def test_retry_after_a_partial_save_keeps_one_journal_row_and_one_truth(setups, tmp_path, monkeypatch):
    record, log, journal = _planned(setups[0], tmp_path)
    with monkeypatch.context() as patch:
        _fail_session_save(patch)
        with pytest.raises(OSError):
            ses.record_result(record['id'], 'worse', 'revert', 'peor en C3', log, journal, applied='all')
    assert len(read_trials(journal)) == 1 and not ses.load_log(log)[0]['sessions'][0].get('result')
    done = ses.record_result(record['id'], 'better', 'keep', 'otra nota', log, journal)     # the retry
    rows = read_trials(journal)
    assert [r['session_id'] for r in rows] == [record['id']] and rows[0]['decision'] == 'revert'
    stored = ses.load_log(log)[0]['sessions'][0]['result']
    assert stored == done['result'] and (stored['verdict'], stored['decision'], stored['notes']) == ('worse', 'revert', 'peor en C3')
    assert stored['time'] == rows[0]['time'] and stored['applied'] == 'all'
    with pytest.raises(ValueError):
        ses.record_result(record['id'], 'better', 'keep', '', log, journal)                 # closed once


def test_each_session_keeps_its_own_row_and_old_duplicates_are_not_touched(setups, tmp_path):
    first, log, journal = _planned(setups[0], tmp_path)
    second = _planned(setups[0], tmp_path)[0]
    ses.record_result(first['id'], 'same', 'keep', '', log, journal)
    ses.record_result(second['id'], 'same', 'keep', '', log, journal)
    assert [r['session_id'] for r in read_trials(journal)] == [first['id'], second['id']]
    data = json.loads(journal.read_text(encoding='utf-8'))
    data['trials'].append(dict(data['trials'][0]))                       # a duplicate written by an older version
    journal.write_text(json.dumps(data), encoding='utf-8')
    third = _planned(setups[0], tmp_path)[0]
    ses.record_result(third['id'], 'same', 'keep', '', log, journal)
    assert [r['session_id'] for r in read_trials(journal)] == [first['id'], second['id'], first['id'], third['id']]


# ------------------------------------------------------------------------------- C: analysis and setup identity
def _attachment(ctx, setup, record):
    bind = ai.binding(ctx, setup, record, ai.context(setup, 'race', [], None))
    return ai.attachment({'status': 'DIAGNOSED', 'summary': []}, bind)


def test_an_analysis_of_setup_b_never_joins_the_session_of_setup_a(setups, tmp_path):
    a, b = setups
    record, log, _ = _planned(a, tmp_path)
    before = log.read_bytes()
    with pytest.raises(ValueError, match='another setup'):
        ses.attach_ai(record['id'], _attachment(ses.context('Jon', b), b, record), log)
    with pytest.raises(ValueError, match='another setup'):
        ses.attach_ai(record['id'], _attachment(ses.context('Otro', a), a, record), log)
    assert log.read_bytes() == before
    ses.attach_ai(record['id'], _attachment(ses.context('jon', a), a, record), log)
    assert len(ses.load_log(log)[0]['sessions'][0]['ai']) == 1


def test_the_page_refuses_the_debrief_while_another_base_is_selected(setups, tmp_path, qapp):
    view = _view(tmp_path)
    try:
        page = view._session
        _plan_on_page(page)
        calls = []
        page.ai_job = lambda *a, **k: calls.append(a) or (lambda cancel, timeout: {})
        page._ai_avail = None
        view.load_setup(tmp_path / 'other.svm')
        assert page._setup().digest != page.pending['setup']['digest']
        page._notes.setText('Entra mejor')
        page.run_ai()
        assert calls == [] and not page._ai.busy and page._ai_message
        assert page._ai_why('setup_changed') in page._ai_message
    finally:
        view.close()


# ------------------------------------------------------------------------------- D: incomplete history
@pytest.mark.parametrize('broken', [{'id': 'noctx'}, {'id': 'empty', 'context': []}, {'id': 'nulls', 'context': None},
                                    {'id': 'short', 'context': ['Otro']}, {'id': 'numbers', 'context': [1, 2, 3]},
                                    {'id': 'nochange', 'context': ['Jon', 'Test_Car Hypercar', 'Fuji']}])
def test_an_incomplete_record_never_stops_the_page_and_is_kept(setups, tmp_path, qapp, broken):
    log = tmp_path / 'race_engineer_sessions.json'
    good, *_ = _planned(setups[0], tmp_path)
    data = json.loads((tmp_path / 'sessions.json').read_text(encoding='utf-8'))
    data['sessions'].append(dict(broken, created='2099-01-01T00:00:00+00:00'))
    log.write_text(json.dumps(data), encoding='utf-8')
    loaded, error = ses.load_log(log)
    assert error is None
    assert [s['id'] for s in ses.history(loaded, ses.context('Jon', setups[0]))] == [good['id']]
    from stintoryx.ui.widgets.race_session_panel import RaceSessionPanel
    page = RaceSessionPanel(lambda: (setups[0], None), lambda *_: None, SimpleNamespace(profile=coach.validate_profile({})),
                           log_path=log, journal_path=tmp_path / 'trials.json')
    assert page._driver.text() == 'Jon' and page.pending['id'] == good['id']
    assert json.loads(log.read_text(encoding='utf-8'))['sessions'][-1]['id'] == broken['id']     # nothing lost


def test_an_older_record_stays_in_the_memory_but_is_not_offered_as_the_pending_test(setups, tmp_path, qapp):
    log = tmp_path / 'older.json'
    old = {'id': 'aaaaaaaaaaaa', 'created': '2026-11-01', 'context': ['Jon', setups[0].car, 'Fuji'], 'status': 'planned',
           'objective': 'race', 'changes': [{'key': 'RWSetting', 'section': 'REARWING', 'direction': 'softer'}], 'result': None}
    log.write_text(json.dumps({'version': 1, 'track_prefs': {}, 'sessions': [old]}), encoding='utf-8')
    from stintoryx.ui.widgets.race_session_panel import RaceSessionPanel
    page = RaceSessionPanel(lambda: (setups[0], None), lambda *_: None, SimpleNamespace(profile=coach.validate_profile({})),
                            log_path=log, journal_path=tmp_path / 'trials.json')
    assert page._driver.text() == 'Jon' and page.pending is None and 'RWSetting' in page._memory.item(0).text()


def test_a_log_with_only_incomplete_records_opens_empty(setups, tmp_path, qapp):
    log = tmp_path / 'only_broken.json'
    log.write_text(json.dumps({'version': 1, 'track_prefs': {}, 'sessions': [{'id': 'x'}, {'id': 'y', 'context': []}]}),
                   encoding='utf-8')
    before = log.read_bytes()
    from stintoryx.ui.widgets.race_session_panel import RaceSessionPanel
    page = RaceSessionPanel(lambda: (setups[0], None), lambda *_: None, SimpleNamespace(profile=coach.validate_profile({})),
                           log_path=log, journal_path=tmp_path / 'trials.json')
    assert page._driver.text() == '' and page.pending is None and log.read_bytes() == before


# ------------------------------------------------------------------------------- E: non-finite session clock
def _live():
    data = L.SharedMemoryLayout()
    writer = Writer(data)
    writer.session()
    writer.cars([{'slot': 7, 'is_player': True, 'control': 0, 'laps': 0}])
    writer.telemetry([7], 7)
    writer.player(7, elapsed=1.0, tyre_c=(80.0, 81.0, 82.0, 83.0))
    return data, data.data.scoring.scoringInfo


@pytest.mark.parametrize('bad', [math.nan, math.inf, -math.inf])
@pytest.mark.parametrize('field', ['mStartET', 'mEndET'])
def test_a_non_finite_session_time_is_not_a_restart_loop(field, bad):
    data, info = _live()
    view, tracker, kinds = BufferView(data), LiveTracker(), []
    uid = tracker.update(read_snapshot(view), 0)['status']['session_uid']
    setattr(info, field, bad)
    for tick in range(1, 101):                                    # two seconds at the reader's 50 Hz
        info.mCurrentET += .02
        out = tracker.update(read_snapshot(view), tick * 20_000_000)
        kinds += [e['event'] for e in out['events']]
    assert 'RESTART' not in kinds and tracker.epoch == 0 and out['status']['session_uid'] == uid
    setattr(info, field, 7200.0)                                  # a real new value is still a new session
    assert [e['event'] for e in tracker.update(read_snapshot(view), 3_000_000_000)['events']].count('RESTART') == 1
    assert tracker.epoch == 1


def test_a_session_first_seen_with_nan_settles_without_a_restart():
    data, info = _live()
    info.mStartET = math.nan
    view, tracker = BufferView(data), LiveTracker()
    tracker.update(read_snapshot(view), 0)
    info.mStartET = 12.0
    info.mCurrentET += .02
    assert not [e for e in tracker.update(read_snapshot(view), 20_000_000)['events'] if e['event'] == 'RESTART']
    assert tracker.epoch == 0


@pytest.mark.parametrize('bad', [math.nan, math.inf, -math.inf])
def test_a_clock_that_recovers_from_an_invalid_value_is_the_same_session(bad):
    data, info = _live()
    view, tracker = BufferView(data), LiveTracker()
    clock = info.mCurrentET
    tracker.update(read_snapshot(view), 0)
    info.mCurrentET = bad
    out = tracker.update(read_snapshot(view), 20_000_000)
    assert (out['status']['state'], out['status']['reason'], out['frame']) == ('INCOMPATIBLE', 'non_finite_clock', None)
    info.mCurrentET = clock + .04
    out = tracker.update(read_snapshot(view), 40_000_000)
    assert out['status']['state'] == 'LIVE' and tracker.epoch == 0 and not out['events']


def _poison(value, bad):
    import ctypes
    if isinstance(value, ctypes.Structure):
        for name, kind, *_ in value._fields_:
            if kind in (ctypes.c_double, ctypes.c_float):
                setattr(value, name, bad)
            else:
                _poison(getattr(value, name), bad)
    elif isinstance(value, ctypes.Array):
        for k in range(len(value)):
            if value._type_ in (ctypes.c_double, ctypes.c_float):
                value[k] = bad
            elif issubclass(value._type_, (ctypes.Structure, ctypes.Array)):
                _poison(value[k], bad)


@pytest.mark.parametrize('bad', [math.nan, math.inf, -math.inf])
@pytest.mark.parametrize('block', ['info', 'vehicle', 'telemetry'])
def test_invalid_numbers_in_any_block_give_clean_output_and_no_event_flood(block, bad):
    data, info = _live()
    view, tracker = BufferView(data), LiveTracker()
    tracker.update(read_snapshot(view), 0)
    shared = data.data
    target = {'info': info, 'vehicle': next(v for v in shared.scoring.vehScoringInfo if v.mID == 7),
              'telemetry': next(t for t in shared.telemetry.telemInfo if t.mID == 7)}[block]
    _poison(target, bad)
    seen = []
    for tick in range(1, 51):
        out = tracker.update(read_snapshot(view), tick * 20_000_000)
        json.dumps(out, allow_nan=False)                                  # strict JSON: no NaN reaches the app
        seen += [e['event'] for e in out['events']]
    assert tracker.epoch == 0 and 'RESTART' not in seen and len(seen) < 10


# ------------------------------------------------------------------------------- F: chat with images
def _chat():
    from stintoryx.core.app_state import AppState
    from stintoryx.core.event_bus import EventBus
    from stintoryx.ui.event_bridge import QtEventBridge
    from stintoryx.ui.widgets.chat import ChatWidget
    bus = EventBus()
    return ChatWidget(AppState(_event_bus=bus), QtEventBridge(bus))


# ------------------------------------------------------------------------------- secondary defects
def test_changing_driver_clears_the_previous_drivers_texts(setups, tmp_path, qapp):
    view = _view(tmp_path)
    try:
        page = view._session
        _plan_on_page(page)
        page._status.setText('Guardado')
        page._ai_message = 'Respuesta anterior'
        assert _shown(page._plan) and _shown(page._parsed)
        page._driver.setText('Otro piloto')
        page.refresh_setup()
        assert (page.pending, _shown(page._plan), _shown(page._parsed), _shown(page._status)) == (None, '', '', '')
        assert page.options == [] and page._list.count() == 0 and page._ai_message is None
        page._driver.setText('Jon')
        page.refresh_setup()
        assert page.pending is not None and _shown(page._plan)        # the first driver's test was never lost
    finally:
        view.close()


def test_buttons_recover_when_a_cancelled_analysis_really_ends(setups, tmp_path, qapp):
    import threading
    view = _view(tmp_path)
    release = threading.Event()
    try:
        page = view._session
        _plan_on_page(page)
        page.ai_job = lambda *a, **k: lambda cancel, timeout: release.wait(10) and {}
        page._ai_avail = None
        page._notes.setText('Entra mejor')
        page.run_ai()
        assert page._btn_ai_cancel.isEnabled()
        page._ai_cancel()
        assert page._ai.busy and page._btn_ai_cancel.isEnabled()      # the engine has not stopped yet
        release.set()
        _wait(qapp, lambda: not page._ai.busy)
        assert not page._btn_ai_cancel.isEnabled() and page._btn_ai.isEnabled()
    finally:
        release.set()
        view.close()


def test_extreme_strategy_values_never_overflow():
    from stintoryx.ui.widgets.race_strategy_panel import RaceStrategyPanel, _duration
    from stintoryx.ui.widgets.race_strategy_presenter import format_race_time
    assert _duration(1e308 * 10) == '—' and _duration(math.nan) == '—' and _duration(3725) == '1:02:05'
    with pytest.raises(ValueError):
        format_race_time(1e308)
    assert format_race_time(65.25) == '1:05.2'
    lost = lambda lap, excess: RaceStrategyPanel._lost_laps(SimpleNamespace(_sim_lap_s=lambda: lap),
                                                            SimpleNamespace(duration_excess_s=excess))
    assert lost(5e-324, 10.0) == 0 and lost(math.nan, 10.0) == 0 and lost(0.0, 10.0) == 0 and lost(100.0, 250.0) == 3


def _direct_windows(d, v):
    n = len(d)
    return ([min(v[j] for j in range(n) if abs(d[j] - d[i]) <= 120) for i in range(n)],
            [max((v[j] for j in range(n) if d[i] - 600 <= d[j] < d[i]), default=None) for i in range(n)])


@pytest.mark.parametrize('seed', range(6))
def test_sliding_windows_match_the_direct_scan(seed):
    rng = random.Random(seed)
    d, here = [], 0.0
    for _ in range(700):
        here += rng.choice((0.0, 0.5, 3.0, 40.0, 120.0, 600.0))        # repeated points and exact window edges
        d.append(here)
    v = [rng.uniform(10, 90) for _ in d]
    assert coach._speed_windows(d, v) == _direct_windows(d, v)
    shuffled = d[:]
    rng.shuffle(shuffled)
    assert coach._speed_windows(shuffled, v) == _direct_windows(shuffled, v)


def test_corners_of_a_long_lap_at_50_hz_take_a_fraction_of_the_old_time():
    apexes, samples, dist, clock = [800.0 + 450 * k for k in range(28)], [], 0.0, 0.0
    while dist < 13600:
        near = min(abs(dist - x) for x in apexes)
        speed = 25 + min(near, 225) / 225 * 55
        row = [0.0] * 12
        row[coach.T], row[coach.D], row[coach.V] = clock, dist, speed
        row[coach.A] = 1.0 if near > 100 else .3
        samples.append(row)
        clock += .02
        dist += speed * .02
    start = time.perf_counter()
    corners = coach.find_corners(samples)
    assert len(samples) > 9000 and len(corners) == 28 and time.perf_counter() - start < 3

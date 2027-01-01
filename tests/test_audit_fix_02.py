"""AUDIT-FIX-02: regressions of the defects confirmed on 10ab787 by the second round of audits. Synthetic data only:
no test opens LMU, and every process that starts NEXO's windows proves its isolation first."""
import json
import math
import os
import random
import subprocess
import sys
import threading
import time
import warnings
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx import live
from stintoryx.engineering import race_engineer_coach as coach
from stintoryx.engineering import race_engineer_session as ses
from stintoryx.live.hub import MAX_LAPS, LiveHub
from stintoryx.setups.race_engineer import read_trials
from tests.test_audit_fix import _plan_on_page, _planned, _shown, _view, _wait, qapp, setups  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def _page(setups, log, tmp_path):
    from stintoryx.ui.widgets.race_session_panel import RaceSessionPanel
    return RaceSessionPanel(lambda: (setups[0], None), lambda *_: None, SimpleNamespace(profile=coach.validate_profile({})),
                            log_path=log, journal_path=tmp_path / 'trials.json')


def _job(release):
    def factory(bind, ctx, report, **_):
        def job(cancel, timeout):
            release.wait(10)
            return {'status': 'DIAGNOSED', 'summary': [], 'fallback': False,
                    'runtime': {'origin': 'SCRIPTED_TEST', 'elapsed_ms': 1, 'cleanup_confirmed': True}}
        return job
    return factory


# ------------------------------------------------------------------ 1. driver, mode, session and setup identity
def test_a_new_driver_never_inherits_the_previous_drivers_drafts(setups, tmp_path, qapp):
    view = _view(tmp_path)
    try:
        page = view._session
        _plan_on_page(page)
        page._conditions.setText('lluvia')
        page._notes.setText('nota de Jon')
        page._verdict.setCurrentIndex(2)
        page._decision.setCurrentIndex(1)
        page._applied.setCurrentIndex(1)
        page._feel.setPlainText('Sobrevira en la salida')
        page._driver.setText('Ana')
        page.refresh_setup()
        assert (page._conditions.text(), page._notes.text(), page._feel.toPlainText()) == ('', '', '')
        assert (page._verdict.currentIndex(), page._decision.currentIndex(), page._applied.currentIndex()) == (0, 0, 0)
        assert page.pending is None and page.options == []
    finally:
        view.close()


def test_an_interpretation_started_in_demo_never_reaches_the_real_memory(setups, tmp_path, qapp):
    view = _view(tmp_path)
    release = threading.Event()
    try:
        page = view._session
        page.ai_job, page._ai_avail = _job(release), None
        page._demo.setChecked(True)
        page._feel.setPlainText('Subvira en la entrada')
        page.run_ai_feel()
        assert page._ai.busy
        page._demo.setChecked(False)                       # back to the real memory while the engine works
        release.set()
        _wait(qapp, lambda: not page._ai.busy)
        assert page._feel_ai is None
        page._feel.setPlainText('Subvira en la entrada')
        page.interpret()
        page.plan_test()
        assert page.pending is not None and not page.pending.get('demo')
        record = next(s for s in ses.load_log(page._log_path)[0]['sessions'] if s['id'] == page.pending['id'])
        assert not record.get('ai')
    finally:
        release.set()
        view.close()


def test_the_core_refuses_an_attachment_made_in_the_other_mode(setups, tmp_path):
    from tests.test_audit_fix import _attachment
    a = setups[0]
    record, log, _ = _planned(a, tmp_path)
    att = dict(_attachment(ses.context('Jon', a), a, record), mode='demo')
    with pytest.raises(ValueError, match='another'):
        ses.attach_ai(record['id'], att, log)
    ses.attach_ai(record['id'], dict(att, mode='real'), log)


def test_a_result_is_never_recorded_while_another_base_is_selected(setups, tmp_path, qapp):
    view = _view(tmp_path)
    try:
        page = view._session
        _plan_on_page(page)
        planned = page.pending['id']
        view.load_setup(tmp_path / 'other.svm')
        assert page._setup().digest != page.pending['setup']['digest']
        page._notes.setText('mejor')
        page.record_result()
        assert not (tmp_path / 'journal.json').exists() or not read_trials(tmp_path / 'journal.json')
        record = next(s for s in ses.load_log(page._log_path)[0]['sessions'] if s['id'] == planned)
        assert record.get('result') is None and page._notes.text() == 'mejor'
        assert page._status.text() == ses_text('ses.base_changed')
        assert not page._btn_result.isEnabled()
    finally:
        view.close()


def ses_text(key):
    from stintoryx.ui.widgets.race_coach_texts import text
    return text(key)


# ------------------------------------------------------------------ 2. journal retries keep the exact content
def _retry(record, log, journal, monkeypatch, first, second):
    with monkeypatch.context() as patch:
        patch.setattr(ses, '_update', lambda path, change: (_ for _ in ()).throw(OSError('synthetic')))
        with pytest.raises(OSError):
            ses.record_result(record['id'], *first, log, journal)
    return ses.record_result(record['id'], *second, log, journal)


@pytest.mark.parametrize('notes', ['x' * 999 + ':', 'prueba:', ': empieza', ''])
def test_a_retry_keeps_the_exact_notes(setups, tmp_path, monkeypatch, notes):
    record, log, journal = _planned(setups[0], tmp_path)
    done = _retry(record, log, journal, monkeypatch, ('worse', 'revert', notes), ('worse', 'revert', notes))
    row = read_trials(journal)[0]
    assert done['result']['notes'] == notes and row['notes'] == notes and row['verdict'] == 'worse'
    assert ses.load_log(log)[0]['sessions'][0]['result']['notes'] == notes and 'conflict' not in done['result']


def test_a_retry_with_other_content_reports_the_conflict_and_loses_nothing(setups, tmp_path, monkeypatch):
    record, log, journal = _planned(setups[0], tmp_path)
    done = _retry(record, log, journal, monkeypatch, ('worse', 'revert', 'peor en C3'), ('better', 'keep', 'otra nota'))
    stored = ses.load_log(log)[0]['sessions'][0]['result']
    assert (stored['verdict'], stored['decision'], stored['notes']) == ('worse', 'revert', 'peor en C3')
    assert stored['conflict'] == {'verdict': 'better', 'decision': 'keep', 'notes': 'otra nota', 'applied': None,
                                  'measured': None}
    assert done['result'] == stored and len(read_trials(journal)) == 1


def test_the_page_shows_the_evaluation_that_was_saved(setups, tmp_path, qapp, monkeypatch):
    view = _view(tmp_path)
    try:
        page = view._session
        _plan_on_page(page)
        saved_eval = {'status': 'not_measured', 'reason': 'first'}
        page.evaluation = lambda: saved_eval
        real_update = ses._update
        monkeypatch.setattr(ses, '_update', lambda path, change: (_ for _ in ()).throw(OSError('synthetic')))
        page.record_result()
        monkeypatch.setattr(ses, '_update', real_update)
        page.evaluation = lambda: {'status': 'not_measured', 'reason': 'second'}
        shown = []
        page._measured_text = lambda m: shown.append(m) or 'M'
        page.record_result()
        assert shown == [saved_eval]
        assert ses_text('ses.result_conflict') in page._status.text()
    finally:
        view.close()


def test_pytest_itself_cannot_write_into_the_real_folders():
    target = ROOT / 'data' / '__audit_fix_02_never_created__' / 'probe.json'
    from tests import isolation
    with pytest.raises(PermissionError):
        open(target, 'w')
    assert not target.parent.exists() and str(target) in isolation._BLOCKED
    isolation._BLOCKED.remove(str(target))            # expected here; any other refusal still fails its test


# ------------------------------------------------------------------ 5. nested history structures
def test_invalid_preferences_and_checks_never_stop_the_page(setups, tmp_path, qapp):
    good, *_ = _planned(setups[0], tmp_path)
    data = json.loads((tmp_path / 'sessions.json').read_text(encoding='utf-8'))
    broken = dict(good, id='bbbbbbbbbbbb', created='2099-01-01T00:00:00+00:00', plan=dict(good['plan'], checks=[{}]))
    data['sessions'].append(broken)
    ctx = ses.context('Jon', setups[0])
    data['track_prefs'] = {ses.track_key(ctx): True, 'jon|otro': {'kerbs': 7}, 'x': [1]}
    log = tmp_path / 'race_engineer_sessions.json'
    log.write_text(json.dumps(data), encoding='utf-8')
    before = log.read_bytes()
    assert ses.track_prefs(ses.load_log(log)[0], ctx) == {}
    page = _page(setups, log, tmp_path)
    assert page.pending['id'] == good['id'] and page._kerbs.currentData() == 'medium'
    assert log.read_bytes() == before


@pytest.mark.parametrize('field,value', [('changes', [{'key': 1, 'section': 'S', 'direction': 'up', 'raw': 'r',
                                                       'annotation': 'a'}]),
                                         ('ai', [None]), ('ai', 'texto'), ('answers', ['code text']),
                                         ('plan', {'laps': 'tres', 'package': False, 'checks': [], 'watch': []}),
                                         ('plan', {'laps': 3, 'package': False, 'checks': [{'code': 'x', 'corners': 'C3'}],
                                                   'watch': []}),
                                         ('result', {'verdict': 'worse', 'decision': 'revert', 'applied': 7})])
def test_records_with_wrong_nested_types_are_kept_but_not_used(setups, tmp_path, qapp, field, value):
    good, *_ = _planned(setups[0], tmp_path)
    data = json.loads((tmp_path / 'sessions.json').read_text(encoding='utf-8'))
    data['sessions'].append(dict(good, id='cccccccccccc', created='2099-01-01T00:00:00+00:00', **{field: value}))
    log = tmp_path / 'nested.json'
    log.write_text(json.dumps(data), encoding='utf-8')
    page = _page(setups, log, tmp_path)
    assert page.pending['id'] == good['id']
    page.refresh_setup()
    page.show_strategy()


# ------------------------------------------------------------------ 6. Strategy results that cannot be shown
@pytest.mark.parametrize('laps,lap_s', [('1', '2e307'), ('2', '1e307')])
def test_simulation_with_unrepresentable_times_is_a_controlled_error(laps, lap_s):
    from tests.test_race_strategy_presenter import SIM, example
    from stintoryx.ui.widgets.race_strategy_presenter import FormInputError, build_simulation, build_view
    raw = {**example(race_laps=laps, average_lap_seconds=lap_s, fuel_stint_budget_l='500'), **SIM}
    with pytest.raises(FormInputError) as exc:
        build_simulation(raw, build_view(raw))
    assert exc.value.code == 'result_out_of_range'


def test_the_panel_never_announces_a_simulation_it_cannot_show(qapp):
    from tests.test_race_strategy_presenter import SIM, example
    from stintoryx.ui.i18n import tr
    from stintoryx.ui.widgets.race_strategy_panel import RaceStrategyPanel
    import tempfile
    with tempfile.TemporaryDirectory() as temp:
        panel = RaceStrategyPanel(plans_path=Path(temp) / 'plans.json')
        for name, value in {**example(race_laps='1', average_lap_seconds='2e307', fuel_stint_budget_l='500')}.items():
            if name in panel._fields:
                panel._fields[name].setText(value)
        panel._ui_mode.setCurrentIndex(1)
        for name, value in SIM.items():
            if name in panel._sim_fields:
                panel._sim_fields[name].setText(value)
        panel.simulate()
        assert panel._simulation is None and panel._sim_status.text() == tr('race_strategy.result_out_of_range')
        panel.close()


# ------------------------------------------------------------------ 7. standings outside authorized states
def test_no_standings_row_while_the_source_is_in_conflict(monkeypatch):
    from tests.test_pit_wall import _panel, ingest
    panel, _ = _panel(monkeypatch, True)
    panel.source = 'game'
    car = {'place': 1, 'driver': 'J', 'car_class': 'Hyper', 'laps': 2, 'gap_leader_s': 0.0, 'last_s': 92.0,
           'in_pits': False, 'is_player': True}
    ingest(panel, {'type': 'status', 'state': 'CONFLICT', 'reason': 'two_players', 'capture_ns': 1, 'evidence': 'game'})
    ingest(panel, {'type': 'standings', 'capture_ns': 1, 'session_uid': 'u', 'cars': [car]})
    panel._standings_dirty = True
    panel._render()
    assert panel._table.rowCount() == 0
    panel._my_class.setChecked(True)
    panel._my_class.setChecked(False)
    assert panel._table.rowCount() == 0
    ingest(panel, {'type': 'status', 'state': 'LIVE', 'reason': '', 'capture_ns': 2, 'evidence': 'game'})
    panel._standings_dirty = True
    panel._render()
    assert panel._table.rowCount() == 1                       # an authorized state shows it again
    panel.stop()


# ------------------------------------------------------------------ 8. LiveHub and radio contracts
def _rival(laps, last):
    return {'slot': 2, 'laps': laps, 'last_s': last, 'in_pits': False, 'place': 2, 'car_class': 'H', 'is_player': False}


def test_a_rival_lap_time_arriving_before_or_after_its_lap_counter_is_kept():
    hub = LiveHub()
    hub._track_rivals([_rival(3, 90.0)], 0)
    hub._track_rivals([_rival(4, 90.0)], 1)                 # the counter first...
    hub._track_rivals([_rival(4, 91.5)], 2)                 # ...the time on the next standings
    hub._track_rivals([_rival(4, 93.2)], 3)                 # the time first...
    hub._track_rivals([_rival(5, 93.2)], 4)                 # ...the counter after it
    hub._track_rivals([_rival(6, 94.0)], 5)                 # both together
    assert hub._rival[2]['times'] == [91.5, 93.2, 94.0]


def test_strategy_pace_follows_new_laps_beyond_the_lap_cap(monkeypatch):
    import stintoryx.strategy.race_strategy_telemetry as telemetry
    calls = []
    monkeypatch.setattr(telemetry, 'pace_from_session',
                        lambda session: calls.append(len(session.laps)) or SimpleNamespace(status='need', lap_times=[]))
    hub = LiveHub()
    hub.session_uid = 'u'
    lap = lambda n: {'lap_uid': f'u:{n}', 'lap_number': n, 'lap_time_s': 100.0 + n % 3}
    hub.laps = [lap(n) for n in range(1, MAX_LAPS + 1)]
    hub.live_strategy()
    hub.ingest({'type': 'event', 'event': 'LAP_COMPLETED', 'lap': lap(MAX_LAPS + 1), 'session_uid': 'u',
                'contract': live.CONTRACT})
    assert len(hub.laps) == MAX_LAPS
    hub.live_strategy()
    assert calls == [MAX_LAPS, MAX_LAPS]


def _radio_hub():
    hub = LiveHub()
    hub.ingest({'type': 'frame', 'frame': {'lap': 5, 'speed_mps': 50.0}, 'session_uid': 'u', 'capture_ns': 1,
                'contract': live.CONTRACT})
    hub.ingest({'type': 'status', 'state': 'LIVE', 'contract': live.CONTRACT})
    hub._strategy_messages = lambda: [('stop_window', 'P1', 'Ventana abierta', 'Window open')]
    return hub


def test_a_p1_held_by_heavy_braking_is_not_spent_until_shown():
    hub = _radio_hub()
    for t in range(8):                                        # longer than its 5 s TTL
        assert not hub.radio_frame(100.0 + t, 'heavy').messages
    frame = hub.radio_frame(108.5, False)
    assert [m.code for m in frame.messages] == ['stop_window']
    assert all(108.5 - m.issued_at_s < m.ttl_s for m in frame.messages)     # a fresh notice, never an expired one
    hub.radio_delivered(frame.messages[0].event_id)
    assert not hub.radio_frame(109.0, False).messages         # delivered once in this stint
    assert not hub.radio_frame(140.0, False).messages


def test_the_panel_marks_a_notice_delivered_only_when_it_is_shown(monkeypatch):
    from tests.test_pit_wall import _panel
    panel, _ = _panel(monkeypatch, True)
    panel.hub = _radio_hub()
    seen = []
    panel.hub.radio_delivered = lambda event_id: seen.append(event_id)
    panel._radio_tick(100.0)
    assert seen and seen[0].endswith(':stop_window')
    panel.stop()


# ------------------------------------------------------------------ 9. find_corners with one distance step back
def test_one_backward_distance_does_not_bring_back_the_quadratic_scan():
    samples, dist, clock = [], 0.0, 0.0
    apexes = [600.0 + 480 * k for k in range(27)]
    while len(samples) < 21000:
        near = min(abs(dist - x) for x in apexes)
        speed = 25 + min(near, 225) / 225 * 30
        row = [0.0] * 12
        row[coach.T], row[coach.D], row[coach.V] = clock, dist, speed
        row[coach.A] = 1.0 if near > 100 else .3
        samples.append(row)
        clock += .02
        dist += speed * .02
    samples[10500][coach.D] -= 5.0                            # one sample goes back
    start = time.perf_counter()
    coach.find_corners(samples)
    assert time.perf_counter() - start < 3


@pytest.mark.parametrize('seed', range(4))
def test_unordered_distances_keep_the_exact_previous_result(seed):
    from tests.test_audit_fix import _direct_windows
    rng = random.Random(seed)
    d = [rng.choice((0.0, 50.0, 120.0, 600.0)) + rng.uniform(0, 3000) for _ in range(500)]
    d[100:110] = [d[99]] * 10                                 # ties
    v = [rng.uniform(10, 90) for _ in d]
    assert coach._speed_windows(d, v) == _direct_windows(d, v)


# ------------------------------------------------------------------ 10. small items
def test_light_reads_are_skipped_without_duckdb(tmp_path):
    code = ("import sys; sys.modules['duckdb'] = None; import pytest; "
            "sys.exit(pytest.main(['-q', '-p', 'no:cacheprovider', 'tests/test_light_reads.py']))")
    done = subprocess.run([sys.executable, '-B', '-c', code], cwd=ROOT, capture_output=True, timeout=120,
                          creationflags=NO_WINDOW)
    assert done.returncode in (0, 5) and b'1 skipped' in done.stdout and b'rror' not in done.stdout,         (done.stdout + done.stderr)[-2000:]                # 5: nothing left to run once the module is skipped


def test_the_distance_reason_is_translated():
    from stintoryx.ui.i18n import tr
    key = 'race_driving.detail.distance_invalid_values'
    assert tr(key) != key

"""RACE-DATA-01: verifiable race <-> recording links, chronology, sittings of a resumed race, race analysis and the
«Reconstrucción» sub-tab. SYNTHETIC results and catalogue sessions (tmp_path); the real-data run is the demonstration."""
import os
from datetime import datetime, timezone
from pathlib import Path

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.sessions import race_analysis as ra
from stintoryx.sessions import race_link as rl
from stintoryx.sessions import race_story as rs
from tests.test_race_analysis import _linked_session, _with_session_utc, race_xml

UTC = 1795031180


def _race(tmp_path, name='r.xml', **kw):
    return ra.analyze(_with_session_utc(race_xml(tmp_path / name, **kw)), 'Race')


def _link(a, session):
    return rl.link(rl.race_facts(a), rl.recording_facts(session))


# ------------------------------------------------------------------------------------------ links
def test_a_recording_with_the_same_laps_at_the_same_session_moments_is_confirmed(tmp_path):
    a = _race(tmp_path)
    x = _link(a, _linked_session(a))
    assert x['status'] == 'confirmed' and x['offset'] == 1 and x['matched'] == x['overlap'] >= 3
    assert x['clock_s'] == pytest.approx(0.05, abs=1e-3) and x['time'] == 'ok'
    assert dict((c[0], c[1]) for c in x['checks'])['driver'] == 'unknown'          # LMU writes no driver


@pytest.mark.parametrize('change, reason', [
    (lambda s: setattr(s, 'car_name', 'Another #9:WEC'), 'entry'),
    (lambda s: setattr(s, 'track_layout', 'Fuji Short'), 'layout'),
    (lambda s: s.raw_metadata.update(RecordingTime='2027-01-01T10_00_00Z'), 'time'),   # after the session ended
])
def test_one_contradicting_identity_or_time_makes_it_incompatible(tmp_path, change, reason):
    a = _race(tmp_path)
    s = _linked_session(a)
    change(s)
    x = _link(a, s)
    assert x['status'] == 'incompatible' and reason in x['reasons'] and x['laps'] == {}


def test_the_same_session_moment_with_another_lap_time_is_a_contradiction(tmp_path):
    a = _race(tmp_path)
    x = _link(a, _linked_session(a, shift_t=0.5))
    assert x['status'] == 'incompatible' and 'lap_times' in x['reasons']


def test_the_lap_time_tolerance_keeps_its_inclusive_bound(tmp_path):
    a = _race(tmp_path)
    x = _link(a, _linked_session(a, shift_t=0.002))                  # 128.002 - 128.000 style float residue
    assert x['status'] == 'confirmed'


def test_missing_evidence_is_insufficient_or_probable_never_confirmed(tmp_path):
    a = _race(tmp_path)
    no_laps = _linked_session(a)
    no_laps.laps = []
    assert _link(a, no_laps)['status'] == 'insufficient'
    few = _linked_session(a)
    few.laps = few.laps[:2]
    x = _link(a, few)
    assert x['status'] == 'probable' and 'few_laps' in x['reasons']
    file_only = ra.analyze(race_xml(tmp_path / 'f.xml'), 'Race')       # only the FILE's DateTime: not the session's
    y = _link(file_only, _linked_session(file_only))
    assert y['status'] == 'probable' and 'no_session_utc' in y['reasons'] and y['time'] == 'unknown'


def test_a_recording_of_an_earlier_sitting_is_confirmed_only_by_lap_times_and_session_clock(tmp_path):
    a = _race(tmp_path)
    earlier = _linked_session(a, utc_after=-3 * 86400)                # made three days before this result's sitting
    x = _link(a, earlier)
    assert x['status'] == 'confirmed' and x['time'] == 'earlier_sitting'
    unrelated = _linked_session(a, utc_after=-3 * 86400, shift_t=0.5)
    assert _link(a, unrelated)['status'] == 'incompatible'


def test_two_recordings_claiming_the_same_laps_are_ambiguous(tmp_path):
    a = _race(tmp_path)
    one, two = _linked_session(a, path='X:/a.duckdb'), _linked_session(a, path='X:/b.duckdb')
    links = rl.link_all(rl.race_facts(a), [one, two])
    assert [x['status'] for x in links] == ['probable', 'probable'] and all('ambiguous' in x['reasons'] for x in links)


def test_repeated_lap_times_cannot_shift_the_numbering(tmp_path):
    """The review's counterexample: identical lap times would fit two numberings; the session clock pins one."""
    a = _race(tmp_path)
    s = _linked_session(a)
    for lap in s.laps:
        lap.recorded_lap_time_s = 91.0
    for l in a['laps']:
        l['time_s'] = 91.0
    x = _link(a, s)
    assert x['status'] == 'confirmed' and all(xml == n + 1 for n, xml in x['laps'].items())


def test_the_chronology_keeps_xml_and_recording_apart_and_fills_nothing(tmp_path):
    a = _race(tmp_path)
    s = _linked_session(a)
    s.laps = s.laps[:4]                                               # the recording covers laps 2..5 only
    tl = rl.timeline(a, rl.link_all(rl.race_facts(a), [s]))
    assert tl['laps'] == len(a['laps']) and tl['covered'] == 4
    row = next(r for r in tl['rows'] if r['lap'] == 2)
    assert row['tel']['n'] == 1 and row['tel']['matched'] and row['xml']['time_s'] == a['laps'][1]['time_s']
    assert next(r for r in tl['rows'] if r['lap'] == 8)['tel'] is None


# ------------------------------------------------------------------------------------------ resumed races
def test_result_files_of_one_resumed_race_are_one_chain_with_its_sittings():
    first = {(n, 90.0 + n / 100) for n in range(1, 31)}               # sitting 1: laps 1-30
    second = first | {(n, 90.0 + n / 100) for n in range(31, 61)}     # sitting 2 repeats them and adds 31-60
    reloaded = first | {(n, 91.0 + n / 100) for n in range(31, 41)}   # a reload of the lap-30 save, laps redriven
    other = {(n, 80.0 + n / 100) for n in range(1, 20)}
    groups = rl.chains({'a': first, 'b': second, 'c': reloaded, 'x': other})
    assert sorted(map(sorted, groups)) == [['a', 'b', 'c'], ['x']] and next(g for g in groups if 'b' in g)[0] == 'b'
    rows = rl.sittings([{'key': 'a', 'start_utc': 1, 'signature': first}, {'key': 'b', 'start_utc': 2, 'signature': second},
                        {'key': 'c', 'start_utc': 3, 'signature': reloaded}])
    assert [(r['carried'], r['new'], r['replaced']) for r in rows] == [(0, 30, 0), (30, 30, 0), (30, 0, 10)]


def test_competition_learning_counts_a_resumed_race_once():
    from stintoryx.strategy import competition as comp
    base = {'session': 'Race', 'laps': 40, 'finished': False, 'stints': [20], 'stop_loss_s': 80.0,
            'trend_s_per_lap': -0.01, 'fuel_per_lap_pct': 1.6, 've_per_lap_pct': 2.4}
    sig = [[n, 92.0 + n / 1000] for n in range(1, 41)]
    a = dict(base, file='a', start_utc=1, median_lap_s=92.9, signature=sig[:30], laps=30)
    b = dict(base, file='b', start_utc=2, median_lap_s=92.9, signature=sig)
    other = dict(base, file='c', start_utc=3, median_lap_s=93.5, signature=[[n, 95.0 + n / 1000] for n in range(1, 41)])
    p = comp.patterns([a, b, other])
    assert p['races'] == 2 and p['files'] == 3


# ------------------------------------------------------------------------------------------ analysis
def _analysis_with(times, stints):
    laps = [{'lap': n, 'time_s': t, 'pit': False, 'out': False} for n, t in enumerate(times, 1)]
    return {'laps': laps, 'stints': stints, 'stops': [], 'events': [], 'summary': {'finish': 'Finished Normally'}}


def test_rolling_pace_restarts_at_every_stint():
    a = _analysis_with([95.0] + [90.0] * 9 + [93.0] * 10,
                       [{'n': 1, 'first': 1, 'last': 10, 'laps': 10}, {'n': 2, 'first': 11, 'last': 20, 'laps': 10}])
    pts = dict(rs.rolling(a))
    assert pts[6] == 90.0 and 11 not in pts and 14 not in pts and pts[15] == 93.0   # never a 90/93 mix


def test_a_millisecond_spread_never_makes_a_slow_lap_and_short_stints_show_no_change():
    a = _analysis_with([95.0] + [90.000] * 6 + [90.001, 90.002],
                       [{'n': 1, 'first': 1, 'last': 9, 'laps': 9}])
    assert rs.slow_laps(a) == []
    row = rs.stints(a)[0]
    assert row['change'] is None and row['compatible']                 # 8 green laps: no two disjoint windows of 5


def test_conditions_need_eight_laps_and_stay_a_correlation():
    a = _analysis_with([95.0] + [90.0 + k / 10 for k in range(10)], [{'n': 1, 'first': 1, 'last': 11, 'laps': 11}])
    few = rs.conditions(a, {2: 30.0, 3: 31.0})
    assert few['temp_rho'] is None and few['n'] == 2
    c = rs.conditions(a, {n: 30.0 + n for n in range(2, 12)})
    assert c['n'] == 10 and c['temp_rho'] == 1.0 and c['order_rho'] == 1.0   # confounded: both follow the lap order


# ------------------------------------------------------------------------------------------ interface
@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _panel(tmp_path, a, sessions):
    from stintoryx.ui.widgets.race_analysis_panel import RaceAnalysisPanel
    panel = RaceAnalysisPanel(results_dir=tmp_path, log_folder=tmp_path / 'no_logs')
    panel.catalog_sessions = lambda: sessions
    panel.show_analysis(a)
    return panel


def test_the_reconstruction_tab_shows_links_chronology_and_labelled_analysis(tmp_path, qapp):
    from stintoryx.ui.widgets.race_story_texts import text
    a = _race(tmp_path, laps=12, stop_lap=6)
    good, twin = _linked_session(a), _linked_session(a, path='X:/rec/twin.duckdb', shift_t=0.5)
    panel = _panel(tmp_path, a, [good, twin])
    story = panel.story
    try:
        assert [story._links.item(r, 1).text() for r in range(2)] == [text('st.confirmed'), text('st.incompatible')]
        assert story._rows.rowCount() == len(a['laps']) and 'CALCULADO' in story._text.text()
        assert panel._matches == [good.file_path]                         # the Engineer gets confirmed ones only
        lab, comp_, ab = [], [], []
        story.lab_requested.connect(lab.append)
        story.competition_requested.connect(lambda: comp_.append(True))
        story.ab_requested.connect(lambda x, y: ab.append((x, y)))
        assert story.open_lab() == 'sha' and lab == ['sha']
        story._btn_comp.click()
        assert comp_
        uids = story.compare_fast_slow()
        assert uids and ab == [uids] and uids[0] != uids[1]
    finally:
        panel.stop()
        panel.close()


def test_without_a_confirmed_link_the_telemetry_stays_not_verified(tmp_path, qapp):
    from stintoryx.ui.widgets.race_story_texts import text
    a = _race(tmp_path)
    panel = _panel(tmp_path, a, [_linked_session(a, shift_t=0.5)])
    try:
        assert panel._matches == [] and panel.story._cover.text() == text('none')
        assert not panel.story._btn_detail.isEnabled() and panel.story.compare_fast_slow() is None
    finally:
        panel.stop()
        panel.close()


def test_the_telemetry_detail_adds_track_temperature_to_the_confirmed_laps(tmp_path, qapp):
    a = _race(tmp_path, laps=14, stop_lap=0)
    good = _linked_session(a)
    panel = _panel(tmp_path, a, [good])
    story = panel.story
    try:
        story._stint.start = lambda *a_, **k: 1
        assert story.read_detail()
        laps = [{'lap_uid': l.lap_uid[len('sha:'):], 'pit': False,
                 'channels': {'Track Temperature': {'values': [{'avg': 30.0 + k / 4}]}}} for k, l in enumerate(good.laps)]
        story._on_detail(1, [{'type': 'result', 'result': {'file_sha256': 'sha', 'laps': laps}}])
        assert len(story.track_c) >= 10 and story.story['conditions']['n'] >= 8
        assert 'CORRELACIÓN' in story._text.text() or 'CORRELATION' in story._text.text()
        long_ = _linked_session(a)
        long_.gps_duration_s = 30 * 3600.0
        story.set_analysis(a, [long_])
        assert not story.read_detail()                                    # a 30 h recording is not read from here
    finally:
        panel.stop()
        panel.close()


def test_a_late_detail_answer_for_another_race_is_dropped(tmp_path, qapp):
    a = _race(tmp_path)
    panel = _panel(tmp_path, a, [_linked_session(a)])
    story = panel.story
    try:
        story._stint.start = lambda *a_, **k: 1
        story.read_detail()
        story.set_analysis(a, [])                                         # another race on screen meanwhile
        assert story._on_detail(1, [{'type': 'result', 'result': {'file_sha256': 'sha', 'laps': []}}]) is None
    finally:
        panel.stop()
        panel.close()


def test_sittings_are_rebuilt_from_the_other_lmu_results(tmp_path, qapp):
    import time
    a = _race(tmp_path, name='long.xml', laps=12, stop_lap=6)
    short = _with_session_utc(race_xml(tmp_path / 'short.xml', laps=8, stop_lap=6), utc=UTC - 86400)
    panel = _panel(tmp_path, a, [])
    story = panel.story
    try:
        row = {'source': 'lmu', 'session': 'Race', 'car': a['race']['vehicle'], 'track': a['race']['track']}
        panel.races = [dict(row, path=str(tmp_path / 'long.xml')), dict(row, path=str(short))]
        assert story.rebuild_sittings()
        end = time.monotonic() + 60
        while story.sittings is None and time.monotonic() < end:
            qapp.processEvents()
            time.sleep(0.02)
        assert [s['key'] for s in story.sittings] == ['short.xml', 'long.xml']
        assert story.sittings[1]['carried'] >= 3 and 'Tandas' in story._text.text() or 'Sittings' in story._text.text()
    finally:
        panel.stop()
        panel.close()


@pytest.mark.parametrize('size', [(2560, 1440), (3840, 2160)])
def test_the_reconstruction_tab_fits_at_1440p_and_4k(tmp_path, qapp, size):
    a = _race(tmp_path, laps=12, stop_lap=6)
    panel = _panel(tmp_path, a, [_linked_session(a)])
    try:
        panel.resize(*size)
        panel.show()
        panel._tabs.setCurrentWidget(panel._tabs.widget(panel._tabs.count() - 1))
        qapp.processEvents()
        assert panel.height() <= size[1] and panel.story.minimumSizeHint().width() <= 1800
        for b in (panel.story._btn_detail, panel.story._btn_ab, panel.story._btn_lab):
            assert b.isVisible() and b.width() >= b.minimumSizeHint().width()
    finally:
        panel.stop()
        panel.close()


# ------------------------------------------------------------------------------------------ final review (Codex)
def test_a_cut_segment_at_the_same_moment_is_context_never_a_lap_to_open(tmp_path):
    """H1: navigation and coverage only through laps whose LMU time agrees AND that D1 verified complete."""
    a = _race(tmp_path)
    s = _linked_session(a)
    cut = next(l for l in s.laps if l.lap_number == 2)                 # recording lap 2 (XML lap 3) is a cut segment
    cut.complete_lap_verified = False
    x = _link(a, s)
    assert x['status'] == 'confirmed' and 2 not in x['laps'] and x['context'][2] == 3
    tl = rl.timeline(a, rl.link_all(rl.race_facts(a), [s]))
    row = next(r for r in tl['rows'] if r['lap'] == 3)
    assert row['tel'] and not row['tel']['matched'] and tl['covered'] == len(s.laps) - 1


def test_a_last_stint_that_ended_in_the_pits_is_complete(tmp_path):
    """M8: an unfinished race whose last stint ended with a pit entry still has a complete, comparable stint."""
    a = _analysis_with([95.0] + [90.0] * 9, [{'n': 1, 'first': 1, 'last': 10, 'laps': 10}])
    a['summary']['finish'] = 'DNF'
    assert not rs.stints(a)[0]['complete']
    a['laps'][-1]['pit'] = True
    assert rs.stints(a)[0]['complete'] and rs.stints(a)[0]['compatible']


def test_switching_race_clears_the_reconstruction_and_its_reads(tmp_path, qapp):
    """H2: a race that cannot be shown leaves no evidence of the previous one."""
    a = _race(tmp_path)
    panel = _panel(tmp_path, a, [_linked_session(a)])
    story = panel.story
    try:
        story._stint.start = lambda *a_, **k: 1
        assert story.read_detail()
        panel._clear_detail('x')
        assert story.links == [] and story.timeline is None and story.tel_of(3) is None
        assert story._on_detail(1, [{'type': 'result', 'result': {'file_sha256': 'sha', 'laps': []}}]) is None
    finally:
        panel.stop()
        panel.close()


def test_a_catalogue_change_links_the_race_on_screen_again(tmp_path, qapp):
    """H3: a removed recording stops being navigable; an added one becomes navigable."""
    a = _race(tmp_path)
    sessions = [_linked_session(a)]
    panel = _panel(tmp_path, a, sessions)
    try:
        panel._select_lap(3)
        assert panel._btn_tel.isEnabled()
        sessions.clear()
        panel.relink()
        assert panel._matches == [] and not panel._btn_tel.isEnabled() and panel.story.tel_of(3) is None
        sessions.append(_linked_session(a))
        panel.relink()
        assert panel._matches and panel._btn_tel.isEnabled()
    finally:
        panel.stop()
        panel.close()


def test_selecting_a_chronology_row_selects_that_lap(tmp_path, qapp):
    """M5: the chronology drives Telemetry's lap."""
    a = _race(tmp_path)
    panel = _panel(tmp_path, a, [_linked_session(a)])
    try:
        panel.story._rows.selectRow(3)                                    # XML lap 4
        assert panel._event['lap'] == 4 and panel._btn_tel.isEnabled()
    finally:
        panel.stop()
        panel.close()


def test_fast_and_slow_come_from_the_laps_that_have_telemetry(tmp_path, qapp):
    """M7: the fastest/slowest green laps WITH an agreeing, verified recording lap, not the race's global extremes."""
    a = _race(tmp_path, laps=12, stop_lap=0)
    s = _linked_session(a)
    s.laps = s.laps[2:6]                                                  # XML laps 4..7 only
    panel = _panel(tmp_path, a, [s])
    try:
        uids = panel.story.compare_fast_slow()
        covered = {r['tel']['uid']: r['xml']['time_s'] for r in panel.story.timeline['rows'] if r['tel']}
        assert uids and set(uids) <= set(covered) and covered[uids[0]] <= covered[uids[1]]
        assert covered[uids[0]] == min(covered.values()) and covered[uids[1]] == max(covered.values())
    finally:
        panel.stop()
        panel.close()


def test_the_lab_says_when_the_recording_is_not_in_the_coach_index(tmp_path, qapp):
    """M6: an explicit status instead of a silent no-op."""
    from tests.test_competition_center import _view
    from stintoryx.ui.widgets.race_story_texts import text
    view = _view(tmp_path)
    try:
        assert view._open_race_lab('0' * 64) is False
        assert view._session_panel.analysis_panel.story._status.text() == text('lab_none')
    finally:
        view.close()


def test_competition_deviations_count_one_review_per_resumed_race(tmp_path, qapp, monkeypatch):
    """H4: two sittings (result files) of one race give ONE prior-plan review, as the patterns count it."""
    from tests.test_competition_center import _view
    from stintoryx.strategy import competition as comp
    monkeypatch.setattr(comp, 'review_plan', lambda plan, slim: {'rows': []})
    view = _view(tmp_path)
    bar = view._competition
    try:
        e = bar.new_event()
        start = 1900000000
        bar.current = dict(e, race={'course': 'A', 'car': 'Ferrari 499P', 'track': 'Fuji Speedway'})
        sig = [[n, 92.0 + n / 1000] for n in range(1, 41)]
        refs = [{'file': f, 'session': 'Race', 'start_utc': start + k, 'course': 'A', 'car': 'Ferrari 499P',
                 'track': 'Fuji Speedway'} for k, f in enumerate(('s1.xml', 's2.xml'))]
        plans = [{'id': 'p', 'frozen_at': datetime.fromtimestamp(start - 3600, timezone.utc).isoformat()}]
        bar._mine = lambda: ([dict(e, race=r, plans=plans) for r in refs], None)
        item = {'summaries': [dict(refs[0], signature=sig[:30]), dict(refs[1], signature=sig)],
                'races': [{'race': dict(r), 'summary': {}, 'stops': [], 'stints': [], 'laps': [],
                           'strategy': {'lines': []}} for r in refs]}
        assert bar.learning_from(item)['events'] == 1
        item['summaries'][1]['signature'] = [[n, 95.0 + n / 1000] for n in range(1, 41)]   # two different races
        assert bar.learning_from(item)['events'] == 2
    finally:
        view.close()

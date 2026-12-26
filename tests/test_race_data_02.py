"""RACE-DATA-02: multi-recording race continuity, segment recovery, joint analysis, navigation and the Telemetry width.
SYNTHETIC data (tmp_path); the real-data run is the demonstration."""
import os

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_a_long_lap_label_never_sets_the_telemetry_header_width(qapp):
    """The lap selector sized the header after its longest label (real run: 642 px for a 51-character label) and pushed
    the window to 2721 px at 2560. Its minimum is now a fixed number of characters, whatever the labels."""
    from PySide6.QtWidgets import QComboBox
    from stintoryx.ui.widgets.race_telemetry import LAP_COMBO_CHARS, TelemetryPreview
    view = TelemetryPreview()
    try:
        c = view._lap_combo
        assert c.sizeAdjustPolicy() == QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        assert c.minimumContentsLength() == LAP_COMBO_CHARS
        before = c.minimumSizeHint().width()
        c.addItems(['Vuelta 1', 'Tramo 0 · parcial no verificado ' + 'x' * 400])
        assert c.minimumSizeHint().width() == before                     # the label never widens the header
    finally:
        view.close()


@pytest.mark.parametrize('margin, row1', [(-1, False), (40, True)])
def test_the_lap_selector_moves_to_its_own_row_when_row_one_does_not_fit(qapp, margin, row1):
    """Review finding: 2560 px at 125 % scaling leaves 2048 logical px, less than the ~2335 px row 1 needs in Spanish
    with the selector. The selector leaves row 1 exactly when row 1 would not fit the usable width."""
    from stintoryx.ui.widgets.race_telemetry import TelemetryPreview
    view = TelemetryPreview()
    try:
        view._lap_combo.addItems([f'Vuelta {n} · completa verificada (93.00 s · 4527 m)' for n in range(40)])
        view._selector_row.show()
        view.resize(3000, 900)
        view._usable_width = lambda: 10 ** 5
        view._fit_header()
        need = view._header.minimumSizeHint().width()               # row 1 with the selector
        view._usable_width = lambda: need + margin
        view._fit_header()
        assert (view._header._selector_container.indexOf(view._selector_row) >= 0) is row1
        assert view._header.minimumSizeHint().width() <= need + max(margin, 0)
        if not row1:
            assert view._header._selector_wrap.indexOf(view._selector_row) >= 0
            assert view._header.minimumSizeHint().width() < need - 300   # the selector no longer adds to row 1
    finally:
        view.close()


# ------------------------------------------------------------------------------------------ the whole race (core)
from datetime import datetime, timezone  # noqa: E402
from pathlib import Path  # noqa: E402

UTC0 = 1795031180


def _res(utc, laps, vehicle='Car #7:ELMS', file='r.xml', source='xml_session'):
    """A SYNTHETIC LMU result: laps = [(lap, LMU time, session-clock start)]."""
    rows = [{'lap': n, 'time_s': t, 'et_start': s, 'et': round(s + t, 4), 'pit': False, 'out': False, 'p': 1, 'cp': 1}
            for n, t, s in laps]
    return {'race': {'vehicle': vehicle, 'car': 'Model', 'car_class': 'LMP2', 'track': 'Algarve', 'course': 'Algarve',
                     'session': 'Race', 'start_utc': utc, 'start_source': source, 'file': file},
            'laps': rows, 'stints': [{'n': 1, 'first': rows[0]['lap'], 'last': rows[-1]['lap'], 'laps': len(rows),
                                      'trend_s_per_lap': None}], 'stops': [], 'events': [],
            'summary': {'finish': 'Finished Normally'}}


def _drive(first, count, start, base=95.0, step=0.01):
    out, et = [], start
    for n in range(first, first + count):
        t = round(base + n * step, 4)
        out.append((n, t, round(et, 4)))
        et += t
    return out


def _rec(path, sha, utc, laps, offset=0.05, verified=None):
    """A SYNTHETIC catalogue recording of the given result laps (recording lap n = XML lap - 1)."""
    from stintoryx.sessions.race_catalog import RealLapInfo, RealSessionInfo
    when = datetime.fromtimestamp(utc, timezone.utc)
    ls = [RealLapInfo(lap_number=n - 1, complete_lap_verified=verified is None or n in verified, duration_s=t,
                      distance_m=4600, start_m=0, end_m=4600, gps_start_s=s + offset, gps_end_s=s + t + offset,
                      verification_status='verified', lap_uid=f'{sha}:complete_lap:{n - 1}', recorded_lap_time_s=t,
                      time_source='lmu_lap_time') for n, t, s in laps]
    meta = {'RecordingTime': f'{when:%Y-%m-%dT%H_%M_%SZ}', 'CarName': 'Car #7:ELMS', 'CarClass': 'LMP2',
            'TrackName': 'Algarve', 'TrackLayout': 'Algarve', 'SessionType': 'Race'}
    return RealSessionInfo(session_id=path, file_path=path, file_name=path.split('/')[-1], file_size_bytes=1,
                           file_sha256=sha, circuit_id='Algarve', track_layout='Algarve', car_name='Car #7:ELMS',
                           car_class='LMP2', session_type='Race', session_date=meta['RecordingTime'],
                           gps_duration_s=3600.0, complete_lap_count=len(ls), partial_segment_count=0, laps=ls,
                           raw_metadata=meta)


def _resumed():
    """Sitting A: laps 1-10. Sitting B (a day later) reloads the lap-5 save: carries 1-5, drives 6-12 again."""
    a_laps = _drive(1, 10, 72.4)
    b_laps = a_laps[:5] + _drive(6, 7, a_laps[5][2], base=96.0)
    return {'a.xml': _res(UTC0, a_laps, file='a.xml'), 'b.xml': _res(UTC0 + 86400, b_laps, file='b.xml')}, a_laps, b_laps


def test_results_are_one_race_only_with_a_carried_prefix_on_the_same_session_clock():
    from stintoryx.telemetry import race_multi as rm
    an, a_laps, _b = _resumed()
    assert rm.same_race(an['a.xml'], an['b.xml'])
    moved = _res(UTC0, [(n, t, s + 30) for n, t, s in a_laps])               # same times, another session clock
    other = _res(UTC0, a_laps, vehicle='Another #9')
    gap = _res(UTC0, [x for x in a_laps if x[0] != 2] + [(2, 80.0, a_laps[1][2])])   # lap 2 differs: no prefix
    assert not rm.same_race(an['a.xml'], moved) and not rm.same_race(an['a.xml'], other)
    assert not rm.same_race(an['a.xml'], gap)
    assert rm.chain_of({**an, 'x.xml': other, 'm.xml': moved}, 'b.xml') == ['a.xml', 'b.xml']


def test_the_final_result_needs_every_session_utc_and_no_tie():
    from stintoryx.telemetry import race_multi as rm
    an, _a, _b = _resumed()
    assert rm.final_of(list(an.items())) == ('b.xml', None)
    tie = {'a.xml': an['a.xml'], 'b.xml': dict(an['b.xml'], race=dict(an['b.xml']['race'], start_utc=UTC0))}
    assert rm.final_of(list(tie.items())) == (None, 'tie')
    no_utc = {'a.xml': an['a.xml'], 'b.xml': dict(an['b.xml'], race=dict(an['b.xml']['race'], start_source='file'))}
    assert rm.final_of(list(no_utc.items())) == (None, 'no_session_utc')
    assert rm.reconstruct(no_utc, [])['rows'] == []                             # nothing is attributed


def test_two_sittings_and_two_recordings_rebuild_the_race_with_each_lap_origin():
    from stintoryx.telemetry import race_multi as rm
    an, a_laps, b_laps = _resumed()
    ra = _rec('X:/a.duckdb', 'shaA', UTC0 + 60, a_laps[1:9])                 # XML laps 2-9 of sitting A
    rb = _rec('X:/b.duckdb', 'shaB', UTC0 + 86400 + 60, b_laps[5:11])        # XML laps 6-11 of sitting B
    m = rm.reconstruct(an, [ra, rb])
    origin = {r['lap']: r['origin']['source'][0] if r['origin'] else None for r in m['rows']}
    assert m['final'] == 'b.xml'
    assert [origin[n] for n in range(1, 13)] == [None, 'shaA', 'shaA', 'shaA', 'shaA'] + ['shaB'] * 6 + [None]
    assert m['gaps'] == [(1, 1), (12, 12)] and m['covered'] == 10
    assert {s['id'][0]: s['role'] for s in m['sources']} == {'shaA': 'final', 'shaB': 'final'}
    replaced = {a['lap']: a['origin']['source'][0] if a['origin'] else None for a in m['replaced']}
    assert replaced == {6: 'shaA', 7: 'shaA', 8: 'shaA', 9: 'shaA', 10: None}  # A's attempts later driven again
    assert m['resumes'][0]['lap'] == 6 and m['resumes'][0]['rewind_s'] > 0     # the reload sent the clock back
    assert [o['kind'] for o in m['overlaps']] == ['redriven']
    assert m['redriven']['laps'] == 5 and m['redriven']['delta_s'] > 0          # laps 6-10; CALCULATED, no cause


def test_a_lap_driven_again_with_the_same_time_never_takes_the_first_attempts_telemetry():
    """Review finding: the same lap number and LMU time after a reload, at another session-clock start."""
    from stintoryx.telemetry import race_multi as rm
    an, a_laps, b_laps = _resumed()
    n7 = next(x for x in a_laps if x[0] == 7)
    b = [x if x[0] != 7 else (7, n7[1], x[2]) for x in b_laps]               # B's lap 7: A's time, B's own start
    an['b.xml'] = _res(UTC0 + 86400, b, file='b.xml')
    m = rm.reconstruct(an, [_rec('X:/a.duckdb', 'shaA', UTC0 + 60, a_laps[1:9])])
    assert next(r for r in m['rows'] if r['lap'] == 7)['origin'] is None


def test_a_lap_two_different_recordings_claim_is_ambiguous_and_only_that_lap():
    from stintoryx.telemetry import race_multi as rm
    an, a_laps, _b = _resumed()
    one = _rec('X:/one.duckdb', 'sha1', UTC0 + 60, a_laps[1:5])              # laps 2-5
    two = _rec('X:/two.duckdb', 'sha2', UTC0 + 70, a_laps[4:8])              # laps 5-8: lap 5 is claimed twice
    m = rm.reconstruct({'a.xml': an['a.xml']}, [one, two])
    rows = {r['lap']: r for r in m['rows']}
    assert rows[5]['origin'] is None and len(rows[5]['ambiguous']) == 2
    assert rows[2]['origin']['source'][0] == 'sha1' and rows[7]['origin']['source'][0] == 'sha2'
    assert any(o['kind'] == 'duplicate' for o in m['overlaps'])


def test_identical_copies_are_one_source_never_an_ambiguity():
    from stintoryx.telemetry import race_multi as rm
    an, a_laps, _b = _resumed()
    m = rm.reconstruct({'a.xml': an['a.xml']}, [_rec('X:/a.duckdb', 'same', UTC0 + 60, a_laps[1:9]),
                                                _rec('X:/copy/a.duckdb', 'same', UTC0 + 60, a_laps[1:9])])
    assert len(m['sources']) == 1 and m['sources'][0]['copies'] == ['X:/copy/a.duckdb'] and m['covered'] == 8


def test_a_cut_lap_is_never_counted_as_complete():
    from stintoryx.telemetry import race_multi as rm
    an, a_laps, _b = _resumed()
    m = rm.reconstruct({'a.xml': an['a.xml']}, [_rec('X:/a.duckdb', 'shaA', UTC0 + 60, a_laps[1:9],
                                                     verified={2, 3, 4, 6, 7, 8, 9})])
    assert next(r for r in m['rows'] if r['lap'] == 5)['origin'] is None


def _epoch(k, of, t_first, t_last, laps, offered=True, verified=True):
    session = None if laps is None else _rec('X:/r13.duckdb', 'copy', UTC0 + 86400 + 60, laps).to_dict()
    if session and not verified:
        for l in session['laps']:
            l['complete_lap_verified'] = False
    return {'segment': k, 'of': of, 't_first': t_first, 't_last': t_last, 'duration_s': t_last - t_first,
            'offered': offered, 'regular': True, 'session': session, 'reason': '' if laps is not None else 'x'}


def test_recovered_epochs_get_roles_only_from_evidence():
    from stintoryx.telemetry import race_multi as rm
    an, a_laps, b_laps = _resumed()
    t0 = b_laps[5][2]
    attempt = _drive(6, 4, t0, base=97.0)                                     # driven, then the save reloaded
    stray = _drive(20, 4, t0 + 5000, base=90.0)                               # an epoch at another session time
    rec = {'path': 'X:/r13.duckdb', 'sha': 'sha13', 'segments': [
        _epoch(1, 6, t0 - 0.1, t0 + 400, attempt), _epoch(2, 6, t0, t0 + 140, None),
        _epoch(3, 6, t0, t0 + 180, attempt[:1], verified=False), _epoch(4, 6, t0, t0 + 14, None, offered=False),
        _epoch(5, 6, t0, t0 + 700, b_laps[5:11]), _epoch(6, 6, t0 + 5000, t0 + 5400, stray)]}
    m = rm.reconstruct(an, [], [rec])
    roles = {e['segment']: e['role'] for e in m['epochs']}
    assert roles == {1: 'discarded', 2: 'rejected', 3: 'unverified', 4: 'not_offered', 5: 'final', 6: 'undetermined'}
    assert all(r['origin']['source'] == ('sha13', 5) for r in m['rows'] if r['origin']) and m['covered'] == 6
    assert next(e for e in m['epochs'] if e['segment'] == 1)['rewind_s'] > 0   # MEASURED by the record order


def test_the_engineer_gets_coverage_and_tests_only_covered_laps():
    from stintoryx.sessions import race_context as rc
    from stintoryx.telemetry import race_multi as rm
    an, _a, b_laps = _resumed()
    m = rm.reconstruct(an, [_rec('X:/b.duckdb', 'shaB', UTC0 + 86400 + 60, b_laps[5:11])])
    cov = rm.engineer_coverage(m, {s['id']: 'b.duckdb' for s in m['sources']})
    assert cov['laps'] == list(range(6, 12)) and cov['by_path'] == {str(Path('X:/b.duckdb')): [(6, 11)]}
    final = dict(an['b.xml'], strategy={'lines': []},
                 stints=[{'n': 1, 'first': 1, 'last': 5, 'laps': 5, 'trend_s_per_lap': 0.5},
                         {'n': 2, 'first': 6, 'last': 12, 'laps': 7, 'trend_s_per_lap': 0.5}])
    sections = {'consistency': [{'key': 'slow_lap', 'lap': 3, 'contact': False},
                                {'key': 'slow_lap', 'lap': 8, 'contact': False}]}
    hyp = rc._hypotheses(final, sections, {'status': 'not_analyzed'}, [], cov)
    tests = [(h['key'], h['test']['key'], h.get('n') or h.get('laps')) for h in hyp]
    assert ('stint_fades', 'record_stint', 1) in tests and ('stint_fades', 'diagnose_stint', 2) in tests
    assert ('slow_laps', 'diagnose_laps', [8]) in tests and ('slow_laps', 'record_race', [3]) in tests
    items = rc._sources(cov)
    assert items[0]['key'] == 'src_files' and any(i['key'] == 'src_gaps' for i in items)
    old = rc._hypotheses(final, sections, {'status': 'not_analyzed'}, [])       # without coverage: as before
    assert [h['test']['key'] for h in old if h['key'] == 'slow_laps'] == ['diagnose_laps']


def test_private_recovery_folders_are_removed(tmp_path, monkeypatch):
    import os
    import time
    from stintoryx.telemetry import race_multi as rm
    monkeypatch.setattr(rm, 'recover_root', lambda: tmp_path / 'NEXO_recover')
    work = rm.new_work_dir()
    (work / 'x.duckdb.partial').write_bytes(b'1')
    old = rm.new_work_dir()
    os.utime(old, (time.time() - 2 * rm.STALE_S,) * 2)
    rm.remove_work(keep=[work])
    assert work.exists() and not old.exists()
    rm.remove_work(work)
    assert not work.exists()


def test_recovery_reads_each_epoch_from_a_private_copy_and_leaves_nothing(tmp_path):
    import hashlib
    from stintoryx.telemetry import race_multi as rm
    from tests.test_race_segments import _recording
    src = _recording(tmp_path / 'r.duckdb', [(1000.0, 150), (1000.5, 300)])     # a save reloaded: clock back
    before = hashlib.sha256(src.read_bytes()).hexdigest()
    work = tmp_path / 'work'
    out = rm.recover(src, work)
    assert out['sha'] == before == hashlib.sha256(src.read_bytes()).hexdigest()   # the original is untouched
    assert [s['segment'] for s in out['segments']] == [1, 2] and all(s['offered'] for s in out['segments'])
    assert all(s['session'] is None and s['reason'] for s in out['segments'])     # D1 rejects this toy: nothing kept
    assert list(work.iterdir()) == []                                              # every copy deleted
    with pytest.raises(ValueError, match='changed_file'):
        rm.recover(src, work, sha='0' * 64)                                        # not the catalogued recording


def _story_with(tmp_path, an, sessions, recovered=()):
    """A Reconstruction panel showing a rebuilt race (the reader's work done synthetically)."""
    from stintoryx.telemetry import race_multi as rm
    from stintoryx.sessions import race_story as rs
    from stintoryx.ui.widgets.race_analysis_panel import RaceAnalysisPanel
    panel = RaceAnalysisPanel(results_dir=tmp_path, log_folder=tmp_path / 'no_logs')
    panel.catalog_sessions = lambda: sessions
    final = an[max(an, key=lambda k: an[k]['race']['start_utc'])]
    final.setdefault('strategy', {'lines': []})
    panel.analysis = final                                   # the page state show_analysis would leave
    story = panel.story
    story.analysis, story._sessions = final, list(sessions)
    for r in recovered:
        story._recovered[r['sha']] = r
    story.multi = rm.reconstruct(an, sessions, list(recovered))
    story._race = final
    story.timeline = story._multi_timeline()
    story.story = rs.story(final)
    story._show()
    return panel, story


def _select(story, rows):
    from PySide6.QtCore import QItemSelectionModel
    sm = story._rows.selectionModel()
    sm.clearSelection()
    for r in rows:
        sm.select(story._rows.model().index(r, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)


def test_a_run_of_laps_opens_in_its_own_source_and_mixed_sources_are_refused(tmp_path, qapp):
    an, a_laps, b_laps = _resumed()
    ra = _rec('X:/a.duckdb', 'shaA', UTC0 + 60, a_laps[1:9])
    rb = _rec('X:/b.duckdb', 'shaB', UTC0 + 86400 + 60, b_laps[5:11])
    panel, story = _story_with(tmp_path, an, [ra, rb])
    try:
        asked = []
        panel.telemetry_selection_requested.connect(asked.append)
        _select(story, [6, 7, 8])                                    # XML laps 7-9: recording b
        sel = story.open_selection()
        assert sel and sel['path'] == 'X:/b.duckdb' and sel['laps'] == (7, 9) and asked == [sel]
        assert sel['start'] == pytest.approx(b_laps[6][2] + 0.05) and sel['end'] == pytest.approx(
            b_laps[8][2] + b_laps[8][1] + 0.05)
        _select(story, [3, 4, 5])                                    # laps 4-5 from a, 6 from b
        assert story.selection() == (None, 'sel_sources') and story.open_selection() is None
        _select(story, [0])                                          # lap 1: no recording
        assert story.selection() == (None, 'sel_no_tel')
        cov = story.engineer_coverage()
        assert cov['laps'] == list(range(2, 12)) and story.final_paths() == ['X:/a.duckdb', 'X:/b.duckdb']
        assert panel.ask_engineer() and panel.engineer_coverage == cov
    finally:
        panel.stop()
        panel.close()


def test_epoch_laps_open_that_epoch_and_never_reach_ab_or_the_lab(tmp_path, qapp):
    an, a_laps, b_laps = _resumed()
    t0 = b_laps[5][2]
    rec = {'path': 'X:/r13.duckdb', 'sha': 'sha13', 'segments': [_epoch(1, 2, t0 - 0.1, t0 + 400, _drive(6, 4, t0, 97.0)),
                                                                  _epoch(2, 2, t0, t0 + 700, b_laps[5:11])]}
    panel, story = _story_with(tmp_path, an, [], [rec])
    try:
        asked = []
        panel.telemetry_selection_requested.connect(asked.append)
        _select(story, [5, 6])
        sel = story.open_selection()
        assert sel['segment'] == 2 and sel['sha'] == 'sha13' and sel['path'] == 'X:/r13.duckdb'
        assert story.compare_fast_slow() is None                     # an epoch copy is temporary: no A/B
        assert story.open_lab() is None and story._status.text() == __import__(
            'stintoryx.ui.widgets.race_story_texts', fromlist=['text']).text('lab_segment')
        panel._select_lap(7)
        assert panel.open_telemetry() and asked[-1]['segment'] == 2 and asked[-1]['laps'] == (7, 7)
    finally:
        panel.stop()
        panel.close()


def test_telemetry_opens_the_asked_epoch_and_refuses_another_one(tmp_path, qapp, monkeypatch):
    from tests.test_competition_center import _view
    view = _view(tmp_path)
    try:
        rec = tmp_path / 'r13.duckdb'
        rec.write_bytes(b'x')
        started, opened = [], []
        view._segments.start = lambda payload, **kw: started.append(payload) or 1
        monkeypatch.setattr(view, '_has_restart', lambda path: True)
        view._open_race_selection({'path': str(rec), 'sha': 'sha13', 'segment': 5, 'of': 5, 'file': 'r13 · 5/5',
                                   'start': 3329.08, 'end': 3830.18, 'laps': (33, 37)})
        assert started == [{'path': str(rec), 'segment': 5}] and view._race_focus == (3329.08, 3830.18)
        copy = tmp_path / 'r13__tramo4de5.duckdb'
        copy.write_bytes(b'x')
        monkeypatch.setattr(view._telemetry, 'load_file', lambda p: opened.append(str(p)))
        view._on_segment(1, [{'type': 'result', 'path': str(copy), 'provenance': {'source_sha256': 'sha13', 'segment': 4}}])
        assert view._race_focus is None and str(copy) not in opened          # another epoch: never focused
        other = tmp_path / 'other.duckdb'
        other.write_bytes(b'x')
        view._segment_wanted = (str(rec), 'sha13', 5)                      # a pending epoch of ANOTHER file
        view._open_telemetry_for_session(str(other))
        assert started[-1] == {'path': str(other)} and view._segment_wanted is None
    finally:
        view.close()


# ------------------------------------------------------------------------------------------ final review (Codex)
def test_a_lap_of_an_earlier_sitting_opens_its_own_attempt(tmp_path, qapp):
    """H1: with sitting A on screen, its lap 7 (driven again in B) opens A's recording, never B's lap 7."""
    an, a_laps, b_laps = _resumed()
    ra = _rec('X:/a.duckdb', 'shaA', UTC0 + 60, a_laps[1:9])
    rb = _rec('X:/b.duckdb', 'shaB', UTC0 + 86400 + 60, b_laps[5:11])
    panel, story = _story_with(tmp_path, an, [ra, rb])
    try:
        story.analysis = panel.analysis = an['a.xml']               # the earlier sitting is the file on screen
        assert story.tel_of(7)['path'] == 'X:/a.duckdb' and story.tel_of(10) is None
        story.analysis = panel.analysis = story._race                # the final one: its own laps
        assert story.tel_of(7)['path'] == 'X:/b.duckdb'
    finally:
        panel.stop()
        panel.close()


def test_a_shared_suffix_or_a_missing_session_start_never_joins_results():
    """H2: only consecutive laps from 1 with valid keys on both sides; a missing et_start never crashes."""
    from stintoryx.telemetry import race_multi as rm
    an, a_laps, _b = _resumed()
    suffix = _res(UTC0, [(1, 70.0, a_laps[0][2])] + a_laps[1:])           # lap 1 differs: 2-10 shared
    assert not rm.same_race(an['a.xml'], suffix)
    hole = _res(UTC0 + 10, a_laps)
    hole['laps'][1]['et_start'] = None                                    # lap 2 without its session start
    assert not rm.same_race(an['a.xml'], hole) and not rm.same_race(hole, an['a.xml'])


def test_an_incomplete_read_leaves_the_final_result_undecided():
    """H4: unreadable or left-out results could hold the final one."""
    from stintoryx.telemetry import race_multi as rm
    an, a_laps, _b = _resumed()
    m = rm.reconstruct(an, [_rec('X:/a.duckdb', 'shaA', UTC0 + 60, a_laps[1:9])], incomplete='unreadable')
    assert m['final'] is None and m['unresolved'] == 'unreadable' and m['rows'] == [] and m['covered'] == 0


def test_the_chain_read_always_includes_the_file_on_screen(tmp_path, monkeypatch):
    from stintoryx.sessions import race_analysis as ra
    from stintoryx.telemetry import race_multi as rm
    seen = []
    monkeypatch.setattr(ra, 'analyze', lambda path, session: seen.append(path) or _res(UTC0, _drive(1, 5, 72.4)))
    races = [{'path': f'r{k}.xml', 'session': 'Race'} for k in range(rm.MAX_RACES + 5)]
    rm.read_chain(races, 'r64.xml')
    assert 'r64.xml' in seen and len(seen) == rm.MAX_RACES


def test_an_epoch_matching_some_result_laps_is_never_called_discarded():
    """M5: two matching laps are below the 3 a link needs, but they are evidence: undetermined."""
    from stintoryx.telemetry import race_multi as rm
    an, _a, b_laps = _resumed()
    t0 = b_laps[5][2]
    rec = {'path': 'X:/r.duckdb', 'sha': 'shaR', 'segments': [
        _epoch(1, 2, t0 - 0.1, t0 + 300, b_laps[5:7]), _epoch(2, 2, t0, t0 + 700, b_laps[5:11])]}
    m = rm.reconstruct(an, [], [rec])
    assert {e['segment']: e['role'] for e in m['epochs']}[1] == 'undetermined'


def test_the_first_attempt_is_the_one_of_the_earliest_result():
    """M6: three sittings; the earliest result's attempt is the 'first' one even with a later session-clock start."""
    from stintoryx.telemetry import race_multi as rm
    a_laps = _drive(1, 10, 72.4)
    b_laps = a_laps[:5] + _drive(6, 5, a_laps[5][2] + 2.0, base=99.0)    # sitting B: laps 6-10 again, starts later
    c_laps = a_laps[:5] + _drive(6, 5, a_laps[5][2], base=97.0)          # sitting C (final): again
    an = {'a.xml': _res(UTC0, a_laps), 'b.xml': _res(UTC0 + 3600, b_laps), 'c.xml': _res(UTC0 + 7200, c_laps)}
    m = rm.reconstruct(an, [])
    assert m['final'] == 'c.xml'
    first_median = sorted(t for n, t, _s in a_laps[5:])[2]
    assert m['redriven']['replaced_median_s'] == round(first_median, 3)   # A's laps, not B's


def test_the_diagnosis_of_a_recording_with_replaced_laps_is_not_used(tmp_path, qapp):
    """M7: its findings may come from laps the final result no longer contains."""
    from stintoryx.telemetry import race_multi as rm
    from stintoryx.ui.widgets.race_context_panel import RaceContextPanel
    an, a_laps, b_laps = _resumed()
    ra = _rec('X:/a.duckdb', 'shaA', UTC0 + 60, a_laps[1:9])           # laps 6-9 of A were replaced
    m = rm.reconstruct(an, [ra])
    cov = rm.engineer_coverage(m, {})
    assert cov['mixed'] == [str(Path('X:/a.duckdb'))]

    class Coach:
        result, recs, _shown_paths = {'file_sha256': 'shaA'}, [], ['X:/a.duckdb']

        def _title(self, rec):
            return 'finding'
    panel = RaceContextPanel(lambda: ('', False, None), lambda: {'sessions': [], 'track_prefs': {}}, Coach())
    try:
        panel.analysis, panel.matches, panel.coverage = an['b.xml'], ['X:/a.duckdb', 'X:/other.duckdb'], cov
        assert panel._telemetry() == ({'status': 'mixed', 'file': 'a.duckdb'}, None)
    finally:
        panel.close()


def test_identical_copies_take_one_recovery_place():
    from stintoryx.telemetry import race_multi as rm
    an, _a, _b = _resumed()
    cands = [{'path': f'X:/copy{k}.duckdb', 'sha': 'same', 'utc': UTC0 + 60} for k in range(4)] + \
        [{'path': 'X:/other.duckdb', 'sha': 'other', 'utc': UTC0 + 60}]
    assert [c['path'] for c in rm.recover_window(cands, an)] == ['X:/copy0.duckdb', 'X:/other.duckdb']


def test_a_late_extraction_never_replaces_a_newer_navigation(tmp_path, qapp, monkeypatch):
    """H3: an extraction answer that belongs to a replaced request is ignored."""
    from tests.test_competition_center import _view
    view = _view(tmp_path)
    try:
        rec, other = tmp_path / 'r13.duckdb', tmp_path / 'normal.duckdb'
        rec.write_bytes(b'x')
        other.write_bytes(b'x')
        rids = iter(range(1, 100))
        view._segments.start = lambda payload, **kw: next(rids)
        cancelled, opened = [], []
        view._segments.cancel = lambda silent=False: cancelled.append(True)
        monkeypatch.setattr(view, '_has_restart', lambda path: Path(path) == rec)
        monkeypatch.setattr(view._telemetry, 'load_file', lambda p: opened.append(str(p)))
        view._open_race_selection({'path': str(rec), 'sha': 'sha13', 'segment': 5, 'of': 5, 'file': 'r13',
                                   'start': 1.0, 'end': 2.0, 'laps': (1, 1)})
        first = view._segment_rid
        view._open_telemetry_for_session(str(other))                   # the user opens another recording
        assert cancelled and view._segment_rid is None and opened == [str(other)]
        copy = tmp_path / 'r13__tramo5de5.duckdb'
        copy.write_bytes(b'x')
        view._on_segment(first, [{'type': 'result', 'path': str(copy),
                                  'provenance': {'source_sha256': 'sha13', 'segment': 5}}])
        assert opened == [str(other)]                                  # the late answer changed nothing
    finally:
        view.close()


def test_a_new_rebuild_stops_the_running_reader_before_removing_its_folder(tmp_path, qapp, monkeypatch):
    """M9: the folder is never removed while its reader can still write into it."""
    from stintoryx.telemetry import race_multi as rm
    an, a_laps, _b = _resumed()
    panel, story = _story_with(tmp_path, an, [])
    try:
        order = []
        story._work = tmp_path / 'old'
        story._chain.cancel = lambda silent=False: order.append('cancel')
        story._chain.start = lambda payload, **kw: order.append('start') or 1
        monkeypatch.setattr(rm, 'remove_work', lambda path=None, keep=(), stale_s=rm.STALE_S:
                            order.append(('remove', Path(path).name if path else None)))
        panel.races = [{'source': 'lmu', 'session': 'Race', 'car': story.analysis['race']['vehicle'],
                        'track': 'Algarve', 'path': str(tmp_path / 'b.xml')}]
        story.analysis['race']['file'] = 'b.xml'
        assert story.rebuild_sittings()
        assert order.index('cancel') < order.index(('remove', 'old')) < order.index('start')
    finally:
        panel.stop()
        panel.close()


def test_the_join_stays_fast_with_many_results_and_recordings():
    """M10: 60 results of 190 laps against 30 recordings (10 of this entry) in the interface thread."""
    import time
    from stintoryx.telemetry import race_multi as rm
    base = _drive(1, 190, 72.4)
    an = {f'f{k}.xml': _res(UTC0 + k * 3600, base[:100] + _drive(101, 90, base[100][2] + k, base=95.5 + k / 100))
          for k in range(60)}
    recs = [_rec(f'X:/r{k}.duckdb', f'sha{k}', UTC0 + k * 3600 + 60, base[k:k + 150]) for k in range(10)]
    for k in range(20):
        other = _rec(f'X:/o{k}.duckdb', f'osha{k}', UTC0 + 60, base[:150])
        other.car_name = other.raw_metadata['CarName'] = 'Other #1'
        recs.append(other)
    t = time.perf_counter()
    m = rm.reconstruct(an, recs)
    assert time.perf_counter() - t < 5.0 and m['final'] == 'f59.xml'


def test_only_results_that_could_be_sittings_keep_the_final_undecided(tmp_path, qapp):
    """A result with no laps of yours is not a sitting of this race; any other unreadable result could be the final."""
    an, a_laps, _b = _resumed()
    panel, story = _story_with(tmp_path, an, [])
    try:
        story._chain_gen, story._chain_t = story._gen, 0.0
        items = [{'type': 'chain', 'analyses': an, 'errors': [{'file': 'empty.xml', 'reason': 'no_laps'}]}]
        assert story._on_multi(1, items)['final'] == 'b.xml'
        story._chain_gen = story._gen
        items[0]['errors'].append({'file': 'broken.xml', 'reason': 'read_failed'})
        m = story._on_multi(1, items)
        assert m['final'] is None and m['unresolved'] == 'unreadable' and 'broken.xml' in story._cover.text()
    finally:
        panel.stop()
        panel.close()

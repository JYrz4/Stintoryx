"""RACE-ENGINEER-ADAPT-01: the Engineer tab words the analysis and closes the trial loop."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.engineering import race_engineer_coach as coach
from stintoryx.setups.race_engineer import read_trials
from tests.test_race_engineer_coach import lap, run


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def g_channels_verified(monkeypatch):
    monkeypatch.setattr(coach, 'lateral_g_check', lambda laps: {'lateral_corr': 0.9, 'longitudinal_corr': -0.99, 'ok': True})


def slow_stint(sha):
    return coach.analyze(run([lap('L1'), lap('L2')] + [lap(f'L{i}', brake_shift=40, vmin_drop=2) for i in (3, 4, 5)], sha=sha))


def test_engineer_tab_renders_diagnosis_and_records_a_measured_trial(tmp_path, qapp):
    from stintoryx.ui.widgets.race_coach_panel import RaceCoachPanel
    recorded = []
    panel = RaceCoachPanel(lambda: (None, None), lambda: None, tmp_path / 'trials.json',
                           tmp_path / 'profile.json', on_recorded=lambda: recorded.append(1),
                           feedback_path=tmp_path / 'feedback.json')
    assert not panel._btn_base.isEnabled() and not panel._btn_record.isEnabled()
    panel._on_finished(1, [{'type': 'result', 'result': slow_stint('a' * 64)}])
    titles = [panel._list.item(i).text() for i in range(panel._list.count())]
    assert any('C2' in t for t in titles)
    panel._list.setCurrentRow(next(i for i, r in enumerate(panel.recs) if r['finding'] == 'corner_time_loss'))
    assert '•' in panel._detail.text() and panel._btn_base.isEnabled()
    panel.set_base()
    better = coach.analyze(run([lap(f'L{i}') for i in range(1, 6)], sha='b' * 64))
    panel._on_finished(2, [{'type': 'result', 'result': better}])
    panel.compare_with_base()
    assert panel._comparison['verdict'] == 'improved' and panel._btn_record.isEnabled()
    panel.record()
    rows = read_trials(tmp_path / 'trials.json')
    assert recorded and rows[0]['kind'] == 'driving' and rows[0]['evidence']['comparison']['verdict'] == 'improved'
    assert rows[0]['base_hash'] == 'a' * 64 and rows[0]['candidate_hash'] == 'b' * 64


def test_few_laps_failure_reason_and_profile_are_handled(tmp_path, qapp):
    from stintoryx.ui.widgets.race_coach_panel import RaceCoachPanel
    panel = RaceCoachPanel(lambda: (None, None), lambda: None, tmp_path / 'trials.json', tmp_path / 'profile.json',
                           feedback_path=tmp_path / 'feedback.json')
    panel._on_finished(1, [{'type': 'result', 'result': coach.analyze(run([lap('L1')]))}])
    assert panel._list.count() == 0 and '3' in panel._detail.text()
    panel._on_failed(2, 'recording_in_progress')
    assert 'LMU' in panel._status.text()
    panel._on_failed(3, 'weird_code')
    assert 'weird_code' in panel._status.text()
    panel.apply_profile({'objective': 'qualifying'})
    assert coach.load_profile(tmp_path / 'profile.json')['objective'] == 'qualifying'


def test_race_engineer_view_hosts_the_engineer_tab(tmp_path, qapp):
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    from stintoryx.ui.widgets.race_coach_texts import text
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    try:
        # RE-UX-UNIFY-01 / RACE-ENGINEER-05: the guided session, then the coach, under Ingeniero (second section)
        assert view._pages.widget(1) is view._engineer_scroll and view._engineer.stack.widget(0) is view._session
        assert view._engineer.stack.widget(1) is view._coach
        assert view._session._log_path == tmp_path / 'race_engineer_sessions.json'
        assert view._coach._profile_path == tmp_path / 'race_driver_profile.json'
        assert view._coach.lmu_folders is view._lmu
        assert view._coach._feedback_path == tmp_path / 'race_driver_feedback.json'
    finally:
        view.close()


def test_feedback_is_quick_persistent_and_cross_checked(tmp_path, qapp):
    from stintoryx.ui.widgets.race_coach_panel import RaceCoachPanel
    result = coach.analyze(run([lap(f'L{i}', understeer=0.5) for i in range(1, 6)], sha='e' * 64))
    make = lambda: RaceCoachPanel(lambda: (None, None), lambda: None, tmp_path / 'trials.json',
                                  tmp_path / 'profile.json', feedback_path=tmp_path / 'feedback.json')
    panel = make()
    assert not panel._btn_fb_add.isEnabled()
    panel._on_finished(1, [{'type': 'result', 'result': result}])
    panel._fb_symptom.setCurrentIndex(panel._fb_symptom.findData('understeer'))
    panel._fb_phase.setCurrentIndex(panel._fb_phase.findData('mid'))
    panel._fb_corners.setText('c1')
    panel.add_feedback()
    assert 'C1' in panel._fb_list.item(0).text() and panel._fb_corners.text() == ''
    assert any('coincide' in panel._list.item(i).text() or 'matches' in panel._list.item(i).text()
               for i in range(panel._list.count()))
    again = make()                                              # persisted for this recording
    again._on_finished(1, [{'type': 'result', 'result': result}])
    assert again.feedback == [{'symptom': 'understeer', 'phase': 'mid', 'corners': ['C1']}]
    again._fb_list.setCurrentRow(0)
    again.remove_feedback()
    assert coach.load_feedback('e' * 64, tmp_path / 'feedback.json') == []


def test_failed_analysis_names_its_file_and_marks_the_report_on_screen_as_earlier(tmp_path, qapp):
    """QA Windows 14/11: a failed analysis (e.g. a recording D1 rejects) must not look like the cause of the report
    below it. The valid report stays, is named as the earlier analysis, and the panel points back at it."""
    from stintoryx.ui.widgets.race_coach_panel import RaceCoachPanel
    from stintoryx.ui.widgets.race_coach_texts import text
    panel = RaceCoachPanel(lambda: (None, None), lambda: None, tmp_path / 'trials.json', tmp_path / 'profile.json',
                           feedback_path=tmp_path / 'feedback.json')
    panel._reader.start = lambda *a, **k: 1                       # no process: the replies are given by the test
    good = slow_stint('a' * 64)
    panel.analyze_paths([tmp_path / 'Fuji_R.duckdb'])
    panel._on_finished(1, [{'type': 'result', 'result': good}])
    assert panel._previous.isHidden() and panel._shown_paths == [str(tmp_path / 'Fuji_R.duckdb')]
    panel.analyze_paths([tmp_path / 'Algarve_R.duckdb'], origin='telemetry')
    panel._on_failed(2, 'clock_or_units_unverified')
    status = panel._status.text()
    assert 'Algarve_R.duckdb' in status and text('reason.clock_or_units_unverified') in status
    assert 'clock_or_units_unverified' not in status                 # explained, not the raw code
    assert not panel._previous.isHidden() and good['file'] in panel._previous.text()
    assert panel.result is good                                      # the valid report is never removed
    assert panel._paths == [str(tmp_path / 'Fuji_R.duckdb')]         # re-analysis re-reads what is shown
    panel.analyze_paths([tmp_path / 'Fuji_P.duckdb'])
    panel._on_finished(3, [{'type': 'result', 'result': dict(good, file='Fuji_P.duckdb')}])
    assert panel._previous.isHidden() and panel._status.text() == ''

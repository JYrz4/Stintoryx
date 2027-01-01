"""Several recordings in one table, and the corrections asked for after the owner's check of Telemetry."""
import json
from pathlib import Path

import pytest

from stintoryx.driving import performance_coach as coach
from stintoryx.telemetry.race_telemetry import compare_laps
from tests.test_race_lap_compare import fixture
from tests.test_stintoryx_studio import studio, wait_for  # noqa: F401
from tests.test_studio_analysis import opened


def catalogue(view, sessions):
    path = view.race._coach_page.index_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'files': {s.file_path: {'session': s.to_dict()} for s in sessions}}), encoding='utf-8')
    view.refresh()
    view.show_page('telemetry', 'many')
    return view.analysis.many


def recordings(tmp_path):
    """Two sessions of one car with their own conditions, and one of another car."""
    one, two, car = (fixture(tmp_path, f'{n}.duckdb', **more) for n, more in (('one', {}), ('two', {}), ('car', {'car': 'Another car'})))
    for n, (session, weather, wing) in enumerate(((one, 'Clear', 1), (two, 'Rain', 2), (car, 'Clear', 1))):
        session.session_date = f'2026-12-2{n}T18_00_00Z'
        session.raw_metadata['WeatherConditions'] = weather
        session.car_setup = {'values': {'VM_WING': wing}}
    return one, two, car


def choose(page, number, sha):
    """Press that lap in the table, as a click does."""
    row = next(i for i in range(page.laps.rowCount())
               if page.shown[page.laps.item(i, 0).data(0x100)][1].lap_number == number
               and page.laps.item(i, 0).data(0x100).startswith(sha))
    page.laps.selectRow(row)
    return page.laps.item(row, 0).data(0x100)


def test_differences_say_everything_certifiable_asks_for():
    base = {'type': 'Race', 'weather': 'Clear', 'setup': 'a', 'setup_changed': [], 'identity': {'car': 'c', 'car_class': '', 'circuit': 'x', 'layout': 'y'}}
    cases = ({}, {'type': 'Practice'}, {'weather': 'Rain'}, {'weather': None}, {'setup': 'b'}, {'setup': None}, {'setup_changed': ['x']})
    for change in cases:
        pair = base, dict(base, **change)
        assert (coach.certifiable(*pair) == 'ok') is (not coach.differences(pair)), change
    assert coach.differences((base, dict(base, weather='Rain', setup=None))) == {'weather': 'differs', 'setup': 'unknown'}


def test_laps_of_several_recordings_share_one_table_and_two_open_in_telemetry(studio, tmp_path):  # noqa: F811
    view, _ = studio
    one, two, car = recordings(tmp_path)
    assert len({one.file_sha256, two.file_sha256, car.file_sha256}) == 3
    stamps = [(Path(s.file_path).stat().st_size, Path(s.file_path).stat().st_mtime_ns) for s in (one, two, car)]
    page = catalogue(view, (one, two, car))
    assert view.telemetry_nav.group.checkedButton().text() == 'Varias grabaciones'
    assert page.sessions.rowCount() == 2 and page.laps.rowCount() == 4      # the other car is another choice of the picker
    assert page.where.count() == 2 and view.data.phase == 'empty'           # and no recording had to be opened
    row = next(r for r in page.rows if r['sha'] == one.file_sha256)
    times = [lap.recorded_lap_time_s for lap in one.laps if lap.comparable]
    assert (row['best'], row['median']) == (coach.stats(times)['best'], coach.stats(times)['median'])
    assert 'distinto clima' in page.alike.text() and 'distinto reglaje' in page.alike.text() and 'se pueden alinear' in page.alike.text()

    shown = [page.laps.item(i, 1).order for i in range(4)]
    assert shown == sorted(shown)                                            # quickest first
    page.which.setCurrentIndex(2)
    page.fill_laps()
    assert page.laps.rowCount() == 2
    page.which.setCurrentIndex(1)
    page.fill_laps()
    page.sessions.item(0, 0).setCheckState(page.sessions.item(0, 0).checkState().__class__.Unchecked)
    assert page.laps.rowCount() == 2
    page.tick_all(True)

    for width in (940, 1280, 1600):                                          # every column in sight, whatever the window
        view.resize(width, 720)
        wait_for(lambda: all(t.horizontalScrollBar().maximum() == 0 for t in (page.sessions, page.laps)))

    assert not page.go.isEnabled()
    reference, compared = choose(page, 2, one.file_sha256), choose(page, 1, two.file_sha256)
    assert page.pair == [reference, compared] and page.go.isEnabled() and 'distinto reglaje' in page.verdict.text()
    third = choose(page, 2, two.file_sha256)                                 # a third one replaces the compared lap
    assert page.pair == [reference, third] and len(page.laps.selectionModel().selectedRows()) == 2
    page.go.click()
    analysis = view.analysis
    wait_for(lambda: analysis.pair is not None and analysis.pair.other.uid == third)
    assert view.page == 'telemetry' and analysis.view_name == 'lanes' and analysis.stack.currentIndex() == 0
    assert Path(view.data.path) == Path(one.file_path) and analysis.reference.number == 2
    assert analysis.pair.total == pytest.approx(
        compare_laps(analysis.reference.trace, analysis.compared.trace, points=2).candidate_minus_reference_s)
    assert not analysis.notice

    # With that recording open, its lap may also be the compared one: nothing is loaded again.
    entries = analysis.entries
    view.show_page('telemetry', 'many')
    page.laps.clearSelection()
    reference, compared = choose(page, 1, two.file_sha256), choose(page, 1, one.file_sha256)
    page.go.click()
    wait_for(lambda: analysis.pair is not None and analysis.reference.uid == reference)
    assert analysis.compared.number == 1 and analysis.home_lap() is analysis.compared and analysis.entries == entries
    # Two of the open one.
    view.show_page('telemetry', 'many')
    page.laps.clearSelection()
    choose(page, 2, one.file_sha256), choose(page, 1, one.file_sha256)
    page.go.click()
    assert (analysis.reference.number, analysis.compared.number) == (2, 1) and analysis.pair and not analysis.reader.running
    assert stamps == [(Path(s.file_path).stat().st_size, Path(s.file_path).stat().st_mtime_ns) for s in (one, two, car)]


def test_a_recording_gone_from_disk_keeps_its_times_but_not_its_traces(studio, tmp_path):  # noqa: F811
    view, _ = studio
    one, two, _car = recordings(tmp_path)
    Path(two.file_path).unlink()
    page = catalogue(view, (one, two))
    choose(page, 1, one.file_sha256), choose(page, 1, two.file_sha256)
    assert len(page.pair) == 2 and not page.go.isEnabled() and 'ya no está en el disco' in page.verdict.text()


def test_without_a_catalogue_the_page_offers_to_read_the_recordings(studio):  # noqa: F811
    view, _ = studio
    view.show_page('telemetry', 'many')
    assert view.analysis.many.stack.currentIndex() == 1


def test_a_click_leaves_no_focus_ring_and_the_keyboard_keeps_it():
    from math import cos, sin
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from stintoryx.ui.studio.relief import CircuitMap, Post
    app = QApplication.instance() or QApplication([])
    track = CircuitMap()
    track.bind(tuple(Post(300 * cos(n / 10), 200 * sin(n / 10), 0., 100., n * 20., True) for n in range(63)))
    track.resize(400, 300)
    track.show()
    track.activateWindow()
    app.processEvents()

    def ring():
        return track.grab().toImage().pixelColor(200, 1)
    track.clearFocus()
    bare = ring()
    QTest.mouseClick(track, Qt.LeftButton, Qt.NoModifier, QPoint(6, 290))    # away from the track
    assert track.hasFocus() and ring() == bare                               # the arrows still work after a click
    QTest.keyClick(track, Qt.Key_Right)
    assert ring() != bare
    track.clearFocus()
    track.setFocus(Qt.TabFocusReason)
    assert ring() != bare
    track.close()
    track.deleteLater()


def test_channels_are_chosen_over_the_graphs_in_each_view(studio, tmp_path):  # noqa: F811
    from tests.test_race_duckdb import _build_lmu_multirate_recording
    view, _ = studio
    page = opened(view, _build_lmu_multirate_recording(tmp_path / 'one.duckdb'))
    boxes = page.channel_row.boxes
    assert all(box.isVisible() for box in boxes.values()) and boxes['Brake Pos'].isChecked()
    boxes['Brake Pos'].click()
    assert 'Brake Pos' not in page.traces.names
    have = page.available()
    assert all(box.isEnabled() is (name in have or name == 'delta') and bool(box.toolTip()) is not box.isEnabled() for name, box in boxes.items())
    view.show_page('telemetry', 'map')
    page.across = False
    page.show_lanes()
    assert not boxes['Brake Pos'].isChecked() and boxes['Ground Speed'].isChecked()
    boxes['Throttle Pos'].click()                                            # the circuit keeps its own choice
    assert 'Throttle Pos' in page.traces.names and page.settings.value('telemetry/channels-map')[-1] == 'Throttle Pos'
    page.restore_defaults()
    assert boxes['Brake Pos'].isChecked() is ('Brake Pos' in page.channels()) and page.chosen_map == ['delta', 'Ground Speed']


def test_the_light_appearance_is_one_click_and_comes_back(studio):  # noqa: F811
    from stintoryx.ui.studio.skin import COLORS, luminance
    view, _ = studio
    view.change_theme('noche')
    view.light_action.trigger()
    assert view.theme == 'dia' and luminance(COLORS['bg']) > .6 > luminance(COLORS['text'])
    assert view.layouts.settings.value('appearance') == 'dia' and view.light_action.isChecked()
    view.light_action.trigger()
    assert view.theme == 'noche' and not view.light_action.isChecked()

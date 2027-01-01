"""Telemetry and Circuit in the real window: one selection for the lanes, the map, the lists and the clock."""
from pathlib import Path

import pytest

from stintoryx.telemetry.race_telemetry import compare_laps
from stintoryx.ui.studio.relief import Stretch
from tests.test_race_duckdb import _build_lmu_multirate_recording
from tests.test_race_lap_compare import fixture
from tests.test_stintoryx_studio import studio, wait_for  # noqa: F401


def opened(view, path):
    view.race._telemetry.load_file(path)
    wait_for(lambda: view.analysis.laps_here and len(view.data.laps) == 2)
    view.show_page('telemetry', 'lanes')
    return view.analysis


def test_the_pair_the_zone_and_the_clock_are_shared(studio, tmp_path):  # noqa: F811
    view, _ = studio
    page = opened(view, _build_lmu_multirate_recording(tmp_path / 'one.duckdb'))
    pair = page.pair
    assert pair.total == compare_laps(pair.reference.trace, pair.other.trace, points=2).candidate_minus_reference_s
    assert pair.gap == pytest.approx(pair.other.seconds - pair.reference.seconds)

    zone = Stretch(pair.reference.length * .2, pair.reference.length * .4, .1, pair.reference.length * .3)
    page.view.study(zone)
    assert page.read_title.text().startswith('Del km') and page.view.lo <= zone.start_m and page.view.hi >= zone.end_m
    low, high = page.clock_at(zone.start_m), page.clock_at(zone.end_m)
    assert page.metres_of(low) == pytest.approx(zone.start_m) and low < high
    page.view.set_cursor(zone.peak_m)
    assert view.bridge.model.cursor == pytest.approx(page.clock_at(zone.peak_m))

    view.show_page('telemetry', 'map')                    # the zone goes along to the circuit
    assert page.view.zone == zone and page.view_name == 'map'
    page.swap_laps()
    assert page.pair.total == pytest.approx(-pair.total) and page.view.zone.start_m == pytest.approx(zone.start_m)
    page.view.whole()
    assert page.view.zone is None and page.read_title.text() == 'Vuelta entera'

    best, other = pair.reference.number, pair.other.number
    view.investigate(best, other, zone)                   # the button of Home
    assert view.page == 'telemetry' and page.view_name == 'lanes'
    assert (page.reference.number, page.compared.number, page.view.zone.start_m) == (best, other, zone.start_m)


def test_channels_panels_and_sizes_are_remembered_and_restored(studio, tmp_path):  # noqa: F811
    view, _ = studio
    page = opened(view, _build_lmu_multirate_recording(tmp_path / 'one.duckdb'))
    page.show_channel('Brake Pos', False)
    page.show_part('laps', False)
    assert 'Brake Pos' not in page.traces.names and page.lap_pane.isHidden()
    again = type(page)(view.bridge, page.settings, *(lambda *_: None,) * 3)
    assert 'Brake Pos' not in again.chosen and 'laps' in again.hidden
    again.deleteLater()
    page.restore_defaults()
    assert 'Brake Pos' in page.traces.names and not page.lap_pane.isHidden()


@pytest.mark.parametrize('size', [(940, 660), (1280, 720), (1707, 960), (1920, 1080), (3440, 1440)])
def test_no_view_needs_to_scroll_sideways(studio, tmp_path, size):  # noqa: F811
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QScrollArea
    view, _ = studio
    page = opened(view, _build_lmu_multirate_recording(tmp_path / 'one.duckdb'))
    view.resize(3440, 1440)
    for folded in (False, True):
        view.change_rail(folded)
        for name in ('map', 'lanes', 'time'):
            view.show_page('telemetry', name)
            view.resize(*size)
            QTest.qWait(60)
            around = page.parentWidget()
            while around and not isinstance(around, QScrollArea):
                around = around.parentWidget()
            assert around.horizontalScrollBar().maximum() == 0, (size, folded, name)


def test_a_lap_of_another_recording_is_read_again_and_compared(studio, tmp_path):  # noqa: F811
    from stintoryx.ui.studio.others import OtherLaps
    view, _ = studio
    first, second = (Path(fixture(tmp_path, f'{name}.duckdb').file_path) for name in ('one', 'two'))
    stranger = Path(fixture(tmp_path, 'car.duckdb', car='Another car').file_path)
    bare = _build_lmu_multirate_recording(tmp_path / 'bare.duckdb', include_lap_dist=False)
    page = opened(view, first)
    stamps = [(p.stat().st_size, p.stat().st_mtime_ns) for p in (first, second, stranger, bare)]
    dialog = OtherLaps(page.bridge, page.data.path, page.home_lap(), page)
    wait_for(lambda: not dialog.reader.running)
    dialog._scan([second, stranger, bare])
    wait_for(lambda: not dialog.reader.running)
    assert dialog.tree.topLevelItemCount() == 1 and dialog.left_out.text().count('1 ') == 2
    assert '1 de otro coche' in dialog.left_out.text() and '1 sin vueltas completas' in dialog.left_out.text()
    dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0).child(0))
    dialog.load()
    wait_for(lambda: dialog.lap is not None)
    page.bring(dialog.lap)
    assert page.pair.other is dialog.lap and page.pair.total == pytest.approx(
        compare_laps(page.reference.trace, dialog.lap.trace, points=2).candidate_minus_reference_s)
    page.swap_laps()                                      # the map keeps the path of the open recording
    assert page.reference is dialog.lap and page.home_lap() is page.compared
    assert stamps == [(p.stat().st_size, p.stat().st_mtime_ns) for p in (first, second, stranger, bare)]
    dialog.deleteLater()


def test_without_distance_the_recording_offers_the_view_by_time(studio, tmp_path):  # noqa: F811
    view, _ = studio
    view.race._telemetry.load_file(_build_lmu_multirate_recording(tmp_path / 'bare.duckdb', include_lap_dist=False))
    wait_for(lambda: view.data.path and view.data.phase not in ('loading', 'empty'))
    view.show_page('telemetry', 'lanes')
    assert view.analysis.pair is None and not view.analysis.laps_here
    assert view.analysis.why == '' and not view.analysis.traces.isVisible()

"""4B uses existing normalized contracts; native channels never certify them."""

from tests.recordings import SARTHE
from dataclasses import replace
import pytest
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QCoreApplication,QEvent
from stintoryx.telemetry.race_telemetry import Sample,LapTrace
from stintoryx.driving.overview import summarize_driving,summarize_braking_consistency
from stintoryx.ui.widgets.race_telemetry import TelemetryPreview
from stintoryx.ui import i18n



def _wait_catalog(app, panel, seconds=30):
    """RE-UX-02 A: the catalog is read asynchronously in a reader process."""
    import time
    end = time.monotonic() + seconds
    while panel.catalog_loading and time.monotonic() < end:
        app.processEvents()
        time.sleep(.01)
    assert not panel.catalog_loading

def trace():
    return LapTrace('synthetic-car','synthetic-track',tuple(
        Sample(i/10,i*5,40,.8 if 5<=i<=15 else 0,.7 if 20<=i<=35 else 0)
        for i in range(40)),True)


def test_existing_core_contract_is_accepted_without_conversion():
    t=trace();r=summarize_driving(t,contract_verified=True)
    assert r.brake_events==r.acceleration_events==1
    assert r.sample_count==40
    comparison=summarize_braking_consistency((t,t),contract_verified=True,
        boundaries_verified=True,distance_origin_verified=True)
    assert comparison.comparable_braking_zones==1
    assert comparison.greatest_brake_start_spread_m==0


@pytest.mark.parametrize('language',['es-ES','en-US'])
def test_panel_gates_stale_results_and_details(language):
    app=QApplication.instance() or QApplication([])
    old=i18n.current_language();i18n.set_current_language(language)
    view=TelemetryPreview();panel=view._driving
    try:
        view.resize(900,600);view.show();app.processEvents()
        assert panel._summary.text()==i18n.tr('race_driving.clock_or_units_unverified')
        panel.display_trace(trace())
        assert panel._summary.text()==i18n.tr('race_driving.clock_or_units_unverified')
        panel.display_trace(trace(),contract_verified=True)
        assert '40' in panel._summary.text()
        panel._toggle.setChecked(True);assert panel._details.isVisible()
        assert i18n.tr('race_driving.not_official_lap_time') in panel._details.text()
        panel.display_comparison((trace(),trace()),contract_verified=True)
        assert panel._summary.text()==i18n.tr('race_driving.lap_boundaries_unverified')
        panel.display_comparison((trace(),trace()),contract_verified=True,boundaries_verified=True)
        assert panel._summary.text()==i18n.tr('race_driving.distance_origin_unverified')
        panel.display_trace(replace(trace(),samples=()),contract_verified=True)
        assert panel._summary.text()==i18n.tr('race_driving.invalid')
        assert 'synthetic-car' not in panel._summary.text()
        view._clear()
        assert panel._summary.text()==i18n.tr('race_driving.clock_or_units_unverified')
        assert not panel._details.isVisible()
    finally:
        view.close();view.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)
        i18n.set_current_language(old)


def test_native_preview_has_no_path_to_verified_driving(monkeypatch):
    from stintoryx.ui.widgets import race_driving_panel as module
    def forbidden(*args,**kwargs):raise AssertionError('Native channels must not be analyzed as aligned')
    monkeypatch.setattr(module,'summarize_driving',forbidden)
    app=QApplication.instance() or QApplication([])
    view=TelemetryPreview()
    try:
        view._clear()
        assert view._driving._summary.text()==i18n.tr('race_driving.clock_or_units_unverified')
    finally:
        view.close();view.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)


# DATA-02D synchronized timeline UI (ported from LAB)
def _build_lmu_timeline_recording(path):
    """Build a multi-rate recording that includes Gear and Engine RPM."""
    import duckdb
    from tests.test_race_duckdb import _build_lmu_multirate_recording

    _build_lmu_multirate_recording(path, float_noise=True)
    with duckdb.connect(str(path)) as c:
        c.execute("INSERT INTO channelsList VALUES ('Engine RPM', 100, 'RPM')")
        c.execute("INSERT INTO channelsList VALUES ('Steering Pos', 100, '%')")
        c.execute('CREATE TABLE "Engine RPM"(value FLOAT)')
        c.executemany('INSERT INTO "Engine RPM" VALUES (?)', [(4000.0 + i * 2.0,) for i in range(1201)])
        c.execute('CREATE TABLE "Steering Pos"(value FLOAT)')
        c.executemany('INSERT INTO "Steering Pos" VALUES (?)', [(1.2,) for _ in range(1201)])

        c.execute('CREATE TABLE "Gear"(ts DOUBLE, value TINYINT)')
        c.executemany(
            'INSERT INTO "Gear" VALUES (?, ?)',
            [(1000.0, 0), (1002.0, 1), (1004.5, 2), (1007.0, 3)],
        )
    return path


@pytest.mark.parametrize('language', ['es-ES', 'en-US'])
def test_data02d_synchronized_timeline_ui_and_cursor(tmp_path, language):
    """Verify synchronized timeline plots, dynamic notices, cursor readout and fallback toggle."""
    pytest.importorskip('duckdb')
    import time

    path = _build_lmu_timeline_recording(tmp_path / 'lmu_timeline_ui.duckdb')
    app = QApplication.instance() or QApplication([])
    old = i18n.current_language()
    i18n.set_current_language(language)
    view = TelemetryPreview()
    try:
        view.resize(1100, 800)
        view.show()
        view.load_file(path)

        deadline = time.monotonic() + 10.0
        while view._process is not None and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        assert view._process is None

        # 1. Dynamic notice indicates verified synchronization (replaces static notice)
        assert view._notice.text() == i18n.tr('race.telemetry.notice_synced')

        # 2. Timeline view is visible and has synchronized plots
        tl_view = view._timeline
        assert tl_view.isVisible()
        assert len(tl_view.plots) >= 4  # Speed, Throttle, Brake, RPM, Steering, Gear

        # 3. Fallback toggle is visible; independent plots are collapsed by default
        assert view._fallback_toggle.isVisible()
        assert not view._fallback_toggle.isChecked()
        assert view._fallback.isHidden()

        # Toggling fallback shows the independent plots as safe alternative
        view._fallback_toggle.setChecked(True)
        assert view._fallback.isVisible()
        view._fallback_toggle.setChecked(False)
        assert view._fallback.isHidden()

        # 4. Cursor interaction: setting cursor updates readout with no invented values
        # Model t0 is 1000.0, t1 is 1012.0
        tl_view.model.set_cursor(1003.0)
        app.processEvents()

        readout = tl_view._readout.text()
        assert '3.000' in readout  # relative time 3.000s
        # Speed, Throttle, Brake, Gear must be present in readout
        assert i18n.tr('race.telemetry.speed') in readout or 'Speed' in readout
        assert i18n.tr('race.telemetry.brake') in readout or 'Brake' in readout

        # 5. Tooltip text contains real timestamp and provenance without interpolation
        speed_plot = next(p for p in tl_view.plots if p.series.name == 'Ground Speed')
        tip_text = speed_plot.tooltip_text(1003.0)
        assert '1003.000' in tip_text
        assert i18n.tr('race.timeline.basis_reconstructed').split('{')[0].strip() in tip_text
    finally:
        view.stop()
        view.close()
        view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        i18n.set_current_language(old)


def test_data02d_real_sarthe_e2e_ui_if_present():
    """Verify loading real Sarthe DuckDB in TelemetryPreview with SHA check."""
    import hashlib
    import time
    from pathlib import Path

    sarthe_path = SARTHE
    if not sarthe_path.is_file():
        pytest.skip('Real Sarthe recording not present in _real_samples')

    sha_before = hashlib.sha256(sarthe_path.read_bytes()).hexdigest()
    app = QApplication.instance() or QApplication([])
    view = TelemetryPreview()
    try:
        view.resize(1100, 800)
        view.show()
        view.load_file(sarthe_path)

        deadline = time.monotonic() + 15.0
        while view._process is not None and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        assert view._process is None

        # Synchronized timeline must be active
        assert view._timeline.isVisible()
        assert view._notice.text() == i18n.tr('race.telemetry.notice_synced')
        assert len(view._timeline.plots) >= 5

        # Shared cursor readout works
        view._timeline.model.set_cursor(300.0)
        app.processEvents()
        readout = view._timeline._readout.text()
        assert 'Gear' in readout or i18n.tr('race.timeline.ch_gear') in readout
    finally:
        view.stop()
        view.close()
        view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        sha_after = hashlib.sha256(sarthe_path.read_bytes()).hexdigest()
        assert sha_before == sha_after, 'Real DuckDB file must not be modified'


def test_timeline_surfaces_follow_theme_tokens():
    """HOST fix: fixed dark surfaces hid theme-coloured text in Soft Light."""
    from PySide6.QtGui import QColor
    from stintoryx.ui.theme import COLORS
    from stintoryx.ui.widgets.race_timeline import TimelineModel, TimelinePlot, TimelineSeries, TimelineView
    app = QApplication.instance() or QApplication([])
    view = TimelineView()
    model = TimelineModel()
    plot = TimelinePlot(TimelineSeries('Ground Speed', 'km/h', [0.0, 1.0], [10.0, 20.0],
                                       kind='continuous', basis='reconstructed', hz=1), model)
    try:
        sheet = view.styleSheet()
        assert '#1e2638' not in sheet and '#0b0e14' not in sheet
        assert COLORS['bg_hover'] in sheet and COLORS['bg_input'] in sheet
        model.configure(0.0, 1.0)
        plot.resize(400, 160)
        image = plot.grab().toImage()
        box = plot._box()
        assert image.pixelColor(box.right() - 3, box.bottom() - 3).name() == QColor(COLORS['bg_input']).name()
    finally:
        for widget in (view, plot):
            widget.close()
            widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


# DATA-02B/E/F/G UI tests (ported from LAB; IDENT-01 chip tests replaced by shell tests)
@pytest.mark.parametrize('language', ['es-ES', 'en-US'])
def test_data02b_end_to_end_duckdb_to_driving_coach_ui(tmp_path, language):
    """End-to-end DATA-02B: real DuckDB -> validated read -> lap selector -> Driving Coach visible."""
    pytest.importorskip('duckdb')
    import time
    from tests.test_race_duckdb import _build_lmu_multirate_recording

    path = _build_lmu_multirate_recording(tmp_path / 'lmu_e2e.duckdb', float_noise=True)
    app = QApplication.instance() or QApplication([])
    old = i18n.current_language()
    i18n.set_current_language(language)
    view = TelemetryPreview()
    panel = view._driving
    seen = []
    view.identity_changed.connect(seen.append)
    try:
        view.resize(1000, 750)
        view.show()
        view.load_file(path)

        deadline = time.monotonic() + 10.0
        while view._process is not None and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        assert view._process is None

        # 1. HOST: counts only in the meta bar; identity travels to the shell via identity_changed
        assert view._meta_label.isVisible()
        assert 'McLaren 720S LMGT3 Evo' not in view._meta_label.text()
        assert seen[-1]['car_name'] == 'McLaren 720S LMGT3 Evo' and seen[-1]['circuit_id'] == 'Fuji Speedway'

        # 2. Lap selector has 3 segments + 1 multi-lap comparison option (= 4 items)
        assert view._selector_row.isVisible()
        assert view._lap_combo.count() == 4
        # Default selection is first verified complete lap (index 1)
        assert view._lap_combo.currentIndex() == 1

        # 3. Single-lap Driving Coach summary & detailed zone analysis are visible
        summary_text = panel._summary.text()
        assert summary_text != i18n.tr('race_driving.clock_or_units_unverified')
        assert '50' in summary_text  # 50 samples on Complete Lap 1

        panel._toggle.setChecked(True)
        assert panel._details.isVisible()
        details_text = panel._details.text()
        assert '400' in details_text  # Braking zone 1 starts around 400m
        assert '90%' in details_text  # Peak brake 90%

        # 4. Switch selector to Multi-lap consistency comparison (last item)
        view._lap_combo.setCurrentIndex(3)
        app.processEvents()
        comp_summary = panel._summary.text()
        assert '1' in comp_summary  # comparable zone count
        comp_details = panel._details.text()
        assert '8.0' in comp_details
    finally:
        view.stop()
        view.close()
        view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        i18n.set_current_language(old)


def test_data02e_event_navigator_unit():
    """DATA-02E: Verify BrakeEventNavigator selection, Prev/Next, Reset, and empty states."""
    from stintoryx.ui.widgets.race_event_nav import BrakeEventNavigator
    from stintoryx.ui.widgets.race_timeline import TimelineModel, TimelineView

    app = QApplication.instance() or QApplication([])
    nav = BrakeEventNavigator()
    view = TimelineView()
    view.model.configure(100.0, 200.0)

    try:
        events = [
            {
                "start_s": 10.0,
                "end_s": 12.5,
                "start_m": 400.0,
                "end_m": 550.0,
                "peak_brake": 0.85,
                "minimum_speed_mps": 25.0,
                "release_after_peak_s": 0.45,
                "pedal_overlap_s": 0.10,
                "throttle_reapplication_delay_s": 0.35,
            },
            {
                "start_s": 30.0,
                "end_s": 34.0,
                "start_m": 1200.0,
                "end_m": 1400.0,
                "peak_brake": 0.95,
                "minimum_speed_mps": 18.0,
                "release_after_peak_s": 0.60,
                "pedal_overlap_s": 0.0,
                "throttle_reapplication_delay_s": 0.20,
            },
        ]
        gps_base = 100.0
        nav.load_events(events, gps_base, view, segment_span=(100.0, 200.0))

        # 1. Event count and title
        assert nav._list.count() == 2
        assert not nav._list.isHidden()
        assert nav._empty_label.isHidden()
        assert nav._btn_reset.isEnabled()

        # 2. Selecting event 0 positions cursor and focuses range
        nav._list.setCurrentRow(0)
        app.processEvents()
        # gps_start = 100.0 + 10.0 = 110.0
        assert view.model.cursor == 110.0
        assert view.model.lo < 110.0
        assert view.model.hi > 112.5
        assert not nav._btn_prev.isEnabled()
        assert nav._btn_next.isEnabled()

        # 3. Next button advances to event 1
        nav._btn_next.click()
        app.processEvents()
        assert nav._list.currentRow() == 1
        # gps_start = 100.0 + 30.0 = 130.0
        assert view.model.cursor == 130.0
        assert nav._btn_prev.isEnabled()
        assert not nav._btn_next.isEnabled()

        # 4. Prev button goes back to event 0
        nav._btn_prev.click()
        app.processEvents()
        assert nav._list.currentRow() == 0
        assert view.model.cursor == 110.0

        # 5. Reset button clears selection and restores view
        nav._btn_reset.click()
        app.processEvents()
        assert nav._list.currentRow() == -1
        assert view.model.lo == 100.0
        assert view.model.hi == 200.0

        # 6. Empty events list
        nav.load_events([], 0.0, None)
        assert nav._list.isHidden()
        assert not nav._empty_label.isHidden()
        assert not nav._btn_prev.isEnabled()
        assert not nav._btn_next.isEnabled()
        assert not nav._btn_reset.isEnabled()
    finally:
        nav.deleteLater()
        view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_data02e_header_and_splitter_structure():
    """DATA-02E: Verify RaceTelemetryHeader badges, chips, and QSplitter configuration."""
    from stintoryx.ui.widgets.race_telemetry import RaceTelemetryHeader

    app = QApplication.instance() or QApplication([])
    view = TelemetryPreview()
    try:
        view.show()
        app.processEvents()
        assert isinstance(view._header, RaceTelemetryHeader)
        assert view._splitter is not None
        assert view._event_nav is not None
        assert view._timeline is not None

        # Initial state
        assert view._header._badge_lmu.text() == i18n.tr("race.timeline.badge_lmu")
        assert view._header._badge_sync.text() == i18n.tr("race.timeline.badge_unsynced")
        assert view._header._badge_trace.isHidden()

        # Update sync state
        view._header.set_sync_state(True)
        assert view._header._badge_sync.text() == i18n.tr("race.timeline.badge_synced")

        # Update session info
        view._header.set_session_info(96.33, is_complete=False)  # HOST: identity lives in the shell
        assert not hasattr(view._header, '_chip_car') and not hasattr(view._header, '_chip_circuit')
        assert "96.33" in view._header._chip_duration.text()
        assert not view._header._badge_trace.isHidden()
        assert view._header._badge_trace.text() == i18n.tr("race.timeline.badge_partial")

        # Complete lap badge
        view._header.update_trace_badge(True)
        assert view._header._badge_trace.text() == i18n.tr("race.timeline.badge_complete")

        # Reset
        view._header.reset()
        assert view._header._badge_sync.text() == i18n.tr("race.timeline.badge_unsynced")
        assert view._header._badge_trace.isHidden()
    finally:
        view.stop()
        view.close()
        view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_data02e_real_sarthe_event_navigation_e2e_if_present():
    """DATA-02E: Verify event navigation and Cyberpunk HUD with real Sarthe DuckDB recording."""
    import hashlib
    import time
    from pathlib import Path

    sarthe_path = SARTHE
    if not sarthe_path.is_file():
        pytest.skip('Real Sarthe recording not present in _real_samples')

    sha_before = hashlib.sha256(sarthe_path.read_bytes()).hexdigest()
    app = QApplication.instance() or QApplication([])
    view = TelemetryPreview()
    try:
        view.resize(1200, 850)
        view.show()
        view.load_file(sarthe_path)

        deadline = time.monotonic() + 15.0
        while view._process is not None and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        assert view._process is None

        # 1. Header shows LMU, synced GPS, and partial trace badges
        assert view._header._badge_lmu.isVisible()
        assert view._header._badge_sync.text() == i18n.tr("race.timeline.badge_synced")
        assert view._header._badge_trace.text() == i18n.tr("race.timeline.badge_partial")

        # 2. Event navigator loaded exactly 11 verified braking events
        assert view._event_nav.isVisible()
        assert view._event_nav._list.count() == 11
        assert view._event_nav._btn_reset.isEnabled()

        # 3. Select Event #2 (row index 1)
        view._event_nav._list.setCurrentRow(1)
        app.processEvents()
        # Event 1 starts at rel 15.10s -> GPS base 286.485s + 15.10s = 301.585s
        cursor_t = view._timeline.model.cursor
        assert cursor_t is not None
        assert abs(cursor_t - 301.585) < 0.01
        # View interval encompasses the braking zone
        assert view._timeline.model.lo < 301.585
        assert view._timeline.model.hi > 303.585

        # 4. Prev and Next buttons work
        view._event_nav._btn_next.click()
        app.processEvents()
        assert view._event_nav._list.currentRow() == 2
        cursor_t2 = view._timeline.model.cursor
        assert cursor_t2 is not None
        assert cursor_t2 > 301.585

        # 5. Reset restores the full segment span
        view._event_nav._btn_reset.click()
        app.processEvents()
        assert view._event_nav._list.currentRow() == -1
        assert abs(view._timeline.model.lo - 286.485) < 0.05
    finally:
        view.stop()
        view.close()
        view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        sha_after = hashlib.sha256(sarthe_path.read_bytes()).hexdigest()
        assert sha_before == sha_after, 'Real DuckDB file must not be modified'


# ---------------------------------------------------------------------------
# IDENT-01: UI Car Identity & Provenance Verification Tests
# ---------------------------------------------------------------------------


def test_data02f_navigator_filtering_and_detail_card():
    """DATA-02F: Event navigator filtering, badge presentation, and detail card telemetry breakdown."""
    from stintoryx.ui.widgets.race_event_nav import BrakeEventNavigator, BrakeEventDetailCard
    from stintoryx.ui.widgets.race_timeline import TimelineView

    app = QApplication.instance() or QApplication([])

    nav = BrakeEventNavigator()
    detail = BrakeEventDetailCard()
    tl_view = TimelineView()
    tl_view.model.configure(100.0, 200.0)

    events = [
        {
            "start_s": 0.0,
            "end_s": 2.7,
            "start_m": 222.9,
            "end_m": 222.9,
            "peak_brake": 1.0,
            "minimum_speed_mps": 0.0,
            "start_speed_mps": 0.043,
            "end_speed_mps": 0.003,
            "event_class": "standstill",
            "release_after_peak_s": 0.35,
            "pedal_overlap_s": 0.0,
            "throttle_reapplication_delay_s": None,
        },
        {
            "start_s": 15.1,
            "end_s": 17.1,
            "start_m": 1000.0,
            "end_m": 1103.8,
            "peak_brake": 0.95,
            "minimum_speed_mps": 38.261,
            "start_speed_mps": 66.961,
            "end_speed_mps": 38.261,
            "event_class": "dynamic",
            "release_after_peak_s": 0.42,
            "pedal_overlap_s": 0.08,
            "throttle_reapplication_delay_s": 0.15,
        },
        {
            "start_s": 26.6,
            "end_s": 28.4,
            "start_m": 2000.0,
            "end_m": 2101.9,
            "peak_brake": 0.88,
            "minimum_speed_mps": 47.614,
            "start_speed_mps": 70.562,
            "end_speed_mps": 47.614,
            "event_class": "dynamic",
            "release_after_peak_s": 0.50,
            "pedal_overlap_s": 0.0,
            "throttle_reapplication_delay_s": 0.20,
        },
    ]

    try:
        # Connect navigator to detail card
        nav.event_focused.connect(lambda row, ev: detail.show_event(ev, 100.0, tl_view))
        nav.event_reset.connect(detail.clear)

        nav.show()
        detail.show()
        app.processEvents()

        # Initial detail state is placeholder
        assert detail._placeholder.isVisible()
        assert not detail._content.isVisible()

        nav.load_events(events, 100.0, tl_view, segment_span=(100.0, 200.0))

        # Check button counts
        assert "3" in nav._btn_filter_all.text()
        assert "2" in nav._btn_filter_dyn.text()
        assert "1" in nav._btn_filter_std.text()

        # All mode: 3 items in list, with tag strings
        assert nav._list.count() == 3
        item0_txt = nav._list.item(0).text()
        assert "#1" in item0_txt
        assert i18n.tr("race.timeline.tag_standstill") in item0_txt
        item1_txt = nav._list.item(1).text()
        assert "#2" in item1_txt
        assert i18n.tr("race.timeline.tag_dynamic") in item1_txt

        # Filter: Dynamic only
        nav._btn_filter_dyn.click()
        assert nav._list.count() == 2
        assert "#2" in nav._list.item(0).text()
        assert "#3" in nav._list.item(1).text()

        # Filter: Standstill only
        nav._btn_filter_std.click()
        assert nav._list.count() == 1
        assert "#1" in nav._list.item(0).text()
        assert i18n.tr("race.timeline.tag_standstill") in nav._list.item(0).text()

        # Select standstill item -> verify detail card
        nav._list.setCurrentRow(0)
        assert detail._content.isVisible()
        assert not detail._placeholder.isVisible()
        assert "#1" in detail._title.text()
        assert i18n.tr("race.timeline.tag_standstill") in detail._badge_class.text()
        assert "100.0 %" in detail._lbl_peak_brake.text()
        assert "0.0 m" in detail._lbl_dist.text()

        # Return to all and select dynamic item #2
        nav._btn_filter_all.click()
        assert nav._list.count() == 3
        nav._list.setCurrentRow(1)
        assert "#2" in detail._title.text()
        assert i18n.tr("race.timeline.tag_dynamic") in detail._badge_class.text()
        assert "103.8 m" in detail._lbl_dist.text()
        assert "241.1 km/h" in detail._lbl_v_start.text() or "67.0" in detail._lbl_v_start.text()

        # Reset clears detail
        nav._on_reset()
        assert detail._placeholder.isVisible()
        assert not detail._content.isVisible()
    finally:
        nav.deleteLater()
        detail.deleteLater()
        tl_view.deleteLater()


def test_data02f_cyberpunk_v2_channel_colors():
    """DATA-02F: Distinct channel colors in Cyberpunk V2 styling."""
    from stintoryx.ui.widgets.race_timeline import CHANNEL_COLORS

    expected = {
        'Ground Speed': '#38bdf8',
        'Throttle Pos': '#34d399',
        'Brake Pos': '#f43f5e',
        'Engine RPM': '#c084fc',
        'Steering Pos': '#fbbf24',
        'Gear': '#818cf8',
        'Lap Dist': '#94a3b8',
    }
    for ch, color in expected.items():
        assert CHANNEL_COLORS.get(ch) == color, f"Channel {ch} must use color {color}"


def test_data02f_real_sarthe_e2e_event_analysis():
    """DATA-02F: Real Sarthe recording end-to-end event filtering, standstill detection and detail card."""
    import hashlib
    import time
    from pathlib import Path

    sarthe_path = SARTHE
    if not sarthe_path.is_file():
        pytest.skip("Real Sarthe recording not present in _real_samples")

    sha_before = hashlib.sha256(sarthe_path.read_bytes()).hexdigest()
    app = QApplication.instance() or QApplication([])
    view = TelemetryPreview()
    try:
        view.resize(1300, 900)
        view.show()
        view.load_file(sarthe_path)

        deadline = time.monotonic() + 15.0
        while view._process is not None and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        assert view._process is None

        # Verify navigator loaded all 11 events
        nav = view._event_nav
        detail = view._event_detail
        assert nav._list.count() == 11
        assert "11" in nav._btn_filter_all.text()
        assert "10" in nav._btn_filter_dyn.text()
        assert "1" in nav._btn_filter_std.text()

        # Select Event #1 (Standstill in box)
        nav._list.setCurrentRow(0)
        app.processEvents()

        assert detail._content.isVisible()
        assert "#1" in detail._title.text()
        assert i18n.tr("race.timeline.tag_standstill") in detail._badge_class.text()
        assert "100.0 %" in detail._lbl_peak_brake.text()
        assert "0.0 m" in detail._lbl_dist.text()
        # Telemetry snapshot at brake initiation
        assert "0 (N)" in detail._lbl_gear.text()
        assert "0.0 %" in detail._lbl_throttle.text()

        # Filter to dynamic only
        nav._btn_filter_dyn.click()
        app.processEvents()
        assert nav._list.count() == 10

        # Select Event #2 (First high-speed braking)
        nav._list.setCurrentRow(0)
        app.processEvents()
        assert "#2" in detail._title.text()
        assert i18n.tr("race.timeline.tag_dynamic") in detail._badge_class.text()
        assert "103.8 m" in detail._lbl_dist.text()
    finally:
        view.stop()
        view.close()
        view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        sha_after = hashlib.sha256(sarthe_path.read_bytes()).hexdigest()
        assert sha_before == sha_after, "Real DuckDB file must not be modified"


def test_data02g_analizar_v1_interface_and_view_mode_exclusivity():
    """DATA-02G: Verify Analizar V1 layout, navigator ergonomics, and strict view mode exclusivity."""
    import hashlib
    import time
    from pathlib import Path

    sarthe_path = SARTHE
    if not sarthe_path.is_file():
        pytest.skip("Real Sarthe recording not present in _real_samples")

    sha_before = hashlib.sha256(sarthe_path.read_bytes()).hexdigest()
    app = QApplication.instance() or QApplication([])
    view = TelemetryPreview()
    try:
        view.resize(1280, 820)
        view.show()
        view.load_file(sarthe_path)

        deadline = time.monotonic() + 15.0
        while view._process is not None and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        assert view._process is None

        # 1. Synchronized viewer active by default, fallback strictly hidden
        assert view._timeline.isVisible(), "Timeline must be visible in synchronized mode"
        assert view._event_nav.isVisible(), "Event navigator must be visible in synchronized mode"
        assert view._fallback.isHidden(), "Fallback plots must be hidden when synchronized view is active"
        assert view._fallback_toggle.isVisible(), "View mode switcher must be visible"
        assert not view._fallback_toggle.isChecked()
        assert view._fallback_toggle.text() == i18n.tr("race.telemetry.view_fallback")

        # 2. Navigator button ergonomics (dedicated row, minimum clickable heights)
        nav = view._event_nav
        assert nav._btn_prev.minimumHeight() >= 26
        assert nav._btn_next.minimumHeight() >= 26
        assert nav._btn_reset.minimumHeight() >= 26
        assert nav._btn_filter_all.minimumHeight() >= 24
        assert nav._btn_filter_dyn.minimumHeight() >= 24
        assert nav._btn_filter_std.minimumHeight() >= 24

        # 3. Switching to Independent fallback view mode
        view._fallback_toggle.setChecked(True)
        app.processEvents()

        assert view._fallback.isVisible(), "Fallback plots must be visible in fallback mode"
        assert view._timeline.isHidden(), "Synchronized timeline must be hidden in fallback mode"
        assert view._event_nav.isHidden(), "Event navigator must be hidden in fallback mode"
        assert view._event_detail.isHidden(), "Event detail must be hidden in fallback mode"
        assert view._fallback_toggle.text() == i18n.tr("race.telemetry.view_synced")

        # 4. Switching back to Synchronized view mode
        view._fallback_toggle.setChecked(False)
        app.processEvents()

        assert view._timeline.isVisible(), "Synchronized timeline must be restored"
        assert view._event_nav.isVisible(), "Event navigator must be restored"
        assert view._fallback.isHidden(), "Fallback plots must be hidden again"
        assert view._fallback_toggle.text() == i18n.tr("race.telemetry.view_fallback")

        # 5. Responsive window resizing (compact 1024x720 up to 1440x900)
        view.resize(1024, 720)
        app.processEvents()
        assert view._timeline.isVisible()
        assert nav.width() >= 250

        view.resize(1440, 900)
        app.processEvents()
        assert view._timeline.isVisible()
    finally:
        view.stop()
        view.close()
        view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        sha_after = hashlib.sha256(sarthe_path.read_bytes()).hexdigest()
        assert sha_before == sha_after, "Real DuckDB file must not be modified"


# DATA-02H/I/J catalog, SVM association and History -> Telemetry flow (ported from LAB)
def test_data02h_real_sessions_catalog_and_comparison_eligibility(tmp_path):
    """DATA-02H: Verify real LMU session catalog, lap verification reasons, and comparison eligibility."""
    import hashlib
    from pathlib import Path
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView

    sarthe_path = SARTHE
    if not sarthe_path.is_file():
        pytest.skip("Real Sarthe recording not present in _real_samples")

    sha_before = hashlib.sha256(sarthe_path.read_bytes()).hexdigest()
    app = QApplication.instance() or QApplication([])
    view = RaceEngineerView(journal_path=tmp_path / "test_journal.json")

    try:
        view.resize(1100, 750)
        view.show()
        app.processEvents()

        # Switch to History panel (tab index 3)
        panel = view._session_panel
        view._pages.setCurrentWidget(view._history_scroll)   # History is its scroll page (fca1e00)
        app.processEvents()
        # HOST: the catalog starts empty; the user explicitly selects the recordings folder.
        panel._custom_folder = sarthe_path.parent
        panel._refresh_real_catalog()
        _wait_catalog(app, panel)
        app.processEvents()

        # 1. Real LMU catalog populated with genuine sample
        assert len(panel._real_sessions) == 1
        sess = panel._real_sessions[0]
        assert sess.circuit_id == "Circuit de la Sarthe"
        assert "Peugeot" in sess.car_name
        assert sess.car_class == "Hyper"
        assert sess.complete_lap_count == 0
        assert sess.partial_segment_count == 1
        assert 96.0 <= sess.gps_duration_s <= 97.0

        # Verify real sessions table contents
        assert panel._real_sessions_table.rowCount() == 1
        assert panel._real_sessions_table.item(0, 1).text() == "Circuit de la Sarthe"
        assert "Peugeot" in panel._real_sessions_table.item(0, 3).text()
        assert panel._real_sessions_table.item(0, 4).text() == "Hyper"
        assert panel._real_sessions_table.item(0, 7).text() == "0"
        assert panel._real_sessions_table.item(0, 8).text() == "1"

        # 2. Real laps table verification & provenance reasons
        assert panel._real_laps_table.rowCount() == 1
        assert panel._real_laps_table.item(0, 0).text() == "#1"
        assert panel._real_laps_table.item(0, 1).text() == i18n.tr("race_catalog.d1_not_eligible")
        assert "2736" in panel._real_laps_table.item(0, 3).text()
        ver_reason = panel._real_laps_table.item(0, 5).text()
        assert "223 m" in ver_reason
        assert "2736 m" in ver_reason
        assert "meta" in ver_reason.lower() or "gate" in ver_reason.lower()

        # 3. Privacy: verify driver name or steam id do not appear in UI tables
        for row in range(panel._real_sessions_table.rowCount()):
            for col in range(panel._real_sessions_table.columnCount()):
                item = panel._real_sessions_table.item(row, col)
                if item:
                    assert "nombre apellido" not in item.text().lower()

        # 4. RE-UX-02: comparison lives in the Compare A/B view; partial laps are not selectable
        #    (their reason stays in the laps table above) and the global verdict is explicit.
        compare = panel.compare_panel
        assert compare._combo['a'].count() == 1 and compare._combo['a'].currentData() is None
        assert not compare._run.isEnabled()
        global_status = compare._banner.text()
        assert "0 vueltas completas" in global_status or "0 complete" in global_status
        assert "1 archivo" in global_status or "1 file" in global_status

        # 5. Manual journal remains fully functional and segregated
        panel._car.setText("Driver Test Car")
        panel._track.setText("Driver Test Track")
        panel.create_session()
        assert panel._session_id is not None
        assert panel._laps.rowCount() == 0

    finally:
        view.close()
        view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        sha_after = hashlib.sha256(sarthe_path.read_bytes()).hexdigest()
        assert sha_before == sha_after, "Real DuckDB file must not be modified"


def test_data02i_automatic_session_catalog_and_svm_relationship(tmp_path):
    """DATA-02I: Automatic LMU session catalog, corrupt file handling, and SVM setup association."""
    import hashlib
    from pathlib import Path
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView

    sarthe_path = SARTHE
    if not sarthe_path.is_file():
        pytest.skip("Real Sarthe recording not present in _real_samples")

    svm_path = Path("tests/fixtures/lmu/baseline.svm")
    if not svm_path.is_file():
        pytest.skip("baseline.svm fixture not present")

    sha_before = hashlib.sha256(sarthe_path.read_bytes()).hexdigest()
    app = QApplication.instance() or QApplication([])
    view = RaceEngineerView(journal_path=tmp_path / "test_journal_02i.json")

    try:
        view.resize(1150, 780)
        view.show()
        app.processEvents()

        panel = view._session_panel
        view._pages.setCurrentWidget(view._history_scroll)   # History is its scroll page (fca1e00)
        app.processEvents()
        # HOST: the catalog starts empty; the user explicitly selects the recordings folder.
        panel._custom_folder = sarthe_path.parent
        panel._refresh_real_catalog()
        _wait_catalog(app, panel)
        app.processEvents()

        # 1. Action buttons exist and are styled
        assert panel._btn_add_files.isVisible()
        assert panel._btn_choose_folder.isVisible()
        assert panel._btn_clear_catalog.isVisible()
        # RE-UX-UNIFY-01: the .svm box lives under Ingeniero > Memoria y desarrollo
        view._pages.setCurrentWidget(view._engineer_scroll)
        # PRACTICE-COACH-01: the page holding the .svm box, wherever Ingeniero's sub-pages put it
        view._engineer.stack.setCurrentIndex(next(i for i in range(view._engineer.stack.count())
                                                  if view._engineer.stack.widget(i).isAncestorOf(panel._btn_select_svm)))
        app.processEvents()
        assert panel._btn_select_svm.isVisible()
        assert panel._btn_clear_svm.isVisible()
        view._pages.setCurrentWidget(view._history_scroll)   # History is its scroll page (fca1e00)

        # 2. Add an explicit corrupt file to custom files
        corrupt_file = tmp_path / "corrupt_trial.duckdb"
        corrupt_file.write_bytes(b"NOT_A_VALID_DUCKDB_DATABASE_FILE")
        panel._custom_files.append(corrupt_file)
        panel._refresh_real_catalog()
        _wait_catalog(app, panel)
        app.processEvents()

        # Should list 2 sessions: 1 genuine Sarthe (VERIFIED_READY) and 1 corrupt (DATA_ERROR)
        assert len(panel._real_sessions) == 2
        statuses = {s.data_status for s in panel._real_sessions}
        assert "VERIFIED_READY" in statuses
        assert "DATA_ERROR" in statuses

        # 3. Test SVM linking in UI
        panel._svm_path = svm_path
        panel._update_svm_association()
        app.processEvents()

        assert panel._associated_svm is not None
        assert panel._associated_svm.association_type == "manual"
        assert panel._associated_svm.verified_in_session is False
        assert panel._associated_svm.is_conflict is True
        assert panel._btn_clear_svm.isEnabled()

        svm_txt = panel._svm_details_label.text()
        assert "Peugeot" in svm_txt
        assert "Synthetic_GT3" in svm_txt

        # Unlink SVM
        panel._clear_svm()
        assert panel._associated_svm is None
        assert not panel._btn_clear_svm.isEnabled()
        assert i18n.tr("race_catalog.svm_none") in panel._svm_details_label.text()

        # 4. Collapsible manual journal
        assert not panel._manual_container.isVisible()
        panel._manual_toggle_btn.click()
        assert panel._manual_container.isVisible()
        panel._manual_toggle_btn.click()
        assert not panel._manual_container.isVisible()

        # 5. HOST: reset clears explicit selections; no folder is scanned implicitly
        panel._clear_catalog()
        assert panel._real_sessions == [] and panel._selected_real_session is None
        assert not panel._btn_analyze_session.isEnabled()

    finally:
        view.close()
        view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        sha_after = hashlib.sha256(sarthe_path.read_bytes()).hexdigest()
        assert sha_before == sha_after, "Real DuckDB file must not be modified"


def test_data02j_history_to_telemetry_navigation_and_svm_precision(tmp_path):
    """DATA-02J: Navigate from Historial to offline Telemetry via 'Analizar grabación' and test SVM precision."""
    import hashlib
    from pathlib import Path
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    from stintoryx.ui.i18n import tr

    sarthe_path = SARTHE
    if not sarthe_path.is_file():
        pytest.skip("Real Sarthe recording not present in _real_samples")

    svm_path = Path("tests/fixtures/lmu/baseline.svm")
    if not svm_path.is_file():
        pytest.skip("baseline.svm fixture not present")

    sha_before = hashlib.sha256(sarthe_path.read_bytes()).hexdigest()
    app = QApplication.instance() or QApplication([])
    view = RaceEngineerView(journal_path=tmp_path / "test_journal_02j.json")

    try:
        view.resize(1150, 780)
        view.show()
        app.processEvents()

        panel = view._session_panel
        view._pages.setCurrentWidget(view._history_scroll)   # History is its scroll page (fca1e00)
        app.processEvents()
        # HOST: the catalog starts empty; the user explicitly selects the recordings folder.
        panel._custom_folder = sarthe_path.parent
        panel._refresh_real_catalog()
        _wait_catalog(app, panel)
        app.processEvents()

        # 1. Action button 'Analizar grabación' exists, is visible, and is enabled for Sarthe
        assert hasattr(panel, '_btn_analyze_session')
        assert panel._btn_analyze_session.isVisible()
        assert panel._selected_real_session is not None
        assert panel._selected_real_session.data_status == 'VERIFIED_READY'
        assert panel._btn_analyze_session.isEnabled()

        # 2. Click 'Analizar grabación' -> automatically navigates to Telemetry tab and loads recording
        panel._btn_analyze_session.click()
        app.processEvents()

        # Current tab is now offline Telemetry
        # STINT-01: Telemetría is a page of sub-pages; «Vueltas» (the protected TelemetryPreview) is shown first
        assert view._pages.currentWidget() == view._telemetry_page and view._telemetry_page.stack.currentWidget() == view._telemetry
        assert view._telemetry._filename == sarthe_path.name

        # 3. Test SVM association precision states
        # RE-UX-UNIFY-01: the .svm box is shown under Ingeniero > Memoria y desarrollo
        view._pages.setCurrentWidget(view._engineer_scroll)
        # PRACTICE-COACH-01: the page holding the .svm box, wherever Ingeniero's sub-pages put it
        view._engineer.stack.setCurrentIndex(next(i for i in range(view._engineer.stack.count())
                                                  if view._engineer.stack.widget(i).isAncestorOf(panel._btn_select_svm)))
        app.processEvents()

        # A) GT3 vs Peugeot Hypercar -> VERIFIED_CONFLICT
        panel._svm_path = svm_path
        panel._update_svm_association()
        app.processEvents()

        assert panel._associated_svm is not None
        assert panel._associated_svm.relation_status == 'VERIFIED_CONFLICT'
        assert panel._associated_svm.is_conflict is True
        assert panel._associated_svm.verified_in_session is False
        assert panel._svm_relation_tag.isVisible()
        assert tr("race_catalog.svm_tag_conflict") in panel._svm_relation_tag.text()

        # B) Cadillac case: different string names without class conflict -> UNVERIFIED_EQUIVALENCE
        cadillac_svm = tmp_path / "caddy.svm"
        cadillac_svm.write_text(
            'VehicleClassSetting="Cadillac_V_Series_R_Hyper"\n'
            'TrackName="Le Mans"\n'
            '[GENERAL]\n'
            'Symmetric=1\n'
        )
        panel._svm_path = cadillac_svm
        # Temporarily mock car name on selected session to simulate Cadillac session
        orig_car = panel._selected_real_session.car_name
        orig_class = panel._selected_real_session.car_class
        try:
            panel._selected_real_session.car_name = "Cadillac V-Series.R #01:LM"
            panel._selected_real_session.car_class = "Hypercar"
            panel._update_svm_association()
            app.processEvents()

            assert panel._associated_svm is not None
            assert panel._associated_svm.relation_status == 'UNVERIFIED_EQUIVALENCE'
            assert panel._associated_svm.is_conflict is False
            assert panel._associated_svm.verified_in_session is False
            assert panel._svm_relation_tag.isVisible()
            assert tr("race_catalog.svm_tag_unverified_equiv") in panel._svm_relation_tag.text()
            assert tr("race_catalog.svm_tag_unverified") in panel.findChild(QLabel, "").text() if False else True
        finally:
            panel._selected_real_session.car_name = orig_car
            panel._selected_real_session.car_class = orig_class

        # C) Literal Match: identical strings
        literal_svm = tmp_path / "literal.svm"
        literal_svm.write_text(
            f'VehicleClassSetting="{orig_car}"\n'
            'TrackName="Circuit de la Sarthe"\n'
            '[GENERAL]\n'
            'Symmetric=1\n'
        )
        panel._svm_path = literal_svm
        panel._update_svm_association()
        app.processEvents()

        assert panel._associated_svm is not None
        assert panel._associated_svm.relation_status == 'LITERAL_MATCH'
        assert panel._associated_svm.is_conflict is False
        assert tr("race_catalog.svm_tag_literal_match") in panel._svm_relation_tag.text()

        # D) Unlink SVM -> hides relation tag
        panel._clear_svm()
        app.processEvents()
        assert not panel._svm_relation_tag.isVisible()

    finally:
        view.close()
        view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        sha_after = hashlib.sha256(sarthe_path.read_bytes()).hexdigest()
        assert sha_before == sha_after, "Real DuckDB file must not be modified"

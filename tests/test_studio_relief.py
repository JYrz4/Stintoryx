"""Glass and Home: colour means measured lap time only, and earlier preferences survive."""
import pytest

from tests.test_stintoryx_studio import studio, wait_for  # noqa: F401  (fixture)


def trace(slow=(), verified=True):
    from stintoryx.telemetry.race_telemetry import LapTrace, Sample
    samples, clock = [], 0.
    for metre in range(0, 4001, 20):
        speed = 40. if any(a <= metre < b for a, b in slow) else 50.
        samples.append(Sample(clock, float(metre), speed, 0., 1.))
        clock += 20 / speed
    return LapTrace('coche', 'circuito', tuple(samples), verified)


def test_colour_only_marks_the_stretch_where_time_was_measured():
    from stintoryx.ui.studio.relief import compare
    found = compare(trace(), trace(slow=((2000, 2400),)))
    assert len(found.stretches) == 1
    worst = found.worst
    assert 1900 <= worst.start_m <= 2050 and 2350 <= worst.end_m <= 2500 and worst.start_m < worst.peak_m < worst.end_m
    assert worst.seconds == pytest.approx(2., abs=.05) and sum(found.seconds) == pytest.approx(2., abs=.05)
    assert set(found.signs) == {0, 1}
    gained = compare(trace(slow=((2000, 2400),)), trace())
    assert gained.worst is None and set(gained.signs) == {0, -1}
    assert compare(trace(), trace(verified=False)) is None          # not comparable: neutral terrain, no figure


def test_map_keeps_gaps_and_stays_inside_the_lap():
    from stintoryx.ui.studio.relief import lap_posts
    lap = trace()
    end = lap.samples[-1].time_s
    ticks = round(end * 10)
    points = [(float(i), 0.) for i in range(ticks + 40)]
    keep = [i for i in range(len(points)) if not 200 <= i < 260]
    track = {'status': 'ready', 'timed': True, 'times': [100 + i / 10 for i in range(len(points))],
             'segments': [{'indices': keep, 'points': [points[i] for i in keep]}]}
    posts = lap_posts(track, {'gps_span': (101., 101. + end), 'trace': lap})
    assert posts and [p.joined for p in posts].count(False) == 2    # the start and the gap
    assert 0 <= posts[0].distance and posts[-1].distance <= 4000
    assert all(p.value == pytest.approx(180.) for p in posts)
    assert lap_posts(track, {'gps_span': None, 'trace': lap}) == ()


def test_glass_is_the_default_and_keeps_the_earlier_theme(studio):  # noqa: F811
    from stintoryx.ui.studio.skin import COLORS, IDENTITIES, identity_palette, luminance
    view, _settings = studio
    stored = view.layouts.settings
    assert view.theme == 'glass' and not view.color_menu.isEnabled()
    view.change_theme('silverstone')
    view.change_theme('dia')
    assert stored.value('theme') == 'silverstone' and stored.value('appearance') == 'dia'
    assert COLORS['act'] == '#f7ad1e'

    def contrast(a, b):
        low, high = sorted((luminance(a), luminance(b)))
        return (high + .05) / (low + .05)
    for variant in IDENTITIES:
        p = identity_palette(variant)
        for ground in ('bg', 'bg_input', 'bg_hover'):
            assert min(contrast(p[ink], p[ground]) for ink in ('text', 'text_dim', 'accent')) >= 4.5
        assert contrast(p['on_act'], p['act']) >= 4.5
        assert min(contrast(p[key], p['bg']) for key in ('loss_text', 'gain')) >= 4.5
        assert min(contrast(p['control'], p[ground]) for ground in ('bg', 'bg_input', 'bg_hover')) >= 3


def test_home_reads_a_whole_demo_lap_and_picks_laps_with_the_keyboard(studio, tmp_path):  # noqa: F811
    pytest.importorskip('duckdb')
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from scripts import demo_lap
    view, _settings = studio
    home = view.home
    assert home.track.unit == 'm' and home.now.isVisible() and home.focus.isHidden()       # reference circuit, labelled
    path = tmp_path / 'DEMO.duckdb'
    laps = demo_lap.build(path)
    view.race._telemetry.load_file(path)
    wait_for(lambda: view.data.laps and home.track.posts and home.track.unit == 'km/h')
    assert min(seconds for _, seconds in view.data.laps) == pytest.approx(min(laps))
    first = home.track.comparison
    assert not home.delta.property('even') and home.delta.text().startswith('+0,4')
    assert first and first.worst and home.analyze.isVisible()
    home.pace.setFocus()
    QTest.keyClick(home.pace, Qt.Key_Right)
    assert home.chosen is not None and home.track.comparison != first
    view.resize(940, 660)
    QTest.qWait(200)
    assert view.width() == 940 and home.width() <= view.home_area.viewport().width()
    home.analyze.click()
    assert view.page == 'telemetry' and not home.isVisible()


def catalogue(*sessions):
    """The index the catalogue keeps on disk; each session: circuit, date, lap times."""
    files = {}
    for n, (circuit, date, times) in enumerate(sessions):
        laps = [{'lap_number': k + 1, 'lap_uid': f'{n}:{k}', 'recorded_lap_time_s': t, 'complete_lap_verified': True,
                 'verification_status': 'verified', 'time_source': 'lmu_lap_time'} for k, t in enumerate(times)]
        files[f'C:/no/{n}.duckdb'] = {'session': {
            'file_sha256': f'{n:064x}', 'file_name': f'{n}.duckdb', 'file_path': f'C:/no/{n}.duckdb', 'car_name': 'Coche',
            'car_class': 'GT3', 'circuit_id': circuit, 'track_layout': circuit, 'session_type': 'Practice',
            'session_date': f'{date}T10_00_00Z', 'raw_metadata': {}, 'laps': laps}}
    return {'files': files}


def test_home_tells_the_history_of_one_circuit_and_never_mixes_an_unlisted_recording(studio, tmp_path):  # noqa: F811
    pytest.importorskip('duckdb')
    import json
    from scripts import demo_lap
    view, _settings = studio
    home, page = view.home, view.race._coach_page
    page.index_path.parent.mkdir(parents=True, exist_ok=True)
    page.index_path.write_text(json.dumps(catalogue(
        ('Uno', '2026-11-01', (101., 100., 102.)), ('Uno', '2026-11-08', (99., 98., 100.)), ('Uno', '2026-11-15', (98., 97., 99.)),
        ('Dos', '2026-12-01', (60., 61.)))), encoding='utf-8')
    view.refresh()
    assert home.season.key.endswith('|Dos|Dos') and home.best.text() == '1:00,000'        # the latest one
    assert [row['identity']['circuit'] for row in home.season.recent] == ['Dos', 'Uno', 'Uno', 'Uno']
    home.where.setCurrentIndex(home.where.findText('Uno, Coche'))
    home.where.activated.emit(home.where.currentIndex())
    assert home.best.text() == '1:37,000' and [row['median'] for row in home.evolution.rows] == [101., 99., 98.]
    assert '3,00' in home.headline.text() and 'sin confirmar' in home.headline.text()     # weather and setup unknown
    assert home.lap.isHidden() and home.pace.chosen is None
    path = tmp_path / 'suelta.duckdb'
    demo_lap.build(path)
    view.race._telemetry.load_file(path)
    wait_for(lambda: view.data.laps and home.track.posts)
    assert home.season.key == '' and not home.season.rows and home.headline.text() == 'Grabación abierta'
    page.index_path.write_text('{ roto', encoding='utf-8')                                # a damaged index is not an error here
    view.refresh()
    assert not home.season.contexts and home.best.text() == '3:43,300'


def test_every_text_of_home_has_english():
    import ast
    from pathlib import Path
    from stintoryx.ui.studio import home
    from stintoryx.ui.studio.texts import ENGLISH
    tree = ast.parse(Path(home.__file__).read_text(encoding='utf-8'))
    shown = ('ui', 'label', 'Figure', 'Shelf', 'picker', 'action')
    asked = {call.args[0].value for call in ast.walk(tree) if isinstance(call, ast.Call) and call.args
             and getattr(call.func, 'id', '') in shown and isinstance(call.args[0], ast.Constant) and call.args[0].value}
    # sentences kept in a variable first: assignments, never docstrings
    asked |= {part.value for node in ast.walk(tree) if isinstance(node, ast.Assign) for part in ast.walk(node.value)
              if isinstance(part, ast.Constant) and isinstance(part.value, str) and ' ' in part.value and part.value[0].isupper()} - set(home.MONTHS.values())
    assert len(asked) > 40 and not {words for words in asked if words not in ENGLISH and words != '—'}


def test_names_the_recording_lacks_are_left_out():
    from stintoryx.ui.studio.home import kind, place
    lost = 'NO DISPONIBLE'
    assert place({'circuit': 'Uno', 'layout': lost}) == 'Uno' and place({'circuit': lost, 'layout': lost}) == 'Circuito sin nombre'
    assert kind({'type': lost}) == '' and kind({'type': 'Practice'}) == 'Práctica'

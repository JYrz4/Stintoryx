"""RACE-LOG-02: post-race analysis from LMU result files and NEXO race logs (SYNTHETIC races only; no real file is
read or written)."""
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.sessions import race_analysis as ra
from stintoryx.sessions import race_results
from tests.test_race_log import Race, _files, _logged, _xml

START = '2026/11/18 20:51:34'
PACE = {'Me': 91.0, 'Ahead': 90.5, 'Behind': 92.0, 'GT': 100.0}


def _lap(n, et, time_s, p, pit=False, ve=None, ve_used=0.025, fuel=None, fuel_used=0.016):
    ve = 0.6 - 0.025 * n if ve is None else ve
    fuel = 0.5 - 0.016 * n if fuel is None else fuel
    return (f'<Lap num="{n}" p="{p}" et="{et:.4f}" s1="30" s2="30" s3="30" fuel="{fuel:.3f}" fuelUsed="{fuel_used:.3f}" '
            f've="{ve:.3f}" veUsed="{ve_used:.3f}" twfl="{1 - n / 100:.3f}" twfr="{1 - n / 100:.3f}" twrl="{1 - n / 100:.3f}" '
            f'twrr="{1 - n / 100:.3f}" FL="0,Medium" FR="0,Medium" RL="0,Medium" RR="0,Medium"{" pit=\"1\"" if pit else ""}>'
            f'{time_s:.4f}</Lap>')


def _driver(name, cls, laps, *, player=False, position=1, class_position=1, grid=1, class_grid=1, stops=0,
            finish='Finished Normally'):
    return (f'<Driver><Name>{name}</Name><isPlayer>{int(player)}</isPlayer><VehName>{name} car</VehName>'
            f'<CarType>{name} type</CarType><CarClass>{cls}</CarClass><Position>{position}</Position>'
            f'<ClassPosition>{class_position}</ClassPosition><GridPos>{grid}</GridPos><ClassGridPos>{class_grid}</ClassGridPos>'
            f'<Laps>{len(laps)}</Laps><Pitstops>{stops}</Pitstops><FinishStatus>{finish}</FinishStatus>'
            f'<BestLapTime>90.0</BestLapTime>{"".join(laps)}</Driver>')


def race_xml(path, *, laps=8, stop_lap=4, me_laps=None, players=('Me',), kind='Race', extra_session='', incidents=(),
             finish='Finished Normally'):
    """Three Hyper cars and one GT3. 'Me' starts 3rd, passes 'Behind'... 'Ahead' never stops; you stop on stop_lap."""
    def run(name, count, stop=None, start=72.4):
        out, et = [], start
        for n in range(1, count + 1):
            t = PACE[name] + (10 if n == 1 else 0) + (5 if stop and n == stop else 0) + (35 if stop and n == stop + 1 else 0)
            out.append((n, et, t))
            et += t
        return out
    me = run('Me', me_laps or laps, stop_lap)
    ahead, behind, gt = run('Ahead', laps), run('Behind', laps), run('GT', laps - 1)

    def place(name, n):
        # overall order at each lap: by laps done, then crossing time (what LMU's p means)
        ends = {k: dict((m, e + t) for m, e, t in v) for k, v in (('Me', me), ('Ahead', ahead), ('Behind', behind), ('GT', gt))}
        key = lambda k: (-sum(1 for x in ends[k].values() if x <= ends[name][n] + 1e-6),
                         max((x for x in ends[k].values() if x <= ends[name][n] + 1e-6), default=1e9))
        return sorted(ends, key=key).index(name) + 1
    lap_xml = lambda name, rows, stop=None: [_lap(n, e, t, place(name, n), pit=stop == n) for n, e, t in rows]
    final = {'Ahead': 1, 'Behind': 2, 'Me': 3} if stop_lap else {'Ahead': 1, 'Me': 2, 'Behind': 3}
    drivers = [_driver('Me', 'Hyper', lap_xml('Me', me, stop_lap), player='Me' in players, position=final['Me'],
                       class_position=final['Me'], grid=3, class_grid=3, stops=1 if stop_lap else 0, finish=finish),
               _driver('Ahead', 'Hyper', lap_xml('Ahead', ahead), player='Ahead' in players, position=1, class_position=1,
                       grid=1, class_grid=1),
               _driver('Behind', 'Hyper', lap_xml('Behind', behind), position=final['Behind'],
                       class_position=final['Behind'], grid=2, class_grid=2),
               _driver('GT', 'GT3', lap_xml('GT', gt), position=4, class_position=1, grid=4, class_grid=1)]
    stream = ''.join(f'<Incident et="{et}">{who}(0) reported contact ({mag}) with another vehicle {other}(1)</Incident>'
                     for et, who, mag, other in incidents)
    path.write_text(f'''<?xml version="1.0"?><rFactorXML><RaceResults><TimeString>{START}</TimeString>
<DateTime>1795031180</DateTime><TrackVenue>Fuji Speedway</TrackVenue><TrackCourse>Fuji Speedway</TrackCourse>
{extra_session}<{kind}><TimeString>{START}</TimeString><Minutes>30</Minutes><Laps>2147483647</Laps><Stream>{stream}</Stream>
{"".join(drivers)}</{kind}></RaceResults></rFactorXML>''', encoding='utf-8')
    return path


# ------------------------------------------------------------------------------------------------ core
def test_lap_times_start_at_lmus_et_and_class_positions_match_the_final_result(tmp_path):
    a = ra.analyze(race_xml(tmp_path / 'r.xml'), 'Race')
    laps = a['laps']
    assert laps[1]['et_start'] == pytest.approx(laps[0]['et']) and laps[0]['et_start'] == pytest.approx(72.4)
    assert [l['cp'] for l in laps][-1] == 3 and a['checks']['class_position'] == {'calculated': 3, 'lmu': 3, 'same': True}
    assert all(l['cp'] <= l['p'] for l in laps)                       # never behind your own overall place
    assert a['source'] == 'lmu' and a['race']['class_size'] == 3 and a['race']['laps_setting'] is None


def test_stints_stops_and_strategy_are_measured_or_calculated(tmp_path):
    a = ra.analyze(race_xml(tmp_path / 'r.xml'), 'Race')
    assert [(s['first'], s['last']) for s in a['stints']] == [(1, 4), (5, 8)]
    stop = a['stops'][0]
    assert stop['lap'] == 4 and stop['loss_s'] == pytest.approx(96 + 126 - 2 * 91.0, abs=0.05)
    assert a['laps'][4]['out'] and not a['laps'][3]['out']
    kinds = {l['key']: l for l in a['strategy']['lines']}
    assert a['strategy']['status'] == 'evaluated' and kinds['stops']['evidence'] == 'measured'
    assert kinds['stops']['stopped'] == 1 and kinds['pace']['evidence'] == 'calculated'
    assert kinds['ve_load']['start_pct'] == pytest.approx(60.0) and kinds['ve_load']['need_pct'] == pytest.approx(20.0)
    assert all(l['evidence'] in ('measured', 'calculated') for l in a['strategy']['lines'])
    json.dumps(a, allow_nan=False)


def test_timeline_orders_start_contacts_stops_and_finish_and_groups_repeated_reports(tmp_path):
    a = ra.analyze(race_xml(tmp_path / 'r.xml', incidents=[(120.0, 'Me', 50.1, 'Behind'), (121.5, 'Me', 300.2, 'Behind'),
                                                         (122.0, 'Me', 80.0, 'Behind'), (400.0, 'Behind', 90.0, 'Me')]),
                   'Race')
    kinds = [e['kind'] for e in a['events']]
    assert kinds[0] == 'start' and kinds[-1] == 'finish' and 'stop' in kinds
    contacts = [e for e in a['events'] if e['kind'] == 'contact']
    assert [(c['reports'], c['magnitude'], c['other'], c['lap']) for c in contacts] == [(3, 300.2, 'Behind', 1),
                                                                                       (1, None, 'Behind', 4)]
    assert a['summary']['contacts'] == 2
    ets = [e['et'] for e in a['events'][1:-1] if e['et'] is not None]
    assert ets == sorted(ets)


def test_a_retirement_has_no_final_check_and_few_laps_give_no_evaluation(tmp_path):
    a = ra.analyze(race_xml(tmp_path / 'r.xml', me_laps=3, stop_lap=None, finish='DNF'), 'Race')
    assert a['checks']['class_position']['same'] is None
    assert a['strategy'] == {'status': 'insufficient', 'reason': 'few_laps', 'lines': []}


@pytest.mark.parametrize('kwargs,reason', [({'players': ('Me', 'Ahead')}, 'ambiguous_player'),
                                           ({'players': ()}, 'no_player'), ({'kind': 'Qualify'}, 'not_a_race')])
def test_incompatible_results_are_refused_with_their_reason(tmp_path, kwargs, reason):
    path = race_xml(tmp_path / 'r.xml', **kwargs)
    with pytest.raises(ValueError, match=reason):
        ra.analyze(path, 'Qualify' if kwargs.get('kind') else 'Race')


def test_a_file_with_several_sessions_analyses_only_the_race_and_a_missing_one_is_refused(tmp_path):
    quali = '<Qualify><TimeString>2026/11/18 20:40:00</TimeString><Driver><Name>Me</Name><isPlayer>1</isPlayer></Driver></Qualify>'
    path = race_xml(tmp_path / 'r.xml', extra_session=quali)
    assert ra.analyze(path, 'Race')['race']['session'] == 'Race'
    with pytest.raises(ValueError, match='session_missing'):
        ra.analyze(path, 'Race2')
    listed = ra.races(tmp_path)['races']
    assert [(r['session'], r['source']) for r in listed] == [('Race', 'lmu')]


def test_no_data_lists_nothing_and_never_fails(tmp_path):
    assert ra.races(None, tmp_path / 'no_logs') == {'races': [], 'skipped': {}}
    assert ra.races(tmp_path / 'missing', tmp_path / 'no_logs') == {'races': [], 'skipped': {}}
    (tmp_path / 'broken.xml').write_text('<rFactorXML><RaceResults>', encoding='utf-8')
    assert ra.races(tmp_path, tmp_path / 'no_logs') == {'races': [], 'skipped': {'malformed': 1}}


# ------------------------------------------------------------------------------------------------ NEXO logs
def test_a_nexo_log_of_the_same_race_adds_its_gaps_and_flags(tmp_path):
    path, race = _logged(tmp_path, laps=3)
    results = tmp_path / 'results'
    results.mkdir()
    _xml(results / 'race.xml', [1, 1, 1], mtime=race.now + 5)
    listed = ra.races(results, tmp_path / 'logs')['races']
    assert len(listed) == 1 and listed[0]['source'] == 'lmu' and listed[0]['log'] == str(path)
    a = ra.analyze(results / 'race.xml', 'Race', listed[0]['log'], str(results))
    assert a['source'] == 'lmu+nexo' and a['log']['status'] == 'merged' and a['log']['all_match']
    assert any(l['gap_behind_s'] is not None for l in a['laps'])


def test_a_log_of_another_session_or_a_damaged_one_is_not_used(tmp_path):
    path, race = _logged(tmp_path, laps=3)
    results = tmp_path / 'results'
    results.mkdir()
    _xml(results / 'race.xml', [1, 1, 1], vehicle='Car Z', mtime=race.now + 5)
    a = ra.analyze(results / 'race.xml', 'Race', str(path), str(results))
    assert a['source'] == 'lmu' and a['log']['status'] == 'log_other_session'
    assert all(l['gap_behind_s'] is None for l in a['laps'])
    bad = tmp_path / 'logs' / 'bad.jsonl'
    bad.write_text('{"t": "nope"}\n', encoding='utf-8')
    assert ra.analyze(results / 'race.xml', 'Race', str(bad), str(results))['log']['status'] == 'log_invalid'


def test_a_race_only_nexo_logged_shows_your_laps_and_no_rivals(tmp_path):
    path, _race = _logged(tmp_path, laps=4)
    listed = ra.races(None, tmp_path / 'logs')['races']
    assert [r['source'] for r in listed] == ['nexo']
    a = ra.analyze_log(path)
    assert a['source'] == 'nexo' and a['positions']['class'] == [] and a['class_stops'] is None
    assert [l['lap'] for l in a['laps']] == [1, 2, 3, 4] and a['strategy']['reason'] == 'no_class'
    assert a['window'] is None


# ------------------------------------------------------------------------------------------------ telemetry
def _recording(name, circuit='Fuji Speedway', kind='Race'):
    return {'path': f'X:/rec/{name}', 'file_name': name, 'circuit': circuit, 'session_type': kind}


def test_only_a_recording_of_that_very_race_is_offered(tmp_path):
    a = ra.analyze(race_xml(tmp_path / 'r.xml'), 'Race')
    start = datetime.fromtimestamp(a['window']['start_ts'], timezone.utc)
    stamp = lambda minutes: (start.timestamp() + minutes * 60)
    name = lambda minutes, kind='R': f"Fuji Speedway_{kind}_{datetime.fromtimestamp(stamp(minutes), timezone.utc):%Y-%m-%dT%H_%M_%SZ}.duckdb"
    good = _recording(name(1))
    assert ra.match_recordings(a['window'], [good]) == [good['path']]
    assert ra.match_recordings(a['window'], [_recording(name(1, 'P'), kind='Practice')]) == []
    assert ra.match_recordings(a['window'], [_recording(name(1), circuit='Sebring International Raceway')]) == []
    assert ra.match_recordings(a['window'], [_recording(name(-60))]) == []
    assert ra.match_recordings(a['window'], [_recording('no stamp.duckdb')]) == []
    assert ra.match_recordings(None, [good]) == []


# ------------------------------------------------------------------------------------------------ interface
@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _wait(app, condition, seconds=30):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        app.processEvents()
        time.sleep(.02)
    assert condition()


def _linked_session(a, path='X:/rec/race.duckdb', shift_t=0.0, utc_after=60):
    """A SYNTHETIC catalogue recording of the race `a`: same entry, class, circuit and layout, its UTC RecordingTime just
    after LMU's session start, and its laps starting at the XML's session times (+0.05 s) with LMU's lap times."""
    from stintoryx.sessions.race_catalog import RealLapInfo, RealSessionInfo
    rec_utc = datetime.fromtimestamp(a['race']['start_utc'] + utc_after, timezone.utc)
    laps = [RealLapInfo(lap_number=l['lap'] - 1, complete_lap_verified=True, duration_s=l['time_s'], distance_m=4500,
                        start_m=0, end_m=4500, gps_start_s=l['et_start'] + 0.05, gps_end_s=l['et'] + 0.05,
                        verification_status='verified', lap_uid=f"sha:seg{l['lap']}",
                        recorded_lap_time_s=l['time_s'] + shift_t, time_source='lmu_lap_time')
            for l in a['laps'] if l['time_s'] and l['et_start'] is not None]
    meta = {'RecordingTime': f'{rec_utc:%Y-%m-%dT%H_%M_%SZ}', 'CarName': a['race']['vehicle'], 'CarClass': 'Hyper',
            'TrackName': a['race']['track'], 'TrackLayout': a['race']['course'], 'SessionType': 'Race'}
    return RealSessionInfo(session_id='s', file_path=path, file_name=Path(path).name, file_size_bytes=1,
                           file_sha256='sha', circuit_id=a['race']['track'], track_layout=a['race']['course'],
                           car_name=a['race']['vehicle'], car_class='Hyper', session_type='Race',
                           session_date=meta['RecordingTime'], gps_duration_s=3600.0, complete_lap_count=len(laps),
                           partial_segment_count=0, laps=laps, raw_metadata=meta)


def _with_session_utc(path, utc=1795031180):
    s = path.read_text(encoding='utf-8').replace('<Minutes>30</Minutes>', f'<DateTime>{utc}</DateTime><Minutes>30</Minutes>')
    path.write_text(s, encoding='utf-8')
    return path


def test_the_page_lists_analyses_and_opens_a_lap_in_the_confirmed_recording(tmp_path, qapp):
    """RACE-DATA-01: a recording is the race's only when its link is CONFIRMED, and Telemetry opens on its own GPS."""
    from stintoryx.ui.widgets.race_analysis_panel import RaceAnalysisPanel
    from stintoryx.ui.widgets.race_analysis_texts import text
    _with_session_utc(race_xml(tmp_path / 'r.xml'))
    panel = RaceAnalysisPanel(results_dir=tmp_path, log_folder=tmp_path / 'no_logs')
    try:
        a = ra.analyze(tmp_path / 'r.xml', 'Race')
        good = _linked_session(a)
        panel.catalog_sessions = lambda: [good]
        panel.load()
        _wait(qapp, lambda: panel._races.rowCount() == 1)
        panel._races.selectRow(0)
        _wait(qapp, lambda: panel.analysis is not None)
        assert 'P3 (P3 de 3 en clase)' in panel._summary.text() or 'P3 (P3 of 3 in class)' in panel._summary.text()
        assert panel._timeline.rowCount() == len(panel.analysis['events']) and panel._stints.rowCount() == 2
        assert not panel._btn_tel.isEnabled() and text('tel.one', file='race.duckdb') == panel._tel_status.text()
        assert panel.story.links[0]['status'] == 'confirmed'
        asked = []
        panel.telemetry_requested.connect(lambda path, s, e: asked.append((path, s, e)))
        stop_row = next(i for i, e in enumerate(panel.analysis['events']) if e['kind'] == 'stop')
        panel._timeline.selectRow(stop_row)
        assert panel._btn_tel.isEnabled() and panel.chart.marker == 4 and panel.open_telemetry()
        lap = panel.analysis['laps'][3]
        assert asked == [(good.file_path, round(lap['et_start'] + 0.05, 6), round(lap['et'] + 0.05, 6))] or             asked[0][0] == good.file_path and abs(asked[0][1] - (lap['et_start'] + 0.05)) < 1e-6
        twin = _linked_session(a, path='X:/rec/twin.duckdb', shift_t=0.5)            # same hour, other lap times
        panel.catalog_sessions = lambda: [twin]
        panel.show_analysis(panel.analysis)
        panel._timeline.selectRow(stop_row)
        assert not panel._btn_tel.isEnabled() and panel.story.links[0]['status'] == 'incompatible'
    finally:
        panel.stop()
        panel.close()


def test_the_page_explains_when_there_is_nothing_to_analyse(tmp_path, qapp):
    from stintoryx.ui.widgets.race_analysis_panel import RaceAnalysisPanel
    from stintoryx.ui.widgets.race_analysis_texts import text
    panel = RaceAnalysisPanel(results_dir=tmp_path, log_folder=tmp_path / 'no_logs')
    try:
        panel.load()
        _wait(qapp, lambda: panel._status.text() != text('running'))
        assert panel._status.text() == text('none') and panel._races.rowCount() == 0
        panel.results_dir = None
        panel.load()
        _wait(qapp, lambda: panel._status.text() != text('running'))
        assert panel._status.text() == text('no_folder')
    finally:
        panel.stop()
        panel.close()


def test_a_log_only_race_says_rivals_are_not_available(tmp_path, qapp):
    from stintoryx.ui.widgets.race_analysis_panel import PositionChart, summary_text
    from stintoryx.ui.widgets.race_analysis_texts import text
    path, _race = _logged(tmp_path, laps=3)
    a = ra.analyze_log(path)
    assert text('sum.source_nexo', file=path.name) in summary_text(a)
    chart = PositionChart()
    chart.set_data(a)
    assert chart.series[0]['player'] and chart.class_line == []


@pytest.mark.parametrize('size', [(2560, 1440), (3840, 2160)])
def test_the_analysis_fits_1440p_and_4k(tmp_path, qapp, size):
    from PySide6.QtGui import QColor
    from stintoryx.ui.theme import COLORS
    from stintoryx.ui.widgets.race_analysis_panel import RaceAnalysisPanel
    panel = RaceAnalysisPanel(results_dir=tmp_path, log_folder=tmp_path)
    try:
        panel._loaded_once = True
        panel.resize(*size)
        panel.show()
        panel.show_analysis(ra.analyze(race_xml(tmp_path / 'r.xml'), 'Race'))
        qapp.processEvents()
        assert panel.chart.width() > size[0] * 0.8 and panel.chart.height() >= 220
        image = panel.chart.grab().toImage()
        accent = QColor(COLORS['accent'])
        hits = sum(1 for x in range(0, image.width(), 3) for y in range(0, image.height(), 3)
                   if image.pixelColor(x, y) == accent)
        assert hits > 20                                        # your line is drawn
        assert panel.minimumSizeHint().width() <= size[0]
    finally:
        panel.close()


def test_results_parser_keeps_lap_start_times_and_contacts(tmp_path):
    r = race_results.parse(race_xml(tmp_path / 'r.xml', incidents=[(10.0, 'Me', 12.5, 'Ahead')]))
    s = r['sessions'][0]
    assert s['drivers'][0]['laps'][0]['et'] == pytest.approx(72.4)
    assert s['incidents'] == [{'et': 10.0, 'driver': 'Me', 'slot': 0, 'magnitude': 12.5, 'other': 'Ahead'}]

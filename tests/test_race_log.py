"""RACE-LOG-01: saving, crash safety, identity, review and the check against LMU's results (SYNTHETIC races)."""
import json
import os
import time
from datetime import datetime

import pytest

from stintoryx import live
from stintoryx.core import user_data
from stintoryx.live import __main__ as reader
from stintoryx.live import race_log as rl

T0 = datetime(2026, 11, 18, 20, 0, 0).timestamp()
NAME = 'Secret Driver'


class Race:
    """A two-car race fed to the logger exactly as the reader's lines arrive."""

    def __init__(self, folder, uid='u1', now=T0, et=100.0, notify=None):
        self.now, self.et, self.uid, self.ns, self.lap = now, et, uid, 1, 0
        self.states = []
        self.log = rl.RaceLogger(reader.Outbox, notify or self.states.append, folder, clock=lambda: self.now)

    def _base(self, kind):
        self.ns += 1_000_000
        return {'type': kind, 'session_uid': self.uid, 'capture_ns': self.ns, 'contract': live.CONTRACT, 'evidence': 'game'}

    def frame(self, **extra):
        data = dict({'car': 'Car A', 'car_class': 'Hyper', 'track': 'Fuji', 'session_kind': 'Race', 'phase': 5, 'et': self.et,
                     'remaining_s': 1000.0, 'max_laps': 2147483647, 'lap': self.lap, 'lap_dist': 100.0, 'fuel_l': 50.0 - self.lap * 2,
                     'fuel_capacity_l': 110.0, 've': 0.9 - self.lap * 0.03, 'in_pits': False, 'place': 1, 'speed_mps': 70.0}, **extra)
        self.log.observe(dict(self._base('frame'), frame=data))

    def cars(self, place=1, last=92.0):
        rows = [dict(slot=s, place=p, driver=NAME, car=c, car_class='Hyper', laps=self.lap, lap_dist=4000.0, gap_leader_s=g, gap_next_s=g,
                     laps_behind_leader=0, last_s=last, best_s=last, in_pits=False, pit_state=0, pitstops=0, penalties=0, finish=0,
                     is_player=s == 0) for s, p, c, g in ((0, place, 'Car A', 0.0), (1, 3 - place, 'Car B', 2.0))]
        self.log.observe(dict(self._base('standings'), cars=rows))

    def event(self, name, **fields):
        self.log.observe(dict(self._base('event'), event=name, **fields))

    def complete_lap(self, complete=True, time_s=92.0, place=1):
        self.lap += 1
        self.now += time_s
        self.et += time_s
        self.frame()
        self.event('LAP_COMPLETED', lap={'lap_uid': f'{self.uid}:{self.lap}', 'lap_number': self.lap, 'lap_time_s': time_s, 'complete': complete,
                                         'pit': False, 'invalidated': False, 'count_flag': 2, 'impacts': 0, 'time_source': 'lmu_lap_time',
                                         'sectors': {'status': 'missing'}, 'channels': {
                                             'Fuel Level': {'values': [{'first': 52.0 - self.lap * 2, 'last': 50.0 - self.lap * 2}]},
                                             'Virtual Energy': {'values': [{'first': 93.0 - self.lap * 3, 'last': 90.0 - self.lap * 3}]}}})
        self.ns += 3_000_000_000
        self.cars(place, time_s)

    def run(self, laps):
        self.frame()
        self.cars()
        for _ in range(laps):
            self.complete_lap()
        return self


def _files(folder):
    return sorted(folder.glob('*.jsonl')) if folder.is_dir() else []


def test_a_session_without_a_complete_lap_leaves_no_file(tmp_path):
    race = Race(tmp_path).run(0)
    race.complete_lap(complete=False)
    race.log.close()
    assert _files(tmp_path) == [] and race.states == []


def test_the_log_holds_measurements_without_names_or_unaccredited_events(tmp_path):
    race = Race(tmp_path).run(3)
    race.event('IMPACT', magnitude=1.0)
    race.event('DAMAGE', detached=True)
    race.event('PENALTY', count=1, driver=NAME)
    race.log.close()
    path = _files(tmp_path)[0]
    text = path.read_text(encoding='utf-8')
    assert NAME not in text and '"driver"' not in text and 'IMPACT' not in text and 'DAMAGE' not in text
    rows, cut, damaged = rl._read_rows(path)
    assert not cut and not damaged and rows[0]['t'] == 'session' and rows[-1]['t'] == 'end'
    assert {r['t'] for r in rows} >= {'car', 'lap', 'snap', 'event'}
    assert race.states[0]['state'] == 'recording' and race.states[0]['file'] == path.name


def test_the_demo_is_never_saved(tmp_path):
    race = Race(tmp_path)
    race.log.observe({'type': 'frame', 'session_uid': 'demo', 'evidence': 'synthetic', 'capture_ns': 1, 'frame': {'et': 1.0}})
    race.log.observe({'type': 'event', 'session_uid': 'demo', 'event': 'LAP_COMPLETED', 'capture_ns': 2, 'lap': {'complete': True}})
    race.log.close()
    assert _files(tmp_path) == []


def test_a_crash_keeps_every_written_row_and_a_cut_line_is_ignored(tmp_path):
    race = Race(tmp_path).run(3)
    race.log._out.close(3.0)                                   # the process dies: no end row, nothing closed properly
    path = _files(tmp_path)[0]
    with open(path, 'ab') as f:
        f.write(b'{"t":"car","slot"')
    summary = rl.summary(path)
    assert summary['laps'] == 3 and summary['cut'] and not summary['damaged'] and not summary['closed']
    lines = path.read_bytes().split(b'\n')
    lines[2] = b'not json'
    path.write_bytes(b'\n'.join(lines))
    assert rl.summary(path)['damaged']


def test_restart_starts_a_new_log_and_reconnect_continues_with_a_gap(tmp_path):
    first = Race(tmp_path).run(2)
    first.log.close()
    # another reader, same running session (its id may differ after a restart of the tracker)
    again = Race(tmp_path, uid='u2', now=first.now + 30, et=first.et + 30).run(2)
    again.log.close()
    assert len(_files(tmp_path)) == 1 and rl.summary(_files(tmp_path)[0])['gaps'] == 1
    assert rl.summary(_files(tmp_path)[0])['laps'] == 4
    # the session clock went back: a restart, never merged
    restart = Race(tmp_path, uid='u3', now=again.now + 60, et=50.0).run(2)
    restart.log.close()
    assert len(_files(tmp_path)) == 2


def test_an_old_or_different_session_never_continues_a_log(tmp_path):
    first = Race(tmp_path).run(2)
    first.log.close()
    late = Race(tmp_path, uid='u2', now=first.now + rl.RESUME_S + 200, et=first.et + 2000).run(2)
    late.log.close()
    assert len(_files(tmp_path)) == 2


def test_a_write_failure_stops_only_the_log(tmp_path):
    blocked = tmp_path / 'file'
    blocked.write_text('x', encoding='utf-8')
    race = Race(blocked / 'logs').run(2)
    end = time.monotonic() + 5
    while not race.log.failed and time.monotonic() < end:
        race.frame()
        race.cars()
        time.sleep(0.01)
    assert race.log.failed and race.states[-1]['state'] == 'failed'
    race.frame()                                               # nothing raises into the read loop any more
    race.log.close()


def _xml(path, lap_places, stamp=T0, vehicle='Car A', pit_lap=None, mtime=None):
    laps = lambda pos, base: ''.join(
        f'<Lap num="{n}" p="{pos[n - 1]}"{" pit=\'1\'" if n == pit_lap and base else ""}>92.0</Lap>' for n in range(1, len(pos) + 1))
    other = [3 - p for p in lap_places]
    when = datetime.fromtimestamp(stamp - 30).strftime('%Y/%m/%d %H:%M:%S')
    path.write_text(f'''<?xml version="1.0"?><rFactorXML><RaceResults><TimeString>{when}</TimeString><TrackVenue>Fuji</TrackVenue>
<Race><TimeString>{when}</TimeString>
<Driver><Name>Me</Name><isPlayer>1</isPlayer><VehName>{vehicle}</VehName><CarClass>Hyper</CarClass><Laps>{len(lap_places)}</Laps>{laps(lap_places, True)}</Driver>
<Driver><Name>Other</Name><VehName>Car B</VehName><CarClass>Hyper</CarClass><Laps>{len(other)}</Laps>{laps(other, False)}</Driver>
</Race></RaceResults></rFactorXML>''', encoding='utf-8')
    if mtime:
        os.utime(path, (mtime, mtime))


def _logged(tmp_path, laps=3):
    race = Race(tmp_path / 'logs').run(laps)
    race.log.close()
    return _files(tmp_path / 'logs')[0], race


def test_review_recalculates_and_matches_lmu_results(tmp_path):
    path, race = _logged(tmp_path)
    results = tmp_path / 'results'
    results.mkdir()
    _xml(results / 'race.xml', [1, 1, 1], mtime=race.now + 5)
    review = rl.review(path, results)
    check = review['check']
    assert check['status'] == 'checked' and check['all_match'] and check['cars'] == 2
    assert check['counts']['lap_time'] == [6, 6] and check['counts']['place'] == [6, 6] and check['counts']['stops'] == [6, 6]
    assert [l['lap'] for l in review['laps']] == [1, 2, 3] and review['laps'][-1]['fuel_per_lap'] == 2.0
    assert review['laps'][-1]['class_place'] == 1 and review['laps'][-1]['limit'] in ('fuel', 've')


def test_differences_are_reported_and_doubtful_results_are_not_used(tmp_path):
    path, race = _logged(tmp_path)
    results = tmp_path / 'results'
    results.mkdir()
    _xml(results / 'race.xml', [1, 2, 1], pit_lap=2, mtime=race.now + 5)
    check = rl.review(path, results)['check']
    assert not check['all_match'] and {m['field'] for m in check['mismatches']} == {'place', 'stops'}
    _xml(results / 'twin.xml', [1, 1, 1], mtime=race.now + 6)
    assert rl.review(path, results)['check'] == {'status': 'not_checked', 'reason': 'ambiguous_results'}
    for f in results.glob('*.xml'):
        f.unlink()
    _xml(results / 'other_car.xml', [1, 1, 1], vehicle='Car Z', mtime=race.now + 5)
    assert rl.review(path, results)['check']['reason'] == 'no_matching_results'
    assert rl.review(path, None)['check']['reason'] == 'no_results_folder'


def test_delete_only_touches_a_log_of_the_folder(tmp_path):
    path, _race = _logged(tmp_path)
    outside = tmp_path / 'outside.jsonl'
    outside.write_text('{}', encoding='utf-8')
    with pytest.raises(ValueError):
        rl.delete(outside, tmp_path / 'logs')
    with pytest.raises(ValueError):
        rl.delete(tmp_path / 'logs' / '..' / 'outside.jsonl', tmp_path / 'logs')
    rl.delete(path, tmp_path / 'logs')
    assert not path.exists() and outside.exists()


def test_personal_backup_includes_and_restores_the_logs(tmp_path):
    home = tmp_path / 'home'
    logs = home / 'data' / 'race_logs'
    logs.mkdir(parents=True)
    (logs / 'a.jsonl').write_text('{"t":"session"}\n', encoding='utf-8')
    backup = user_data.backup('t', dest_root=tmp_path / 'b', source=home)
    assert dict(user_data.verify(backup)) == {'data/race_logs/a.jsonl': 'ok'}
    (logs / 'a.jsonl').write_text('changed', encoding='utf-8')
    user_data.restore(backup, home)
    assert (logs / 'a.jsonl').read_text(encoding='utf-8') == '{"t":"session"}\n'


def test_only_the_game_mapping_can_ask_for_a_log():
    assert reader.validate({'mapping': 'Stintoryx-Test-x', 'race_log': True})['race_log'] is False


def _wait(app, condition, seconds=30):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.005)
    assert condition()


def test_history_panel_lists_reviews_and_deletes_only_after_confirming(tmp_path):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from stintoryx.ui.widgets.race_log_panel import RaceLogPanel
    path, _race = _logged(tmp_path)
    panel = RaceLogPanel(folder=tmp_path / 'logs')
    panel.load()
    _wait(app, lambda: panel._table.rowCount() == 1)
    panel._table.selectRow(0)
    _wait(app, lambda: panel.review is not None)
    assert 'Fuji' in panel._table.item(0, 1).text() and 'V3' in panel._detail.toPlainText() or 'L3' in panel._detail.toPlainText()
    assert panel.delete_selected(confirm=lambda: False) is False and path.exists()
    assert panel.delete_selected(confirm=lambda: True) is True and not path.exists()
    _wait(app, lambda: panel._table.rowCount() == 0)


def test_live_panel_shows_when_the_race_is_being_saved():
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from stintoryx.ui.widgets.race_live_panel import RaceLivePanel
    panel = RaceLivePanel()
    panel._on_item({'type': 'race_log', 'state': 'recording', 'file': 'a.jsonl', 'contract': live.CONTRACT})
    assert 'a.jsonl' in panel._race_log.text()
    panel._on_item({'type': 'race_log', 'state': 'failed', 'reason': 'x', 'contract': live.CONTRACT})
    assert 'a.jsonl' not in panel._race_log.text() and panel._race_log.text()

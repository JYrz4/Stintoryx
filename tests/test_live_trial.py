"""LIVE-TRIAL-G1 tool: bounded, read-only, gate restored, stops on incompatibility, no rival names on disk.
No test opens the game's mapping: a private Stintoryx-Test-* mapping, or a fake view that must never be called."""
import json
import sys
import threading
import uuid

import pytest

from stintoryx import live
from stintoryx.live import layout as L
from stintoryx.live import trial
from stintoryx.live.synthetic import DemoRace, Writer, open_private


def test_only_authorized_stages_and_their_limits(tmp_path):
    with pytest.raises(ValueError, match='stage_not_authorized'):
        trial.run_trial('G4', 60, tmp_path / 'o.jsonl', None)
    with pytest.raises(ValueError, match='seconds_out_of_range'):
        trial.run_trial('G1', 121, tmp_path / 'o.jsonl', None)
    with pytest.raises(ValueError, match='seconds_out_of_range'):
        trial.run_trial('G2', 601, tmp_path / 'o.jsonl', None)
    with pytest.raises(SystemExit):
        trial.main([])                                       # --confirm is required


def test_game_mapping_stops_on_incompatible_headers_without_opening_it(tmp_path):
    opened = []
    summary = trial.run_trial('G1', 5, tmp_path / 'o.jsonl', tmp_path / 'no_headers',
                              view_factory=lambda name: opened.append(name))
    assert summary['stopped_by'] == 'INCOMPATIBLE:headers_missing' and opened == []
    assert live.LIVE_BLOCKED is True and summary['live_blocked_after'] is True    # the gate is back
    line = json.loads((tmp_path / 'o.jsonl').read_text(encoding='utf-8').splitlines()[0])
    assert line['state'] == 'INCOMPATIBLE' and line['contract'] == live.CONTRACT


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows named mappings')
def test_private_mapping_run_is_bounded_and_strips_rival_names(tmp_path):
    name = live.TEST_MAPPING_PREFIX + uuid.uuid4().hex
    block, data = open_private(name)
    race, stop = DemoRace(Writer(data)), threading.Event()

    def produce():
        k = 0
        while not stop.is_set():
            race.step(k / 20)
            k += 1
            stop.wait(0.01)
    thread = threading.Thread(target=produce, daemon=True)
    thread.start()
    try:
        summary = trial.run_trial('G1', 3, tmp_path / 'o.jsonl', None, mapping=name)
    finally:
        stop.set()
        thread.join(2)
        race = data = None
        block.close()
    assert summary['stopped_by'] is None and summary['reads'] > 10 and summary['wall_s'] <= 6
    assert summary['states'].get('LIVE') and summary['region_bytes'] >= L.LAYOUT_SIZE
    assert summary['live_blocked_after'] is True and live.LIVE_BLOCKED is True
    rows = [json.loads(line) for line in (tmp_path / 'o.jsonl').read_text(encoding='utf-8').splitlines()]
    standings = [r for r in rows if r['type'] == 'standings']
    assert standings and all(c['driver'] == '' for r in standings for c in r['cars'])   # no names on disk


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows named mappings')
def test_g2_measures_rates_identity_and_plausibility(tmp_path):
    name = live.TEST_MAPPING_PREFIX + uuid.uuid4().hex
    block, data = open_private(name)
    race, stop = DemoRace(Writer(data)), threading.Event()

    def produce():
        k = 0
        while not stop.is_set():
            race.step(k / 100)              # 100 Hz producer, like LMU's telemetry
            k += 1
            stop.wait(0.01)
    thread = threading.Thread(target=produce, daemon=True)
    thread.start()
    try:
        summary = trial.run_trial('G2', 4, tmp_path / 'o.jsonl', None, mapping=name)
    finally:
        stop.set()
        thread.join(2)
        race = data = None
        block.close()
    m = summary['measured']
    assert summary['stopped_by'] is None and m['synced_reads'] > 50 and m['player_slots'] == [7]
    assert m['torn_share'] is not None and m['torn_share'] <= 0.05 and m['longest_conflict_s'] == 0
    assert m['scoring_update_hz'] > 5 and m['telemetry_update_hz'] > 5
    assert m['telemetry_minus_scoring_s']['max'] == 0 and m['implausible_frames'] == {}   # demo: same clock, sane
    assert live.LIVE_BLOCKED is True


def test_g2_stops_on_a_lasting_player_conflict(tmp_path):
    from stintoryx.live.win32_view import BufferView
    data = L.SharedMemoryLayout()
    w = Writer(data)
    w.session()
    w.cars([{'slot': 7, 'is_player': True}, {'slot': 9, 'is_player': True}])     # two players: never confirmed
    w.telemetry([7, 9], 7)
    summary = trial.run_trial('G2', 6, tmp_path / 'o.jsonl', None, mapping=live.TEST_MAPPING_PREFIX + 'conflict',
                              view_factory=lambda n: BufferView(data))
    assert summary['stopped_by'].startswith('CONFLICT:two_players') and summary['wall_s'] < 5
    assert live.LIVE_BLOCKED is True


def test_g3_compare_pairs_live_laps_with_the_recording(tmp_path):
    pytest.importorskip('duckdb')
    from tests.live_replay import replay
    from tests.test_race_stint import _stint_recording
    rec = _stint_recording(tmp_path / 'rec.duckdb', pit=False)
    _stint, laps, _tracker, _n = replay(rec, hz=100)
    trial_file = tmp_path / 'trial.jsonl'
    trial_file.write_text(''.join(json.dumps({'type': 'event', 'event': 'LAP_COMPLETED', 'lap': lap}) + '\n'
                                  for lap in laps), encoding='utf-8')
    out = trial.compare(trial_file, rec)
    assert out['paired'] == 2 and out['verdict']['lap_times'] and out['verdict']['sectors']
    d = out['diff_live_minus_recording']        # the replay writes only the centre temperature (L/R = centre ± 2)
    assert d['TyresTempCentre']['max'] == 0 and d['TyresPressure']['max'] == 0
    assert abs(out['channel_ratio_live_over_recording']['TyresTempCentre'] - 1) < 0.01
    missing = trial.main(['--compare', str(tmp_path / 'nope.jsonl')])
    assert missing == 2                         # a wrong path is a message, not a traceback


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows named mappings')
def test_reader_keeps_its_cadence(tmp_path):
    name = live.TEST_MAPPING_PREFIX + uuid.uuid4().hex
    block, data = open_private(name)
    race, stop = DemoRace(Writer(data)), threading.Event()
    thread = threading.Thread(target=lambda: [race.step(k / 100) or stop.wait(0.01) for k in range(10 ** 6)
                                              if not stop.is_set()], daemon=True)
    thread.start()
    try:
        summary = trial.run_trial('G3', 3, tmp_path / 'o.jsonl', None, mapping=name)
    finally:
        stop.set()
        thread.join(2)
        race = data = None
        block.close()
    assert summary['reads'] / summary['wall_s'] >= 42          # 50 Hz asked: the read time no longer adds up

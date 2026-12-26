"""RE-TRACK-01: recorded-path core. Synthetic cases check the contract; Sarthe is real LMU data."""

from tests.recordings import SARTHE
import hashlib
import json
import math
from pathlib import Path

import pytest

from stintoryx.tracks.race_spatial_track import (MAX_PLAUSIBLE_SPEED_MPS, build_track, nearest_sample,
                                     position_at)

REAL_SARTHE = SARTHE
R = 6_371_008.8


def spatial(points_m, hz=10, times=None, lat0=60.0):
    """SYNTHETIC spatial block from planar metres (x east, y north) around lat0."""
    lats = [None if p is None else lat0 + math.degrees(p[1] / R) for p in points_m]
    lons = [None if p is None else math.degrees(p[0] / (R * math.cos(math.radians(lat0)))) for p in points_m]
    block = {'status': 'ready', 'latitude': lats, 'longitude': lons, 'hz': hz,
             'times': None, 'time_basis': None, 'phase_uncertainty_s': None, 'time_reason': 'reference_unavailable'}
    if times is not None:
        block.update(times=times, time_basis='reference_tick_by_rate', phase_uncertainty_s=1 / hz, time_reason=None)
    return block


def line(n, step=5.0):
    return [(k * step, 0.0) for k in range(n)]


def test_valid_open_path_keeps_order_and_length():
    track = build_track(spatial(line(11)))
    assert track['status'] == 'ready' and len(track['segments']) == 1
    seg = track['segments'][0]
    assert seg['indices'] == list(range(11))           # recorded order, nothing reordered
    assert seg['points'][0] != seg['points'][-1]        # never closed into a loop
    assert track['length_m'] == pytest.approx(50.0, rel=1e-6)
    assert not track['timed'] and track['time_reason'] == 'reference_unavailable'


def test_invalid_samples_split_segments_without_filling_gaps():
    pts = line(10)
    pts[4] = None                                       # non-finite in the reader -> None
    block = spatial(pts)
    block['latitude'][7] = 95.0                         # out of range
    track = build_track(block)
    assert track['invalid_count'] == 2 and track['valid_count'] == 8
    assert [s['indices'] for s in track['segments']] == [[0, 1, 2, 3], [5, 6], [8, 9]]
    assert track['length_m'] == pytest.approx(5.0 * (3 + 1 + 1), rel=1e-6)  # no bridge across gaps


def test_impossible_jump_is_a_discontinuity():
    pts = line(6) + [(5000.0, 0.0), (5005.0, 0.0)]
    track = build_track(spatial(pts))
    assert track['jump_count'] == 1 and len(track['segments']) == 2
    assert MAX_PLAUSIBLE_SPEED_MPS / 10 < 4975.0


@pytest.mark.parametrize('block, reason', [
    (None, 'no_data'),
    ({'status': 'unavailable', 'reason_code': 'absent'}, 'absent'),
    ({'status': 'ready', 'latitude': [60.0], 'longitude': [0.0, 0.1], 'hz': 10}, 'invalid_payload'),
])
def test_unavailable_inputs(block, reason):
    track = build_track(block)
    assert track['status'] == 'unavailable' and track['reason_code'] == reason and track['segments'] == []


def test_insufficient_stationary_and_implausible():
    assert build_track(spatial([(0.0, 0.0), None, None]))['reason_code'] == 'insufficient_samples'
    assert build_track(spatial([(1.0, 1.0)] * 5))['reason_code'] == 'stationary'
    far = [(k * 10.0, 0.0) for k in range(10)] + [(k * 10.0, 60_000.0) for k in range(10)]
    assert build_track(spatial(far, hz=0.0001))['reason_code'] == 'implausible_extent'


def test_position_follows_measured_ticks_only():
    times = [100.0 + k * 0.1 for k in range(9)]  # one fewer than samples: dropped tail has no time
    track = build_track(spatial(line(10), times=times))
    assert track['timed'] and track['phase_uncertainty_s'] == pytest.approx(0.1)
    hit = position_at(track, 100.25)
    assert hit['index'] == 2 and hit['sample_time'] == pytest.approx(100.2) and hit['age_s'] == pytest.approx(0.05)
    assert position_at(track, 99.9) is None                 # before the first sample
    assert position_at(track, 100.8 + 0.15) is None          # older than one own period: no value
    assert position_at(build_track(spatial(line(10))), 100.25) is None  # no time link -> no marker
    x4, y4 = track['xy_by_index'][4]  # planar frame is centred on the recording's mean position
    near = nearest_sample(track, x4 + 1.0, y4 + 3.0)
    assert near['index'] == 4 and near['time'] == pytest.approx(100.4)
    last = track['segments'][0]['points'][-1]
    assert nearest_sample(track, *last)['time'] is None   # last sample has no reconstructed tick


def test_real_lmu_recording_path_if_present():
    pytest.importorskip('duckdb')
    if not REAL_SARTHE.is_file():
        pytest.skip('Real Sarthe recording not present')
    from stintoryx.telemetry.race_duckdb import read_preview
    before = hashlib.sha256(REAL_SARTHE.read_bytes()).hexdigest()
    report = read_preview(REAL_SARTHE)
    block = report['timeline']['spatial']
    assert block['status'] == 'ready' and block['channels']['latitude'] == {'name': 'GPS Latitude', 'hz': 10, 'unit': 'deg'}
    track = build_track(block)
    assert track['status'] == 'ready' and track['valid_count'] == 964 and track['invalid_count'] == 0
    assert track['jump_count'] == 0 and len(track['segments']) == 1
    laps = report['driving_analysis']['laps']
    lap_dist_span = laps[0]['distance_span_m']
    assert abs(track['length_m'] - lap_dist_span) / lap_dist_span < 0.03  # independent channels agree
    assert track['timed'] and position_at(track, block['times'][100])['index'] == 100
    assert 'DriverName' not in json.dumps(block) and 'SteamID' not in json.dumps(block)
    assert hashlib.sha256(REAL_SARTHE.read_bytes()).hexdigest() == before

"""RE-UX-02 B: A/B lap comparison contract.

Positive cases use SYNTHETIC FIXTURES only (clearly labelled metadata). The real LMU sample
available today has no complete verified lap, so the real-data test asserts the block.
"""

from tests.recordings import SARTHE
from dataclasses import replace
from pathlib import Path

import pytest

from stintoryx.sessions.race_catalog import inspect_real_session
from stintoryx.sessions.race_catalog_async import read_lap
from stintoryx.driving.race_lap_compare import (CompareError, LapChoice, build_comparison, complete_lap_choices,
                                   declared, eligibility)

REAL_SARTHE = SARTHE
LAYOUT = 'Fuji GP (SYNTHETIC FIXTURE)'
CAR = 'Synthetic GT3 (SYNTHETIC FIXTURE)'


def fixture(tmp_path, name, *, layout=LAYOUT, car=CAR, track=None):
    duckdb = pytest.importorskip('duckdb')
    from tests.test_race_duckdb import _build_lmu_multirate_recording
    path = _build_lmu_multirate_recording(tmp_path / name, float_noise=True)
    with duckdb.connect(str(path)) as c:
        rows = [('CarName', car)] if car else []
        rows += [('TrackLayout', layout)] if layout else []
        if rows:
            c.executemany('INSERT INTO metadata VALUES (?, ?)', rows)
        if track:
            c.execute("UPDATE metadata SET value=? WHERE key='TrackName'", [track])
    return inspect_real_session(path)


def payload(choice):
    return read_lap(choice.session.file_path, choice.local_uid, choice.session.file_sha256)


def pick(session, number):
    """D1: choices carry the lap_uid; the number is only how a test names the lap."""
    matches = [lap for lap in session.laps if lap.lap_number == number]
    assert len(matches) == 1
    return LapChoice(session, matches[0].lap_uid)


def test_same_recording_two_verified_laps(tmp_path):
    session = fixture(tmp_path, 'fuji.duckdb')
    choices = complete_lap_choices([session])
    assert [c.lap_number for c in choices] == [1, 2]
    a, b = choices
    assert eligibility(a, b).eligible
    result = build_comparison(a, b, payload(a), payload(b))
    rows = {row['key']: row for row in result['rows']}
    assert rows['gps_duration']['delta'] == pytest.approx(result['b_minus_a_s'], abs=1e-3)
    assert rows['distance']['unit'] == 'm' and rows['gps_duration']['provenance'] == 'gps_time'
    assert len(result['delta_points']) == 101 and result['delta_points'][0][1] == pytest.approx(0)
    assert result['speed_a'][0][0] == 0 and result['speed_b'][0][0] == 0
    assert result['circuit'] == 'Fuji Speedway' and result['layout'] == LAYOUT
    # LMU recorded lap time only shown where the recording has it; never filled in.
    assert rows['lap_time_lmu']['delta'] is None or rows['lap_time_lmu']['a'] is not None


def test_cross_recording_comparison(tmp_path):
    one, two = fixture(tmp_path, 'one.duckdb'), fixture(tmp_path, 'two.duckdb')
    a, b = pick(one, 1), pick(two, 2)
    assert eligibility(a, b).eligible
    result = build_comparison(a, b, payload(a), payload(b))
    assert result['a']['file'] == 'one.duckdb' and result['b']['file'] == 'two.duckdb'


def test_blocking_rules_never_treat_missing_as_equal(tmp_path):
    good = fixture(tmp_path, 'good.duckdb')
    no_layout = fixture(tmp_path, 'nolayout.duckdb', layout=None)
    other_car = fixture(tmp_path, 'othercar.duckdb', car='Other Car (SYNTHETIC FIXTURE)')
    other_track = fixture(tmp_path, 'othertrack.duckdb', track='Other Track (SYNTHETIC FIXTURE)')
    no_car = fixture(tmp_path, 'nocar.duckdb', car=None)
    a = pick(good, 1)
    assert eligibility(a, pick(good, 1)).reason_code == 'same_lap'
    assert eligibility(a, pick(good, 0)).reason_code == 'lap_b_partial'
    assert eligibility(pick(no_layout, 1), pick(no_layout, 2)).reason_code == 'identity_or_time_unverified'
    assert eligibility(a, pick(other_car, 2)).reason_code == 'car_mismatch'
    assert eligibility(pick(no_car, 1), pick(no_car, 2)).reason_code == 'identity_or_time_unverified'
    assert eligibility(a, pick(other_track, 2)).reason_code == 'circuit_mismatch'
    no_gps = replace(good, laps=[replace(lap, gps_start_s=None) for lap in good.laps])
    assert eligibility(pick(no_gps, 1), pick(good, 2)).reason_code == 'identity_or_time_unverified'
    assert eligibility(a, LapChoice(good, good.file_sha256 + ':nope')).reason_code == 'lap_b_missing'
    assert eligibility(None, a, [good]).reason_code == 'insufficient_complete_laps'
    for placeholder in ('', '  ', None):
        assert not declared(placeholder)


def test_not_available_placeholder_in_both_languages():
    from stintoryx.i18n import translate
    for lang in ('es-ES', 'en-US'):
        assert not declared(translate(lang, 'race_catalog.not_available'))


def test_integrity_gates_on_payloads_read_back(tmp_path):
    session = fixture(tmp_path, 'fuji.duckdb')
    a, b = pick(session, 1), pick(session, 2)
    pa, pb = payload(a), payload(b)
    with pytest.raises(CompareError) as err:
        build_comparison(a, b, dict(pa, file_sha256='0' * 64), pb)
    assert err.value.code == 'file_changed'
    with pytest.raises(CompareError) as err:
        build_comparison(a, b, {'error': 'lap_ambiguous'}, pb)
    assert err.value.code == 'lap_ambiguous'
    with pytest.raises(CompareError) as err:
        build_comparison(a, b, dict(pa, lap=dict(pa['lap'], complete_lap_verified=False)), pb)
    assert err.value.code == 'not_complete'
    with pytest.raises(CompareError) as err:   # another segment read back: never accepted
        build_comparison(a, b, pb, pb)
    assert err.value.code == 'identity_changed'
    with pytest.raises(CompareError) as err:
        build_comparison(a, b, dict(pa, session_metadata={'circuit_id': 'Elsewhere'}), pb)
    assert err.value.code == 'identity_changed'
    half = dict(pb['lap'], samples=pb['lap']['samples'][: len(pb['lap']['samples']) // 2])
    with pytest.raises(CompareError) as err:
        build_comparison(a, b, pa, dict(pb, lap=half))
    assert err.value.code == 'distance_incompatible'
    # File modified after cataloguing: the reader refuses before parsing anything.
    with open(session.file_path, 'ab') as stream:
        stream.write(b'\0')
    assert read_lap(session.file_path, a.local_uid, session.file_sha256) == {'error': 'file_changed'}


def test_same_lap_numbers_in_two_files_are_never_confused(tmp_path):
    one, two = fixture(tmp_path, 'one.duckdb'), fixture(tmp_path, 'two.duckdb')
    choices = complete_lap_choices([one, two])
    assert [c.lap_number for c in choices] == [1, 2, 1, 2]
    assert len({c.lap_uid for c in choices}) == 4                        # numbers repeat, uids do not
    assert all(c.lap_uid.startswith(c.session.file_sha256 + ':') for c in choices)
    again = fixture(tmp_path, 'one_copy.duckdb')                          # same bytes, same file contents
    assert [c.local_uid for c in complete_lap_choices([again])] == [c.local_uid for c in choices[:2]]
    a, b = choices[0], choices[2]                                         # lap 1 of each file
    assert eligibility(a, b).eligible
    assert payload(b)['lap']['lap_uid'] == b.local_uid


def test_real_lmu_sample_stays_blocked_if_present():
    pytest.importorskip('duckdb')
    if not REAL_SARTHE.is_file():
        pytest.skip('Real Sarthe recording not present')
    session = inspect_real_session(REAL_SARTHE)
    assert session.data_status == 'VERIFIED_READY' and session.complete_lap_count == 0
    assert complete_lap_choices([session]) == []
    verdict = eligibility(None, None, [session])
    assert not verdict.eligible and verdict.reason_code == 'insufficient_complete_laps'

"""Tests for the session catalog (DATA-02H).

Verifies:
- Read-only scanning of real LMU DuckDB recordings in _real_samples.
- Strict PII filtering (no DriverName, SteamID, personal identifiers).
- Accurate lap verification contracts (complete vs partial with explicit reasons).
- Strict comparison eligibility (insufficient laps, circuit mismatch, layout mismatch, partial laps, eligible).
- Zero-write SHA-256 integrity preservation of real recordings.
"""

from tests.recordings import SAMPLES, SARTHE
from pathlib import Path
import pytest

from stintoryx.sessions.race_catalog import (
    RealLapInfo,
    RealSessionInfo,
    ComparisonEligibility,
    inspect_real_session,
    scan_real_sessions,
    evaluate_comparison_eligibility,
    _get_real_samples_dir,
)
from stintoryx.telemetry.race_duckdb import _digest


SARTHE_EXPECTED_SHA = "f123e74ef26a39d6ce9b64abf0e86b75a20d7fbef0cbcdca98977d3e65ca8914"


@pytest.fixture
def real_sarthe_path() -> Path:
    if not SARTHE.is_file():
        pytest.skip('Real Sarthe recording not present')
    return SARTHE


def test_scan_real_samples_genuine_recording(real_sarthe_path):
    """Scan the genuine recording and verify extracted metadata and GPS duration."""
    sha_pre = _digest(real_sarthe_path).hex()
    assert sha_pre == SARTHE_EXPECTED_SHA

    sessions = scan_real_sessions(directory=SAMPLES)
    assert len(sessions) == 1

    sess = sessions[0]
    assert sess.circuit_id == "Circuit de la Sarthe"
    assert sess.track_layout == "Circuit de la Sarthe"
    assert "Peugeot" in sess.car_name
    assert sess.car_class == "Hyper"
    assert sess.session_type == "Practice"
    assert sess.session_date == "2026-11-08T20_15_27Z"
    assert 96.0 <= sess.gps_duration_s <= 97.0
    assert sess.complete_lap_count == 0
    assert sess.partial_segment_count == 1
    assert sess.data_status == "VERIFIED_READY"
    assert len(sess.laps) == 1

    # Check lap details
    lap = sess.laps[0]
    assert lap.lap_number == 1
    assert lap.complete_lap_verified is False
    assert lap.verification_status == "not_eligible"          # D1: partial segment, crossings missing
    assert lap.lap_uid.startswith(SARTHE_EXPECTED_SHA + ":") and not lap.comparable
    assert lap.time_source == "gps_time" and lap.recorded_lap_time_s is None
    assert 96.0 <= lap.duration_s <= 97.0
    assert 2700.0 <= lap.distance_m <= 2800.0
    assert 220.0 <= lap.start_m <= 225.0
    assert "223 m" in lap.verification_note
    assert "2736 m" in lap.verification_note

    sha_post = _digest(real_sarthe_path).hex()
    assert sha_post == SARTHE_EXPECTED_SHA


def test_privacy_pii_strictly_excluded(real_sarthe_path):
    """Ensure driver personal identifiers are stripped from the catalog."""
    sess = inspect_real_session(real_sarthe_path)
    assert sess is not None

    meta = sess.raw_metadata
    assert "DriverName" not in meta
    assert "drivername" not in meta
    assert "SteamID" not in meta
    assert "steamid" not in meta
    assert "playername" not in meta
    assert "accountid" not in meta
    assert "guid" not in meta

    # Exported dictionary must not contain driver personal name
    d = sess.to_dict()
    d_str = str(d).lower()
    assert "nombre apellido" not in d_str


def test_comparison_eligibility_real_samples_insufficient(real_sarthe_path):
    """Evaluate comparison with only the available real recordings."""
    sessions = scan_real_sessions(directory=SAMPLES)
    assert len(sessions) == 1

    # No selection / catalog passed
    res = evaluate_comparison_eligibility(None, None, None, None, catalog_sessions=sessions)
    assert res.eligible is False
    assert res.reason_code == "insufficient_complete_laps"
    assert "0 vueltas completas" in res.message or "0 complete" in res.message
    assert "1 archivo" in res.message or "1 file" in res.message

    # Attempting to select the partial lap in the real recording (D1: by lap_uid)
    from dataclasses import replace
    sess = sessions[0]
    uid = sess.laps[0].lap_uid
    assert evaluate_comparison_eligibility(sess, uid, sess, uid).reason_code == "same_lap"
    other = replace(sess, file_sha256="other", laps=[replace(sess.laps[0], lap_uid="other:x")])
    res_partial = evaluate_comparison_eligibility(sess, uid, other, "other:x", catalog_sessions=sessions)
    assert res_partial.eligible is False
    assert res_partial.reason_code == "lap_a_partial"
    assert "no es completa" in res_partial.message or "not complete" in res_partial.message


def test_comparison_eligibility_scenarios():
    """Test all five rule scenarios using synthetic session descriptors."""
    def lap(number, verified, gps, status, uid):
        return RealLapInfo(number, verified, 210.0, 13626.0, 0.0, 13626.0, gps, gps + 210.0, status, 'note',
                           lap_uid=uid)
    lap_comp_1 = lap(1, True, 100.0, 'verified', 'hash1:L1')
    lap_comp_2 = lap(2, True, 310.5, 'verified', 'hash1:L2')
    lap_part = lap(3, False, 520.3, 'not_eligible', 'hash1:L3')
    lap_plausible = lap(4, False, 730.0, 'plausible', 'hash1:L4')
    other_lap_1 = lap(1, True, 100.0, 'verified', 'hash2:L1')     # same number, other file

    sess_sarthe_a = RealSessionInfo(
        's1', 'path1', 'sess_a.duckdb', 1000, 'hash1', 'Circuit de la Sarthe', '24H',
        'Peugeot #94', 'Hyper', 'Practice', '2026-11-08', 615.3, 2, 2,
        [lap_comp_1, lap_comp_2, lap_part, lap_plausible]
    )
    sess_sarthe_b = RealSessionInfo(
        's2', 'path2', 'sess_b.duckdb', 1000, 'hash2', 'Circuit de la Sarthe', '24H',
        'Peugeot #94', 'Hyper', 'Qualifying', '2026-11-09', 215.0, 1, 0, [other_lap_1]
    )
    sess_ferrari = RealSessionInfo(
        's5', 'path5', 'sess_f.duckdb', 1000, 'hash5', 'Circuit de la Sarthe', '24H',
        'Ferrari 499P', 'Hyper', 'Qualifying', '2026-11-09', 215.0, 1, 0, [lap(1, True, 0.0, 'verified', 'hash5:L1')]
    )
    sess_spa = RealSessionInfo(
        's3', 'path3', 'sess_spa.duckdb', 1000, 'hash3', 'Circuit de Spa-Francorchamps', 'Grand Prix',
        'Peugeot #94', 'Hyper', 'Practice', '2026-11-07', 150.0, 1, 0, [lap_comp_1]
    )
    sess_sarthe_bugatti = RealSessionInfo(
        's4', 'path4', 'sess_bugatti.duckdb', 1000, 'hash4', 'Circuit de la Sarthe', 'Bugatti',
        'Peugeot #94', 'Hyper', 'Practice', '2026-11-08', 120.0, 1, 0, [lap_comp_1]
    )

    # 1. Compatible complete laps on same circuit and layout -> Eligible
    res_ok = evaluate_comparison_eligibility(sess_sarthe_a, 'hash1:L1', sess_sarthe_b, 'hash2:L1')
    assert res_ok.eligible is True
    assert res_ok.reason_code == "eligible"
    assert "Circuit de la Sarthe" in res_ok.message
    assert (res_ok.lap_a_number, res_ok.lap_b_number) == (1, 1)    # same number, different laps

    # 2. Same session, two different complete laps -> Eligible; the same uid twice -> same_lap
    res_same_sess = evaluate_comparison_eligibility(sess_sarthe_a, 'hash1:L1', sess_sarthe_a, 'hash1:L2')
    assert res_same_sess.eligible is True
    assert res_same_sess.reason_code == "eligible"
    assert evaluate_comparison_eligibility(sess_sarthe_a, 'hash1:L1', sess_sarthe_a, 'hash1:L1').reason_code == "same_lap"
    assert evaluate_comparison_eligibility(sess_sarthe_a, 'hash1:L1', sess_ferrari, 'hash5:L1').reason_code == "car_mismatch"

    # 3. Circuit mismatch -> Ineligible
    sess_spa.laps[0] = RealLapInfo(**dict(lap_comp_1.to_dict(), lap_uid='hash3:L1', extra_warnings=()))
    res_diff_circ = evaluate_comparison_eligibility(sess_sarthe_a, 'hash1:L1', sess_spa, 'hash3:L1')
    assert res_diff_circ.eligible is False
    assert res_diff_circ.reason_code == "circuit_mismatch"

    # 4. Layout mismatch -> Ineligible
    sess_sarthe_bugatti.laps[0] = RealLapInfo(**dict(lap_comp_1.to_dict(), lap_uid='hash4:L1', extra_warnings=()))
    res_diff_layout = evaluate_comparison_eligibility(sess_sarthe_a, 'hash1:L1', sess_sarthe_bugatti, 'hash4:L1')
    assert res_diff_layout.eligible is False
    assert res_diff_layout.reason_code == "layout_mismatch"

    # 5. Partial lap selected -> Ineligible
    res_part_a = evaluate_comparison_eligibility(sess_sarthe_a, 'hash1:L3', sess_sarthe_b, 'hash2:L1')
    assert res_part_a.eligible is False
    assert res_part_a.reason_code == "lap_a_partial"
    # 5b. Plausible (no official Lap Time) is never compared as valid
    res_plausible = evaluate_comparison_eligibility(sess_sarthe_b, 'hash2:L1', sess_sarthe_a, 'hash1:L4')
    assert res_plausible.reason_code == "lap_b_partial"

    # 6. Nonexistent lap selected -> Ineligible
    res_missing = evaluate_comparison_eligibility(sess_sarthe_a, 'hash1:L99', sess_sarthe_b, 'hash2:L1')
    assert res_missing.eligible is False
    assert res_missing.reason_code == "lap_a_missing"


def test_data02i_missing_corrupt_incompatible_files(tmp_path):
    """DATA-02I: Missing, corrupt, and incompatible DuckDB files handled cleanly with explicit status."""
    from stintoryx.sessions.race_catalog import inspect_real_session
    import duckdb

    # 1. Nonexistent file
    missing_path = tmp_path / "nonexistent.duckdb"
    sess_missing = inspect_real_session(missing_path)
    assert sess_missing.data_status == "DATA_ERROR"
    assert sess_missing.circuit_id == "NO DISPONIBLE" or sess_missing.circuit_id == "NOT AVAILABLE"
    assert sess_missing.complete_lap_count == 0

    # 2. Empty file
    empty_path = tmp_path / "empty.duckdb"
    empty_path.write_bytes(b"")
    sess_empty = inspect_real_session(empty_path)
    assert sess_empty.data_status == "DATA_ERROR"

    # 3. Corrupt binary file (random bytes)
    corrupt_path = tmp_path / "corrupt.duckdb"
    corrupt_path.write_bytes(b"CORRUPT_NOT_DUCKDB_DATABASE_HEADER_GARBAGE")
    sess_corrupt = inspect_real_session(corrupt_path)
    assert sess_corrupt.data_status == "DATA_ERROR"

    # 4. Valid DuckDB file but wrong schema (not LMU telemetry)
    incompat_path = tmp_path / "other_db.duckdb"
    conn = duckdb.connect(str(incompat_path))
    conn.execute("CREATE TABLE users (id INTEGER, username VARCHAR)")
    conn.execute("INSERT INTO users VALUES (1, 'alice')")
    conn.close()

    sess_incompat = inspect_real_session(incompat_path)
    assert sess_incompat.data_status == "INCOMPATIBLE"
    assert sess_incompat.complete_lap_count == 0


def test_data02i_explicit_files_and_multi_scan(tmp_path, real_sarthe_path):
    """DATA-02I: Scan multiple explicit files and directories without disc-wide search."""
    # Create a secondary dummy duckdb in tmp_path
    import duckdb
    extra_duckdb = tmp_path / "extra_session.duckdb"
    conn = duckdb.connect(str(extra_duckdb))
    conn.execute("CREATE TABLE metadata (key VARCHAR, value VARCHAR)")
    conn.execute("INSERT INTO metadata VALUES ('TrackName', 'Spa-Francorchamps'), ('CarName', 'Ferrari 499P')")
    conn.execute('CREATE TABLE "GPS Time" (value DOUBLE)')
    conn.execute('INSERT INTO "GPS Time" VALUES (10.0), (110.0)')
    conn.close()

    sessions = scan_real_sessions(directory=tmp_path, explicit_files=[real_sarthe_path])
    paths = [s.file_path for s in sessions]
    assert str(real_sarthe_path.resolve()) in paths
    assert str(extra_duckdb.resolve()) in paths
    assert len(sessions) == 2


def test_data02i_svm_association_fixture_and_conflicts(real_sarthe_path):
    """DATA-02I: Inspect SVM file, verify manual association, unverified track setup tag, and conflict detection."""
    from stintoryx.sessions.race_catalog import inspect_svm_file, inspect_real_session

    svm_path = Path("tests/fixtures/lmu/baseline.svm")
    assert svm_path.is_file(), "baseline.svm fixture missing"
    svm_sha_before = _digest(svm_path).hex()

    # 1. Read standalone SVM
    assoc_standalone = inspect_svm_file(svm_path)
    assert assoc_standalone is not None
    assert assoc_standalone.svm_name == "baseline.svm"
    assert assoc_standalone.svm_car == "Synthetic_GT3 WEC2025"
    assert assoc_standalone.param_count == 6
    assert assoc_standalone.association_type == "manual"
    assert assoc_standalone.verified_in_session is False

    # 2. Link with genuine Sarthe session (Peugeot Hypercar vs Synthetic GT3) -> Conflict
    sess_sarthe = inspect_real_session(real_sarthe_path)
    assoc_linked = inspect_svm_file(svm_path, session=sess_sarthe)
    assert assoc_linked is not None
    assert assoc_linked.association_type == "manual"
    assert assoc_linked.verified_in_session is False
    assert assoc_linked.is_conflict is True
    assert "Peugeot" in assoc_linked.conflict_reason
    assert "Synthetic_GT3" in assoc_linked.conflict_reason

    # 3. Link with matching session -> Compatible
    from stintoryx.sessions.race_catalog import RealSessionInfo
    sess_matching = RealSessionInfo(
        's_match', 'p', 'match.duckdb', 100, 'h', 'Circuit de la Sarthe', '24H',
        'Synthetic_GT3 WEC2025', 'GT3', 'Practice', '2026-11-09', 100.0, 1, 0, [],
        'VERIFIED_READY', 'OK'
    )
    assoc_match = inspect_svm_file(svm_path, session=sess_matching)
    assert assoc_match.is_conflict is False
    assert assoc_match.association_type == "manual"
    assert assoc_match.verified_in_session is False

    # 4. Verify SVM file was never modified during inspection
    svm_sha_after = _digest(svm_path).hex()
    assert svm_sha_before == svm_sha_after


def test_data02j_svm_precision_cadillac_and_states(tmp_path):
    """DATA-02J: Precision of SVM associations - differentiate 4 states without false conflict warnings."""
    from stintoryx.sessions.race_catalog import RealSessionInfo, inspect_svm_file

    # Create dummy SVM files
    svm_cadillac = tmp_path / "cadillac_setup.svm"
    svm_cadillac.write_text(
        'VehicleClassSetting="Cadillac_V_Series_R_Hyper"\n'
        'TrackName="Le Mans"\n'
        '[GENERAL]\n'
        'Symmetric=1\n'
    )

    svm_peugeot_literal = tmp_path / "peugeot_literal.svm"
    svm_peugeot_literal.write_text(
        'VehicleClassSetting="Peugeot 9X8 #94"\n'
        'TrackName="Circuit de la Sarthe"\n'
        '[GENERAL]\n'
        'Symmetric=1\n'
    )

    # 1. Cadillac session: DuckDB declares 'Cadillac V-Series.R #01:LM', SVM declares 'Cadillac_V_Series_R_Hyper'
    sess_cadillac = RealSessionInfo(
        's_caddy', 'p', 'caddy.duckdb', 100, 'h', 'Circuit de la Sarthe', '24H',
        'Cadillac V-Series.R #01:LM', 'Hypercar', 'Race', '2026-11-08', 200.0, 1, 0, [],
        'VERIFIED_READY', 'OK'
    )
    assoc_cadillac = inspect_svm_file(svm_cadillac, session=sess_cadillac)
    assert assoc_cadillac is not None
    # Must NOT report conflict! Must be UNVERIFIED_EQUIVALENCE
    assert assoc_cadillac.relation_status == 'UNVERIFIED_EQUIVALENCE'
    assert assoc_cadillac.is_conflict is False
    assert assoc_cadillac.verified_in_session is False
    assert "Cadillac V-Series.R" in assoc_cadillac.status_message
    assert "Cadillac_V_Series_R_Hyper" in assoc_cadillac.status_message

    # 2. Literal Match: Both declare 'Peugeot 9X8 #94' and 'Circuit de la Sarthe'
    sess_peugeot = RealSessionInfo(
        's_peug', 'p', 'peug.duckdb', 100, 'h', 'Circuit de la Sarthe', '24H',
        'Peugeot 9X8 #94', 'Hypercar', 'Race', '2026-11-08', 200.0, 1, 0, [],
        'VERIFIED_READY', 'OK'
    )
    assoc_peugeot = inspect_svm_file(svm_peugeot_literal, session=sess_peugeot)
    assert assoc_peugeot is not None
    assert assoc_peugeot.relation_status == 'LITERAL_MATCH'
    assert assoc_peugeot.is_conflict is False

    # 3. Verified Conflict: Hypercar session vs GT3 SVM
    svm_gt3 = Path("tests/fixtures/lmu/baseline.svm")
    assoc_conflict = inspect_svm_file(svm_gt3, session=sess_peugeot)
    assert assoc_conflict is not None
    assert assoc_conflict.relation_status == 'VERIFIED_CONFLICT'
    assert assoc_conflict.is_conflict is True

    # 4. Standalone (session=None): NOT_AVAILABLE
    assoc_standalone = inspect_svm_file(svm_cadillac, session=None)
    assert assoc_standalone is not None
    assert assoc_standalone.relation_status == 'NOT_AVAILABLE'
    assert assoc_standalone.is_conflict is False



# -- STRATEGY-RELIABILITY-02: optional fuel/energy fields of RealLapInfo -------------------------
def test_resource_fields_only_credit_positive_values_of_complete_verified_laps():
    import math
    from stintoryx.sessions.race_catalog import RealLapInfo, _resource_fields
    ok = {'fuel_used_l': 1.8, 'fuel_status': 'ok', 'energy_used_pct': 2.6, 'energy_status': 'ok'}
    assert _resource_fields(ok, True) == ok
    assert _resource_fields(ok, False) == {'fuel_used_l': None, 'fuel_status': 'not_available',
                                           'energy_used_pct': None, 'energy_status': 'not_available'}
    for bad in (True, math.nan, -1.0, 0.0, '1.8', None):
        assert _resource_fields({'fuel_used_l': bad, 'fuel_status': 'ok'}, True)['fuel_used_l'] is None
    assert _resource_fields({'fuel_status': 'level_increase'}, True)['fuel_status'] == 'level_increase'
    assert _resource_fields({}, True)['energy_status'] == 'not_available'
    old = RealLapInfo(lap_number=1, complete_lap_verified=True, duration_s=90.0, distance_m=1.0,
                      start_m=0.0, end_m=1.0).to_dict()
    for key in ('fuel_used_l', 'fuel_status', 'energy_used_pct', 'energy_status'):
        old.pop(key)
    assert RealLapInfo(**old).fuel_status == 'not_available'          # older payloads still load

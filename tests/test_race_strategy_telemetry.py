"""STRATEGY-TELEMETRY-01: pace from D1-verified laps; nothing is invented or silently applied."""
from __future__ import annotations

from stintoryx.sessions.race_catalog import RealLapInfo, RealSessionInfo
from stintoryx.strategy.race_strategy_telemetry import manual_delta, pace_from_session


def lap(number, time=None, *, status="verified", complete=True, uid=None, source="lmu_lap_time",
        fuel=None, fuel_status="not_available", energy=None, energy_status="not_available"):
    return RealLapInfo(lap_number=number, complete_lap_verified=complete, duration_s=time or 90.0,
                       distance_m=4500.0, start_m=0.0, end_m=4500.0, verification_status=status,
                       lap_uid=uid if uid is not None else f"{'a' * 64}:lap:{number}",
                       recorded_lap_time_s=time, time_source=source, fuel_used_l=fuel,
                       fuel_status=fuel_status, energy_used_pct=energy, energy_status=energy_status)


def session(laps, *, status="VERIFIED_READY", kind="Race", circuit="Fuji Speedway"):
    return RealSessionInfo(
        session_id="s", file_path="x.duckdb", file_name="x.duckdb", file_size_bytes=1,
        file_sha256="a" * 64, circuit_id=circuit, track_layout="GP", car_name="Entry #1",
        car_class="Hyper", session_type=kind, session_date="2026-11-05", gps_duration_s=600.0,
        complete_lap_count=len(laps), partial_segment_count=0, laps=list(laps), data_status=status)


def test_only_unique_verified_official_laps_make_the_median():
    laps = [lap(1, 93.6), lap(2, 92.6), lap(3, 99.9), lap(4, 93.1), lap(5, 93.0),
            lap(6, 80.0, complete=False),                     # partial segment
            lap(7, 91.0, status="plausible"), lap(8, 91.0, status="ambiguous"),
            lap(9, None), lap(10, 92.0, source="gps_time"),  # no official LMU time
            lap(11, 90.0), lap(11, 90.5, uid="b" * 64 + ":lap:x"),   # same lap number twice
            lap(12, 90.0, uid=""), ]                           # no identity
    pace = pace_from_session(session(laps))
    assert pace.status == "ready"
    assert [n for n, _ in pace.lap_times] == [1, 2, 3, 4, 5]
    assert pace.median_s == 93.1                               # not the best lap (92.6)
    assert (pace.best_s, pace.worst_s) == (92.6, 99.9)
    assert dict(pace.excluded) == {"partial": 1, "ambiguous": 1, "not_verified": 1,
                                   "no_official_time": 2, "duplicate_identity": 3}
    assert pace.warnings == ()
    assert pace.fuel.status == "not_available" and pace.fuel.reasons == (("not_available", 5),)


def test_too_few_laps_or_a_rejected_session_propose_nothing():
    single = pace_from_session(session([lap(1, 92.0), lap(2, 91.0, complete=False)]))
    assert single.status == "insufficient" and single.median_s is None
    assert single.lap_times == ((1, 92.0),)                    # still shown, never proposed
    empty = pace_from_session(session([]))
    assert empty.status == "insufficient" and empty.best_s is None
    rejected = pace_from_session(session([lap(1, 92.0), lap(2, 93.0)], status="DATA_ERROR"))
    assert rejected.status == "session_rejected" and rejected.reason == "data_error"
    assert rejected.median_s is None and rejected.lap_times == ()


def test_warnings_for_practice_small_samples_and_another_circuit():
    pace = pace_from_session(session([lap(1, 92.0), lap(2, 94.0)], kind="Practice"), "Sebring")
    assert pace.median_s == 93.0
    assert pace.warnings == ("non_race_session", "small_sample", "circuit_differs")
    same = pace_from_session(session([lap(1, 92.0), lap(2, 94.0)]), "  fuji speedway ")
    assert "circuit_differs" not in same.warnings


def test_manual_comparison_needs_two_valid_values():
    pace = pace_from_session(session([lap(1, 92.0), lap(2, 94.0)]))
    assert manual_delta(pace.median_s, "95,5") == -2.5
    for bad in ("", "abc", "0", "-3", "nan", "inf"):
        assert manual_delta(pace.median_s, bad) is None
    assert manual_delta(None, "95") is None


# -- STRATEGY-RELIABILITY-02: fuel and Virtual Energy per lap ---------------------------------
def test_fuel_and_energy_medians_use_only_credited_laps_and_stay_separate():
    laps = [lap(1, 93.0, fuel=1.82, fuel_status="ok", energy=2.59, energy_status="ok"),
            lap(2, 92.0, fuel=1.80, fuel_status="ok", energy=None, energy_status="no_decrease"),
            lap(3, 94.0, fuel=None, fuel_status="level_increase", energy=2.60, energy_status="ok"),
            lap(4, 95.0, fuel=1.81, fuel_status="ok", energy=2.58, energy_status="ok"),
            lap(5, 80.0, complete=False, fuel=9.0, fuel_status="ok")]            # partial: ignored
    pace = pace_from_session(session(laps))
    assert pace.fuel.status == "ready" and pace.fuel.median == 1.81
    assert pace.fuel.per_lap == ((1, 1.82), (2, 1.80), (4, 1.81))
    assert pace.fuel.reasons == (("level_increase", 1),)                  # refuel lap left out
    assert pace.energy.status == "ready" and pace.energy.median == 2.59    # % only, never litres
    assert pace.energy.reasons == (("no_decrease", 1),)


def test_fuel_needs_two_credited_laps_and_a_valid_session():
    one = pace_from_session(session([lap(1, 93.0, fuel=1.8, fuel_status="ok"),
                                     lap(2, 94.0, fuel_status="gap")]))
    assert one.fuel.status == "not_available" and one.fuel.median is None
    assert one.fuel.per_lap == ((1, 1.8),) and one.fuel.reasons == (("gap", 1),)
    rejected = pace_from_session(session([lap(1, 93.0, fuel=1.8, fuel_status="ok")] * 2, status="DATA_ERROR"))
    assert rejected.fuel.status == rejected.energy.status == "not_available"

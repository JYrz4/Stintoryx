"""QA-PERFORMANCE-INTEGRATION-01: light reads where only verified laps are used; full reads stay full."""
import pytest

pytest.importorskip("duckdb")       # AUDIT-FIX-02: an environment without DuckDB skips these reads, never errors

from stintoryx.telemetry import race_duckdb as reader  # noqa: E402
from tests.test_race_duckdb import _build_lmu_multirate_recording


def _forbid_visuals(monkeypatch):
    def forbidden(*_a):
        raise AssertionError("visual work reached")
    monkeypatch.setattr(reader, "_build_timeline", forbidden)


def test_compare_lap_load_and_engineer_skip_visual_work(tmp_path, monkeypatch):
    from stintoryx.sessions.race_catalog_async import read_lap
    from stintoryx.engineering import race_engineer_coach as coach
    path = _build_lmu_multirate_recording(tmp_path / "synthetic.duckdb", float_noise=True)
    full = reader.read_preview(path)
    uid = next(lap["lap_uid"] for lap in full["driving_analysis"]["laps"] if lap["complete_lap_verified"])
    _forbid_visuals(monkeypatch)
    out = read_lap(path, uid, reader._digest(path).hex())
    assert out["lap"]["lap_uid"] == uid
    assert coach.extract(path)["laps"]


def test_full_reader_still_builds_timeline_and_rejects_bad_mode(tmp_path):
    path = _build_lmu_multirate_recording(tmp_path / "synthetic.duckdb", float_noise=True)
    assert reader.read_preview(path)["timeline"]["spatial"] is not None
    with pytest.raises(ValueError, match="invalid_visual_mode"):
        reader.read_preview(path, include_visual=1)

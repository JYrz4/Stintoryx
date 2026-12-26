"""RE-TRACK-REFERENCE-V2.1: read the spatial reference data of ONE recording, read-only, out of process.

    python -B -m stintoryx.tracks.race_track_reference_reader      (one JSON request line on stdin)
Request:  {"path": str, "language": "es-ES"}
Response: {"type": "reference", "file_sha256", "file_name", "identity": {circuit, layout, car},
           "spatial": {status, latitude, longitude, hz, times, time_basis, phase_uncertainty_s},
           "lap_dist": [m | null per spatial sample], "laps": [{lap_uid, lap_number,
           verification_status, gps_start_s, gps_end_s, recorded_lap_time_s}]}
          {"type": "error", "reason": "file_changed" | "no_spatial" | "read_failed" | "missing_dependency"}
          {"type": "done"}
The Qt thread never opens DuckDB (same isolation as stintoryx.sessions.race_catalog_async). The file is
hashed before and after the read; a change aborts with file_changed. Nothing is written.
"""
import json
import math
import sys
from bisect import bisect_right
from pathlib import Path


def _emit(out, item):
    out.write(json.dumps(item, allow_nan=False) + "\n")
    out.flush()


def _clean(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def _lap_dist_at(timeline, times):
    """Last real Lap Dist sample at each spatial time (within one own period), else None."""
    channel = next((c for c in timeline.get("channels") or () if c.get("name") == "Lap Dist"
                    and c.get("status") == "reconstructed"), None)
    if channel is None or not isinstance(times, list):
        return None
    ts, vs, hz = channel.get("times") or [], channel.get("values") or [], channel.get("hz")
    if not ts or not hz:
        return None
    out = []
    for t in times:
        if t is None:
            out.append(None)
            continue
        k = bisect_right(ts, t + 1e-9) - 1
        out.append(_clean(vs[k]) if k >= 0 and t - ts[k] <= 1.0 / hz + 1e-9 else None)
    return out


def read_reference(path):
    from stintoryx.telemetry.race_duckdb import _digest, read_preview
    path = Path(path)
    if not path.is_file():
        return {"error": "read_failed"}
    before = _digest(path).hex()
    preview = read_preview(path)
    if _digest(path).hex() != before:
        return {"error": "file_changed"}
    timeline = preview.get("timeline") or {}
    spatial = timeline.get("spatial") or {}
    if spatial.get("status") != "ready":
        return {"error": "no_spatial"}
    meta = preview.get("session_metadata") or {}
    laps = []
    for lap in (preview.get("driving_analysis") or {}).get("laps") or ():
        if lap.get("gps_start_s") is None or lap.get("gps_end_s") is None:
            continue
        verified = lap.get("complete_lap_verified") is True and lap.get("verification_status") == "verified"
        laps.append({"lap_uid": before + ":" + str(lap.get("lap_uid")), "lap_number": lap.get("lap_number"),
                     "verification_status": lap.get("verification_status") or "not_eligible",
                     "gps_start_s": lap["gps_start_s"], "gps_end_s": lap["gps_end_s"],
                     "recorded_lap_time_s": _clean(lap.get("recorded_lap_time_s")) if verified else None})
    keep = ("status", "latitude", "longitude", "hz", "times", "time_basis", "phase_uncertainty_s")
    clean_spatial = {k: spatial.get(k) for k in keep}
    clean_spatial["latitude"] = [_clean(v) for v in spatial.get("latitude") or ()]
    clean_spatial["longitude"] = [_clean(v) for v in spatial.get("longitude") or ()]
    return {"file_sha256": before, "file_name": path.name,
            "identity": {"circuit": meta.get("circuit_id") or "", "layout": meta.get("track_layout") or "",
                         "car": meta.get("car_name") or meta.get("car_id") or ""},
            "spatial": clean_spatial, "lap_dist": _lap_dist_at(timeline, spatial.get("times")), "laps": laps}


def main():
    out = sys.stdout
    try:
        request = json.loads(sys.stdin.readline(1024 * 1024))
        result = read_reference(request["path"])
    except ImportError:
        _emit(out, {"type": "error", "reason": "missing_dependency"})
        return
    except Exception:
        _emit(out, {"type": "error", "reason": "read_failed"})   # no SDK text crosses the boundary
        return
    if "error" in result:
        _emit(out, {"type": "error", "reason": result["error"]})
        return
    _emit(out, dict(result, type="reference"))
    _emit(out, {"type": "done"})


if __name__ == "__main__":
    main()

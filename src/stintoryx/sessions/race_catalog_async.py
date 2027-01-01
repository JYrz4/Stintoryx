"""RE-UX-02 A: read-only catalog and lap reader run in a separate process.

The Qt thread never opens DuckDB. The UI starts ``python -B -m stintoryx.sessions.race_catalog_async`` (the
same isolation ``stintoryx.telemetry.race_duckdb`` already provides for the telemetry preview), writes one JSON
request line and receives one JSON line per item. Cancelling kills the process, which also
releases the read-only DuckDB connection, so no cooperative interruption is needed.

Request (one line):
    {"mode": "scan", "files": [str], "directory": str | null, "language": "es-ES"}
    {"mode": "laps", "requests": [{"path": str, "lap_uid": str, "sha256": str}], "language": ..., "channels": bool}
    {"mode": "lab", ...}  (PERFORMANCE-COACH-02, see run_lab)
    (lap_uid here is the segment id inside the file, without the "<sha256>:" catalog prefix)
Response lines:
    {"type": "progress", "done": int, "total": int}
    {"type": "session", "session": RealSessionInfo.to_dict()}
    {"type": "lap", "index": int, "lap": {...}, "file_sha256": str, "session_metadata": {...},
     "boundaries_verified": bool, "distance_origin_verified": bool,
     "channels": [timeline channel and event entries, cut to the lap]}   (only when the request asks for them)
    {"type": "lap", "index": int, "error": "file_changed" | "lap_missing" | "lap_ambiguous" | "read_failed"}
    {"type": "error", "reason": "missing_dependency" | "read_failed"}
    {"type": "done"}
"""
from bisect import bisect_right
import json
from pathlib import Path
import sys


def _emit(out, item):
    out.write(json.dumps(item, allow_nan=False) + '\n')
    out.flush()


def run_scan(request, out):
    from stintoryx.sessions.race_catalog import collect_catalog_paths, inspect_real_session
    directory = request.get('directory')
    paths = collect_catalog_paths(Path(directory) if directory else None,
                                  [Path(f) for f in request.get('files') or ()],
                                  default_dir=bool(request.get('default_dir', False)))
    _emit(out, {'type': 'progress', 'done': 0, 'total': len(paths)})
    for done, path in enumerate(paths, 1):
        session = inspect_real_session(path)  # handles missing/corrupt files itself
        if session is not None:
            _emit(out, {'type': 'session', 'session': session.to_dict()})
        _emit(out, {'type': 'progress', 'done': done, 'total': len(paths)})


def lap_channels(timeline, lap):
    """The channels the timeline could put on the common clock, cut to one lap; a step keeps the state it starts with."""
    lo, hi = lap.get('gps_start_s'), lap.get('gps_end_s')
    if (timeline.get('status') != 'ready' or (timeline.get('reference') or {}).get('continuity') != 'continuous'
            or not all(isinstance(v, (int, float)) for v in (lo, hi))):
        return []
    found = []
    for entry in (timeline.get('channels') or []) + (timeline.get('events') or []):
        if entry.get('status') not in ('reconstructed', 'measured'):
            continue
        times = entry['times']
        a, b = max(0, bisect_right(times, lo) - 1), bisect_right(times, hi)
        if b > a:
            found.append(dict(entry, times=times[a:b], values=entry['values'][a:b]))
    return found


def read_lap(path, lap_uid, expected_sha256, channels=False):
    """One verified-lap payload (with samples) from the exact file the catalog inspected.

    D1: the lap is found by its segment lap_uid (measured GPS span), never by lap number.
    """
    from stintoryx.telemetry.race_duckdb import _digest, read_preview
    path = Path(path)
    if not path.is_file() or _digest(path).hex() != expected_sha256:
        return {'error': 'file_changed'}
    preview = read_preview(path, include_visual=channels)  # raises if the file changes while it is being read
    analysis = preview.get('driving_analysis') or {}
    matches = [lap for lap in analysis.get('laps', []) if lap.get('lap_uid') == lap_uid]
    if len(matches) != 1:
        return {'error': 'lap_missing' if not matches else 'lap_ambiguous'}
    extra = {'channels': lap_channels(preview.get('timeline') or {}, matches[0])} if channels else {}
    return {
        **extra,
        'lap': matches[0],
        'file_sha256': expected_sha256,
        'session_metadata': preview.get('session_metadata') or {},
        'boundaries_verified': bool(analysis.get('boundaries_verified')),
        'distance_origin_verified': bool(analysis.get('distance_origin_verified')),
    }


def run_laps(request, out):
    requests = request.get('requests') or []
    _emit(out, {'type': 'progress', 'done': 0, 'total': len(requests)})
    for index, item in enumerate(requests):
        try:
            result = read_lap(item['path'], str(item['lap_uid']), str(item['sha256']),
                              request.get('channels') is True)
        except ImportError:
            raise
        except Exception:
            # Neither SDK errors nor file contents cross the process boundary.
            result = {'error': 'read_failed'}
        _emit(out, dict(result, type='lap', index=index))
        _emit(out, {'type': 'progress', 'done': index + 1, 'total': len(requests)})


def run_lab(request, out):
    """PERFORMANCE-COACH-02: lab profiles (stintoryx.driving.performance_lab) of the requested laps, reading each file ONCE.
    Request: {"mode": "lab", "zone_at": [m], "starts": [m] | null,
              "requests": [{"path": str, "sha256": str, "lap_uids": [segment lap_uid]}]}
    Response per file: {"type": "lab", "index": int, "file_sha256": str, "profiles": [...], "missing": [uid]}
                    or {"type": "lab", "index": int, "error": "file_changed" | "distance_origin_unverified" | "read_failed"}"""
    from stintoryx.driving import performance_lab as pl
    from stintoryx.telemetry.race_duckdb import _digest, read_preview
    zone_at = [float(x) for x in request.get('zone_at') or ()]
    starts = [float(x) for x in request['starts']] if request.get('starts') else pl.bounds(zone_at)
    requests = request.get('requests') or []
    _emit(out, {'type': 'progress', 'done': 0, 'total': len(requests)})
    for index, item in enumerate(requests):
        try:
            path = Path(item['path'])
            if not path.is_file() or _digest(path).hex() != item['sha256']:
                result = {'error': 'file_changed'}
            else:
                analysis = read_preview(path, include_visual=False).get('driving_analysis') or {}
                if _digest(path).hex() != item['sha256']:
                    result = {'error': 'file_changed'}      # replaced before read_preview's own check began
                elif not analysis.get('distance_origin_verified'):
                    result = {'error': 'distance_origin_unverified'}   # Lap Dist cannot be aligned between laps
                else:
                    by_uid = {}
                    for lap in analysis.get('laps') or ():
                        by_uid.setdefault(lap.get('lap_uid'), []).append(lap)
                    wanted = [str(u) for u in item.get('lap_uids') or ()]
                    profiles = [dict(pl.lap_profile(by_uid[u][0], starts, zone_at), uid=u) for u in wanted
                                if len(by_uid.get(u, ())) == 1]
                    result = {'file_sha256': item['sha256'], 'profiles': profiles,
                              'missing': [u for u in wanted if len(by_uid.get(u, ())) != 1]}
        except ImportError:
            raise
        except Exception:
            result = {'error': 'read_failed'}     # neither SDK errors nor file contents cross the process boundary
        _emit(out, dict(result, type='lab', index=index))
        _emit(out, {'type': 'progress', 'done': index + 1, 'total': len(requests)})


def main():
    out = sys.stdout
    try:
        request = json.loads(sys.stdin.readline(1024 * 1024))
        from stintoryx.i18n import set_current_language
        set_current_language(request.get('language') or 'es-ES')
        {'scan': run_scan, 'laps': run_laps, 'lab': run_lab}[request['mode']](request, out)
    except ImportError:
        _emit(out, {'type': 'error', 'reason': 'missing_dependency'})
        return
    except Exception:
        _emit(out, {'type': 'error', 'reason': 'read_failed'})
        return
    _emit(out, {'type': 'done'})


if __name__ == '__main__':
    main()

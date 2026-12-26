"""LIVE-TRIAL-G1/G2: controlled, read-only looks at LMU's real shared memory, run BY THE OWNER from a normal PowerShell.

    python -B -m stintoryx.live.trial --confirm G1      # LMU in its menu, at most 120 s
    python -B -m stintoryx.live.trial --confirm G2      # a solo practice, driving, at most 600 s
    python -B -m stintoryx.live.trial --confirm G3      # a practice with LMU's telemetry recording on, at most 600 s
    python -B -m stintoryx.live.trial --compare <trial.jsonl> [--recording <file.duckdb>]
                                                   # G3 check, after leaving the session (the recording is closed)

* Authorized stages only. They stop by themselves at their limit.
* G2 also measures every read: scoring and telemetry update rates, their clock offset, the player's identity and slot,
  the share of dropped (torn) copies, and physical plausibility of the frames. It stops on a player conflict lasting
  more than 2 s or on more than 5 % torn copies (after 200 synced reads).
* Uses the existing reader (stintoryx.live.__main__.run): FILE_MAP_READ only, no SDK lock, no game events, no REST, no UI.
  LIVE_BLOCKED stays True in the code and for the app; only this process opens the gate while it runs.
* The SDK headers must be the ones core/live/layout.py was transcribed from, else it stops (INCOMPATIBLE).
* Stops at once on INCOMPATIBLE or on a non-finite clock. Writes one JSON-lines file (default: the TEMP folder) with
  status lines, events and a few frames; rival driver names are removed before writing. Prints a short summary.
"""
from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime
from pathlib import Path

from stintoryx import live

STAGES = {'G1': {'max_seconds': 120, 'hz': 20, 'frame_hz': 1, 'standings_hz': 0.5},
          'G2': {'max_seconds': 600, 'hz': 50, 'frame_hz': 5, 'standings_hz': 0.5},
          'G3': {'max_seconds': 600, 'hz': 50, 'frame_hz': 5, 'standings_hz': 0.5}}
CONFLICT_STOP_S, TORN_STOP_SHARE, TORN_MIN_READS = 2.0, 0.05, 200
STOP_STATES = {'INCOMPATIBLE'}


class StopTrial(Exception):
    """A stop condition was met: the trial ends and says why."""


def run_trial(stage, seconds, out_path, headers_dir, mapping=live.GAME_MAPPING, view_factory=None, clock=time.monotonic_ns):
    from stintoryx.live import __main__ as reader
    if stage not in STAGES:
        raise ValueError('stage_not_authorized')
    cfg = STAGES[stage]
    if not 1 <= seconds <= cfg['max_seconds']:
        raise ValueError('seconds_out_of_range')
    summary = {'stage': stage, 'mapping': mapping, 'states': {}, 'reasons': {}, 'region_bytes': None,
               'game_version': None, 'events': {}, 'frames': 0, 'torn': 0, 'stopped_by': None,
               'layout_bytes': None, 'file': str(out_path)}
    from stintoryx.live.layout import LAYOUT_SIZE
    summary['layout_bytes'] = LAYOUT_SIZE
    if view_factory is None:
        from stintoryx.live.win32_view import Win32View
        view_factory = Win32View

    def factory(name):
        view = view_factory(name)
        summary['region_bytes'] = getattr(view, 'size', None)
        return view

    request = reader.validate({'mapping': mapping if mapping != live.GAME_MAPPING else 'Stintoryx-Test-validation-only',
                               'hz': cfg['hz'], 'frame_hz': cfg['frame_hz'], 'standings_hz': cfg['standings_hz'],
                               'max_seconds': seconds})
    request.update(mapping=mapping, headers_dir=str(headers_dir) if headers_dir else None)
    out = open(out_path, 'w', encoding='utf-8')

    def emit(item):
        item = dict(item, contract=live.CONTRACT)
        if item.get('type') == 'standings':          # rival names are never written to disk
            item['cars'] = [dict(c, driver='') for c in item.get('cars') or ()]
        out.write(json.dumps(item, allow_nan=False) + '\n')
        kind = item.get('type')
        if kind == 'status':
            summary['states'][item['state']] = summary['states'].get(item['state'], 0) + 1
            if item.get('reason'):
                summary['reasons'][item['reason']] = summary['reasons'].get(item['reason'], 0) + 1
            summary['game_version'] = item.get('game_version', summary['game_version'])
            summary['torn'] = max(summary['torn'], item.get('torn') or 0)
            if item['state'] in STOP_STATES or item.get('reason') == 'non_finite_clock':
                raise StopTrial(f"{item['state']}:{item.get('reason')}")
        elif kind == 'event':
            summary['events'][item['event']] = summary['events'].get(item['event'], 0) + 1
        elif kind == 'frame':
            summary['frames'] += 1

    m = {'synced': 0, 'torn': 0, 'sync': {}, 'slots': set(), 'et_changes': 0, 'el_changes': 0, 'offsets': [],
         'conflict_since': None, 'conflict_max_s': 0.0, 'implausible': {}, 'first_ns': None, 'last_ns': None,
         'prev': None}
    original = reader.read_snapshot

    def measured(view):
        # trial-only instrumentation of each read (this process only): rates, offset, identity, torn share
        snap = original(view)
        now = clock()
        m['first_ns'] = m['first_ns'] or now
        m['last_ns'] = now
        m['sync'][snap['sync']] = m['sync'].get(snap['sync'], 0) + 1
        conflict = snap['sync'] in ('two_players', 'desynced')
        m['conflict_since'] = (m['conflict_since'] or now) if conflict else None
        if conflict:
            span = (now - m['conflict_since']) / 1e9
            m['conflict_max_s'] = max(m['conflict_max_s'], span)
            if span > CONFLICT_STOP_S:
                raise StopTrial(f"CONFLICT:{snap['sync']}>{CONFLICT_STOP_S}s")
        if snap['sync'] == 'synced':
            m['synced'] += 1
            m['torn'] += not snap['coherent']
            m['slots'].add(snap['player'].mID)
            et, el = snap['info'].mCurrentET, snap['telem'].mElapsedTime
            prev = m['prev']
            if prev:
                m['et_changes'] += et != prev[0]
                m['el_changes'] += el != prev[1]
            m['prev'] = (et, el)
            m['offsets'].append(el - et)
            if m['synced'] >= TORN_MIN_READS and m['torn'] / m['synced'] > TORN_STOP_SHARE:
                raise StopTrial(f"TORN:{m['torn']}/{m['synced']}")
        return snap

    def plausible(frame):
        cap = max(1.0, (frame.get('fuel_capacity_l') or 200) * 1.05)
        checks = [('speed_mps', frame.get('speed_mps'), 0, 120), ('rpm', frame.get('rpm'), 0, 20000),
                  ('fuel_l', frame.get('fuel_l'), 0, cap)]
        for w in frame.get('wheels') or ():
            # the inner layer (what Stintoryx shows); the surface flashes to 200-245 C under lock-ups/wheelspin (G3, 15/11)
            checks += [('tyre_c', w.get('inner_c'), -20, 200), ('pressure_kpa', w.get('pressure_kpa'), 30, 400),
                       ('brake_c', w.get('brake_c'), -20, 1500)]
        for key, value, lo, hi in checks:
            if value is not None and not lo <= value <= hi:
                m['implausible'][key] = m['implausible'].get(key, 0) + 1

    blocked = live.LIVE_BLOCKED
    cpu0, wall0 = time.process_time(), time.perf_counter()
    try:
        if mapping == live.GAME_MAPPING:
            live.LIVE_BLOCKED = False                  # this process only, for this run only
        reader.read_snapshot = measured
        summary['reads'] = reader.run(request, lambda item: (emit(item), item.get('type') == 'frame'
                                                             and plausible(item['frame'])),
                                      view_factory=factory, clock=clock)
    except StopTrial as exc:
        summary['stopped_by'] = str(exc)
    except KeyboardInterrupt:
        summary['stopped_by'] = 'ctrl_c'               # the owner stopped it: the summary is still printed
    finally:
        reader.read_snapshot = original
        live.LIVE_BLOCKED = blocked
        out.close()
    span = ((m['last_ns'] or 0) - (m['first_ns'] or 0)) / 1e9
    offsets = sorted(m['offsets'])
    summary['measured'] = {
        'synced_reads': m['synced'], 'sync_states': m['sync'], 'player_slots': sorted(m['slots']),
        'torn_share': round(m['torn'] / m['synced'], 4) if m['synced'] else None,
        'scoring_update_hz': round(m['et_changes'] / span, 2) if span > 0 and m['synced'] else None,
        'telemetry_update_hz': round(m['el_changes'] / span, 2) if span > 0 and m['synced'] else None,
        'telemetry_minus_scoring_s': {'min': round(offsets[0], 3), 'median': round(offsets[len(offsets) // 2], 3),
                                      'max': round(offsets[-1], 3)} if offsets else None,
        'longest_conflict_s': round(m['conflict_max_s'], 2), 'implausible_frames': m['implausible']}
    wall = time.perf_counter() - wall0
    summary['wall_s'] = round(wall, 1)
    summary['cpu_share_of_one_core'] = round((time.process_time() - cpu0) / wall, 4) if wall > 0 else None
    summary['live_blocked_after'] = live.LIVE_BLOCKED
    return summary


# --------------------------------------------------------------------------------------------- G3 comparison
LAP_TOL_S, SECTOR_TOL_S, PERCENT_TOL = 0.01, 0.02, 0.01


def _avg(lap, channel, k):
    values = ((lap.get('channels') or {}).get(channel) or {}).get('values') or []
    return values[k].get('avg') if k < len(values) else None


def _first_last(lap, channel, k=0):
    values = ((lap.get('channels') or {}).get(channel) or {}).get('values') or []
    return (values[k].get('first'), values[k].get('last')) if k < len(values) else (None, None)


def compare(trial_jsonl, recording):
    """Live laps (LAP_COMPLETED of the trial) against STINT-01's laps of LMU's own recording of the same session.
    Laps are paired by LMU's lap time (both clocks differ). Returns per-lap differences and unit findings; the
    recording is only read (stintoryx.telemetry.race_stint.read_stint opens DuckDB read-only)."""
    from stintoryx.telemetry.race_stint import read_stint
    rows = [json.loads(line) for line in Path(trial_jsonl).read_text(encoding='utf-8').splitlines() if line.strip()]
    live_laps = [r['lap'] for r in rows if r.get('event') == 'LAP_COMPLETED' and (r.get('lap') or {}).get('complete')
                 and r['lap'].get('lap_time_s')]
    stint = read_stint(recording)
    rec_laps = [lap for lap in stint['laps'] if lap.get('lap_time_s')]
    pairs, start = [], 0
    for live_lap in live_laps:               # in order, never reusing a recorded lap (equal lap times happen)
        for i in range(start, len(rec_laps)):
            if abs(rec_laps[i]['lap_time_s'] - live_lap['lap_time_s']) <= LAP_TOL_S:
                pairs.append((live_lap, rec_laps[i]))
                start = i + 1
                break
    out = {'live_laps': len(live_laps), 'recording_laps': len(rec_laps), 'paired': len(pairs), 'laps': [],
           'recording': Path(recording).name, 'identity': stint.get('identity')}
    ratios = {'TyresTempCentre': [], 'TyresTempLeft': [], 'TyresPressure': [], 'Brakes Temp': []}
    # G3b: differences in the channels' own unit (an offset is visible, a ratio hides it); live channel -> recording
    diff_pairs = {'TyresTempLeft': 'TyresTempLeft', 'TyresTempCentre': 'TyresTempCentre',
                  'TyresTempRight': 'TyresTempRight', 'TyresSurfaceTempCentre': 'TyresTempCentre',
                  'TyresCarcassTemp': 'TyresCarcassTemp', 'Brakes Temp': 'Brakes Temp', 'TyresPressure': 'TyresPressure'}
    diffs = {k: [] for k in diff_pairs}
    units = {'fuel_used_l': [], 've_used': [], 'wear_used': [], 'regen_max': []}
    for live_lap, rec in pairs:
        row = {'lap_time_s': rec['lap_time_s'], 'lap_diff_s': round(live_lap['lap_time_s'] - rec['lap_time_s'], 3),
               'sector_diff_s': {k: (round(live_lap['sectors'][k] - rec['sectors'][k], 3)
                                     if live_lap['sectors'].get(k) is not None and rec['sectors'].get(k) is not None
                                     else None) for k in ('s1', 's2', 's3')}}
        for channel, store in ratios.items():
            for k in range(4):
                a, b = _avg(live_lap, channel, k), _avg(rec, channel, k)
                if a is not None and b:
                    store.append(a / b)
        for live_channel, rec_channel in diff_pairs.items():
            for k in range(4):
                a, b = _avg(live_lap, live_channel, k), _avg(rec, rec_channel, k)
                if a is not None and b is not None:
                    diffs[live_channel].append(a - b)
        for channel, key in (('Fuel Level', 'fuel_used_l'), ('Virtual Energy', 've_used'), ('Tyres Wear', 'wear_used')):
            la, lb = _first_last(live_lap, channel)
            ra, rb = _first_last(rec, channel)
            if None not in (la, lb, ra, rb):
                units[key].append((round(la - lb, 4), round(ra - rb, 4)))
        lr = ((live_lap.get('channels') or {}).get('Regen Rate') or {}).get('values') or []
        rr = ((rec.get('channels') or {}).get('Regen Rate') or {}).get('values') or []
        if lr and rr:
            units['regen_max'].append((lr[0].get('max'), rr[0].get('max')))
        out['laps'].append(row)
    median = lambda v: sorted(v)[len(v) // 2] if v else None
    out['channel_ratio_live_over_recording'] = {k: (round(median(v), 4) if v else None) for k, v in ratios.items()}
    out['units'] = units
    out['diff_live_minus_recording'] = {k: ({'median': round(median(v), 2), 'min': round(min(v), 2),
                                             'max': round(max(v), 2)} if v else None) for k, v in diffs.items()}
    out['verdict'] = {
        'lap_times': bool(pairs) and all(abs(r['lap_diff_s']) <= LAP_TOL_S for r in out['laps']),
        'sectors': bool(pairs) and all(d is None or abs(d) <= SECTOR_TOL_S for r in out['laps']
                                       for d in r['sector_diff_s'].values()),
        'temperatures_and_pressures': bool(pairs) and all(
            d is not None and max(abs(d['min']), abs(d['max'])) <= (2.0 if k == 'TyresPressure' else 1.0)
            for k, d in out['diff_live_minus_recording'].items() if k != 'TyresSurfaceTempCentre' and d is not None),
        'tread_left_same_convention': (None if out['channel_ratio_live_over_recording']['TyresTempLeft'] is None
                                       else abs(out['channel_ratio_live_over_recording']['TyresTempLeft'] - 1) <= 0.02)}
    return out


def _newest_recording(after_ns_epoch, folder):
    from stintoryx.core.lmu_paths import steam_install
    root = Path(folder) if folder else steam_install()
    telemetry = Path(root) / 'UserData' / 'Telemetry' if root else None
    if not telemetry or not telemetry.is_dir():
        return None
    found = [p for p in telemetry.glob('*.duckdb') if p.stat().st_mtime_ns >= after_ns_epoch
             and not p.with_name(p.name + '.wal').exists()]
    return max(found, key=lambda p: p.stat().st_mtime_ns) if found else None


def _headers(folder):
    from stintoryx.core.lmu_paths import install_root, steam_install
    root = install_root(folder) if folder else steam_install()
    return (Path(root) / 'Support' / 'SharedMemoryInterface') if root else None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--confirm', help='the authorized stage: G1, G2 or G3')
    parser.add_argument('--compare', metavar='TRIAL_JSONL', help='G3: compare a trial with LMU\'s recording')
    parser.add_argument('--recording', help='the .duckdb of the same session (default: newest closed one)')
    parser.add_argument('--seconds', type=float, default=120)
    parser.add_argument('--lmu-folder', help='LMU install folder (default: found through Steam)')
    parser.add_argument('--out', help='JSON-lines file (default: TEMP folder)')
    args = parser.parse_args(argv)
    if args.compare:
        trial_file = Path(args.compare)
        if not trial_file.is_file():
            print(json.dumps({'error': f'trial_file_not_found: {trial_file} (use the path printed by the trial)'}))
            return 2
        recording = Path(args.recording) if args.recording else _newest_recording(
            trial_file.stat().st_mtime_ns - 1200 * 10 ** 9, args.lmu_folder)
        if recording is None:
            print(json.dumps({'error': 'no_closed_recording_found: leave the session in LMU, then run again'}))
            return 2
        try:
            out = compare(trial_file, recording)
        except ValueError as exc:            # e.g. no_verified_lap: the recorded run had no complete lap
            print(json.dumps({'error': f'{exc}: {recording.name} (at least one complete lap is needed)'}))
            return 2
        print(json.dumps(out, indent=1, ensure_ascii=False))
        return 0
    if not args.confirm:
        parser.error('--confirm G1|G2|G3 or --compare is required')
    headers = _headers(args.lmu_folder)
    out = Path(args.out) if args.out else Path(os.environ.get('TEMP', '.')) / \
        f"stintoryx_live_trial_{args.confirm}_{datetime.now():%Y%m%d_%H%M%S}.jsonl"
    try:
        summary = run_trial(args.confirm, args.seconds, out, headers)
    except ValueError as exc:
        print(json.dumps({'error': str(exc)}))
        return 2
    summary['headers_dir'] = str(headers) if headers else None
    print(json.dumps(summary, indent=1, ensure_ascii=False))
    return 0 if summary['stopped_by'] is None else 3


if __name__ == '__main__':
    raise SystemExit(main())

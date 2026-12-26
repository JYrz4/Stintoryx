"""RACE-DATA-02: one race rebuilt from every source that verifiably belongs to it (no Qt; DuckDB only in the isolated
reader at the bottom).

A saved-and-resumed LMU race leaves several result files (one per sitting) and several recordings; a recording whose
clock goes back (a save reloaded) has several epochs (SEGMENT-01). Nothing is joined on a name or a date:

* same race: two result files of the same entry, circuit and layout sharing a CARRIED PREFIX - at least MIN_LAPS laps
  1..k with the same LMU lap time AND the same session-clock start (`same_race`; stricter than race_link.chains);
* final classification: the most recent result, only when every file has its own session UTC and no two tie;
* a driven lap (attempt) is (lap number, LMU time to 0.1 ms, session-clock start to 0.01 s): a lap driven again after
  a reload never takes the telemetry of the first attempt;
* each source is linked with RACE-DATA-01's unchanged `link()` against EVERY result of the race; a lap two different
  sources claim is ambiguous (no origin), their other laps keep theirs;
* discarded epoch: an epoch of the same recording as a confirmed epoch that restarts at the same session instant (the
  same save reloaded) and that no result contains; otherwise its membership stays undetermined;
* gaps, overlaps and clock rewinds are CALCULATED from MEASURED values and never filled in.
"""
from __future__ import annotations

import copy
import json
import shutil
import statistics as st
import sys
import tempfile
import time
from pathlib import Path

from stintoryx.sessions import race_link as rl

SEGMENT_REASON = 'time_nonmonotonic'
CLOCK_TOL_S = 0.01           # a carried lap keeps its session-clock start (XML: 4 decimals)
MAX_RACES = 60               # result files read for one chain (same entry and circuit)
MAX_RECOVER = 4              # restarted recordings recovered for one chain
STALE_S = 3600               # private recovery folders older than this are removed


def _ts(a):
    return a['race'].get('start_utc')


def attempt(l):
    """The key of one driven lap, None when LMU gave no time or no session-clock start."""
    if not l.get('time_s') or l.get('et_start') is None:
        return None
    return (l['lap'], round(l['time_s'], 4), round(l['et_start'], 2))


# -- same race ------------------------------------------------------------------------------------------------------
def same_race(a, b):
    """Two results of ONE race: same entry, circuit and layout, and a carried prefix (laps 1..k timed in both files are
    the same attempts, k >= MIN_LAPS)."""
    ra, rb = a['race'], b['race']
    if any(rl._same(ra.get(f), rb.get(f)) != 'ok' for f in ('vehicle', 'track')) \
            or rl._same(ra.get('course'), rb.get('course')) == 'differs':
        return False
    ka = {l['lap']: attempt(l) for l in a.get('laps') or ()}
    kb = {l['lap']: attempt(l) for l in b.get('laps') or ()}
    k = 0                                            # the carried prefix: laps 1..k, the same attempt in both files
    while (k + 1) in ka and (k + 1) in kb and ka[k + 1] is not None and kb[k + 1] is not None \
            and ka[k + 1][1] == kb[k + 1][1] and abs(ka[k + 1][2] - kb[k + 1][2]) <= CLOCK_TOL_S:
        k += 1
    return k >= rl.MIN_LAPS


def chain_of(analyses, me):
    """Keys of the results of `me`'s race (connected by same_race)."""
    keys = list(analyses)
    group, todo = {me}, [me]
    while todo:
        k = todo.pop()
        for other in keys:
            if other not in group and same_race(analyses[k], analyses[other]):
                group.add(other)
                todo.append(other)
    return sorted(group)


def final_of(files):
    """(key, reason): the most recent result; None with 'no_session_utc' / 'tie' when that cannot be decided."""
    if any(a['race'].get('start_source') != 'xml_session' or _ts(a) is None for _k, a in files):
        return None, 'no_session_utc'
    ordered = sorted(files, key=lambda kv: _ts(kv[1]))
    if len(ordered) > 1 and _ts(ordered[-1][1]) == _ts(ordered[-2][1]):
        return None, 'tie'
    return ordered[-1][0], None


# -- sources --------------------------------------------------------------------------------------------------------
def unique_sessions(sessions):
    """Catalogue sessions with identical content (same SHA-256) are ONE source with its other paths as copies."""
    out, seen = [], {}
    for s in sorted(sessions or (), key=lambda s: str(s.file_path)):
        sha = getattr(s, 'file_sha256', None)
        if sha and sha in seen:
            seen[sha].copies.append(s.file_path)
            continue
        s = copy.copy(s)                                # the catalogue's own objects are never changed
        s.copies = []
        if sha:
            seen[sha] = s
        out.append(s)
    return out


def segment_sessions(recovered):
    """RealSessionInfo of every recovered epoch D1 accepts, named after its ORIGINAL (path, SHA) and its epoch k of n."""
    from stintoryx.sessions.race_catalog import RealSessionInfo
    out = []
    for r in recovered or ():
        for seg in r.get('segments') or ():
            if not seg.get('session'):
                continue
            s = RealSessionInfo.from_dict({k: v for k, v in seg['session'].items() if k != 'reader_version'})
            s.file_path, s.file_sha256, s.file_name = r['path'], r['sha'], Path(r['path']).name
            s.segment, s.segment_of, s.copies = seg['segment'], seg['of'], []
            out.append(s)
    return out


def _source_id(rec):
    return (rec.get('sha') or rec['path'], rec.get('segment'))


def _candidate(race, rec):
    return rl._same(race['track'], rec['track']) != 'differs' and str(rec['session_type'] or '')[:1] in ('R', '')


# -- reconstruction -------------------------------------------------------------------------------------------------
def reconstruct(analyses, sessions, recovered=None, incomplete=None):
    """`analyses`: {key: analysis} of the results of ONE race (chain_of). `sessions`: catalogue RealSessionInfo of race
    recordings. `recovered`: [{'path', 'sha', 'segments': [{'segment', 'of', 't_first', 't_last', 'duration_s',
    'offered', 'regular', 'session' (dict | None), 'reason'}]}] from the isolated reader. `incomplete`: why the read
    of the race's results may miss one (unreadable files, too many results): the final classification is then left
    undecided."""
    files = sorted(analyses.items(), key=lambda kv: (_ts(kv[1]) is None, _ts(kv[1]) or 0, kv[0]))
    if not files:
        return None
    final_key, unresolved = final_of(files) if not incomplete else (None, incomplete)
    srcs = [rl.recording_facts(s) for s in unique_sessions(sessions) + segment_sessions(recovered)]
    sources, claims, attempts = {}, {}, {}
    for key, a in files:
        race = rl.race_facts(a)
        by_lap = {l['lap']: l for l in a.get('laps') or ()}
        for l in a.get('laps') or ():
            k = attempt(l)
            if k:
                attempts.setdefault(k, {'lap': l['lap'], 't': k[1], 'start': k[2], 'pit': l.get('pit'),
                                        'files': []})['files'].append(key)
        for rec in srcs:
            if not _candidate(race, rec) or rl._same(race['entry'], rec['entry']) == 'differs':
                continue
            x = rl.link(race, rec)
            sid = _source_id(rec)
            src = sources.setdefault(sid, {'id': sid, 'path': rec['path'], 'file': rec['file'], 'sha': rec.get('sha'),
                                           'segment': rec.get('segment'), 'of': rec.get('segment_of'),
                                           'utc': rec['utc'], 'copies': rec.get('copies') or [],
                                           'verified': sum(1 for l in rec['laps'] if l['verified']),
                                           'laps': rec['laps'], 'links': {}})
            src['links'][key] = {'status': x['status'], 'time': x['time'], 'matched': x['matched'],
                                 'reasons': list(x['reasons']), 'clock_s': x['clock_s']}
            if x['status'] != 'confirmed':
                continue
            rec_laps = {l['n']: l for l in rec['laps']}
            for n, xml_lap in x['laps'].items():           # agreeing AND D1-verified (RACE-DATA-01 contract)
                k = attempt(by_lap.get(xml_lap) or {})
                if k is None or n not in rec_laps:
                    continue
                o = claims.setdefault(k, {}).setdefault(sid, {'source': sid, 'n': n, 'uid': rec_laps[n]['uid'],
                                                              'gps': (rec_laps[n]['start'], rec_laps[n]['end']),
                                                              'own_sitting': False, 'via': key})
                if x['time'] == 'ok' and not o['own_sitting']:
                    o.update(own_sitting=True, via=key)

    def origin_of(k):
        found = list((claims.get(k) or {}).values()) if k else []
        if len(found) == 1:
            return found[0], []
        return None, found                                # 0: no telemetry; >= 2 distinct sources: ambiguous

    final = analyses[final_key] if final_key else None
    rows = []
    if final:
        stint_of = {lap: s['n'] for s in final.get('stints') or () for lap in range(s['first'], s['last'] + 1)}
        for l in final.get('laps') or ():
            k = attempt(l)
            o, amb = origin_of(k)
            rows.append({'lap': l['lap'], 'stint': stint_of.get(l['lap']), 'key': k,
                         'xml': {f: l.get(f) for f in ('time_s', 'et_start', 'et', 'p', 'cp', 'pit', 'out', 'fuel_pct',
                                                       've_pct', 'wear_pct', 'compound')},
                         'sitting': attempts[k]['files'][0] if k in attempts else None,   # first result with it
                         'origin': o, 'ambiguous': [c['source'] for c in amb]})
    final_keys = {r['key'] for r in rows if r['key']}
    order = {k: n for n, (k, _a) in enumerate(files)}               # results in UTC order
    replaced = sorted((dict(at, key=k, first_file=min(order[f] for f in at['files']))
                       for k, at in attempts.items() if final and k not in final_keys),
                      key=lambda a: (a['lap'], a['first_file']))
    for at in replaced:
        at['origin'], amb = origin_of(at['key'])
        at['ambiguous'] = [c['source'] for c in amb]
    for sid, s in sources.items():
        s['confirmed_in'] = [f for f, v in s['links'].items() if v['status'] == 'confirmed']
        if any(r['origin'] and r['origin']['source'] == sid for r in rows):
            s['role'] = 'final'
        elif any(sid in r['ambiguous'] for r in rows):
            s['role'] = 'ambiguous'
        elif s['confirmed_in']:
            s['role'] = 'replaced' if final else 'confirmed'
        else:
            s['role'] = 'unlinked'
    out = {'files': [{'key': k, 'start_utc': _ts(a), 'laps': len(a.get('laps') or ()),
                      'signature': sorted(rl.signature(a))} for k, a in files],
           'final': final_key, 'unresolved': unresolved,
           'longer_abandoned': bool(final) and any(len(a.get('laps') or ()) > len(final.get('laps') or ())
                                                   for _k, a in files),
           'rows': rows, 'replaced': replaced,
           'sources': sorted(sources.values(), key=lambda s: (s['utc'] or 0, s['segment'] or 0))}
    out['epochs'] = epochs(recovered, sources)
    for e in out['epochs']:                                    # an epoch's role overrides the plain link outcome
        s = sources.get((e['sha'], e['segment']))
        if s is not None and s['role'] == 'unlinked':
            s['role'] = e['role']
    out['sittings'] = rl.sittings([{'key': f['key'], 'start_utc': f['start_utc'],
                                    'signature': {tuple(x) for x in f['signature']}} for f in out['files']])
    out['resumes'] = resumes(files)
    out['gaps'] = gaps(rows)
    out['overlaps'] = overlaps(out['sources'], claims)
    out['coverage'] = coverage(final, rows) if final else []
    out['redriven'] = redriven(replaced, final) if final else None
    out['covered'] = sum(1 for r in rows if r['origin'])
    return out


def epochs(recovered, sources):
    """Every epoch of each recovered recording with its role: the link role when linked; 'discarded' (same recording as
    a confirmed epoch, restarting at the same session instant - the same save reloaded - in no result); 'undetermined'
    (unlinked, no such evidence); 'unverified' (D1 verifies no complete lap); 'rejected' (D1 rejects the copy);
    'not_offered' (SEGMENT-01 rule)."""
    out = []
    for r in recovered or ():
        segs = sorted(r.get('segments') or (), key=lambda s: s['segment'])
        confirmed_starts = [s['t_first'] for s in segs
                            if (sources.get((r['sha'], s['segment'])) or {}).get('confirmed_in')]
        for k, seg in enumerate(segs):
            src = sources.get((r['sha'], seg['segment']))
            laps = (seg.get('session') or {}).get('laps') or ()
            verified = sum(1 for l in laps if l.get('complete_lap_verified'))
            if not seg.get('offered'):
                role = 'not_offered'
            elif not seg.get('session'):
                role = 'rejected'
            elif src and src.get('confirmed_in'):
                role = src['role']
            elif not verified:
                role = 'unverified'
            elif any(abs(seg['t_first'] - t) <= rl.ANCHOR_S for t in confirmed_starts) \
                    and not any(v['matched'] for v in (src or {}).get('links', {}).values()):
                role = 'discarded'
            else:
                role = 'undetermined'
            out.append({'path': r['path'], 'sha': r['sha'], 'segment': seg['segment'], 'of': seg['of'],
                        't_first': seg['t_first'], 't_last': seg['t_last'], 'duration_s': seg['duration_s'],
                        'role': role, 'reason': seg.get('reason') or '', 'verified': verified,
                        # MEASURED by SEGMENT-01's record order: the next epoch starts before this one ends
                        'rewind_s': round(seg['t_last'] - segs[k + 1]['t_first'], 2)
                        if k + 1 < len(segs) and segs[k + 1]['t_first'] < seg['t_last'] else None,
                        'laps': sorted(l.get('lap_number') for l in laps)})
    return out


def gaps(rows):
    """Ranges of final laps without an origin: [(first, last)]."""
    out, start, prev = [], None, None
    for r in rows:
        if r['origin'] is None and start is None:
            start = r['lap']
        elif r['origin'] is not None and start is not None:
            out.append((start, prev))
            start = None
        prev = r['lap']
    if start is not None:
        out.append((start, prev))
    return out


def _span(src):
    ts = [x for l in src['laps'] for x in (l['start'], l['end']) if x is not None]
    return (min(ts), max(ts)) if ts else None


def overlaps(sources, claims):
    """Pairs of linked sources whose session-clock spans overlap: 'duplicate' when they claim a same driven lap,
    'redriven' when the same session time was driven twice (a reload)."""
    linked = [s for s in sources if s.get('confirmed_in')]
    shared = {frozenset(c) for c in claims.values() if len(c) > 1}
    out = []
    for i, a in enumerate(linked):
        for b in linked[i + 1:]:
            sa, sb = _span(a), _span(b)
            if not sa or not sb or min(sa[1], sb[1]) <= max(sa[0], sb[0]):
                continue
            kind = 'duplicate' if any({a['id'], b['id']} <= c for c in shared) else 'redriven'
            out.append({'a': a['id'], 'b': b['id'], 'kind': kind,
                        'from_s': round(max(sa[0], sb[0]), 2), 'to_s': round(min(sa[1], sb[1]), 2)})
    return out


def resumes(files):
    """Each later result against the previous one (UTC order): its first lap that is not a carried attempt, that lap's
    session-clock start (MEASURED), how far the session clock went back from the previous result's last lap
    ('rewind_s': a reload of an earlier save) and the UTC time between the two results' session starts (CALCULATED,
    start to start: a sitting's end is not in LMU's result)."""
    out = []
    for (pk, pa), (k, a) in zip(files, files[1:]):
        seen = {attempt(l) for l in pa.get('laps') or ()}
        first = next((l for l in a.get('laps') or () if attempt(l) and attempt(l) not in seen), None)
        last_et = max((l.get('et') or 0 for l in pa.get('laps') or ()), default=0)
        start = first.get('et_start') if first else None
        out.append({'key': k, 'after': pk, 'lap': first['lap'] if first else None, 'session_s': start,
                    'rewind_s': round(last_et - start, 2) if start is not None and last_et > start else None,
                    'since_prev_start_h': round((_ts(a) - _ts(pa)) / 3600, 2) if _ts(a) and _ts(pa) else None})
    return out


def coverage(final, rows):
    """Per stint of the final result: laps, laps with telemetry, and which source covers how many."""
    out = []
    for s in final.get('stints') or ():
        mine = [r for r in rows if s['first'] <= r['lap'] <= s['last']]
        per = {}
        for r in mine:
            if r['origin']:
                per[r['origin']['source']] = per.get(r['origin']['source'], 0) + 1
        out.append({'n': s['n'], 'first': s['first'], 'last': s['last'], 'laps': len(mine),
                    'covered': sum(per.values()), 'sources': [{'source': k, 'laps': v} for k, v in per.items()],
                    'covered_laps': [r['lap'] for r in mine if r['origin']]})
    return out


def redriven(replaced, final):
    """Laps driven more than once: the earliest replaced attempt against the final one, same lap numbers, both timed, no
    pit, not lap 1 - their median LMU times (CALCULATED). Never attributed to a cause."""
    fin = {l['lap']: l['time_s'] for l in final.get('laps') or () if l.get('time_s') and not l.get('pit')}
    first = {}
    for at in sorted(replaced, key=lambda a: (a['lap'], a['first_file'])):
        if not at.get('pit') and at['lap'] in fin and at['lap'] > 1:
            first.setdefault(at['lap'], at['t'])
    laps = sorted(first)
    if len(laps) < rl.MIN_LAPS:
        return None
    a, b = [first[n] for n in laps], [fin[n] for n in laps]
    return {'laps': len(laps), 'from': laps[0], 'to': laps[-1], 'replaced_median_s': round(st.median(a), 3),
            'final_median_s': round(st.median(b), 3), 'delta_s': round(st.median(b) - st.median(a), 3)}


def engineer_coverage(result, labels=None):
    """What the Engineer may use: per stint the laps with verified telemetry and their sources, and the covered laps."""
    if not result or not result.get('final'):
        return None
    labels = labels or {}
    return {'stints': {c['n']: {'first': c['first'], 'last': c['last'], 'laps': c['laps'], 'covered': c['covered'],
                                'sources': [labels.get(x['source'], str(x['source'][1] or '')) for x in c['sources']]}
                       for c in result['coverage']},
            'laps': sorted(r['lap'] for r in result['rows'] if r['origin']),
            'gaps': result['gaps'], 'files': len(result['files']),
            # per catalogue recording (a path the Diagnosis can analyse): the ranges of final laps it covers
            'by_path': {str(Path(s['path'])): _ranges([r['lap'] for r in result['rows']
                                                       if r['origin'] and r['origin']['source'] == s['id']])
                        for s in result['sources'] if s['role'] == 'final' and s['segment'] is None},
            # its Diagnosis covers the whole recording: usable only when every verified lap is a final-result lap
            'mixed': sorted(str(Path(s['path'])) for s in result['sources'] if s['role'] == 'final'
                            and s['segment'] is None and sum(1 for r in result['rows'] if r['origin']
                                                             and r['origin']['source'] == s['id']) < s['verified'])}


def _ranges(laps):
    out = []
    for n in sorted(laps):
        if out and n == out[-1][1] + 1:
            out[-1] = (out[-1][0], n)
        else:
            out.append((n, n))
    return out


def recover_candidates(sessions, track):
    """Catalogue race recordings of this circuit that D1 rejects for a clock that goes back. The reader keeps only
    those inside the race's UTC span (recover_window), which only it knows."""
    out = []
    for s in sessions or ():
        rec = rl.recording_facts(s)
        if SEGMENT_REASON not in (getattr(s, 'analysis_reason', '') or '') or rec['utc'] is None:
            continue
        if rl._same(track, rec['track']) == 'ok' and str(rec['session_type'] or '').startswith('R'):
            out.append({'path': str(s.file_path), 'sha': getattr(s, 'file_sha256', None), 'utc': rec['utc']})
    return out


def recover_window(candidates, analyses):
    """Candidates kept only between the first result's session start - EARLY_S and the last result's session start
    plus its longest session time (an upper bound: the link itself decides)."""
    starts = [_ts(a) for a in analyses.values() if _ts(a) is not None]
    if not starts:
        return []
    longest = max((l.get('et') or 0 for a in analyses.values() for l in a.get('laps') or ()), default=0)
    lo, hi = min(starts) - rl.EARLY_S, max(starts) + longest
    out, seen = [], set()
    for c in candidates:
        if c.get('utc') is None or not lo <= c['utc'] <= hi or (c.get('sha') and c['sha'] in seen):
            continue
        seen.add(c.get('sha'))
        out.append(c)
    return out[:MAX_RECOVER]


# -- private recovery folders (owned and removed by the interface process) --------------------------------------------
def recover_root():
    from stintoryx.telemetry.race_segments import profile_scope
    return Path(tempfile.gettempdir()) / 'Stintoryx_recover' / profile_scope()


def new_work_dir():
    root = recover_root()
    root.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix='req_', dir=root))


def remove_work(path=None, keep=(), stale_s=STALE_S):
    """Remove one request folder (`path`), or every folder older than `stale_s` but `keep` (stale_s=0: all)."""
    if path:
        shutil.rmtree(path, ignore_errors=True)
        return
    root = recover_root()
    if not root.is_dir():
        return
    keep = {Path(k).resolve() for k in keep}
    for d in root.iterdir():
        try:
            if d.resolve() not in keep and time.time() - d.stat().st_mtime >= stale_s:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


# -- isolated reader ------------------------------------------------------------------------------------------------
def read_chain(races, me):
    """Full analyses of the results of `me`'s race (only those are returned) and the files that could not be read.
    `me` is always read; beyond MAX_RACES the others are left out (the caller reports it)."""
    from stintoryx.sessions.race_analysis import analyze
    found, errors = {}, []
    races = sorted(races, key=lambda r: r['path'] != me)[:MAX_RACES]
    for r in races:
        try:
            found[r['path']] = analyze(r['path'], r['session'])
        except Exception as exc:                        # one unreadable result never hides the others
            errors.append({'file': Path(r.get('path', '')).name,
                           'reason': str(exc) if str(exc).replace('_', '').isalnum() else 'read_failed'})
    if me not in found:
        return {}, errors
    return {Path(p).name: found[p] for p in chain_of(found, me)}, errors


def track_temps(path):
    """({recording lap number: mean Track Temperature} of the non-pit laps, the channel's Stint status) - the Stint
    reader unchanged: a channel it cannot align with the clock gives no value (NOT AVAILABLE)."""
    from stintoryx.telemetry.race_stint import read_stint
    try:
        result = read_stint(path)
    except ValueError as exc:
        return {}, str(exc) if str(exc).replace('_', '').isalnum() else 'read_failed'
    status = ((result.get('channel_status') or {}).get('Track Temperature') or {}).get('status') or 'absent'
    out = {}
    for lap in result.get('laps') or ():
        temp = ((lap.get('channels') or {}).get('Track Temperature') or {}).get('values') or [{}]
        if temp[0].get('avg') is not None and not lap.get('pit') and lap.get('lap_number') is not None:
            out[str(lap['lap_number'])] = round(temp[0]['avg'], 1)
    return out, status


def recover(path, work, sha=None, detail=True):
    """Every epoch of a restarted recording: ONE inventory and one SHA-256 of the original (checked again at the end),
    then each offered epoch copied into `work` (SEGMENT-01's copy), verified by D1 (inspect_real_session, unchanged)
    and deleted; only the facts come back (with `detail`, also its laps' track temperature, read from the same copy)."""
    from stintoryx.telemetry import race_segments as rs
    from stintoryx.sessions.race_catalog import inspect_real_session
    src, work = Path(path), Path(work)
    if src.suffix.lower() != '.duckdb' or not src.is_file() or src.with_name(src.name + '.wal').exists():
        raise ValueError('invalid_file')
    before = rs._sha(src)
    if sha and sha != before:
        raise ValueError('changed_file')                 # not the recording the catalogue describes
    segments = rs.list_segments(src)
    work.mkdir(parents=True, exist_ok=True)
    if segments and shutil.disk_usage(work).free < 2 * src.stat().st_size:
        raise ValueError('not_enough_disk_space')
    out = []
    for seg in segments:
        item = dict(seg, session=None, reason='')
        if seg['offered']:
            copy_path = work / f"{src.stem}__tramo{seg['segment']}de{seg['of']}.duckdb"
            try:
                rs._copy(src, copy_path, seg, segments)
                info = inspect_real_session(copy_path)
                if info.analysis_reason:
                    item['reason'] = info.analysis_reason
                else:
                    item['session'] = info.to_dict()
                    item['track_c'], item['track_status'] = track_temps(copy_path) if detail else ({}, None)
            except ValueError as exc:
                item['reason'] = str(exc) if str(exc).replace('_', '').isalnum() else 'read_failed'
            finally:
                copy_path.unlink(missing_ok=True)
        out.append(item)
    if rs._sha(src) != before:
        raise ValueError('changed_file')
    return {'path': str(src), 'sha': before, 'segments': out}


def main():
    out = sys.stdout
    try:
        request = json.loads(sys.stdin.readline(1 << 20))
        analyses, errors = read_chain(request.get('races') or [], request.get('me'))
        out.write(json.dumps({'type': 'chain', 'analyses': analyses, 'errors': errors,
                              'truncated': max(0, len(request.get('races') or []) - MAX_RACES)},
                             allow_nan=False) + '\n')
        out.flush()
        for c in recover_window(request.get('recover') or [], analyses):
            try:
                item = {'type': 'recovered', 'result': recover(c['path'], request['work'], c.get('sha'))}
            except Exception as exc:
                reason = str(exc) if isinstance(exc, ValueError) and str(exc).replace('_', '').isalnum() \
                    else 'read_failed'
                item = {'type': 'recovered', 'result': {'path': c['path'], 'sha': c.get('sha'), 'segments': [],
                                                        'error': reason}}
            out.write(json.dumps(item, allow_nan=False) + '\n')
            out.flush()
        out.write(json.dumps({'type': 'done'}) + '\n')
    except ValueError as exc:
        reason = str(exc) if str(exc).replace('_', '').isalnum() else 'read_failed'
        out.write(json.dumps({'type': 'error', 'reason': reason}) + '\n')
    except Exception:
        out.write(json.dumps({'type': 'error', 'reason': 'read_failed'}) + '\n')
    out.flush()


if __name__ == '__main__':
    main()

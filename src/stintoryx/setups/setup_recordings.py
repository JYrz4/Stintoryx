"""COACH-SETUP-LINK-01: the recordings related to one saved setup (.svm), for the Coach (no Qt, no DuckDB, no I/O).

One source of associations: stintoryx.setups.race_setup_memory.associate (CarSetup at the start of each recording vs the
driver's .svm files, plus the driver's manual corrections). Nothing here decides a new association rule:
* credited  - every setup value LMU recorded at the start equals this .svm and no rival file is as close
              ('confirmed'); it still does not prove that this very file was loaded, nor that the setup stayed
              the same while driving (in-car brake bias / TC / ABS changes are reported apart);
* declared  - the driver linked the recording to this .svm (History memory, the existing correction);
* probable  - <= PROBABLE_MAX differences and no rival within MARGIN (a HYPOTHESIS);
* ambiguous - this .svm is among equally close files;
* unknown   - same car, but nothing close enough (or no CarSetup): never counted for this setup;
* other     - credited, probable or declared for ANOTHER .svm.

Car model: LMU records only the entry name and class. A recording's setup space (the min/max ranges of its
CarSetup, race_setup_memory.read_car_setup) is the same for one car model on every circuit (measured on the
owner's catalogue, 2026-11-25). The space gets a model when one of its recordings is credited for an .svm of a
known VehicleClassSetting ('measured'), only probable ('probable': a HYPOTHESIS, never MEASURED), or declared by the
driver as the setup used ('declared': the model follows from the declared setup; the driver never declares the model
itself). Strongest first: measured > declared > probable. Spaces with two different models are left without one.

Availability is not eligibility: every recording of the scope is listed (and its telemetry can be opened); each
analysis keeps its own rule (Coach: D1 verified laps with the LMU lap time; Engineer diagnosis: complete verified
laps, or D1's partial segments only).
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path

from stintoryx.driving import performance_coach as pc
from stintoryx.setups import race_setup_memory as mem
from stintoryx.core.race_identity import CARS, plain, same_circuit, svm_car

RELATIONS = ('credited', 'declared', 'probable', 'ambiguous', 'unknown', 'other')
# linked to this .svm · same car on its circuit · same car anywhere · same class, model not credited (to declare)
SCOPES = ('setup', 'circuit', 'car', 'unidentified')
_LINKED = {'credited', 'declared', 'probable', 'ambiguous'}
_OWN_SOURCE = {'credited': 'measured', 'declared': 'declared', 'probable': 'probable'}
MAX_DIFFS = 40


def model_name(cid):
    return CARS[cid][0] if cid in CARS else ''


def catalogue(index):
    """The catalogue's sessions (index JSON, as the Coach reads it), one per recording SHA-256."""
    out, seen = [], set()
    for entry in (index or {}).get('files', {}).values():
        s = pc._session(entry)
        if s is not None and s['file_sha256'] not in seen:
            seen.add(s['file_sha256'])
            out.append(s)
    return out


def survey(sessions, setups, corrections):
    """The heavy part, independent of the Base: race_setup_memory.associate of every recording against every .svm
    -> {'assoc': {sha: summary}, 'spaces': {space: {'car', 'source'}}}. Run it off the Qt thread."""
    assoc, votes = {}, {}
    for s in sessions:
        cs = s.get('car_setup') or {}
        a = mem.associate(cs, setups, (corrections or {}).get(s['file_sha256']))
        chosen = a['setup']
        assoc[s['file_sha256']] = {'status': a['status'], 'source': a['source'], 'rivals': list(a['rivals']),
                                   'digest': chosen.digest if chosen else None, 'name': chosen.name if chosen else
                                   a.get('missing_name', '')}
        cid = svm_car(chosen.car) if chosen else None
        if cs.get('space') and cid and a['status'] in _SOURCE_OF:
            votes.setdefault(cs['space'], set()).add((cid, _SOURCE_OF[a['status']]))
    spaces = {}
    for space, v in votes.items():
        cars = {c for c, _ in v}
        if len(cars) == 1:                       # two models on one space: never guessed
            spaces[space] = {'car': cars.pop(), 'source': strongest(src for _, src in v)}
    return {'assoc': assoc, 'spaces': spaces}


_SOURCE_OF = {'confirmed': 'measured', 'manual': 'declared', 'probable': 'probable'}
MODEL_SOURCES = ('measured', 'declared', 'probable')      # strongest first


def strongest(sources):
    found = set(sources)
    return next((s for s in MODEL_SOURCES if s in found), None)


def _relation(a, base):
    mine = a['digest'] == base.digest
    if a['status'] == 'manual_missing':
        return 'other'                           # declared for a file that is not among the .svm read now
    if a['status'] == 'manual':
        return 'declared' if mine else 'other'
    if a['status'] == 'confirmed':
        return 'credited' if mine else 'other'
    if a['status'] == 'probable':
        return 'probable' if mine else 'other'
    if a['status'] == 'ambiguous' and (mine or base.name in a['rivals']):
        return 'ambiguous'
    return 'unknown'


def availability(s, eligible):
    """What each analysis can do with this recording (from the catalogue only; nothing is read)."""
    complete = s.get('complete_lap_count') or 0
    partial = s.get('partial_segment_count') or 0
    path = s.get('file_path') or ''
    telemetry = 'ok' if path and Path(path).is_file() else 'missing'
    coach = 'ok' if eligible >= pc.MIN_LAPS else 'few' if eligible else 'none'
    diagnosis = 'laps' if complete else 'segments' if partial else 'none'
    return {'telemetry': telemetry, 'coach': coach, 'diagnosis': diagnosis, 'complete': complete, 'partial': partial,
            'eligible': eligible, 'restart': 'time_nonmonotonic' in (s.get('analysis_reason') or '')}


def link(base, sessions, surveyed, scope='circuit', kind=None, saved_at=None):
    """Recordings related to `base` in `scope`, newest first, plus what was left out and why.

    saved_at: {svm digest: UTC ISO time the file was last written} (optional): a file saved after a recording may
    hold values changed since, which is why a short test may no longer match it."""
    out = {'rows': [], 'model': None, 'model_source': None, 'scope': scope, 'kind': kind, 'excluded': Counter(),
           'other_circuits': Counter(), 'track': ''}
    if base is None or surveyed is None:
        return out
    cid = svm_car(base.car)
    spaces = surveyed['spaces']
    # spaces of this Base's own recordings count even when its VehicleClassSetting names no known model
    own = {}
    for s in sessions:
        a = surveyed['assoc'].get(s['file_sha256'])
        space = (s.get('car_setup') or {}).get('space')
        rel = _relation(a, base) if a else None
        if space and rel in _OWN_SOURCE:
            own[space] = strongest((_OWN_SOURCE[rel], own.get(space)))
    known = {sp: m['source'] for sp, m in spaces.items() if cid and m['car'] == cid}
    car_spaces = set(known) | set(own)
    out['model'] = cid
    out['model_source'] = strongest(strongest((known.get(sp), own.get(sp))) for sp in car_spaces)
    track = base.track_identity[0] if base.track_identity else ''
    out['track'] = track
    if scope == 'circuit' and not track:
        scope = out['scope'] = 'car'             # nothing declared: the circuit filter cannot apply (said in the UI)
    saved = (saved_at or {}).get(base.digest)
    for s in sessions:
        cs = s.get('car_setup') or {}
        a = surveyed['assoc'].get(s['file_sha256'])
        if a is None:
            continue
        rel = _relation(a, base)
        if not cs.get('values'):
            if rel == 'unknown' and _class_ok(s.get('car_class'), base.car):
                out['excluded']['no_setup'] += 1  # LMU recorded no CarSetup: neither the car nor the setup can be told
                continue
        same_car = cs.get('space') in car_spaces
        if scope == 'setup' and rel not in _LINKED:
            continue
        unidentified = (not same_car and rel not in _LINKED and bool(cs.get('values')) and bool(cid)
                        and spaces.get(cs.get('space')) is None and _class_ok(s.get('car_class'), base.car))
        if scope == 'unidentified':
            if not unidentified:
                continue
        elif not same_car and rel not in _LINKED:
            if unidentified:
                out['excluded']['model_unknown'] += 1
            continue
        here = _here(track, s) if track else None
        if scope == 'circuit' and not here:          # (scope 'unidentified' lists every circuit)
            out['other_circuits'][s.get('circuit_id') or s.get('track_layout') or '?'] += 1
            continue
        if kind and s.get('session_type') != kind:
            out['excluded']['type'] += 1
            continue
        eligible = len(pc._laps(s)[0])
        diff = mem.compare(cs, base) if cs.get('values') else None
        stamp = s.get('raw_metadata', {}).get('RecordingTime') or s.get('session_date') or ''
        out['rows'].append({
            'sha': s['file_sha256'], 'path': s.get('file_path'), 'file': s.get('file_name'),
            'date': s.get('session_date') or '', 'type': s.get('session_type'), 'circuit': s.get('circuit_id') or '',
            'layout': s.get('track_layout') or '', 'car_name': s.get('car_name') or '', 'car_class': s.get('car_class') or '',
            'relation': rel, 'status': a['status'], 'source': a['source'], 'other': a['name'] if rel == 'other' else '',
            'rivals': a['rivals'], 'here': here, 'unidentified': unidentified,
            'model_source': strongest((spaces.get(cs.get('space'), {}).get('source'), own.get(cs.get('space')))) if same_car else None,
            'diffs': [(mem.label(k), svm, rec) for k, svm, rec in diff['core'][:MAX_DIFFS]] if diff else None,
            'n_diffs': len(diff['core']) if diff else None, 'n_stint': len(diff['stint']) if diff else None,
            'changed': list(cs.get('changed_in_session') or ()),
            'saved_after': None if not saved or not stamp else saved > _iso(stamp),
            'identity': pc.ident_key(pc.identity_of(s)), 'avail': availability(s, eligible)})
    out['rows'].sort(key=lambda r: r['date'], reverse=True)
    return out


def focus_rows(sessions, keys, surveyed=None, base=None, kind=None):
    """COACH-03: the recordings of other LMU identities (`keys`: Coach identity keys), chosen on purpose, newest first,
    in link()'s row shape. Nothing is associated here: relation 'not_base' unless the existing survey already credits,
    declares or makes probable this recording for the Base (then that relation, from race_setup_memory.associate)."""
    out = {'rows': [], 'excluded': Counter()}
    for s in sessions:
        if pc.ident_key(pc.identity_of(s)) not in keys:
            continue
        if kind and s.get('session_type') != kind:
            out['excluded']['type'] += 1
            continue
        a = (surveyed or {}).get('assoc', {}).get(s['file_sha256'])
        rel = _relation(a, base) if a and base is not None else None
        rel = rel if rel in ('credited', 'declared', 'probable') else 'not_base'
        cs = s.get('car_setup') or {}
        diff = mem.compare(cs, base) if rel != 'not_base' and cs.get('values') else None
        out['rows'].append({
            'sha': s['file_sha256'], 'path': s.get('file_path'), 'file': s.get('file_name'),
            'date': s.get('session_date') or '', 'type': s.get('session_type'), 'circuit': s.get('circuit_id') or '',
            'layout': s.get('track_layout') or '', 'car_name': s.get('car_name') or '', 'car_class': s.get('car_class') or '',
            'relation': rel, 'status': (a or {}).get('status'), 'source': (a or {}).get('source'), 'other': '',
            'rivals': list((a or {}).get('rivals') or ()), 'here': None, 'unidentified': False, 'model_source': None,
            'diffs': [(mem.label(k), svm, rec) for k, svm, rec in diff['core'][:MAX_DIFFS]] if diff else None,
            'n_diffs': len(diff['core']) if diff else None, 'n_stint': len(diff['stint']) if diff else None,
            'changed': list(cs.get('changed_in_session') or ()), 'saved_after': None,
            'identity': pc.ident_key(pc.identity_of(s)), 'avail': availability(s, len(pc._laps(s)[0]))})
    out['rows'].sort(key=lambda r: r['date'], reverse=True)
    return out


def _iso(stamp):
    # LMU 'RecordingTime' / catalogue date: '2026-11-25T16_24_10Z' -> '2026-11-25T16:24:10+00:00' (comparable text)
    t = stamp.replace('_', ':').rstrip('Z')
    return t + '+00:00' if len(t) == 19 else t


def _here(track, s):
    """The .svm's declared circuit vs the recorded one: known aliases, else the same words ('Monza' in
    'Autodromo Nazionale Monza'), as recording_context does."""
    names = [n for n in (s.get('circuit_id'), s.get('track_layout')) if n]
    verdicts = {same_circuit(track, n) for n in names}
    if True in verdicts or False in verdicts:
        return True in verdicts
    words = set(plain(track).split())
    return bool(words) and any(words <= set(plain(n).split()) for n in names)


def _class_ok(recording_class, svm_class):
    from stintoryx.engineering.race_engineer_session import class_matches
    return class_matches(recording_class, svm_class) is not False


def identity_models(sessions, surveyed):
    """{Coach identity key: (car id, model source)} when every recording of that identity has the same identified
    model (so the Coach selector can say the model, not only the team and number, and how it is known)."""
    found, how = {}, {}
    for s in sessions:
        m = surveyed['spaces'].get((s.get('car_setup') or {}).get('space'))
        key = pc.ident_key(pc.identity_of(s))
        found.setdefault(key, set()).add(m['car'] if m else None)
        how.setdefault(key, set()).add(m['source'] if m else None)
    return {k: (v.pop(), strongest(how[k])) for k, v in found.items() if len(v) == 1 and None not in v}


def counts(result):
    """{relation: n} of the rows shown."""
    return Counter(r['relation'] for r in result['rows'])


# -- WINDOWS-APP-02: the survey in its own process ---------------------------------------------------------------------
# A 0.6 s pure-Python survey in a thread starved the Qt thread of the GIL (~0.55 s frozen window on the owner's 435
# recordings x 27 .svm, measured). Same function, same inputs, run by stintoryx.ui.widgets.race_catalog_worker.CatalogReader.
def setup_to_json(setup):
    from dataclasses import asdict
    return asdict(setup)


def setup_from_json(data):
    from stintoryx.setups.race_engineer import Parameter, Setup
    return Setup(**{**data, 'parameters': tuple(Parameter(**p) for p in data['parameters'])})


def main():
    import json
    import sys
    try:
        payload = json.loads(sys.stdin.read())
        result = survey(payload['sessions'], [setup_from_json(d) for d in payload['setups']],
                        payload.get('corrections') or {})
        sys.stdout.write(json.dumps({'type': 'result', 'survey': result}) + '\n')
        sys.stdout.write(json.dumps({'type': 'done'}) + '\n')
    except Exception:
        sys.stdout.write(json.dumps({'type': 'error', 'reason': 'read_failed'}) + '\n')
    sys.stdout.flush()


if __name__ == '__main__':
    main()

"""RACE-ENGINEER-03 (AUTO-MEMORY-OFFLINE-01): which saved setup a recording used, and the driver's setup memory.

Evidence measured on the owner's 158 real recordings and 23 .svm files (2026-11-11):
* Every LMU recording stores metadata ``CarSetup``: JSON with ~170 settings, each with ``value``
  (the same raw index a .svm stores before ``//``), ``stringValue`` (menu text) and min/max.
  It is the setup loaded when the recording started (MEASURED). In-car controls (brake bias,
  TC, ABS) can still change later: their channels say whether they did (57 of 158 changed bias).
* Only 4 recordings equal a saved .svm exactly; most run a saved file plus unsaved changes. A .svm
  is therefore provenance ("derived from"), never proof of what ran during the whole session.
* min/max ranges identify the car's setup space (same model across entries and liveries, e.g.
  #50/#83 Ferrari) once the track/weather dependent keys (fuel, pit stops, compounds, ratio set)
  are left out; CarName is only the entry name.
Read-only on LMU files. The only file written is the driver's memory (corrections and marks).
"""
from __future__ import annotations

from stintoryx.core.paths import USER_DIR
import hashlib
import json
import re
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from statistics import median

MEMORY_PATH = USER_DIR / 'config' / 'race_setup_memory.json'
_WHEEL = {'FL': 'FRONTLEFT', 'FR': 'FRONTRIGHT', 'RL': 'REARLEFT', 'RR': 'REARRIGHT'}
_FENDER = {'leftfenderflare': ('LEFTFENDER', 'fenderflare'), 'rightfenderflare': ('RIGHTFENDER', 'fenderflare')}
# CarSetup name -> .svm name where they differ (each one checked on the real files: 158 of 160 keys pair up).
_ALIAS = {'brakeducts': 'brakeduct', 'brakeductsrear': 'brakeductrear', 'brakebalance': 'rearbrake',
          'fuellevel': 'fuel', 'frontwing': 'fw', 'rearwing': 'rw', 'front3rdpackers': 'front3rdpacker',
          'rear3rdpackers': 'rear3rdpacker', 'front3rdtenderspringtravel': 'front3rdtendertravel',
          'rear3rdtenderspringtravel': 'rear3rdtendertravel', 'tractioncontrolpowercutmap': 'tcpowercutmap',
          'tractioncontrolslipanglemap': 'tcslipanglemap', 'tractioncontrol': 'tc', 'antilockbrakes': 'abs',
          'regenlevel': 'regenerationmap', 'revlimiter': 'revlimit', 'enginebrakemap': 'enginebrakingmap',
          'gearfinal': 'finaldrive', 'gearreverse': 'reverse', 'torquesplit': 'rearsplit', 'weightdistrib': 'cgrear',
          'weightlateral': 'cgright', 'weightvertical': 'cgheight', 'weightwedge': 'wedge',
          'handfrontbrakepressure': 'handfrontbrakepress', 'handbrakepressure': 'handbrakepress',
          'packers': 'packer', 'srubber': 'springrubber', 'tenderspringtravel': 'tendertravel'}
# Chosen per stint (load, stops, tyres): reported apart, they never make it a different setup.
STINT = frozenset({'fuel', 'virtualenergy', 'numpitstops', 'pitstop1', 'pitstop2', 'pitstop3', 'compound',
                   'fronttirecompound', 'reartirecompound'})
_SPACE_SKIP = STINT | {'ratioset'}     # ranges that change with track or weather, not with the car
CHANNELS = {'brake_bias': 'Brake Bias Rear', 'tc': 'TCLevel', 'abs': 'ABSLevel'}
PROBABLE_MAX = 3     # at most this many setup differences for "probable" (real data: rivals sit >= 8 away)
MARGIN = 5           # the runner-up must be this much further away, otherwise "ambiguous"
MIN_COVERAGE = 0.9   # share of the .svm settings present in the recording (other cars fall far below)
_KEY = re.compile(r'[VW]M_[A-Z0-9_]+(-W_(FL|FR|RL|RR))?')
OBJECTIVES = ('qualifying', 'race')


@lru_cache(maxsize=8192)       # ENG-A: pure on the key; ~0.5M calls per Base load before
def ident(key):
    """CarSetup key -> (wheel/fender section or None, name as in the .svm without 'Setting')."""
    if key.startswith('WM_') and '-W_' in key:
        name, wheel = key[3:].split('-W_')
        name = name.replace('_', '').lower()
        return _WHEEL[wheel], _ALIAS.get(name, name)
    name = key[3:].replace('_', '').lower()
    return _FENDER.get(name) or (None, _ALIAS.get(name, name))


def _text(value):
    from stintoryx.telemetry.race_duckdb import _safe_meta_value
    return _safe_meta_value(value) or ''


def read_car_setup(raw, conn=None, tables=()):
    """Compact CarSetup of a recording ({} when it has none); `conn` (read-only) adds in-session changes."""
    try:
        data = json.loads(raw) if isinstance(raw, str) and len(raw) < 2_000_000 else None
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return {}
    values, space = {}, []
    for key, item in data.items():
        if not (isinstance(key, str) and _KEY.fullmatch(key) and isinstance(item, dict)):
            continue
        value = item.get('value')
        if isinstance(value, bool) or not isinstance(value, int):
            continue
        if ident(key)[1] not in _SPACE_SKIP:
            space.append([key, item.get('minValue'), item.get('maxValue'), bool(item.get('available'))])
        if item.get('available'):
            lo, hi = item.get('minValue'), item.get('maxValue')
            ok = all(isinstance(x, int) and not isinstance(x, bool) for x in (lo, hi))
            # [raw index, menu text, min, max]: the range tells a fine step from a radical one (RE-04)
            values[key] = [value, _text(item.get('stringValue')), lo if ok else None, hi if ok else None]
    if not values:
        return {}
    changed = []
    for name, table in CHANNELS.items():
        if conn is not None and table in tables:
            try:
                if (conn.execute(f'SELECT count(DISTINCT value) FROM "{table}"').fetchone()[0] or 0) > 1:
                    changed.append(name)
            except Exception:   # an unreadable channel only means "unknown", never a failed inspection
                continue
    space_id = hashlib.sha256(json.dumps(sorted(space)).encode()).hexdigest()[:16]
    return {'values': values, 'space': space_id, 'changed_in_session': changed}


def shown(v):
    """Menu text of a setting; LMU sometimes records it empty (2 of 158 real files): then its index."""
    return v[1] or f'#{v[0]}'


def version_id(car_setup):
    """Same id = same setup (stint choices aside) on the same car: one 'version' of the driver's setup."""
    core = sorted((k, v[0]) for k, v in car_setup['values'].items() if ident(k)[1] not in STINT)
    return hashlib.sha256(json.dumps([car_setup['space'], core]).encode()).hexdigest()[:12]


_SVM_CACHE = {}                # ENG-A: file bytes (digest) -> its settings; was rebuilt for every recording


def svm_values(setup):
    params, hit = _SVM_CACHE.get(setup.digest, (None, None))
    if params is not setup.parameters:          # the very same parameters object (kept alive here), else rebuild
        if len(_SVM_CACHE) > 512:
            _SVM_CACHE.clear()
        hit = _svm_values(setup.parameters)
        _SVM_CACHE[setup.digest] = (setup.parameters, hit)
    return dict(hit)


def _svm_values(parameters):
    out = {}
    for p in parameters:
        key = p.key.casefold()
        if not key.endswith('setting'):
            continue
        section = p.section if p.section in _WHEEL.values() or p.section in ('LEFTFENDER', 'RIGHTFENDER') else None
        try:
            out[(section, key[:-7])] = (int(float(p.raw)), p.annotation)
        except ValueError:
            continue   # VehicleClass / Upgrade strings: not settings
    return tuple(out.items())


def compare(car_setup, setup):
    """Settings of `setup` that differ from the recording: (CarSetup key, .svm text, recording text)."""
    rec = {ident(k): (v[0], shown(v), k) for k, v in car_setup['values'].items()}
    svm = svm_values(setup)
    common = [k for k in svm if k in rec]
    diffs = [(rec[k][2], svm[k][1], rec[k][1]) for k in common if svm[k][0] != rec[k][0]]
    # Coverage of both sides: a .svm with a handful of settings in common is never "the same setup".
    return {'compared': len(common), 'coverage': len(common) / max(len(svm), len(rec)) if svm else 0.0,
            'core': [d for d in diffs if ident(d[0])[1] not in STINT],
            # stint choices are judged on the menu text (compound indices differ between files): without
            # the recording's text, no difference can be claimed
            'stint': [d for d in diffs if ident(d[0])[1] in STINT and car_setup['values'][d[0]][1]
                      and _plain(d[1]) != _plain(d[2])]}


def _plain(text):
    # Compound indices differ between .svm and CarSetup ('100% Blando' #0 vs 'Blando' #1): compare the menu text.
    return re.sub(r'^\d+%\s*', '', text or '').casefold()


def associate(car_setup, setups, correction=None):
    """Which saved .svm this recording started with.

    confirmed: every setup value equal, no rival · probable: <= PROBABLE_MAX differences and no rival
    within MARGIN · ambiguous: close, but rivals are as close · unknown: nothing close enough (the
    nearest is still reported) · no_data: the recording has no CarSetup · manual: the driver's choice.
    """
    out = {'status': 'no_data', 'setup': None, 'diff': None, 'rivals': [], 'source': 'auto',
           'changed_in_session': list((car_setup or {}).get('changed_in_session', ()))}
    if not (car_setup or {}).get('values'):
        return out
    if correction:
        chosen = next((s for s in setups if s.digest == correction.get('svm_sha')), None)
        out.update(source='manual', status='manual' if chosen else 'manual_missing',
                   setup=chosen, missing_name=correction.get('svm_name', ''))
        if chosen:
            out['diff'] = compare(car_setup, chosen)
        return out
    scored = sorted(((len(c['core']), s.name, s, c) for s in setups
                     for c in [compare(car_setup, s)] if c['coverage'] >= MIN_COVERAGE), key=lambda x: x[:2])
    out['status'] = 'unknown'
    if not scored:
        return out
    best_n, _, best, diff = scored[0]
    rivals = [s for n, _, s, _ in scored[1:] if n - best_n < MARGIN and s.digest != best.digest]
    out.update(setup=best, diff=diff, rivals=[s.name for s in rivals])
    if best_n <= PROBABLE_MAX:
        out['status'] = 'ambiguous' if rivals else 'confirmed' if best_n == 0 else 'probable'
    return out


# -- the driver's memory: corrections and marks (personal data: never overwritten when unreadable) --
def _empty():
    return {'version': 1, 'corrections': {}, 'marks': {}}


def load_memory(path=MEMORY_PATH):
    """(memory, error code or None); a damaged file is reported and left untouched."""
    path = Path(path)
    if not path.exists():
        return _empty(), None
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
        _check(data)
        return data, None
    except (OSError, ValueError):
        return _empty(), 'memory_unreadable'


def _check(data):
    if (not isinstance(data, dict) or data.get('version') != 1 or not isinstance(data.get('corrections'), dict)
            or not isinstance(data.get('marks'), dict)):
        raise ValueError('Invalid setup memory')


def _update(path, change):
    from stintoryx.core.json_store import update_json

    def guarded(data):
        if data:
            _check(data)
        else:
            data.update(_empty())
        change(data)
    update_json(Path(path), guarded)


def save_correction(recording_sha, setup, path=MEMORY_PATH):
    """The driver says which .svm this recording used (None: back to automatic)."""
    if not recording_sha:
        raise ValueError('Recording without identity')

    def change(data):
        if setup is None:
            data['corrections'].pop(recording_sha, None)
        else:
            data['corrections'][recording_sha] = {'svm_sha': setup.digest, 'svm_name': setup.name[:200],
                                                  'updated': datetime.now(timezone.utc).isoformat()}
    _update(path, change)


def track_slot(setup):
    """Key of a circuit confirmation: this file's bytes in this folder (the same .svm copied to another
    circuit's folder is another slot: one file may be run on several circuits)."""
    return f'{setup.digest}|{setup.folder_track}'


def save_track(setup, track, path=MEMORY_PATH):
    """ENG-A: the driver's circuit confirmation of one .svm (DECLARED by the driver, never 'measured');
    None removes it. Kept in the optional 'tracks' section; older files without it stay valid."""
    from stintoryx.core.race_identity import canonical_circuit

    def change(data):
        tracks = data.setdefault('tracks', {})
        if not isinstance(tracks, dict):
            raise ValueError('Invalid setup memory')
        if track is None:
            tracks.pop(track_slot(setup), None)
        else:
            tracks[track_slot(setup)] = {'track': track[:120], 'circuit': canonical_circuit(track),
                                         'svm_name': setup.name[:200], 'folder': setup.folder_track[:120],
                                         'updated': datetime.now(timezone.utc).isoformat()}
    _update(path, change)


def confirmed_track(memory, setup):
    """The driver's stored confirmation for this .svm (text), or ''."""
    entry = (memory.get('tracks') or {}).get(track_slot(setup)) if isinstance(memory.get('tracks'), dict) else None
    return entry.get('track', '') if isinstance(entry, dict) and isinstance(entry.get('track'), str) else ''


def save_mark(version, path=MEMORY_PATH, **fields):
    """favorite / validated (bool), objective (None | qualifying | race), note (text) of one setup version."""
    allowed = {'favorite': bool, 'validated': bool, 'objective': (str, type(None)), 'note': str}
    if not version or not fields or any(k not in allowed or not isinstance(v, allowed[k]) for k, v in fields.items()):
        raise ValueError('Invalid mark')
    if fields.get('objective') not in (None, *OBJECTIVES):
        raise ValueError('Invalid objective')

    def change(data):
        mark = dict(data['marks'].get(version, {}), **{k: (v[:500] if isinstance(v, str) else v) for k, v in fields.items()})
        mark['updated'] = datetime.now(timezone.utc).isoformat()
        data['marks'][version] = mark
    _update(path, change)


# -- references built from what the recordings measured --------------------------------------------
def _objective(session_type):
    text = (session_type or '').casefold()
    return 'qualifying' if text.startswith('qual') else 'race' if text.startswith('race') else 'practice'


def build_memory(sessions, memory=None):
    """References per car setup space + circuit + layout, each with its setup versions (oldest first).

    A version lists where and how it was used (sessions, verified LMU lap times, session types,
    weather) and the driver's own marks. It is never ranked "good" by existing or by one fast lap:
    only the driver's validation says that.
    """
    marks = (memory or {}).get('marks', {})
    groups = {}
    for s in sessions:
        cs = getattr(s, 'car_setup', None) or {}
        if not cs.get('values') or getattr(s, 'data_status', '') != 'VERIFIED_READY':
            continue
        key = (cs['space'], s.circuit_id, s.track_layout)
        g = groups.setdefault(key, {'space': cs['space'], 'circuit': s.circuit_id, 'layout': s.track_layout,
                                    'car_class': s.car_class, 'cars': set(), 'versions': {}})
        g['cars'].add(s.car_name)
        vid = version_id(cs)
        v = g['versions'].setdefault(vid, {'id': vid, 'sessions': [], 'lap_times': [], 'objectives': set(),
                                           'weather': set(), 'first': s.session_date, 'last': s.session_date})
        v['sessions'].append(s)
        v['lap_times'] += [lap.recorded_lap_time_s for lap in s.laps if lap.comparable and lap.recorded_lap_time_s]
        v['objectives'].add(_objective(s.session_type))
        if s.raw_metadata.get('WeatherConditions'):
            v['weather'].add(s.raw_metadata['WeatherConditions'])
        v['first'], v['last'] = min(v['first'], s.session_date), max(v['last'], s.session_date)
    out = []
    for g in groups.values():
        versions = sorted(g['versions'].values(), key=lambda v: v['first'])
        previous = None
        for v in versions:
            latest = max(v['sessions'], key=lambda s: s.session_date)
            v['car_setup'] = latest.car_setup
            v['mark'] = dict(marks.get(v['id'], {}))
            times = v['lap_times']
            v['laps'], v['best_s'] = len(times), min(times) if times else None
            v['median_s'] = median(times) if times else None
            v['changes'] = [] if previous is None else _changes(previous['car_setup'], v['car_setup'])
            previous = v
        g['versions'] = versions
        g['last'] = max(v['last'] for v in versions)
        out.append(g)
    return sorted(out, key=lambda g: g['last'], reverse=True)


def _changes(old, new):
    """Setup settings that differ between two versions: (key, old text, new text)."""
    a, b = old['values'], new['values']
    return [(k, shown(a[k]), shown(b[k])) for k in sorted(set(a) & set(b))
            if a[k][0] != b[k][0] and ident(k)[1] not in STINT]


def recall(session, groups):
    """(group, version) of this recording in the memory, or (None, None)."""
    cs = getattr(session, 'car_setup', None) or {}
    if not cs.get('values'):
        return None, None
    vid = version_id(cs)
    for g in groups:
        if (g['space'], g['circuit'], g['layout']) == (cs['space'], session.circuit_id, session.track_layout):
            return g, next((v for v in g['versions'] if v['id'] == vid), None)
    return None, None


def label(key):
    """Readable setting name from a CarSetup key: 'WM_CAMBER-W_FL' -> 'Camber FL'."""
    name, _, wheel = key[3:].partition('-W_')
    return (' '.join(w.capitalize() for w in name.split('_')) + (f' {wheel}' if wheel else '')).strip()

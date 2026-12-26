"""COMPETITION-CENTER-01: one competition event across Preparar -> Competir -> Analizar (no Qt).

An event is what the driver is preparing to race: driver, DEMO/REAL mode, car and circuit (from the Base .svm), the
strategy form inputs (stintoryx.strategy.race_strategy_plans.clean_inputs: inputs only, recalculated every time, as the plan
library does) and, once raced, the LMU result it was linked to. Nothing here computes a strategy, reads the game or
writes a setup: Estrategia, En directo, Historial > Análisis de carrera and the Engineer keep doing that.

Personal data: config/race_events.json (stintoryx.core.user_data.PERSONAL). A file this module does not understand is never
overwritten. A race is linked only by the driver and only when its car and circuit are the event's; the setup used
in that race stays unknown (LMU does not save it).
"""
from __future__ import annotations

from stintoryx.core.paths import USER_DIR
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from stintoryx.core.json_store import update_json
from stintoryx.core.race_identity import canonical_circuit, cars_mentioned, svm_car
from stintoryx.strategy.race_strategy_plans import clean_inputs

EVENTS_PATH = USER_DIR / 'config' / 'race_events.json'
KIND, VERSION, MAX_EVENTS = 'nexo.race_events', 1, 200
READS = (1,)            # COMPETITION-CENTER-02 adds keys (plans, evidence, conclusions) to v1: no migration, an older
                        # Stintoryx reads the same events and keeps the new keys untouched when it updates an event
MAX_PLANS, MAX_NOTES = 20, 50
PHASES = ('prepare', 'compete', 'analyse')


# -- the event file ---------------------------------------------------------------------------------------------------
def _empty():
    return {'kind': KIND, 'version': VERSION, 'events': []}


def _texts(d, keys):
    return isinstance(d, dict) and all(isinstance(d.get(k), str) for k in keys)


def valid(e):
    race = e.get('race') if isinstance(e, dict) else None
    return (_texts(e, ('id', 'created', 'updated', 'driver', 'car', 'track', 'name')) and isinstance(e.get('demo'), bool)
            and isinstance(e.get('inputs'), dict) and all(isinstance(v, str) for v in e['inputs'].values())
            and (e.get('base') is None or _texts(e['base'], ('name', 'digest')))
            and (race is None or _texts(race, ('file', 'path')))
            and all(isinstance(e.get(k, []), list) for k in ('plans', 'evidence', 'conclusions')))


def load(path=EVENTS_PATH):
    """(data, error): error 'unreadable' | 'foreign' leaves the file untouched and refuses every write."""
    path = Path(path)
    if not path.exists():
        return _empty(), None
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, UnicodeError):
        return _empty(), 'unreadable'
    if not isinstance(data, dict) or data.get('kind') != KIND or data.get('version') not in READS \
            or not isinstance(data.get('events'), list):
        return _empty(), 'foreign'
    return dict(data, events=[e for e in data['events'] if valid(e)]), None


def _write(path, change):
    _data, error = load(path)
    if error:
        raise ValueError(error)

    def guarded(data):
        if not data:
            data.update(_empty())
        change(data)
        data['events'] = data['events'][-MAX_EVENTS:]
    update_json(Path(path), guarded)


def _now():
    return datetime.now(timezone.utc).isoformat()


def create(driver, demo, setup, inputs, name='', path=EVENTS_PATH):
    """A new event from the Base .svm (car and circuit) and the strategy form as it is now."""
    if setup is None or not (driver or '').strip():
        raise ValueError('incomplete')
    now = _now()
    event = {'id': uuid.uuid4().hex[:12], 'created': now, 'updated': now, 'driver': driver.strip()[:60],
             'demo': bool(demo), 'car': setup.car[:120], 'track': (setup.track_identity[0] or '')[:120],
             'base': {'name': setup.name[:200], 'digest': setup.digest}, 'name': (name or '').strip()[:80],
             'inputs': clean_inputs(inputs), 'race': None}
    _write(path, lambda data: data['events'].append(event))
    return event


def update(event_id, path=EVENTS_PATH, **changes):
    """inputs (the strategy form) or race (the linked LMU result); anything else is refused."""
    if set(changes) - {'inputs', 'race'}:
        raise ValueError('field')
    if changes.get('race') is not None and changes['race'].get('start_ts') is not None             and not isinstance(changes['race']['start_ts'], (int, float)):
        raise ValueError('race')
    if 'inputs' in changes:
        changes['inputs'] = clean_inputs(changes['inputs'])
    if changes.get('race') is not None and not _texts(changes['race'], ('file', 'path')):
        raise ValueError('race')
    found = []

    def change(data):
        for e in data['events']:
            if e.get('id') == event_id and valid(e):
                if 'inputs' in changes and e.get('evidence'):       # COMPETITION-CENTER-02: an edit breaks the binding
                    e['evidence'] = drop_edited(e, changes['inputs'])
                e.update(changes, updated=_now())
                found.append(dict(e))
    _write(path, change)
    if not found:
        raise ValueError('unknown')
    return found[0]


def events_for(data, driver, demo):
    """This driver's events in this mode, newest first: DEMO and REAL never mix."""
    who = (driver or '').strip().casefold()
    return sorted((e for e in data['events'] if e['driver'].casefold() == who and e['demo'] == bool(demo)),
                  key=lambda e: e['updated'], reverse=True)


# -- identity ---------------------------------------------------------------------------------------------------------
def _car_id(name):
    """A car model id from an .svm VehicleClassSetting or from LMU's car name; None when not confirmed."""
    model = svm_car(name or '')
    if model:
        return model
    return next((c for c in cars_mentioned(name or '') if '_' in c or c in ('bmw', 'cadillac', 'toyota', 'oreca')), None)


def fits(event, setup, driver, demo):
    """Can this event be worked on with this Base, driver and mode? 'ok' or why not."""
    if event['driver'].casefold() != (driver or '').strip().casefold():
        return 'other_driver'
    if event['demo'] != bool(demo):
        return 'other_mode'
    if setup is None:
        return 'no_base'
    if _car_id(setup.car) != _car_id(event['car']) or _car_id(event['car']) is None:
        return 'other_car'
    if canonical_circuit(setup.track_identity[0] or '') != canonical_circuit(event['track']):
        return 'other_track'
    return 'ok'


def race_fits(event, race):
    """An LMU race (Análisis de carrera) of this event's car and circuit. 'ok' | 'demo' | 'other_car' | ..."""
    if event['demo']:
        return 'demo'                           # a DEMO event never takes a real result
    car = _car_id(race.get('car') or '')
    track = canonical_circuit(race.get('track') or '') or canonical_circuit(race.get('course') or '')
    if car is None:
        return 'unknown_car'
    if car != _car_id(event['car']):
        return 'other_car'
    if track is None or track != canonical_circuit(event['track']):
        return 'other_track'
    return 'ok'


def live_fits(event, live):
    """`live`: {'source': 'demo' | 'game' | None, 'state', 'car', 'track'} of En directo."""
    if not live or not live.get('source'):
        return 'off'
    if live['source'] == 'demo':
        return 'demo'                           # the synthetic stream: shown as DEMO, never as this race
    if event['demo']:
        return 'other_mode'
    if not live.get('car') or not live.get('track'):
        return 'waiting'
    if _car_id(live['car']) != _car_id(event['car']):
        return 'other_car'
    if canonical_circuit(live['track']) != canonical_circuit(event['track']):
        return 'other_track'
    return 'ok'


# -- Preparar: what a past race measured, for the strategy form --------------------------------------------------------
def evidence(analysis):
    """CALCULATED from the LMU laps of one analysed race: clean-lap median and energy / fuel % per lap. Fuel stays in
    % of tank (the form wants litres, and the tank size is not in the result): shown, never applied."""
    lines = {l['key']: l for l in (analysis.get('strategy') or {}).get('lines') or ()}
    out = {'file': analysis['race']['file'], 'session': analysis['race'].get('session'),
           'lap_s': (lines.get('pace') or {}).get('you_s'), 've_per_lap': (lines.get('ve_load') or {}).get('per_lap_pct'),
           'fuel_per_lap_pct': (lines.get('fuel_load') or {}).get('per_lap_pct'),
           'laps': len(analysis.get('laps') or ()), 'stops': (lines.get('stops') or {}).get('n')}
    out['usable'] = out['lap_s'] is not None or out['ve_per_lap'] is not None
    return out


def evidence_inputs(inputs, ev):
    """The strategy form with what that race measured: average lap (marked estimated) and energy per lap. Energy
    counts in the plan only with an energy budget per stint already in the form: the result does not give it."""
    new = dict(inputs)
    if ev.get('lap_s') is not None:
        new.update(average_lap_seconds=f"{ev['lap_s']:.3f}", lap_source='estimated')
    if ev.get('ve_per_lap') is not None:
        new['nrg_pct_per_lap'] = f"{ev['ve_per_lap']:.2f}"
        if str(new.get('nrg_stint_budget_pct') or '').strip():    # the budget per stint is never assumed
            new['nrg_status'] = 'confirmed'
    return new


# -- Analizar: the plan against what happened --------------------------------------------------------------------------
def review(planned, analysis):
    """`planned`: {'laps', 'stops', 'lap_s', 'nrg_per_lap', 'max_stint'} CALCULATED by Estrategia from the event's
    inputs; the race: MEASURED by LMU (or CALCULATED from its laps). Differences only; never a cause."""
    lines = {l['key']: l for l in (analysis.get('strategy') or {}).get('lines') or ()}
    laps = analysis.get('laps') or []
    stints = analysis.get('stints') or []
    actual = {'laps': len(laps), 'stops': len(analysis.get('stops') or ()),
              'lap_s': (lines.get('pace') or {}).get('you_s'),
              'nrg_per_lap': (lines.get('ve_load') or {}).get('per_lap_pct'),
              'max_stint': max((s['laps'] for s in stints), default=None)}
    kind = {'laps': 'measured', 'stops': 'measured', 'lap_s': 'calculated', 'nrg_per_lap': 'calculated',
            'max_stint': 'measured'}
    out = []
    for key in ('laps', 'stops', 'lap_s', 'nrg_per_lap', 'max_stint'):
        p, a = planned.get(key), actual[key]
        if p is None or a is None:
            out.append({'key': key, 'kind': 'na', 'planned': p, 'actual': a, 'delta': None})
        else:
            out.append({'key': key, 'kind': kind[key], 'planned': p, 'actual': a, 'delta': round(a - p, 3)})
    return out


def phases(event, live_state, linked):
    """[{'phase', 'status', 'why'}]: done | current | todo | blocked; one 'current' at most."""
    if event is None:
        return [{'phase': 'prepare', 'status': 'current', 'why': 'no_event'},
                {'phase': 'compete', 'status': 'todo', 'why': None}, {'phase': 'analyse', 'status': 'todo', 'why': None}]
    if linked:
        return [{'phase': 'prepare', 'status': 'done', 'why': None}, {'phase': 'compete', 'status': 'done', 'why': None},
                {'phase': 'analyse', 'status': 'current', 'why': 'review'}]
    compete = {'ok': ('current', 'live'), 'demo': ('current', 'live_demo'), 'off': ('todo', 'live_off'),
               'waiting': ('current', 'live_waiting'), 'other_mode': ('blocked', 'live_other_mode'),
               'other_car': ('blocked', 'live_other_car'), 'other_track': ('blocked', 'live_other_track')}[live_state]
    prepare = ('done', None) if compete[0] in ('current', 'blocked') else ('current', 'prepared')
    return [{'phase': 'prepare', 'status': prepare[0], 'why': prepare[1]},
            {'phase': 'compete', 'status': compete[0], 'why': compete[1]},
            {'phase': 'analyse', 'status': 'todo', 'why': 'link_race'}]


# == COMPETITION-CENTER-02 ================================================================================================
# Contracts (after the independent design review, docs/COMPETITION_CENTER_02.md):
# * time: a race's start is LMU's own UTC <DateTime> of that session; without it the order "plan before race" is NOT
#   verifiable and no plan is compared as a prediction;
# * a plan is a FROZEN snapshot of what Estrategia calculated, with every value the comparison reads;
# * an input is MEASURED only when it is still exactly the value an import of an EARLIER race put there (the import is
#   kept with its race, session, UTC start and time); editing the field drops that binding; fuel in litres never comes
#   from an LMU result (it gives % of tank), so a plan is at most PARTLY backed by data;
# * Estrategia works in equivalent laps (formation + race + safety); LMU's pit laps are official laps: converted with
#   the formation laps run before lap 1, compared as the whole stop sequence;
# * a race that did not finish never supports a deviation of what it could not observe (total laps, stops, the stint it
#   ended in).
PROVENANCE_KEYS = ('average_lap_seconds', 'fuel_l_per_lap', 'nrg_pct_per_lap', 'race_laps', 'duration_minutes',
                   'tyre_stint_limit_laps')
APPLIED_KEYS = ('average_lap_seconds', 'nrg_pct_per_lap')          # what an import of a race may set (evidence_inputs)
CONDITIONS = {'weather': ('dry', 'mixed', 'wet', 'unknown'), 'rain': ('none', 'possible', 'likely', 'unknown')}
ENGINE = 'race_strategy_presenter.build_view/1'
FINISHED = 'finished'


def _ts(iso):
    """Epoch seconds of an ISO-8601 time that carries its UTC offset (None otherwise: never assumed)."""
    try:
        d = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return None
    return d.timestamp() if d.tzinfo is not None else None


def _num(text):
    try:
        return float(str(text).replace(',', '.'))
    except (TypeError, ValueError):
        return None


def race_ref(analysis):
    """A race's stable identity (copies and renames keep it): file, session tag, LMU's UTC start, car, class, track,
    course and how it ended."""
    r = analysis['race']
    return {'file': r['file'], 'path': r['path'], 'session': r['session'], 'start_utc': r.get('start_utc'),
            'start_source': r.get('start_source'), 'car': r['car'], 'car_class': r['car_class'], 'track': r['track'],
            'course': r.get('course'), 'finish': (analysis.get('summary') or {}).get('finish')}


def same_race(ref, analysis):
    """The analysis on screen is the linked race: same session and UTC start when known, else same file and session."""
    if not ref or analysis is None:
        return False
    r = analysis['race']
    for k in ('track', 'course', 'car'):                      # a known field that differs: another race
        if ref.get(k) and r.get(k) and ref[k] != r[k]:
            return False
    if ref.get('start_utc') and r.get('start_utc'):
        return ref['start_utc'] == r['start_utc'] and ref.get('session') == r['session']
    return ref.get('file') == r['file'] and ref.get('session', r['session']) == r['session']


def keep_evidence(event_id, ev, applied, path=EVENTS_PATH):
    """An import of an earlier race into the form (evidence() + the exact form values it set, `applied`), kept with
    its race identity and time, so a frozen plan can say those inputs are MEASURED."""
    rec = {k: ev.get(k) for k in ('file', 'session', 'lap_s', 've_per_lap', 'fuel_per_lap_pct', 'start_utc')}
    rec.update(applied={k: str(v) for k, v in (applied or {}).items() if k in APPLIED_KEYS}, kept_at=_now())

    def change(d):
        for x in d['events']:
            if x['id'] == event_id and valid(x):
                x.setdefault('evidence', []).append(rec)
                x['evidence'] = x['evidence'][-MAX_NOTES:]
    _write(path, change)
    return rec


def applied_by(ev, new_inputs):
    """The form fields an import of `ev` REALLY set (evidence_inputs sets the lap only with a measured lap and the
    energy only with a measured energy): a manual value the import left in place is never attributed to it."""
    out = {}
    if ev.get('lap_s') is not None and 'average_lap_seconds' in new_inputs:
        out['average_lap_seconds'] = new_inputs['average_lap_seconds']
    if ev.get('ve_per_lap') is not None and 'nrg_pct_per_lap' in new_inputs:
        out['nrg_pct_per_lap'] = new_inputs['nrg_pct_per_lap']
    return out


def drop_edited(event, inputs):
    """The evidence list with every binding whose form field no longer holds the imported value removed."""
    out = []
    for e in event.get('evidence') or ():
        kept = {k: v for k, v in (e.get('applied') or {}).items() if str(inputs.get(k)) == v}
        out.append(dict(e, applied=kept))
    return out


def provenance(inputs, evidence, demo):
    """Per strategy input: {'kind': 'measured' | 'declared' | 'demo' | 'missing', ...}. 'measured' only when the field
    still holds exactly what an import set (`applied`), from a race with a known UTC start; the form's own source choice
    (manual / measured / estimated) is DECLARED: Stintoryx cannot verify it."""
    out = {}
    for key in PROVENANCE_KEYS:
        raw = inputs.get(key)
        if _num(raw) is None:
            out[key] = {'kind': 'missing'}
            continue
        if demo:
            out[key] = {'kind': 'demo'}
            continue
        src = next((e for e in reversed(evidence or ()) if (e.get('applied') or {}).get(key) == str(raw)
                    and e.get('start_utc')), None)
        if src is not None:
            out[key] = {'kind': 'measured', 'value': _num(raw), 'source': {
                k: src.get(k) for k in ('file', 'session', 'start_utc', 'kept_at')}}
        else:
            declared = {'average_lap_seconds': inputs.get('lap_source'), 'fuel_l_per_lap': inputs.get('fuel_source')}
            out[key] = {'kind': 'declared', 'declared_as': declared.get(key) or 'manual', 'value': _num(raw)}
    return out


def support(prov, inputs):
    """'backed' (average lap, fuel and - when it counts - energy MEASURED), 'partial' (average lap and energy measured,
    fuel declared: an LMU result gives no litres) or 'simulated' (a consequence of declared numbers)."""
    lap = prov['average_lap_seconds']['kind'] == 'measured'
    nrg = inputs.get('nrg_status') != 'confirmed' or prov['nrg_pct_per_lap']['kind'] == 'measured'
    if lap and nrg and prov['fuel_l_per_lap']['kind'] == 'measured':
        return 'backed'
    return 'partial' if lap and nrg else 'simulated'


def uncertainty(inputs, outputs, prov):
    """What the plan does not know: codes, plus the range of stops across the consumption scenarios."""
    codes = []
    if prov['average_lap_seconds']['kind'] != 'measured':
        codes.append('lap_not_measured')
    if prov['fuel_l_per_lap']['kind'] != 'measured':
        codes.append('fuel_not_measured')
    if inputs.get('nrg_status') != 'confirmed':
        codes.append('energy_unconfirmed')
    if prov['tyre_stint_limit_laps']['kind'] == 'missing':
        codes.append('no_tyre_limit')
    if inputs.get('race_mode') == 'duration':
        codes.append('laps_from_duration')
    stops = [s['stops'] for s in outputs.get('scenarios') or () if s.get('stops') is not None]
    spread = (min(stops), max(stops)) if stops else None
    if spread and spread[0] != spread[1]:
        codes.append('stops_range')
    return {'codes': codes, 'stops_range': list(spread) if spread else None}


def clean_conditions(conditions):
    out = {}
    for k, allowed in CONDITIONS.items():
        v = (conditions or {}).get(k)
        out[k] = v if v in allowed else 'unknown'
    t = _num((conditions or {}).get('track_c'))
    out['track_c'] = None if t is None or not -20 <= t <= 80 else round(t, 1)
    out['compound'] = str((conditions or {}).get('compound') or '')[:30] or None
    return out


OUTPUT_KEYS = ('laps', 'stops', 'max_stint', 'lap_s', 'nrg_per_lap', 'fuel_l_per_lap', 'total_fuel_l', 'formation_laps',
               'safety_laps', 'stints', 'pit_windows', 'tyre_limit_laps', 'scenarios', 'alternatives', 'distribution')


def freeze(event_id, outputs, inputs, conditions=None, note='', path=EVENTS_PATH):
    """Keep the plan as Estrategia calculated it NOW: `outputs` (plain numbers, every value the comparison reads) and
    the effective `inputs` it was calculated from, their provenance, the uncertainty, the declared conditions and
    the UTC time. A frozen plan is never edited: freezing again adds another."""
    if set(OUTPUT_KEYS) - set(outputs or {}):
        raise ValueError('outputs')
    data, error = load(path)
    if error:
        raise ValueError(error)
    e = next((x for x in data['events'] if x['id'] == event_id and valid(x)), None)
    if e is None:
        raise ValueError('unknown')
    inputs = clean_inputs(inputs)
    evidence = drop_edited(e, inputs)
    prov = provenance(inputs, evidence, e['demo'])
    plan = {'id': uuid.uuid4().hex[:12], 'frozen_at': _now(), 'engine': ENGINE, 'inputs': inputs,
            'outputs': json.loads(json.dumps({k: outputs[k] for k in OUTPUT_KEYS})), 'provenance': prov,
            'uncertainty': uncertainty(inputs, outputs, prov), 'support': support(prov, inputs),
            'conditions': clean_conditions(conditions), 'note': (note or '').strip()[:300] or None}

    def change(d):
        for x in d['events']:
            if x['id'] == event_id and valid(x):
                x['inputs'] = inputs
                x['evidence'] = evidence
                x.setdefault('plans', []).append(plan)
                x['plans'] = x['plans'][-MAX_PLANS:]
                x['updated'] = plan['frozen_at']
    _write(path, change)
    return plan


def freeze_strategy(event_id, strategy, outputs, conditions=None, note='', path=EVENTS_PATH):
    """STRATEGY-V3: freeze the alternative chosen from verified evidence as one more plan of the event. A COMPLETE
    plan of this file's schema (v1 readers, the panel and review_plan read it unchanged): its `outputs` from
    stintoryx.strategy.strategy_v3.outputs (equivalent laps, litres None), no form provenance (its evidence is in `strategy`), and
    the V3 snapshot as the additive key 'strategy'. The event's own inputs and evidence links are left untouched."""
    from stintoryx.strategy import strategy_v3 as sv
    if set(OUTPUT_KEYS) - set(outputs or {}) or not isinstance(strategy, dict) or strategy.get('version') != sv.VERSION:
        raise ValueError('outputs')
    data, error = load(path)
    if error:
        raise ValueError(error)
    e = next((x for x in data['events'] if x['id'] == event_id and valid(x)), None)
    if e is None:
        raise ValueError('unknown')
    ident = strategy['params'].get('identity')
    if not ident or e['demo'] or race_fits(dict(e, demo=False), {'car': ident[0], 'track': ident[1]}) != 'ok':
        raise ValueError('identity')           # the evidence must be of this event's car model and circuit, REAL
    params, target = strategy['params'], strategy['target']
    feasible = [a['stops'] for a in strategy['alternatives'] if a['feasible'] in ('robust', 'tight')]
    lap_ok = params['pace_s']['kind'] == 'measured'
    ve_ok = outputs.get('nrg_per_lap') is None or params['ve_pct']['kind'] == 'measured'
    plan = {'id': uuid.uuid4().hex[:12], 'frozen_at': _now(), 'engine': sv.VERSION, 'inputs': dict(e['inputs']),
            'outputs': json.loads(json.dumps({k: outputs[k] for k in OUTPUT_KEYS})), 'provenance': {},
            'uncertainty': {'codes': sv.uncertainty_codes(params, target),
                            'stops_range': [min(feasible), max(feasible)] if feasible else None},
            # litres are never measured (an LMU result gives %): at best 'partial', as COMPETITION-CENTER-02 says
            'support': 'partial' if lap_ok and ve_ok else 'simulated',
            'conditions': clean_conditions(conditions), 'note': (note or '').strip()[:300] or None,
            'strategy': json.loads(json.dumps(strategy))}

    def change(d):
        for x in d['events']:
            if x['id'] == event_id and valid(x):
                x.setdefault('plans', []).append(plan)
                x['plans'] = x['plans'][-MAX_PLANS:]
                x['updated'] = plan['frozen_at']
    _write(path, change)
    return plan


def add_conclusion(event_id, text, lines=(), path=EVENTS_PATH):
    """The driver's conclusion after the race (SUBJECTIVE text) with the labelled learning lines it was written on."""
    text = (text or '').strip()[:500]
    if not text:
        raise ValueError('empty')
    rec = {'at': _now(), 'text': text, 'lines': [[str(k), str(t)[:300]] for k, t in list(lines)[:20]]}
    found = []

    def change(d):
        for x in d['events']:
            if x['id'] == event_id and valid(x):
                x.setdefault('conclusions', []).append(rec)
                x['conclusions'] = x['conclusions'][-MAX_NOTES:]
                found.append(rec)
    _write(path, change)
    if not found:
        raise ValueError('unknown')
    return rec


def plan_for_race(event, start_utc):
    """('prior', plan): the last plan frozen BEFORE the race's LMU UTC start; ('posterior', plan): every plan was frozen
    after it (never a prediction); ('none', None) without plans; ('no_start', None): the race carries no UTC start,
    so the order cannot be verified."""
    plans = [p for p in event.get('plans') or () if _ts(p.get('frozen_at')) is not None]
    if not plans:
        return 'none', None
    if not isinstance(start_utc, (int, float)):
        return 'no_start', None
    prior = [p for p in plans if _ts(p['frozen_at']) < start_utc]
    if prior:
        return 'prior', max(prior, key=lambda p: _ts(p['frozen_at']))
    return 'posterior', min(plans, key=lambda p: _ts(p['frozen_at']))


# -- Analizar: the frozen plan against the race (LMU result) ---------------------------------------------------------------
def finished(analysis):
    return (((analysis.get('summary') or {}).get('finish')) or '').casefold().startswith(FINISHED)


def review_plan(plan, analysis):
    """Rows of the FROZEN plan against the race. Totals (review() on the snapshot), the stop sequence in OFFICIAL laps
    (planned windows minus the formation laps, matched in order; missing / extra stops shown), stints that ended in a
    stop (the first one without its formation laps; the last one only for a finished race, without the safety laps),
    tyres (stint lengths between stops: laps per tyre set are NOT AVAILABLE without a verified change signal) and fuel
    (litres planned, % of tank measured: never converted). A race that did not finish marks what it could not observe
    as 'truncated'. Inputs imported from this very race (or from after its start) are listed as circular."""
    o = plan['outputs']
    done = finished(analysis)
    formation, safety = int(o.get('formation_laps') or 0), int(o.get('safety_laps') or 0)
    planned = list(o.get('stints') or ())
    official = [p - (formation if k == 0 else 0) - (safety if k == len(planned) - 1 else 0) for k, p in enumerate(planned)]
    totals = {k: o.get(k) for k in ('laps', 'stops', 'lap_s', 'nrg_per_lap')}
    totals['max_stint'] = max(official) if official else None      # the scheduled stints, not the engine's range
    rows = review(totals, analysis)
    for r in rows:
        if not done and r['key'] in ('laps', 'stops', 'max_stint'):
            r.update(kind='truncated', delta=None)
    windows = [(w[0], w[1] - formation, w[2] - formation) for w in o.get('pit_windows') or ()]
    steps = [b[i] - a[i] for a, b in zip(windows, windows[1:]) for i in (1, 2)]
    cap = max(steps) if steps else None                 # laps per stint between two stops the windows imply
    stops = analysis.get('stops') or []
    last = max((l['lap'] for l in analysis.get('laps') or ()), default=0)
    for k in range(max(len(windows), len(stops))):
        w = windows[k] if k < len(windows) else None
        s = stops[k] if k < len(stops) else None
        if s is None:
            kind = 'truncated' if not done and w and last < w[2] else 'missing'   # missing only once its window closed
            rows.append({'key': 'pit_window', 'n': k + 1, 'kind': kind, 'planned': [w[1], w[2]], 'actual': None,
                         'delta': None, 'inside': None})
        elif w is None:
            rows.append({'key': 'pit_window', 'n': k + 1, 'kind': 'extra', 'planned': None, 'actual': s['lap'],
                         'delta': None, 'inside': None})
        else:
            prev = stops[k - 1]['lap'] if k else None
            fits = prev is None or cap is None or s['lap'] - prev <= cap
            rows.append({'key': 'pit_window', 'n': k + 1, 'kind': 'calculated', 'planned': [w[1], w[2]],
                         'actual': s['lap'], 'delta': None, 'inside': w[1] <= s['lap'] <= w[2] and fits,
                         **({} if fits else {'stint_over': s['lap'] - prev})})
    stints = analysis.get('stints') or []
    for k in range(max(len(official), len(stints))):
        p = official[k] if k < len(official) else None
        a = stints[k]['laps'] if k < len(stints) else None
        ended = k < len(stints) and (k < len(stints) - 1 or done)
        kind = 'calculated' if p is not None and a is not None and ended else ('truncated' if a is not None else 'na')
        rows.append({'key': 'stint', 'n': k + 1, 'kind': kind, 'planned': p, 'actual': a,
                     'delta': a - p if kind == 'calculated' else None})
    rows.append({'key': 'tyres', 'kind': 'na', 'planned': o.get('tyre_limit_laps'),
                 'actual': [s['laps'] for s in stints], 'delta': None, 'why': 'no_change_signal',
                 'compound': [s.get('compound') for s in stints]})
    fuel_pct = next((l['per_lap_pct'] for l in (analysis.get('strategy') or {}).get('lines') or ()
                     if l['key'] == 'fuel_load'), None)
    rows.append({'key': 'fuel', 'kind': 'na', 'planned': o.get('fuel_l_per_lap'), 'actual': fuel_pct, 'delta': None,
                 'why': 'units'})
    start = analysis['race'].get('start_utc')
    circular = sorted(k for k, v in plan['provenance'].items() if v.get('kind') == 'measured' and (
        (v['source'].get('file'), v['source'].get('session')) == (analysis['race']['file'], analysis['race']['session'])
        or not start or (v['source'].get('start_utc') or 0) >= start))
    return {'rows': rows, 'circular': circular, 'finished': done}


# -- Aprender: across races of the same identity ------------------------------------------------------------------------------
TOLERANCE = {'lap_s': 0.3, 'max_stint': 1, 'stops': 1, 'laps': 1}


def _median(values):
    v = sorted(x for x in values if x is not None)
    if not v:
        return None
    n = len(v)
    return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2


def race_summary(analysis):
    """A compact, labelled summary of one analysed race (runs in the analysis process): MEASURED counts and CALCULATED
    medians and trends, its identity and UTC start. `stints` are the ones that ended in a stop (plus the last one only
    when the race was finished): a stint cut by a retirement is not a stint length."""
    lines = {l['key']: l for l in (analysis.get('strategy') or {}).get('lines') or ()}
    stints = analysis.get('stints') or []
    done = finished(analysis)
    whole = stints if done else stints[:-1]
    losses = [s['loss_s'] for s in analysis.get('stops') or () if s.get('loss_s') is not None]
    trends = [s['trend_s_per_lap'] for s in whole if s.get('trend_s_per_lap') is not None and s['laps'] >= 5]
    return dict(race_ref(analysis), time=analysis['race']['time'], laps=analysis['summary']['laps'],
                stops=analysis['summary']['stops'], finished=done, median_lap_s=analysis['summary']['median_lap_s'],
                stints=[s['laps'] for s in whole], stop_loss_s=_median(losses), trend_s_per_lap=_median(trends),
                # RACE-DATA-01: the (lap, LMU time) pairs, so result files of ONE resumed race count once
                signature=sorted([l['lap'], round(l['time_s'], 4)] for l in analysis.get('laps') or () if l.get('time_s')),
                fuel_per_lap_pct=(lines.get('fuel_load') or {}).get('per_lap_pct'),
                ve_per_lap_pct=(lines.get('ve_load') or {}).get('per_lap_pct'))


def slim(analysis):
    """Just what review_plan() reads of an analysis (race identity, totals, stop laps, stint lengths, pace and loads),
    so several races can come back from the analysis process without their lap-by-lap data."""
    keep = ('pace', 've_load', 'fuel_load')
    return {'race': dict(analysis['race']), 'summary': {k: (analysis.get('summary') or {}).get(k)
                                                        for k in ('finish', 'laps', 'stops', 'median_lap_s')},
            'stops': [{'lap': x['lap']} for x in analysis.get('stops') or ()],
            'stints': [{'laps': x['laps'], 'compound': x.get('compound')} for x in analysis.get('stints') or ()],
            'laps': [{'lap': x['lap']} for x in analysis.get('laps') or ()],
            'strategy': {'lines': [l for l in (analysis.get('strategy') or {}).get('lines') or () if l['key'] in keep]}}


def same_identity(event, summary, course=None):
    """A race summary of this event's car model and circuit (the race_fits rule) and, when given, the same course."""
    ok = race_fits(dict(event, demo=False), {'car': summary.get('car'), 'track': summary.get('track'),
                                             'course': summary.get('course')}) == 'ok'
    return ok and (course is None or (summary.get('course') or '') == course)


def patterns(summaries, min_laps=10):
    """CALCULATED over distinct races (LMU UTC start + session) of one identity with at least `min_laps` laps: median
    of each race's median lap, stint trend, stop loss (in-lap + out-lap against green pace: it includes the service)
    and fuel / energy use per lap (% of tank / of energy); with how many races support each value and their spread."""
    seen, unique = set(), []
    for s in summaries:
        key = (s.get('start_utc'), s.get('session')) if s.get('start_utc') else (s.get('file'), s.get('session'))
        if key not in seen:
            seen.add(key)
            unique.append(s)
    # RACE-DATA-01: LMU repeats, at every resumed sitting, the laps already driven: the files of one race are grouped
    # by identical (lap, time) pairs and only the longest of each counts (its laps include the others')
    from stintoryx.sessions.race_link import chains
    sigs = {k: {tuple(x) for x in s.get('signature') or ()} for k, s in enumerate(unique)}
    races = [unique[g[0]] for g in chains(sigs)] if any(sigs.values()) else unique
    races = [s for s in races if (s.get('laps') or 0) >= min_laps]
    out = {}
    for key in ('median_lap_s', 'trend_s_per_lap', 'stop_loss_s', 'fuel_per_lap_pct', 've_per_lap_pct'):
        vals = [s[key] for s in races if s.get(key) is not None]
        out[key] = {'value': None if not vals else round(_median(vals), 4), 'races': len(vals),
                    'spread': None if len(vals) < 2 else round(max(vals) - min(vals), 4)}
    lengths = [n for s in races for n in s.get('stints') or ()]
    out['stint_laps'] = {'value': _median(lengths), 'races': len([s for s in races if s.get('stints')]),
                         'stints': len(lengths), 'spread': None if len(lengths) < 2 else max(lengths) - min(lengths)}
    out['races'] = len(races)
    out['files'] = len(unique)
    out['finished'] = sum(1 for s in races if s.get('finished'))
    return out


def deviations(reviews):
    """`reviews`: [(race key, review_plan result)] of PRIOR plans, one per distinct race. Per key: 'repeated' (same sign
    beyond its tolerance in >= 2 races), 'mixed' (beyond tolerance with both signs), 'single' (one race) or 'none',
    with the races that support, contradict (within tolerance) or are excluded (truncated / not available)."""
    out = {}
    for key, tol in TOLERANCE.items():
        deltas, excluded = [], 0
        for race, result in reviews:
            r = next((x for x in result['rows'] if x['key'] == key), None)
            if r is None or r.get('delta') is None:
                excluded += 1
                continue
            deltas.append((race, r['delta']))
        big = [d for _r, d in deltas if abs(d) > tol]
        if len(big) >= 2 and (all(d > 0 for d in big) or all(d < 0 for d in big)):
            status = 'repeated'
        elif len(big) >= 2:
            status = 'mixed'
        elif len(big) == 1:
            status = 'single'
        else:
            status = 'none'
        out[key] = {'status': status, 'deltas': deltas, 'tolerance': tol, 'beyond': len(big),
                    'within': len(deltas) - len(big), 'excluded': excluded,
                    'sign': None if not big else (1 if big[0] > 0 else -1)}
    return out


def recommendations(devs, pats, inputs):
    """What the driver could change for the next preparation, from the facts above (RECOMMENDATION, never a cause):
    [(code, values)]. The measured medians are offered for the form or for Estrategia's simulator; nothing is applied."""
    out = []
    lap = pats.get('median_lap_s') or {}
    form_lap = _num(inputs.get('average_lap_seconds'))
    if devs.get('lap_s', {}).get('status') == 'repeated' and lap.get('value') is not None:
        out.append(('use_measured_lap', {'value': lap['value'], 'races': lap['races'], 'sign': devs['lap_s']['sign']}))
    elif lap.get('value') is not None and form_lap is not None and lap['races'] >= 2 \
            and abs(lap['value'] - form_lap) > TOLERANCE['lap_s']:
        out.append(('check_lap', {'value': lap['value'], 'races': lap['races'], 'form': form_lap}))
    for key, code in (('max_stint', 'check_stint_length'), ('stops', 'check_stops')):
        if devs.get(key, {}).get('status') == 'repeated':
            out.append((code, {'sign': devs[key]['sign'], 'races': devs[key]['beyond']}))
    stint = pats.get('stint_laps') or {}
    if stint.get('value') is not None and stint['races'] >= 2:
        out.append(('measured_stint_length', {'value': stint['value'], 'races': stint['races'], 'stints': stint['stints']}))
    for key, code in (('stop_loss_s', 'simulator_pit_loss'), ('trend_s_per_lap', 'simulator_trend')):
        p = pats.get(key) or {}
        if p.get('value') is not None and p['races'] >= 2:
            out.append((code, {'value': p['value'], 'races': p['races'], 'spread': p['spread']}))
    ve = pats.get('ve_per_lap_pct') or {}
    if ve.get('value') is not None and inputs.get('nrg_status') != 'confirmed':
        out.append(('energy_measured', {'value': ve['value'], 'races': ve['races']}))
    return out

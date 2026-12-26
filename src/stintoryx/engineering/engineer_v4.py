"""ENGINEER-V4: the driver's words, the evidence dossier, the physics behind each symptom, the test card, the area
metrics of an A/B/A test and the learning ledger. A layer over ENGINEER-V3 (no Qt, no DuckDB, no model).

* `intake`: what the driver says, read deterministically (ES/EN): sensations (race_engineer_session.parse_sensations,
  SUBJECTIVE), DECLARED goals and priority areas, test results ("con B frena mejor": SUBJECTIVE, never a measurement)
  and problems this page cannot answer (traffic, fuel, strategy, damage) with the page that can.
* `dossier`: every source the Engineer can combine, with its status (available / missing / other context) and why.
* `physics` / `next_evidence`: a POSSIBLE mechanism of each symptom code (a RULE of vehicle dynamics, never a fact
  about this car; driving and conditions stay open) and what evidence would move a sensation out of its category.
* `test_card`: hypothesis, change, expected effect, what supports and what refutes it, the questions to answer after
  each leg and the rules that void the test. The card is stored with the Guided session plan it becomes.
* `area_metrics`: the area's lab metrics per leg of an A/B/A test on ONE segmentation, B against A AND A2 beyond
  max(spread, drift, floor). It never changes the V3 verdict (segment times) and never says why a metric moved.
* `ledger`: a read-only view over the Guided session log: per change, every closed test in order with the driver's
  verdict and the attributable measured verdict. A new conclusion is added; earlier ones stay shown; a repeated run
  is one experiment. race_engineer_session.tier never backs a change with an attributable 'worse' (disputed).
"""
from __future__ import annotations

import re
import statistics as st

from stintoryx.engineering import race_engineer_session as ses
from stintoryx.engineering import race_engineer_coach as coach
from stintoryx.engineering import trial_context
from stintoryx.engineering import setup_interactions

# -- 1 · intake -----------------------------------------------------------------------------------------------------
GOALS = (('qualifying', r'clasificacion|qualy|qualifying|vuelta rapida|una vuelta|hot ?lap|one lap'),
         ('race', r'\bcarrera\b|\brace\b|stint largo|tanda larga|long run|long stint'),
         ('consistency', r'constan|consisten|regular\w*|repetible|predecible|predictable|repeatab'),
         ('tyres', r'cuidar (?:los )?neumaticos|cuidar (?:las )?gomas|desgaste|degradacion|tyre (?:life|wear)|'
                   r'tire (?:life|wear)|save (?:the )?tyres|save (?:the )?tires'),
         ('pace', r'ritmo|mas rapido|bajar tiempos?|bajar (?:el|mi) tiempo|ser rapido|pace|faster|lap ?time'))
_WANT = re.compile(r'\b(?:quiero|queria|me gustaria|busco|buscamos|necesito|prefiero|priorizo|prioridad|mi objetivo|'
                   r'el objetivo es|objetivo:|vamos a por|i want|i would like|i need|i prefer|my goal|the goal is|'
                   r'priority|prioriti[sz]e|aim)\b')
AREA_WORDS = (('braking', r'fren|brak'),
              ('rotation', r'rotac|\brota\b|que gire|girar|entrada|turn.?in|rotat'),
              ('apex', r'paso por curva|vertice|mitad de (?:la )?curva|medio de (?:la )?curva|apex|mid.?corner'),
              ('stability', r'estabil|estable|aplomo|stabil|stable|planted'),
              ('traction', r'traccion|salida|aceler|traction|exit|throttle'))
# a test is being reported: the change, the Candidate or the B leg is named next to a judgement
_TESTED = re.compile(r'\b(?:con (?:el|este|ese|la|esta|esa) (?:cambio|setup|reglaje|ajuste|prueba|candidato|version)|'
                     r'(?:con|en) (?:la )?(?:tanda )?b\b|tras el cambio|despues del cambio|desde el cambio|'
                     r'el cambio|la prueba|el candidato|with (?:the|this|that) (?:change|setup|test|candidate)|'
                     r'after the change|since the change|with b\b|on b\b|the change|the candidate|in leg b)')
_BETTER = re.compile(r'\b(?:mejor\w*|mejora\w*|mejoro|mas (?:estable|rapido|facil|aplomo|agarre)|'
                     r'better|improv\w*|more (?:stable|grip|planted)|easier|faster)\b')
_WORSE = re.compile(r'\b(?:peor\w*|empeor\w*|mas (?:dificil|lento|nervioso|inestable)|worse|more (?:nervous|unstable)|'
                    r'slower|harder)\b')
_SAME = re.compile(r'\b(?:igual|lo mismo|sin cambios|no noto (?:nada|diferencia)|ni mejor ni peor|ninguna diferencia|'
                   r'same|no difference|no change|didn.?t notice)\b')
_NOT = re.compile(r'\b(?:no|ni|nada|not|never|nunca|didn.?t|doesn.?t|isn.?t|wasn.?t)\s+(?:\w+\s+)?$')
OTHER = (('strategy', r'estrateg|combustible|gasolina|\bpit\b|parada|autonomia|consumo|\bfuel\b|strategy|pit stop'),
         ('traffic', r'trafico|me (?:pasan|adelantan)|doblados?|traffic|overtak|lapped'),
         ('damage', r'\bdano|danos|golpe|choque|pinchazo|damage|crash|puncture'))
PAGES = {'strategy': 'competition', 'traffic': None, 'damage': None}


def _judge(plain):
    """'better' | 'worse' | 'same' | 'mixed' | 'not_better' (a negated "better": same or worse, the driver must say)."""
    if _SAME.search(plain):
        return 'same'
    worse, better = _WORSE.search(plain), _BETTER.search(plain)
    if better and _NOT.search(plain[:better.start()]):
        return 'worse' if worse else 'not_better'
    if worse and _NOT.search(plain[:worse.start()]):
        return 'better' if better else 'not_better'
    if worse and not better:
        return 'worse'
    if better and not worse:
        return 'better'
    return 'mixed' if better and worse else None


def intake(text, track=None):
    """{'sensations': parse_sensations of what is NOT a test report, 'goals', 'areas', 'reports', 'other', 'read'}.

    Everything here is what the driver SAID: goals and areas are DECLARED, reports are SUBJECTIVE. A report is a clause
    naming the change / B / Candidate next to a judgement; its symptoms stay with the report (an effect the driver felt
    on the change), never with the complaints the next proposal is built on."""
    raw = (text or '')[:2000]
    goals, areas, reports, other, rest, area_speed = [], [], [], [], [], {}
    asking = '?' in raw or '¿' in raw              # "¿frena mejor con el cambio?" asks; it reports nothing
    carried = False                                # "con B frena mejor, pero la tracción es peor": both are about B
    for clause in (c.strip() for c in re.split(r'[.;\n!?]+|\b(?:pero|aunque|but|although)\b', raw)):
        plain = ses._plain(clause)
        if not plain:
            carried = False
            continue
        named = bool(_TESTED.search(plain))
        judged = _judge(plain) if not asking and (named or carried) else None
        carried = bool(judged) and (named or carried)
        where = [a for a, rx in AREA_WORDS if re.search(rx, plain)]
        if judged:
            items = ses.parse_sensations(clause, track)['items']
            reports.append({'feel': judged if judged in ('better', 'same', 'worse') else None, 'said': judged,
                            'areas': where, 'symptoms': [i['symptom'] for i in items], 'text': clause[:160]})
            continue
        if _WANT.search(plain):
            goals += [g for g, rx in GOALS if re.search(rx, plain) and g not in goals]
            areas += [a for a in where if a not in areas]
            area_speed.update(_area_speeds(plain))       # ENGINEER-V5: "rotación en curvas rápidas"
        other += [o for o, rx in OTHER if re.search(rx, plain) and o not in other]
        rest.append(clause)
    parsed = ses.parse_sensations('. '.join(rest), track)
    return {'sensations': parsed, 'goals': goals, 'areas': areas, 'area_speed': area_speed, 'reports': reports,
            'other': other, 'read': bool(parsed['items'] or parsed['positives'] or goals or reports or other)}


def _area_speeds(plain):
    """{area: 'high' | 'low'} from one wish: each coordinated piece ("rotación en curvas rápidas y estabilidad en
    lentas") keeps its own corner speed; an area in a piece without one takes the clause's only speed, if one."""
    out, loose = {}, []
    for piece in re.split(r',|\b(?:y|e|and)\b', plain):
        where = [a for a, rx in AREA_WORDS if re.search(rx, piece)]
        speeds = ses._found(ses._SPEED, piece)
        if where and len(speeds) == 1:
            out.update({a: speeds[0] for a in where})
        else:
            loose += where
    clause = set(ses._found(ses._SPEED, plain))
    if len(clause) == 1:
        out.update({a: next(iter(clause)) for a in loose if a not in out})
    return out


def report_feel(reports):
    """One B-against-A feeling from the reports, only when every one says the same (SUBJECTIVE); None otherwise
    ("mejor frenando, peor en tracción" is two area feelings, never one verdict)."""
    feels = {r['feel'] for r in reports}
    return feels.pop() if len(feels) == 1 and None not in feels else None


# -- 2 · dossier ----------------------------------------------------------------------------------------------------
SOURCES = ('driver', 'style', 'traits', 'lab', 'history', 'sessions', 'setup', 'ranges', 'linked', 'goals', 'prefs',
           'said')


def dossier(parts):
    """[{'source', 'status': available | missing | other_context, 'cls', 'data'}] - nothing is filled in.

    `parts` (the panel gathers it on the GUI thread): driver, demo, profile (bool), style (history list), traits
    (measured_traits), lab ({'file', 'n'} | None; 'lab_other' when it is of another circuit or car), history (closed
    tests of this driver, car and circuit), truncated (the log is at its cap), sessions (Coach rows), setup
    ({'name', 'car', 'track'} | None), ranges (bool: a compatible recording carries the CarSetup ranges), linked
    ({'file', 'telemetry'} | None), goals / areas (DECLARED in this conversation)."""
    p = parts or {}
    out = []

    def add(source, ok, cls, data=None, other=False):
        out.append({'source': source, 'status': 'available' if ok else 'other_context' if other else 'missing',
                    'cls': cls if ok else 'na', 'data': data or {}})
    add('driver', bool((p.get('driver') or '').strip()), 'declared',
        {'driver': p.get('driver'), 'demo': bool(p.get('demo')), 'profile': bool(p.get('profile'))})
    style = p.get('style') or []
    add('style', bool(style), 'declared', {'n': len(style), 'date': (style[-1].get('at') or '')[:10] if style else None})
    traits = p.get('traits') or []
    add('traits', bool(traits), 'calculated', {'n': len(traits)})
    lab = p.get('lab')
    add('lab', bool(lab), 'calculated', lab or {}, other=bool(p.get('lab_other')))
    hist = p.get('history') or []
    attributable = sum(1 for s in hist if ses._attributed(s))
    add('history', bool(hist), 'subjective', {'n': len(hist), 'attributable': attributable,
                                              'truncated': bool(p.get('truncated'))})
    add('sessions', bool(p.get('sessions')), 'measured', {'n': p.get('sessions') or 0})
    setup = p.get('setup')
    add('setup', bool(setup), 'measured', setup or {})
    add('ranges', bool(p.get('ranges')), 'measured')
    linked = p.get('linked')
    add('linked', bool(linked) and linked.get('telemetry') == 'compatible', 'measured', linked or {},
        other=bool(linked) and linked.get('telemetry') != 'compatible')
    add('goals', bool(p.get('goals') or p.get('areas')), 'declared',
        {'goals': list(p.get('goals') or ()), 'areas': list(p.get('areas') or ())})
    prefs = p.get('prefs') or {}                  # ENGINEER-V5: preferences() for this circuit (DECLARED)
    add('prefs', bool(prefs.get('areas') or prefs.get('stiffness')), 'declared', {'prefs': prefs})
    add('said', bool(p.get('said')), 'subjective', {'n': p.get('said') or 0})   # sensations told to the Engineer
    return out


def missing(dossier_rows):
    return [r['source'] for r in dossier_rows if r['status'] != 'available']


# -- 3 · physics and what separates driving, car and conditions ---------------------------------------------------
# a POSSIBLE mechanism (RULE: vehicle dynamics, never a fact about this car) and the lab metrics that would show the
# DRIVING side (your fast laps against your slow ones). The car side is the symptom measured on the linked recording.
PHYSICS = {'understeer_entry': ('front_saturates_turn_in', ('release_m', 'entry_kmh')),
           'understeer_mid': ('front_saturates_steady', ('min_kmh', 'corner_s')),
           'understeer_exit': ('front_unloads_on_power', ('gas_m', 'exit_kmh')),
           'oversteer_entry': ('rear_unloads_braking', ('brake_m', 'release_m')),
           'oversteer_mid': ('rear_saturates_steady', ('min_kmh',)),
           'oversteer_exit': ('rear_saturates_on_power', ('gas_m', 'full_m')),
           'traction_exit': ('rear_long_slip', ('gas_m', 'full_m', 'exit_kmh')),
           'abs_entry': ('brake_limit', ('brake_m', 'entry_kmh')),
           'slow_response': ('response_lag', ()),
           'kerbs': ('kerb_compliance', ())}


def physics(code):
    """{'code', 'mechanism' (RULE key), 'driving_metrics'} or None for a code the table does not know."""
    row = PHYSICS.get(code)
    return None if row is None else {'code': code, 'mechanism': row[0], 'driving_metrics': row[1]}


def next_evidence(d, lab_available):
    """What would move this sensation out of its category (keys, in order): a discriminating check, never "do it and
    see". The category is where to look first, not a cause."""
    cat, ev = d['category'], {k for _c, k, _d in d['evidence']}
    out = []
    if not lab_available:
        out.append('run_lab')                     # a lab session of the Base's circuit
    if not any(k.startswith('relation.') for k in ev):
        out.append('link_recording')              # a compatible recording where the symptom happens
    if cat == 'insufficient' and 'relation.contradicts' in ev:
        out.append('say_where')                   # the corner / phase: the telemetry disagrees where it was looked for
    if cat == 'driving':
        out.append('compare_fast_slow')           # the validated metric on your fast vs slow laps, before setup
    if cat == 'conditions':
        out.append('repeat_stable')               # the same run with stable conditions
    if cat in ('setup', 'insufficient', 'driving'):
        out.append('aba_test')
    return list(dict.fromkeys(out))


# -- 4 · test card ----------------------------------------------------------------------------------------------------
QUESTIONS = {'braking': ('brake_stable', 'brake_lock', 'brake_release_turn'),
             'rotation': ('turn_in_bite', 'rotation_amount', 'rear_on_entry'),
             'apex': ('mid_balance', 'min_speed_feel', 'steering_held'),
             'stability': ('high_speed_planted', 'rear_mid', 'kerb_settle'),
             'traction': ('exit_wheelspin', 'early_throttle', 'exit_balance')}
VOID = ('setup_changed_in_leg', 'weather_changed', 'few_valid_laps', 'unplanned_change', 'not_reverted',
        'a_not_base', 'other_track_or_type')


def test_card(rec, proto):
    """A concrete short test of ONE recommendation: what is tested, what would support or refute it, what to answer
    after each leg (SUBJECTIVE) and what voids it. `proto`: engineer_v3.protocol() of the recommendation's area.
    Without a verified index step inside the recorded range it is an EXPLORATORY test: whatever it gives, it can
    never be attributable (engineer_v3.measured_record: direction_unverified)."""
    area = proto['area']
    eff = rec.get('effect')
    target = (rec.get('mapping') or {}).get('target_raw')
    lim = rec.get('limits') or {}
    inside = target is not None and lim.get('status') in ('inside', 'at_limit')
    return {'hypothesis': {'code': rec['code'], 'param': rec['param'], 'section': rec['section'],
                           'direction': rec['direction'], 'from': rec.get('raw'), 'to': target if inside else None,
                           'range': [lim.get('min'), lim.get('max')] if lim.get('min') is not None else None},
            'area': area, 'kind': proto['kind'], 'laps': proto['laps'], 'legs': list(proto['legs']),
            'segments': list(rec.get('segments') or ()) or list(proto['segments']),
            'expect': eff, 'support': ['segment_better', 'feel_not_worse'] + (['metric_as_expected'] if eff else []),
            'refute': ['segment_worse', 'feel_worse'] + (['metric_opposite'] if eff else []),
            'questions': list(QUESTIONS[area]), 'void': list(VOID), 'risk': rec.get('risk'),
            'blocked': rec.get('blocked'), 'tier': rec.get('tier'), 'exploratory': not inside,
            'for': [(rec['param'], rec['section'], rec['direction'])]}


def recorded_index(change, car_setup):
    """The index a recording's CarSetup carries for this change's setting (None when it does not carry it)."""
    from stintoryx.setups.race_setup_memory import ident
    p_wheel, p_name = ses._planned(change)
    for key, v in ((car_setup or {}).get('values') or {}).items():
        wheel, name = ident(key)
        if name == p_name and (p_wheel is None or wheel is None or wheel[:4] == p_wheel[:4]):
            return v[0] if v else None
    return None


def a_is_base(changes, car_setup):
    """True when leg A's recorded setup carries the Base's index of every planned setting, False when one differs,
    None when it cannot be shown (the recording does not carry them, or the Base value is not an index)."""
    seen = []
    for c in changes or ():
        got = recorded_index(c, car_setup)
        try:
            base = int(c.get('raw'))
        except (TypeError, ValueError):
            return None
        if got is None:
            return None
        seen.append(got == base)
    return all(seen) if seen else None


# -- 5 · area metrics in A/B/A --------------------------------------------------------------------------------------
FLOOR = {'m': 2.0, 'kmh': 1.0, 's': 0.02}          # HYPOTHESIS: smallest change worth reading, per unit
UNIT = {'brake_m': 'm', 'release_m': 'm', 'gas_m': 'm', 'full_m': 'm', 'entry_kmh': 'kmh', 'min_kmh': 'kmh',
        'exit_kmh': 'kmh', 'corner_s': 's'}


def _values(profiles, zid, metric, exit_x):
    from stintoryx.driving import performance_lab as pl
    if not profiles:
        return []
    if metric != 'exit_kmh':
        return list(pl.metric_values(profiles, zid, metric).values())
    z = pl._zone_index(profiles, zid)
    if z is None or exit_x is None:
        return []
    return [v for p in profiles if p['phases'][z] and not p['phases'][z]['rebrake']
            and (v := pl._at(p, 'v', exit_x)) is not None]


def area_metrics(profiles, segs, area, watch=None, expected=None):
    """Per watched zone segment and area metric (engineer_v3.MEASURES): medians of A, B and A2, the margin
    max(spread, |A2 - A|, floor) in the metric's own unit and the direction B moved against BOTH references
    ('higher' | 'lower' | 'same'; 'too_few' under MIN_LAPS valid values in any leg).
    `profiles`: {'A', 'B', 'A2': [lab profiles read with ONE zone set]}; `segs`: performance_lab.segments of them all;
    the exit speed is read for every leg at ONE Lap Dist fixed from leg A. `expected`: the recommendation's effect
    {'metric', 'direction'} -> 'as_expected' | 'opposite' | 'within_noise' for that metric. CALCULATED; it never
    changes the A/B/A verdict and never says why the metric moved."""
    from stintoryx.engineering import engineer_v3 as v3
    from stintoryx.driving import performance_lab as pl
    metrics = v3.MEASURES[area]
    rows = []
    a_prof = profiles.get('A') or []
    for zid, _a, b in segs:
        if not zid.startswith('Z') or (watch and zid not in watch):
            continue
        exit_x = pl.exit_at(a_prof, zid, b) if a_prof else None
        for m in metrics:
            vals = {leg: _values(profiles.get(leg) or [], zid, m, exit_x) for leg in ('A', 'B', 'A2')}
            row = {'seg': zid, 'metric': m, 'n': [len(vals[k]) for k in ('A', 'B', 'A2')]}
            if any(len(v) < pl.MIN_LAPS for v in vals.values()):
                rows.append(dict(row, moved='too_few'))
                continue
            ma, mb, ma2 = (round(st.median(vals[k]), 2) for k in ('A', 'B', 'A2'))
            spread = max(pl.mad(vals['A']) or 0.0, pl.mad(vals['A2']) or 0.0)
            margin = round(max(spread, abs(ma2 - ma), FLOOR[UNIT[m]]), 2)
            moved = 'higher' if mb > max(ma, ma2) + margin else 'lower' if mb < min(ma, ma2) - margin else 'same'
            row.update(A=ma, B=mb, A2=ma2, margin=margin, moved=moved)
            if expected and expected.get('metric') == m:
                row['hypothesis'] = ('within_noise' if moved == 'same' else
                                     'as_expected' if moved == expected['direction'] else 'opposite')
            rows.append(row)
    return rows


def metric_summary(rows):
    """'as_expected' (some watched segment moved as expected, none opposite), 'opposite' (the reverse), 'mixed',
    'within_noise' or 'not_measured' - only over the rows that carry the hypothesis' metric."""
    h = [r['hypothesis'] for r in rows if 'hypothesis' in r]
    if not h:
        return 'not_measured'
    up, down = 'as_expected' in h, 'opposite' in h
    return 'mixed' if up and down else 'as_expected' if up else 'opposite' if down else 'within_noise'


def watch_segments(rec_segments, lab_zone_at, a_zone_at):
    """The recommendation's segments are used only when they come from the SAME segmentation as leg A (equal zone
    points); otherwise a Z<n> label may name another place: every segment is watched instead (None)."""
    if rec_segments and lab_zone_at is not None and list(lab_zone_at) == list(a_zone_at):
        return set(rec_segments)
    return None


# -- 6 · learning ledger ------------------------------------------------------------------------------------------
STATUSES = ('backed', 'refuted', 'disputed', 'measured_only', 'subjective_only')


def change_key(c):
    """One change, as race_engineer_session._same_change matches it: an axle-paired setting by its axle."""
    section = (c.get('section') or '')
    return (c.get('key'), c.get('direction'), section[:4] if c.get('axle_paired') else section)


def ledger(history, truncated=False, current=None):
    """{change key: {'entries': [...] oldest first, 'status', 'truncated'}} over the closed tests of ONE driver, car and
    circuit (race_engineer_session.history). Nothing is merged or replaced: every test stays an entry with the driver's
    verdict (SUBJECTIVE), whether it was a package, and its attributable measured verdict (MEASURED) when there is one.
    Status: backed (>= 1 attributable 'better', no attributable 'worse'), refuted (the reverse), disputed (both),
    measured_only (measured but never attributable), subjective_only (only the driver's verdict).

    The same recorded run (B file) closed by two plans is ONE experiment: the later entry is shown as `repeat` and never
    counted again. Every entry keeps its Base, from/to index and objective; a conflict across Bases still disputes the
    change (never backed). `truncated`: the Guided session log is at its cap, older tests were dropped."""
    out, runs = {}, set()
    for s in sorted((s for s in history or () if s.get('result')), key=lambda s: s.get('created') or ''):
        r = s['result']
        m = r.get('measured') or {}
        trial = trial_context.stored(r)
        presentation = ses._past(s, current)
        run = (m.get('run') or {}).get('sha') or (m.get('run') or {}).get('file') if m.get('status') == 'measured' else None
        repeat = run is not None and run in runs
        if run is not None:
            runs.add(run)
        for c in s.get('changes') or ():
            e = out.setdefault(change_key(c), {'entries': [], 'param': c.get('key'), 'section': c.get('section'),
                                               'direction': c.get('direction')})
            e['entries'].append({'id': s.get('id'), 'date': (s.get('created') or '')[:10], 'verdict': r.get('verdict'),
                                 'decision': r.get('decision'), 'package': len(s.get('changes') or ()) > 1,
                                 'applied': r.get('applied'), 'attributed': presentation['attributed'],
                                 'revalidate': presentation['revalidate'], 'similarity': presentation['similarity'],
                                 'trial_context': trial,
                                 'measured': m.get('status') == 'measured' and not (m.get('aba') or {}).get('short'),
                                 'kind': m.get('kind'),
                                 'metric': (m.get('aba') or {}).get('metric_summary'),
                                 'base': (s.get('setup') or {}).get('name'), 'from': c.get('raw'), 'to': c.get('target'),
                                 'objective': s.get('objective'), 'repeat': repeat,
                                 'conditions': s.get('conditions') or '',
                                 # ENGINEER-V5: what the driver felt per area (SUBJECTIVE) and a short-test leg
                                 'feels': area_feels((m.get('aba') or {}).get('reports')),
                                 'short': bool((m.get('aba') or {}).get('short'))})
    for e in out.values():
        e['status'] = status([x for x in e['entries'] if not x['repeat']])
        e['truncated'] = bool(truncated)
    return out


def status(entries):
    att = {x['attributed'] for x in entries if x['attributed']}
    if 'better' in att and 'worse' in att:
        return 'disputed'
    if att:
        return 'backed' if 'better' in att else 'refuted'
    return 'measured_only' if any(x['measured'] for x in entries) else 'subjective_only'


def knowledge(option, book):
    """The ledger entry of a proposed option (None when this change was never closed here)."""
    return (book or {}).get(change_key(option))


def annotate(recs, options, book, areas=(), prefs=None, items=None, parameters=()):
    """V3 recommendations with their ledger entry and the declared preferences; a refuted or disputed change goes
    after every other unblocked one (it stays shown, never hidden), priorities renumbered.

    ENGINEER-V5: `prefs` (preferences()) are the driver's DECLARED preferences for this circuit; each recommendation
    carries `pref` (fit()). Evidence first: within V3's category, its 'backed' tier and its conflicts with the profile
    and style, a preference only breaks the tie (a match first, one against a declared preference last). The tier never changes; nothing is hidden."""
    prefs = prefs or preferences(None, None, said={'areas': list(areas or ())})
    tension = setup_interactions.fast_slow_tension(items or ())
    available = {p.key for p in parameters} | {o['key'] for o in options}
    for r in recs:
        r['knowledge'] = knowledge(options[r['option']], book)
        item = items[r['item']] if items and 0 <= r['item'] < len(items) else {}
        r['pref'] = fit(r, item.get('speed'), prefs)
        r['goal_area'] = 'area' in r['pref']
        r['interaction'] = setup_interactions.describe(options[r['option']]['key'], r.get('direction'), available,
                                                       tension=tension, speed=item.get('speed'))

    def rank(r):                               # each declared match counts; going against one weighs more
        f = set(r['pref'])
        return 2 * ('stiffness_against' in f) - ('area' in f) - ('stiffness_with' in f)

    def slow_aero(r):
        # A driver's preference must not make an aerodynamic lever the first exploratory
        # choice for a slow-corner symptom. Keep evidence and safety gates ahead of this tie-break.
        item = items[r['item']] if items and 0 <= r['item'] < len(items) else {}
        return item.get('speed') == 'low' and options[r['option']].get('key') in coach._AERO

    recs.sort(key=lambda r: (bool(r['blocked']), (r['knowledge'] or {}).get('status') in ('refuted', 'disputed'),
                             V3_RANK.get(r.get('category'), 9), r.get('tier') != 'backed',
                             bool(r.get('conflicts') or r.get('style')), r['interaction']['regime_risk'],
                             slow_aero(r), rank(r)))
    for n, r in enumerate(recs, 1):
        r['priority'] = n
    return recs


# -- ENGINEER-V5 · the driver's declared preferences, what was learnt, short tests ----------------------------------
V3_RANK = {'setup': 0, 'insufficient': 2, 'driving': 3, 'conditions': 4}       # engineer_v3._PRIORITY, same order
PRIO_AREA = {'braking_confidence': 'braking', 'traction': 'traction', 'rotation': 'rotation',
             'mid_stability': 'stability', 'corner_pace': 'apex', 'corner_exit': 'exit'}           # profile priority -> V3 area (the others name no area)


def preferences(profile, track, track_prefs=None, said=None, *, car=None, car_class=None, session_goal=None):
    """The driver's DECLARED preferences as they hold on this circuit: {'areas': {area: 'high' | 'low' | None},
    'stiffness': soft | balanced | stiff | None, 'stiffness_from': 'track' | 'profile' | 'excepted' | None,
    'excepted': the circuit named in the exception}. Sources: the profile (priorities, the corner speed each holds
    in, a general suspension preference and the circuits it does not apply to), the Guided session's own preference
    for this circuit (it wins), and what was said in this conversation (`said`: areas, area_speed). Never physics."""
    from stintoryx.core.race_identity import circuit_key
    p, said = profile or {}, said or {}
    def profile_areas(data):
        focus = data.get('focus') or {}
        return {PRIO_AREA[x]: focus.get(x) for x in data.get('priorities') or () if x in PRIO_AREA}

    out = {'areas': profile_areas(p), 'stiffness': p.get('stiffness'),
           'stiffness_from': 'profile' if p.get('stiffness') else None, 'excepted': None,
           'area_scope': None, 'session_goal': tuple(said.get('goals') or ([session_goal] if session_goal else []))}
    if p.get('stiffness'):
        here = circuit_key(track) if track else None
        hit = next((c for c in p.get('stiffness_except') or () if here and circuit_key(c) == here), None)
        if hit:
            out.update(stiffness_from='excepted', excepted=hit)
    context = {'circuit': track or '', 'car': car or '', 'car_class': car_class or ''}
    rules = {coach.preference_key(r): r for r in coach.validate_scoped_preferences(p.get('scoped_preferences'))}
    for scope, fields in coach.PREFERENCE_SCOPES.items():
        if scope == 'circuit' and (track_prefs or {}).get('stiffness'):
            out.update(stiffness=track_prefs['stiffness'], stiffness_from='track', excepted=None)
        key = coach.preference_key(dict(scope=scope, **{field: context[field] for field in fields}))
        rule = rules.get(key)
        if not rule:
            continue
        if 'priorities' in rule:
            out.update(areas=profile_areas(rule), area_scope=scope)
        stiff = rule.get('stiffness')
        if stiff == 'excepted':
            out.update(stiffness_from='excepted', excepted=' / '.join(rule[k] for k in fields))
        elif stiff:
            out.update(stiffness=stiff, stiffness_from=scope, excepted=None)
    for a in said.get('areas') or ():
        out['areas'][a] = (said.get('area_speed') or {}).get(a) or out['areas'].get(a)
    return out


def fit(rec, speed, prefs):
    """How one recommendation meets the declared preferences (labels, never a verdict): 'area' (its area is a declared
    priority, at the corner speed it was declared for), 'area_other_speed' (declared for the other speed),
    'area_speed_unknown' (declared for one speed; where this happens was not said), 'stiffness_with' /
    'stiffness_against' (softer or stiffer against the suspension preference that holds here), 'stiffness_excepted'
    (that preference was declared NOT to hold on this circuit)."""
    out, area = [], rec.get('area')
    focus = 'exit' if (rec.get('code') or '').endswith('_exit') and 'exit' in prefs['areas'] else area
    if focus in prefs['areas']:
        want = prefs['areas'][focus]
        out.append('area' if want is None or want == speed else 'area_speed_unknown' if speed is None
                   else 'area_other_speed')
    d, stiff = rec.get('direction'), prefs.get('stiffness')
    if d in ('softer', 'stiffer') and stiff in ('soft', 'stiff'):
        if prefs.get('stiffness_from') == 'excepted':
            out.append('stiffness_excepted')
        else:
            out.append('stiffness_with' if (d == 'softer') == (stiff == 'soft') else 'stiffness_against')
    return out


def area_feels(reports):
    """[(area, feel)] the driver said about B in the chat, per area (SUBJECTIVE); a report naming no area is skipped."""
    out = []
    for r in reports or ():
        if not isinstance(r, dict) or r.get('said') not in ('better', 'same', 'worse'):
            continue
        for a in r.get('areas') or ():
            if [a, r['said']] not in out:
                out.append([a, r['said']])
    return out


LESSONS = ('worked', 'failed', 'mixed', 'open')


def lessons(book):
    """What this driver learnt with this car on this circuit, per change, for reuse: worked / failed / mixed / open,
    with its class (MEASURED only when an attributable test decides it; otherwise SUBJECTIVE: the driver's verdict),
    the conditions and objectives it was tried in and the per-area feelings. A short test or a feeling never makes a
    measured lesson."""
    out = []
    for e in (book or {}).values():
        xs = [x for x in e['entries'] if not x['repeat']]
        if not xs:
            continue
        status_ = e['status']
        if status_ in ('backed', 'refuted', 'disputed'):
            kind, cls = {'backed': 'worked', 'refuted': 'failed', 'disputed': 'mixed'}[status_], 'measured'
        else:
            said = [x['verdict'] for x in xs]
            if ('better' in said and 'worse' in said) or said[-1] == 'mixed':
                kind = 'mixed'
            else:
                kind = {'better': 'worked', 'worse': 'failed'}.get(said[-1], 'open')
            cls = 'subjective'
        feels = []
        for x in xs:
            feels += [f for f in x.get('feels') or () if f not in feels]
        out.append({'param': e['param'], 'section': e['section'], 'direction': e['direction'], 'lesson': kind,
                    'cls': cls, 'n': len(xs), 'last': xs[-1]['date'], 'short': any(x.get('short') for x in xs),
                    'conditions': list(dict.fromkeys(x['conditions'] for x in xs if x['conditions'])),
                    'objectives': list(dict.fromkeys(x['objective'] for x in xs if x['objective'])),
                    'feels': feels})
    out.sort(key=lambda l: LESSONS.index(l['lesson']))
    return out


SHORT_METRICS = ('brakes_per_km', 'coast_pct', 'overlap_s_per_min', 'min_kmh', 'max_kmh')


def short_profile(seg):
    """One short test (race_driving_review.segments) as rates that do not depend on how long it was: braking events
    per km, coasting share (time-weighted, %), pedal overlap per minute, lowest and highest speed. CALCULATED; None
    when it has no usable segment."""
    seg = seg or {}
    rows = seg.get('segments') or []
    km, dur = (seg.get('distance_m') or 0) / 1000.0, seg.get('duration_s') or 0
    if not rows or km <= 0 or dur <= 0:
        return None
    timed = [(r['duration_s'], r['coasting_share']) for r in rows
             if isinstance(r.get('coasting_share'), (int, float)) and r.get('duration_s')]
    lo = [r['min_kmh'] for r in rows if r.get('min_kmh') is not None]
    hi = [r['max_kmh'] for r in rows if r.get('max_kmh') is not None]
    over = [r['pedal_overlap_s'] for r in rows if isinstance(r.get('pedal_overlap_s'), (int, float))]
    return {'brakes_per_km': round((seg.get('brake_events') or 0) / km, 2),
            'coast_pct': round(100 * sum(d * c for d, c in timed) / sum(d for d, _ in timed), 1) if timed else None,
            'overlap_s_per_min': round(60 * sum(over) / dur, 2) if over else None,
            'min_kmh': min(lo) if lo else None, 'max_kmh': max(hi) if hi else None,
            'distance_m': seg.get('distance_m'), 'duration_s': dur, 'count': seg.get('count')}


def short_intent(raw, card=None):
    """The plan card or the pilot's explicit words supply intent. Measurements never infer it."""
    parsed = intake(raw)
    areas = list(parsed['areas'])
    if re.search(r'\b(?:probar|evaluar|comprobar|test|evaluate|check)\b', ses._plain(raw or '')):
        areas += [area for area, pattern in AREA_WORDS if re.search(pattern, ses._plain(raw))]
    if (card or {}).get('area'):
        areas.append(card['area'])
    speeds = set(parsed['area_speed'].values()) or set(ses._found(ses._SPEED, ses._plain(raw or '')))
    return {'areas': list(dict.fromkeys(areas)), 'speed': next(iter(speeds)) if len(speeds) == 1 else None}


def short_compare(by_leg, intent=None, *, recover=False):
    """{'legs': {leg: short_profile | None}, 'rows': [{'metric', leg: value}], 'label': 'descriptive'} - DESCRIPTIVE
    only: the segments of a short test cover different parts of the track, so no verdict, margin or attribution is
    made from them; the driver's answers (the card's questions) say what the data cannot."""
    legs = {k: short_profile(v) for k, v in by_leg.items()}
    rows = [dict({'metric': m}, **{k: (v or {}).get(m) for k, v in legs.items()}) for m in SHORT_METRICS]
    details = {key: (value or {}).get('maneuver_analysis') for key, value in by_leg.items()}
    from stintoryx.driving.short_maneuvers import compare, selected
    details = {key: selected(value, [m['maneuver_id'] for m in value.get('candidates', ())] if recover else ())
               if value else None for key, value in details.items()}
    out = {'legs': legs, 'rows': rows, 'label': 'descriptive', 'intent': intent or {},
           'recovered': recover and any(v and v.get('candidates') for v in details.values()),
           'candidates': {key: value.get('candidates', []) for key, value in details.items() if value},
           'sources': {key: {'sha': value.get('sha'), 'identity': value.get('identity'),
                             'game_version': value.get('game_version')} for key, value in details.items() if value},
           'maneuvers': {key: len(value['maneuvers']) for key, value in details.items() if value},
           'filtered': {key: [w['window_kind'] for w in value['filtered']] for key, value in details.items() if value},
           'individual': {key: [{k: m[k] for k in ('maneuver_id', 'apex_m', 'speed_band', 'entry_kmh', 'min_kmh',
                                                    'exit_kmh_plus100m')} for m in value['maneuvers'][:12]]
                          for key, value in details.items() if value}}
    if details.get('A') and details.get('B'):
        out['comparison'] = compare(details['A'], details['B'], details.get('A2'), intent=intent)
        if 'A2' in details and not details['A2']:
            out['comparison']['confirm_issues'] = ['alignment']
            if out['comparison']['matched_maneuvers']:
                out['comparison'].update(evidence_level='descriptive_only_confounded', comparable=False)
                out['comparison']['confounders'].append('confirm_unverified')
    return out


# -- 7 · what the conversation reads ------------------------------------------------------------------------------
INTENTS = ('test_report', 'goals', 'knowledge', 'diagnosis', 'test_plan', 'dossier')   # never sent to a model
ASK = (('knowledge', r'que sabemos|que hemos aprendido|aprendido|conclusiones|historial de pruebas|que ha funcionado|'
                     r'what do we know|learn[et]|what worked|test history'),
       ('diagnosis', r'diagnostic|que le pasa al coche|es el coche|soy yo|mi conduccion|es cosa m|is it the car|is it me|'
                     r'my driving|diagnos'),
       ('test_plan', r'como (?:lo )?pruebo|plan de prueba|que prueba|protocolo|tarjeta|test plan|how (?:do|should) i test|'
                     r'\baba\b|a/b/a'),
       ('dossier', r'que datos tienes|con que datos|que sabes de mi|expediente|que fuentes|what data|which data|sources'))
_SNAPSHOT = None


def publish(snapshot):
    """The panel's current V4 state for the conversation: {'identity': (driver, demo, base name), 'pending': test id,
    'topics': {name: [(kind, text)]}} rendered on the GUI thread; None clears it."""
    global _SNAPSHOT
    _SNAPSHOT = snapshot


def snapshot():
    return _SNAPSHOT

"""ENGINEER-V2: the Engineer's whole cycle, Preparar -> Diagnosticar -> Proponer -> Probar -> Evaluar -> Recordar.

Read-only glue over what already decides things: the guided session (stintoryx.engineering.race_engineer_session: sensations,
physically mapped proposals, plans, measured evaluation, memory), the coach Diagnosis, the trial journal and the
race analysis (stintoryx.sessions.race_context). Nothing here proposes a setup value or writes a file. Every line it returns says
what it is: 'measured', 'calculated', 'subjective', 'hypothesis' or 'na' (not available, with the reason).
"""
from __future__ import annotations

import re

from stintoryx.engineering import race_engineer_session as ses
from stintoryx.setups.race_engineer import compare_setups

STEPS = ('prepare', 'diagnose', 'propose', 'test', 'evaluate', 'remember')
# parse_sensations' own positive areas for each symptom (a "ya no subvira" is a positive about rotation)
AREA = {'understeer': 'rotation', 'oversteer': 'stability', 'instability': 'stability', 'braking_instability': 'braking',
        'traction': 'traction', 'slow_response': 'steering', 'low_confidence': 'confidence', 'kerbs': 'kerbs'}
WHEELS = ('FRONTLEFT', 'FRONTRIGHT', 'REARLEFT', 'REARRIGHT')


def _line(kind, key, **values):
    return dict(values, kind=kind, key=key)


# -- Probar: the Candidate .svm against the planned changes ----------------------------------------------------------
def _same_place(param_section, change):
    if param_section == change['section']:
        return True
    return bool(change.get('axle_paired')) and param_section in WHEELS and change['section'] in WHEELS \
        and param_section[:4] == change['section'][:4]


def candidate_check(changes, base, candidate):
    """Which planned changes the Candidate file carries, read from both .svm (MEASURED in the files; it never proves
    LMU loaded that file). Raw values stay opaque: a change without a verified target is only 'changed'."""
    if base is None or candidate is None:
        return {'status': 'no_candidate'}
    if candidate.digest == base.digest:
        return {'status': 'same_file'}
    try:
        diffs = compare_setups(base, candidate)
    except ValueError:
        return {'status': 'incompatible'}
    used, rows = set(), []
    for c in changes:
        hits = [n for n, (old, new) in enumerate(diffs) if (old or new).key.casefold() == c['key'].casefold()
                and _same_place((old or new).section, c)]
        used.update(hits)
        news = [diffs[n][1].raw if diffs[n][1] else None for n in hits]
        if not hits:
            status = 'missing'
        elif c.get('axle_paired') and c['section'] in WHEELS and len(hits) < 2:
            status = 'one_side'
        elif c.get('target') is not None:
            status = 'target' if all(v == str(c['target']) for v in news) else 'other_value'
        else:
            status = 'changed'
        rows.append({'key': c['key'], 'section': c['section'], 'status': status, 'new': [v for v in news if v]})
    unplanned = [f"{(o or n).section}/{(o or n).key}: {o.raw if o else '—'} -> {n.raw if n else '—'}"
                 for i, (o, n) in enumerate(diffs) if i not in used]
    ok = all(r['status'] in ('target', 'changed') for r in rows) and not unplanned
    return {'status': 'matches' if ok else 'differs', 'file': candidate.name, 'rows': rows, 'unplanned': unplanned[:8]}


# -- Evaluar: sensations before and after, and what the result allows to conclude -----------------------------------
def feel_change(before, notes, track=None):
    """The driver's remarks of the plan against the notes after the run (both SUBJECTIVE). Saying nothing about a
    remark is 'not_said', never 'resolved': only a positive about its area ("ya no subvira") counts as resolved."""
    after = ses.parse_sensations(notes or '', track)
    rows, matched = [], set()
    for it in before or ():
        same = [n for n, a in enumerate(after['items']) if a['symptom'] == it['symptom']
                and (not a['phases'] or not it['phases'] or set(a['phases']) & set(it['phases']))]
        matched.update(same)
        status = 'persists' if same else 'resolved' if any(p['area'] == AREA.get(it['symptom'])
                                                            for p in after['positives']) else 'not_said'
        rows.append({'symptom': it['symptom'], 'phases': list(it.get('phases') or ()), 'status': status})
    new = [{'symptom': a['symptom'], 'phases': a['phases']} for n, a in enumerate(after['items']) if n not in matched]
    return {'before': rows, 'new': new}


_DRIVER = {'better': 'improved', 'worse': 'worse', 'mixed': 'mixed', 'same': 'inconclusive'}


def conclude(record):
    """A closed test -> {'outcome', 'basis', 'reasons', 'feel', 'next'}; None while it is open.

    outcome: improved | worse | mixed | inconclusive | not_applied. basis: 'measured' only when evaluate() made the
    lap times ATTRIBUTABLE to the planned change (chronology verified, exactly the planned changes, enough laps,
    beyond the runs' own spread); otherwise 'subjective' (the driver's verdict). A conflict between the two is
    'mixed', never resolved in favour of either.
    """
    r = record.get('result') if isinstance(record, dict) else None
    if not r:
        return None
    feel = feel_change(record.get('items'), r.get('notes'), (record.get('context') or ['', '', ''])[2])
    m = r.get('measured') or {}
    reasons = []
    laps = None
    if m.get('status') == 'measured':
        mv = m['measure']['verdict']
        if m.get('attributable'):
            laps = _DRIVER[mv]
        elif mv == 'not_measured':
            reasons.append('laps_short')
        elif mv == 'inconclusive':
            reasons.append('laps_noise')
        else:
            reasons.append('not_attributable')
    else:
        reasons.append('no_measure')
    driver = _DRIVER[r['verdict']]
    if r.get('applied') == 'none':
        outcome, basis = 'not_applied', 'subjective'
    elif laps is None:
        outcome, basis = driver, 'subjective'
    elif driver in (laps, 'inconclusive'):
        outcome, basis = laps, 'measured'
    else:
        outcome, basis = 'mixed', 'measured'
        reasons.append('driver_vs_laps')
    if r.get('applied') == 'partial':
        reasons.append('partial')
    if any(row['status'] == 'persists' for row in feel['before']):
        reasons.append('remark_persists')
    if feel['new']:
        reasons.append('remark_new')
    return {'outcome': outcome, 'basis': basis, 'reasons': reasons, 'feel': feel,
            'next': _next_test(record, outcome, reasons, m)}


def _next_test(record, outcome, reasons, measured):
    """The next test the existing rules allow; a HYPOTHESIS to be checked, never a promised effect."""
    decision = record['result']['decision']
    if outcome == 'not_applied':
        return {'key': 'apply_first'}
    if 'laps_short' in reasons:
        return {'key': 'repeat_laps', 'need': measured['measure']['required']}
    if outcome == 'worse' or decision == 'revert':
        return {'key': 'revert_other_option'}
    if outcome == 'mixed':
        return {'key': 'isolate' if len(record.get('changes') or ()) > 1 else 'check_watch'}
    if outcome == 'inconclusive':
        return {'key': 'confirm_aba' if 'laps_noise' in reasons else 'next_option'}
    if decision == 'evolve':
        return {'key': 'evolve_step'}
    if 'remark_persists' in reasons:
        return {'key': 'continue_remark'}
    if 'remark_new' in reasons:
        return {'key': 'check_new'}
    return {'key': 'validate'}


# -- Recordar / Preparar: what memory and past races bring to the next session --------------------------------------
def last_closed(past):
    return next((s for s in past if s.get('result')), None)


def resumable(log, driver, demo=False):
    """Planned tests of this driver still open, any car or circuit, same DEMO/REAL memory, newest first: the
    session can be continued after a restart. Only records complete enough to be closed (ses.usable)."""
    who = (driver or '').strip().casefold()
    if not who:
        return []
    rows = [s for s in log['sessions'] if ses.usable(s) and not s.get('result') and bool(s.get('demo')) == demo
            and (s['context'][0] or '').strip().casefold() == who]
    return sorted(rows, key=lambda s: s['created'], reverse=True)


def race_note(report):
    """ENGINEER-CONTEXT-01 report -> what may inform the next session: the race's identity (provenance) and its
    hypotheses with the test that would check them. Only for a linked memory (same driver, REAL, Base of that car and
    circuit). The setup used in that race is unknown and is never assumed to be the Base."""
    if not report or report['identity']['memory'] != 'linked':
        return None
    race = report['identity']['race']
    return {'file': race['file'], 'session': race['session'], 'track': race['track'], 'car': race['car'],
            'setup': 'na', 'hypotheses': [{k: v for k, v in h.items() if k != 'kind'} for h in report['hypotheses']]}


def race_note_applies(note, setup):
    """The carried race note only stays with a Base of that very car and circuit."""
    from stintoryx.sessions.race_context import identity
    if not note or setup is None:
        return False
    ident = identity({'race': {'file': note['file'], 'session': note['session'], 'track': note['track'],
                               'car': note['car'], 'car_class': None}, 'source': None}, '', False, setup)
    return ident['memory'] == 'linked'


# -- where the cycle stands ------------------------------------------------------------------------------------------
def steps(f):
    """`f`: the session's facts (see RaceSessionPanel.cycle_facts). -> [{'step', 'status', 'why'}], one 'current'.
    status: done | current | todo | blocked."""
    out = {}
    ready = bool(f.get('setup')) and bool((f.get('driver') or '').strip())
    out['prepare'] = ('done', None) if ready else ('current', 'no_setup' if not f.get('setup') else 'no_driver')
    pending = f.get('pending')
    if pending and not f.get('pending_on_base'):
        out['prepare'] = ('blocked', 'base_changed')
    if pending:
        out['diagnose'] = out['propose'] = ('done', None)
        out['test'] = ('current', 'drive') if f.get('pending_on_base') else ('blocked', 'base_changed')
        out['evaluate'] = ('todo', 'after_test')
        out['remember'] = ('todo', 'after_test')
    else:
        if not ready:
            out['diagnose'] = ('todo', None)
        elif f.get('identity_blocked'):
            out['diagnose'] = ('blocked', 'identity')
        elif not f.get('read') or not f.get('items'):
            out['diagnose'] = ('current', 'no_words' if not f.get('read') else 'no_remark')
        else:
            out['diagnose'] = ('done', 'questions_open' if f.get('questions') else None)
        if out['diagnose'][0] != 'done':
            out['propose'] = ('todo', None)
        elif not f.get('options'):
            out['propose'] = ('blocked', 'no_options')
        else:
            out['propose'] = ('current', 'choose' if not f.get('checked') else 'plan')
        out['test'] = ('todo', None)
        last = f.get('last')
        out['evaluate'] = ('done', None) if last else ('todo', None)
        out['remember'] = ('done', None) if last else ('todo', None)
    rows = [{'step': s, 'status': out[s][0], 'why': out[s][1]} for s in STEPS]
    if not any(r['status'] == 'current' for r in rows):        # a new cycle after the last result was saved
        first = next((r for r in rows if r['status'] in ('todo', 'blocked')), None)
        if first and first['status'] == 'todo':
            first['status'] = 'current'
    return rows


# -- the Stintoryx chat: a read-only snapshot of the lines above, published by the Engineer view (GUI thread) ----------
_SNAPSHOT = None


def publish(lines):
    """The Engineer's current state as labelled plain lines (None: the Engineer is closed)."""
    global _SNAPSHOT
    _SNAPSHOT = None if lines is None else tuple(str(x) for x in lines)


def snapshot():
    return None if _SNAPSHOT is None else list(_SNAPSHOT)


# -- Pregunta al Ingeniero: deterministic answers from the facts, never a new claim --------------------------------
PAGES = ('session', 'diagnosis', 'memory', 'diary', 'race', 'setup')
_GO = re.compile(r'\b(?:abre|abrir|ve a|ir a|llevame a|muestrame|muestra|ensename|open|go to|show me|show)\b\s*(?:la |el |the )?'
                 r'(.*)')
_TARGETS = (('diagnosis', r'diagnos'), ('memory', r'memoria|memory'), ('diary', r'diario|journal|diary'),
            ('race', r'carrera|race'), ('setup', r'candidat|compar|reglaje|setup|garaje|garage'),
            ('session', r'sesion|session|guiada|guided'))
INTENTS = (('missing', r'que falta|por que no|no puedo|bloquead|no me deja|missing|why not|blocked|can.?t\b|cannot'),
           ('next', r'que hago|siguiente|ahora que|que toca|proximo paso|next|what now|what should'),
           ('candidate', r'candidat|aplicad|\bsvm\b|applied'),
           ('last', r'ultima prueba|ultimo resultado|como fue|como salio|conclusion|last test|last result|how did'),
           ('race', r'carrera|race'),
           ('memory', r'memoria|historial|anteriores|pruebas hechas|memory|history|past tests'),
           ('evidence', r'telemetr|grabaci|medid|evidencia|datos|evidence|recording|data'),
           ('why', r'por que|porque|justific|\bwhy\b'))


def intent(question):
    plain = ses._plain(question or '')
    go = _GO.search(plain)
    if go:
        page = next((p for p, rx in _TARGETS if re.search(rx, go.group(1))), None)
        if page:
            return 'go', page
    return next((name for name, rx in INTENTS if re.search(rx, plain)), 'unknown'), None


def answer(question, f):
    """{'intent', 'page' (where to look, or None), 'lines'}: every line is built from the facts the session holds
    (labelled); a question it cannot answer from them says so and lists what it can answer."""
    name, page = intent(question)
    rows = steps(f)
    lines = []
    if name == 'go':
        return {'intent': name, 'page': page, 'lines': [_line('na', 'go', page=page)]}
    if name in ('next', 'missing'):
        for r in rows:
            if r['status'] == 'blocked' or (name == 'next' and r['status'] == 'current'):
                lines.append(_line('na' if r['status'] == 'blocked' else 'calculated', 'step', step=r['step'],
                                   status=r['status'], why=r['why']))
        if name == 'missing' and not lines:
            lines.append(_line('calculated', 'nothing_missing'))
        page = 'session'               # every step of the cycle is done in Guided session
        if name == 'next' and f.get('last_conclusion') and not f.get('pending'):
            lines.append(_line('hypothesis', 'next_test', next=f['last_conclusion']['next']))
        if name == 'next' and f.get('race_note'):
            lines.append(_line('hypothesis', 'race_carried', n=len(f['race_note']['hypotheses']),
                               file=f['race_note']['file']))
    elif name == 'candidate':
        check = f.get('candidate_check') or {'status': 'no_plan'}
        lines.append(_line('measured' if check['status'] in ('matches', 'differs') else 'na', 'candidate', **check))
        page = 'setup'
    elif name == 'last':
        c, last = f.get('last_conclusion'), f.get('last')
        if not c:
            lines.append(_line('na', 'no_last'))
        else:
            lines.append(_line(c['basis'], 'outcome', outcome=c['outcome'], date=last['created'][:10],
                               reasons=c['reasons']))
            lines += [_line('subjective', 'feel_row', **row) for row in c['feel']['before']]
            lines += [_line('subjective', 'feel_new', **row) for row in c['feel']['new']]
            lines.append(_line('hypothesis', 'next_test', next=c['next']))
        page = 'memory'
    elif name == 'race':
        note = f.get('race_note')
        lines.append(_line('hypothesis', 'race_carried', n=len(note['hypotheses']), file=note['file']) if note
                     else _line('na', 'no_race'))
        page = 'race'
    elif name == 'memory':
        lines.append(_line('measured', 'memory', n=f.get('memory_n', 0), demo=bool(f.get('demo'))))
        page = 'memory'
    elif name == 'evidence':
        tel = f.get('telemetry') or {'telemetry': 'none', 'link': 'unknown'}
        lines.append(_line('measured' if tel['telemetry'] == 'compatible' else 'na', 'evidence',
                           telemetry=tel['telemetry'], link=tel['link'], analysed=bool(f.get('analysed'))))
        page = 'diagnosis'
    elif name == 'why':
        if f.get('pending'):
            lines.append(_line('hypothesis', 'why_plan', n=len(f['pending']['changes'])))
        elif f.get('options'):
            lines.append(_line('hypothesis', 'why_options', n=f['options']))
        else:
            lines.append(_line('na', 'why_none'))
        page = 'session'
    else:
        lines.append(_line('na', 'unknown'))
    return {'intent': name, 'page': page, 'lines': lines}


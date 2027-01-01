"""RACE-ENGINEER-05: a guided setup session that works with or without telemetry.

prepare -> sensations -> diagnosis/proposal -> short test plan -> result -> keep / revert / evolve.

Reuses the coach (setup options, raw-index mapping, telemetry relations, profile) and the trial journal.
Labels: the driver's words are SUBJECTIVE, a cause is a HYPOTHESIS, telemetry relations are MEASURED in
the named recording. The only file written here is the driver's session log (personal data: a damaged
file is reported and never overwritten); the result is also appended to the existing trial journal.
"""
from __future__ import annotations

from stintoryx.core.paths import USER_DIR
import re
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path

from stintoryx.engineering import race_engineer_coach as coach
from stintoryx.core.race_identity import circuit_key, same_circuit

SESSIONS_PATH = USER_DIR / 'config' / 'race_engineer_sessions.json'
OBJECTIVES = ('practice', 'qualifying', 'race')
VERDICTS = ('better', 'same', 'worse', 'mixed')
DECISIONS = ('keep', 'revert', 'evolve')
KERBS = ('low', 'medium', 'high')            # how much this circuit's kerbs matter (driver's call)
STIFFNESS = ('soft', 'balanced', 'stiff')    # stiffness the driver prefers on this circuit
MAX_SESSIONS = 500
TEST_LAPS = coach.TEST_LAPS

# Extra symptoms the driver can describe; (key, axle F/R/None, physical direction, risk).
_EXTRA = {
    'slow_response': [('FrontAntiSwaySetting', None, 'stiffer', 'mid_understeer'),
                      ('SlowBumpSetting', 'F', 'stiffer', 'kerb_compliance')],
    'kerbs': [('FastBumpSetting', 'F', 'softer', 'platform_control'),
              ('FastBumpSetting', 'R', 'softer', 'platform_control'),
              ('Front3rdFastBumpSetting', None, 'softer', 'platform_control'),
              ('RideHeightSetting', None, 'higher', 'less_downforce')],
}
OPTIONS = {code: [(k, None, d, r) for k, d, r in rows] for code, rows in coach.SETUP_OPTIONS.items()}
OPTIONS.update(_EXTRA)
# What the driver likes now -> risks that could take it away.
_KEEPS = {'braking': {'entry_stability', 'longer_braking'}, 'traction': {'exit_traction', 'power_cut'},
          'rotation': {'entry_understeer', 'mid_understeer'}, 'steering': {'slower_response'},
          'stability': {'high_speed_oversteer', 'straight_line_stability'}, 'kerbs': {'kerb_compliance'}}


def _plain(text):
    return ''.join(c for c in unicodedata.normalize('NFKD', text or '') if not unicodedata.combining(c)).casefold()


_BRAKE = r'(?:\bfren|brak)\w*'
_UNSETTLED = (r'(?:inestab|nervios|se mueve|bloque|se cruza|\bculea|se (?:me )?(?:pone|va) de lado|unstable|nervous|lock|'
              r'moves|descontrol|descoloca|desestabiliz|serpentea|squirm|swap ends)\w*')
# ENG-A: natural wording = WHO (rear / front of the car) + WHAT (it goes, escapes, won't turn...), either order.
_REAR = r'(?:trasera|cola|zaga|parte de atras|\bculo\b|\bde atras\b|rear\b|back end|\btail\b)'
_REAR_GOES = (r'(?:se (?:me )?(?:va|escapa|descoloca|suelta|gira|cruza|desliza|mueve)|suelt[oa]|pierd\w*|perder|'
              r'quiere adelantar\w*|adelanta\w*|mantener|sujetar|controlar|flota\w*|baila\w*|latigazo|coletea\w*|'
              r'derrapa\w*|gira demasiado|no se agarra|steps? out|comes? (?:around|round)|is loose|snaps?|'
              r'gets? away|squirm\w*|(?:no (?:tengo|hay|tiene)|sin) agarre|no (?:me )?agarra\w*|resbala\w*|slid(?:es?|ing)|'
              r'all over the place|(?:no|lacks?) grip|los(?:e|es|ing) (?:the|my))')
_FRONT = r'(?:morro|delante\w*|tren delantero|frontal|(?<!\bin )\bfront\b|\bnose\b)'
_FRONT_GOES = (r'(?:no (?:entra|gira|muerde|tiene agarre)|se (?:me )?(?:va|abre)|empuja|falta\w*|le falta|washes? out|'
               r'(?:won|doesn|don).?t (?:bite|grip)|no (?:me )?agarra\w*|(?:no (?:tengo|hay|tienen)|sin) agarre|resbala\w*|'
               r'gives? up|slid(?:es?|ing)|(?:no|lacks?) (?:grip|bite))')
# ENG-LEX-01: the car does not follow the steering ("sigue recto", "me voy ancho"). "Largo" alone is left out: it
# is also a late braking point, or fuel.
_WIDE = (r'(?:sig(?:ue|o)|se (?:me )?va|me voy) (?:todo )?(?:recto|de frente)\b(?! a (?:box|pit))|'
         r'(?:me voy|se (?:me )?va|irme|irse) (?:\w+ )?ancho\b(?! para dejar)|(?:runs?|running|go(?:es)?|going|drifts?) (?:\w+ )?wide\b(?! to let)|'
         r'(?:volante|direccion) y (?:el coche )?(?:no (?:pasa|hace) nada|no (?:gira|responde)|ni se inmuta)|'
         r'no (?:llego|llega) al (?:vertice|apex)|can.?t (?:get|make|hit|reach) .{0,20}apex|'
         r'(?:levantar|soltar gas|frenar mas) para que (?:el coche )?(?:entre|gire)')
# "The car in front spins", "el de atrás me adelanta": a symptom right after this subject is not the driver's car.
_OTHER_CAR = re.compile(r'(?:y |and )?(?:(?:el|un|the|a) )?(?:rival\b|(?:coche )?de (?:delante|atras)\b|'
                        r'car (?:in front|ahead|behind)\b)')
_CALM_BRAKING = re.compile(rf'\b(?:no|nunca|never|not|doesn.?t) (?:se )?(?:me )?{_UNSETTLED}')   # "freno y no se cruza"
_SYMPTOMS = (
    ('braking_instability', rf'{_UNSETTLED}.{{0,25}}{_BRAKE}|{_BRAKE}(?: en (?:linea )?recta)?.{{0,25}}{_UNSETTLED}'),
    ('understeer', r'subvira\w*|no (?:me )?(?:quiere )?(?:gira\w*|meterse)|cuesta girar|'
                   r'empuja de delante|falta (?:de )?rotacion|'
                   r'no rota\b|(?:le )?cuesta rotar|se (?:me )?abre la trazada|el coche se abre\b|no (?:consigo|puedo) cerrar|'
                   r'tarda (?:mucho )?en meterse|no se mete|no (?:consigo|logro) que (?:el coche )?gire|'
                   rf'{_FRONT}.{{0,12}}{_FRONT_GOES}|{_FRONT_GOES}.{{0,12}}{_FRONT}|{_WIDE}|'
                   r'understeer\w*|\bpush(?:es|ing)?\b|plow\w*|won.?t turn|lacks? rotation|doesn.?t turn'),
    ('oversteer', r'sobrevira\w*|se va de (?:atras|cola)|suelta de atras|trasera (?:suelta|nerviosa|se va)|\bculea|'
                  r'\btrompo|\bcoletea\w*|latigazo|rota demasiado|sobre ?rota\w*|pivota demasiado|'
                  rf'{_REAR}.{{0,20}}{_REAR_GOES}|{_REAR_GOES}.{{0,20}}{_REAR}|\batras {_REAR_GOES}|'
                  r'(?:se (?:me )?pone|se (?:me )?va|me pongo|me voy) de lado|contravolant\w*|counter.?steer\w*|opposite lock|'
                  r'swap ends|\b(?:i|car|it|we)(?: (?!wheel|tyre|tire)\w+){0,2} spin(?:s|ning)?\b|\bspun\b|'
                  r'oversteer\w*|\bloose\b|rear (?:steps out|is loose|snaps)|\bsnap\w*'),
    ('traction', r'patina\w*|(?:falta|sin|poca|mala) (?:de )?traccion|wheel ?spin|(?:no|poor|bad|lack of) traction|'
                 r'(?:poner|meter) (?:la )?potencia|potencia en el suelo|power down|giran? en vacio|'
                 r'no (?:me )?tracciona\w*|tracciona\w* (?:muy )?(?:mal|poco|fatal)|ruedas (?:me )?derrapa\w*|'
                 r'(?:wheels?|tyres?|tires?) (?:\w+ )?spin\w*|'
                 r'se (?:me )?encienden las (?:ruedas )?traseras|(?:pierdo|falta|sin|poca) (?:de )?motricidad'),
    ('slow_response', r'direccion.{0,15}(?:lenta|perezosa|vaga|pesada)|perezos\w*|tarda en (?:responder|reaccionar|girar)|'
                      r'\blazy\b|sluggish|slow (?:to respond|response|steering)'),
    ('kerbs', r'piano\w*|kerb\w*|bordillo\w*|\bcurbs?\b'),
    ('low_confidence', r'no me fio|no confio|poca confianza|sin confianza|falta (?:de )?confianza|insegur\w*|'
                       r'no (?:tengo|siento|hay|(?:me )?(?:da|transmite)) (?:\w+ )?confianza|me da (?:\w+ )?miedo|not confident|'
                       r'no confidence|don.?t trust|lack of confidence|low confidence'),
    ('instability', r'inestab\w*|nervios\w*|\bunstable\b|\bnervous\b'),
)
_PHASES = (('entry', r'entrada|al entrar|turn.?in|\bentry\b|inicio de (?:la )?curva|al girar|' + _BRAKE),
           ('mid', r'vertice|apoyo|(?:medio|mitad|centro) de (?:la |las )?curvas?|mid.?corner|\bapex\b|\bmid\b'),
           ('exit', r'salida|saliendo|al salir|al acelerar|acelerando|dar gas|pedal a fondo|\bexit\b|on (?:the )?throttle|'
                    r'abr(?:o|ir|iendo) gas|pis(?:o|ar|ando) el (?:acelerador|gas)|way out|'
                    r'on (?:the )?power'))
_AREAS = (('braking', _BRAKE), ('traction', r'traccion|traction'), ('rotation', r'rotacion|\brota\b|rotation'),
          ('steering', r'direccion|steering|respuesta|response'), ('stability', r'estabil\w*|stab\w*'),
          ('kerbs', r'piano\w*|kerb\w*|bordillo\w*'), ('confidence', r'confianza|confidence'))
_SPEED = (('low', r'(?:curvas?|zonas?|chicanes?|las?|una)(?: \d{1,2})? lentas?\b|(?:curvas?|zonas?) de baja\b|baja velocidad|'
                  r'slow (?:corners?|speed|turns?)|low.?speed|horquilla|hairpin'),
          ('high', r'(?:curvas?|zonas?|chicanes?|las?|una)(?: \d{1,2})? rapidas?\b|(?:curvas?|zonas?) de alta\b|alta velocidad|'
                   r'fast (?:corners?|sweepers?|turns?)|'
                   r'high.?speed'))
_GOOD = re.compile(r'\b(?:bien|buen[ao]?s?|perfect\w*|genial|mejor|good|great|fine|well|better|solid[ao]?)\b')
_BAD_KERB = re.compile(r'salta|rebota|\bbota|pega|golpe|inestab|\bmal\b|dur[oa]|seco|bounc|unsettl|unstab|harsh|kick|jump|'
                       r'\bbad\b|stiff|crash|desestabiliz|descoloca|descontrol|sal\w+ (?:volando|disparad)|lanza|launch|upset')
_NEG = re.compile(r'(?:\b(?:no|ni|sin|ya no|nada de|not|no longer|without|never|nunca|neither|nor|doesn.?t|don.?t|'
                  r'isn.?t|won.?t|didn.?t|does not|is not)\b\W+(?:\w+\W+){0,2})$')
# "la trasera ya no se desliza": a negation BETWEEN who and what; symptoms said with "no" ("no se agarra",
# "no entra", "no gira"...) are not negations.
_INNER_NEG = re.compile(r'\b(?:ya no|nunca|never|no longer|not|doesn.?t(?! (?:bite|grip|turn))|isn.?t)\b|'
                        r'\bno\b(?! (?:se agarra|entra|gira|muerde|tiene agarre|quiere|rota|consigo|logro|puedo|se mete|'
                        r'(?:me )?agarra|(?:tengo|hay|tienen) agarre|me (?:gira|quiere|tracciona)|tracciona|llega|llego|'
                        r'responde|pasa nada|hace nada|traction|grip|bite))')
_CORNER = re.compile(r'\b(?:c|t|curva|turn|corner)\s?(\d{1,2})\b')
_SPLIT = re.compile(r'[.;\n!?]+|,|\b(?:pero|aunque|but|although|however|sin embargo)\b')
# ENG-CTX: conditions the driver DECLARES (SUBJECTIVE: they locate a remark, they never prove a cause).
_TYRE = r'(?:neumaticos?|gomas?|ruedas?|tyres?|tires?)'
CONDITIONS = (
    ('tyres_cold', rf'{_TYRE} (?:\w+ )?(?:frios?|frias?|cold)\b|\bcold {_TYRE}|\ben frio\b|\bcon (?:las |los )?(?:frios|frias)\b'),
    ('tyres_hot', rf'{_TYRE} (?:\w+ )?(?:calientes?|hot)\b|\bhot {_TYRE}|\ben caliente\b|\bcon (?:las |los )?calientes\b'),
    ('tyres_worn', rf'{_TYRE} (?:\w+ )?(?:gastad|usad|desgastad|worn|old)\w*|\bworn {_TYRE}|'
                   r'final (?:del|de la) (?:stint|tanda)|end of (?:the |a )?stint'),
    ('fuel_high', r'(?:mucho|lleno de|full|heavy) (?:combustible|gasolina|fuel|deposito)\b|deposito lleno|'
                  r'full (?:tank|fuel)|heavy (?:fuel|car)\b'),
    ('fuel_low', r'(?:poco|bajo de|low) (?:combustible|gasolina|fuel)\b|deposito (?:vacio|bajo)'),
    ('wet', r'\bmojad\w*|\blluvia|\bllueve|\bwet\b|\brain\w*|\bhumed\w*'),
    ('traffic', r'\btrafico|\btraffic|\bdoblando\b|\blapping\b|aire sucio|dirty air'),
)
_FIRST = re.compile(r'\b(?:primero|al principio|first(?:ly)?|at first)\b')
_THEN = re.compile(r'\b(?:despues|luego|mas tarde|then|later|afterwards)\b')
_ALT = re.compile(r'\b(?:a veces|unas veces|otras(?: veces)?|sometimes|other times|at times)\b')
_LINK = re.compile(r'\b(?:y|e|and|o|or|then|luego|despues|otras(?: veces)?|other times)\b')


def _found(patterns, text):
    return [name for name, rx in patterns if re.search(rx, text)]


def _where(text, track):
    """Phases, declared corner labels, speed, declared conditions and named places in a piece of text."""
    from stintoryx.tracks.race_corners import places_mentioned
    return {'phases': _found(_PHASES, text), 'corners': [f'C{int(n)}' for n in _CORNER.findall(text)],
            'speed': next(iter(_found(_SPEED, text)), None), 'conditions': _found(CONDITIONS, text),
            'places': places_mentioned(text, track) if track else []}


def _merge(a, b):
    """Location b added to location a (lists united, first speed kept)."""
    return {'phases': sorted(set(a['phases']) | set(b['phases'])),
            'corners': sorted(set(a['corners']) | set(b['corners']), key=lambda c: int(c[1:])),
            'speed': a['speed'] or b['speed'],
            'conditions': list(dict.fromkeys(a['conditions'] + b['conditions'])),
            'places': a['places'] + [p for p in b['places'] if p not in a['places']]}


_EMPTY = {'phases': [], 'corners': [], 'speed': None, 'conditions': [], 'places': []}


def _place_keys(item):
    return {p.get('id') or p['said'] for p in item.get('places') or ()}


MAX_SENSATION_CHARS = 2000
_CORRECTION = re.compile(
    r'(?:^|(?<=[.!?;\n])\s*)(?:corrijo|rectifico|me equivoqu[eé]|quise decir|correction|i meant|i was wrong)\b'
    r'[,:\s]*', re.I)
_AXLES = (('front', r'\b(?:eje delantero|front axle|delante|front)\b'),
          ('rear', r'\b(?:eje trasero|rear axle|detras|rear)\b'))
_CORRECTION_SPEED = (('low', r'\blentas\b|\bslow\b'), ('high', r'\brapidas\b|\bfast\b'))
_CORRECTION_NEG = re.compile(r'\b(?:no|ni|nunca|sin|not|never|without)\b')
_WITHDRAWAL = re.compile(r'\b(?:ya no|no longer)\b')
_GOAL_CHANGE = re.compile(r'\b(?:objetiv\w*|prioridad|goal|objective|priority)\b')


def has_correction(text):
    return bool(_CORRECTION.match(text or ''))


def parse_sensations(text, track=None):
    """Apply explicit corrections to one unambiguous remark and keep the driver's wording."""
    raw = (text or '')[:MAX_SENSATION_CHARS]
    marks = list(_CORRECTION.finditer(raw))
    if not marks:
        return _parse_sensations(raw, track)
    out = _parse_sensations(raw[:marks[0].start()], track)
    pending = set()
    for mark, end in zip(marks, [m.start() for m in marks[1:]] + [len(raw)]):
        reply = raw[mark.end():end].strip()
        wording = _plain(reply)
        live = [item for item in out['items'] if not item.get('dominated')]
        if len(live) != 1 or not reply or _GOAL_CHANGE.search(wording):
            pending.add('description')
            continue
        item = live[0]
        stated = _parse_sensations(reply, track)
        if _WITHDRAWAL.search(wording) and not stated['items'] and stated['positives'] and any(
                name == item['symptom'] and re.search(pattern, wording) for name, pattern in _SYMPTOMS):
            item['dominated'] = True
            out['positives'].extend(stated['positives'])
        else:
            fields = {key: values for key, values in (
                ('speed', list(dict.fromkeys(_found(_SPEED, wording) + _found(_CORRECTION_SPEED, wording)))),
                ('phases', _found(_PHASES, wording)),
                ('declared_axle', _found(_AXLES, wording)),
            ) if values}
            if len(stated['items']) > 1 or (stated['items'] and stated['items'][0]['symptom'] != item['symptom']):
                pending.add('description')
                continue
            if not fields or _CORRECTION_NEG.search(wording) or any(len(values) > 1 for values in fields.values()):
                pending.update(fields or ('description',))
                continue
            if 'description' in pending and not stated['items']:
                continue
            # A declared axle locates a sensation. It does not select a setup parameter.
            item.update({key: values if key == 'phases' else values[0] for key, values in fields.items()})
            pending.difference_update(fields)
            if stated['items']:
                pending.discard('description')
            item.setdefault('corrections', []).append(reply[:300])
            continue
        item.setdefault('corrections', []).append(reply[:300])
        pending.clear()
    if not pending:
        return _review(out)
    for item in out['items']:
        item['dominated'] = True
    return _review(dict(out, correction_pending=True), ['correction'])


def _parse_sensations(text, track=None):
    """Free description -> {'items', 'positives', 'questions', 'asks'}; nothing is invented from absent words.

    item: {'symptom', 'phases', 'corners', 'speed', 'text', 'conditions', 'places'} (+ 'order' for a stated
    sequence, 'alternates' for "a veces... otras"); `corners` are the DRIVER'S labels (C3 / curva 3), never the
    detector's numbering; `places` are catalogue matches for the Base's circuit `track` (stintoryx.tracks.race_corners).
    positive: {'area', 'text'}. question codes: 'phase:<symptom>', 'contradiction:<phase|any>', 'alternates',
    'place:<said>', 'kerbs_how', 'confidence_where', 'nothing'. asks: [{'code', 'item'}] = which remark each
    question is about (None: the whole description), so a short answer can complete exactly that remark.
    """
    items, positives, questions = [], [], []
    lead = dict(_EMPTY)                 # "En la curva 3 lenta, saliendo, patina...": where, first
    raw = (text or '')[:MAX_SENSATION_CHARS]
    for clause in (c.strip() for c in _SPLIT.split(raw)):
        plain = _plain(clause)
        if not plain:
            continue
        other = _OTHER_CAR.match(plain)
        found = []                      # (name, match)
        for name, rx in _SYMPTOMS:
            m = re.search(rx, plain)
            if not m or (name == 'instability' and any(n for n, _ in found)):
                continue
            if other and m.start() <= other.end() + 1:
                continue
            if name in ('understeer', 'oversteer') and any(n == 'braking_instability' for n, _ in found):
                continue
            negated = (not m.group(0).startswith('no ') and _NEG.search(plain[:m.start()])) or (
                name in ('oversteer', 'understeer', 'traction') and _INNER_NEG.search(m.group(0))) or (
                name == 'braking_instability' and _CALM_BRAKING.search(m.group(0)))
            if name == 'kerbs':
                bad = [b for b in _BAD_KERB.finditer(plain) if not _NEG.search(plain[:b.start()])]
                if negated or (not bad and (_GOOD.search(plain) or _BAD_KERB.search(plain))):   # "no me desestabilizan"
                    positives.append({'area': 'kerbs', 'text': clause[:160]})
                elif bad:
                    found.append((name, m))
                else:
                    questions.append('kerbs_how')
                continue
            if negated:
                area = {'braking_instability': 'braking', 'traction': 'traction', 'slow_response': 'steering',
                        'understeer': 'rotation', 'instability': 'stability', 'oversteer': 'stability',
                        'low_confidence': 'confidence'}[name]
                positives.append({'area': area, 'text': clause[:160]})
                continue
            if name == 'low_confidence' and re.search(_BRAKE, plain):
                name = 'braking_instability'
            if all(n != name for n, _ in found):
                found.append((name, m))
        whole = _where(plain, track)
        if not found:
            areas = _found(_AREAS, plain)
            located = any(whole[k] for k in _EMPTY)
            if areas and _GOOD.search(plain) and not any(p['text'] == clause[:160] for p in positives):
                positives.append({'area': areas[0], 'text': clause[:160]})
            elif _GOOD.search(plain):                          # "..., aunque en la entrada va bien": not a complaint
                continue
            elif items and located:                           # "..., sobre todo en C3": the previous remark
                items[-1].update(_merge(items[-1], whole))
            elif located:
                lead = _merge(lead, whole)
            continue
        # ENG-CTX: each symptom keeps the location said next to it ("subvira en la entrada y sobrevira en el
        # vértice"); what is said before the first one ("En la entrada, ...") belongs to all of them.
        found.sort(key=lambda f: f[1].start())
        bounds = [0]
        for (_, a), (_, b) in zip(found, found[1:]):
            gap = list(_LINK.finditer(plain, a.end(), b.start()))
            bounds.append(gap[-1].start() if gap else b.start())
        bounds.append(len(plain))
        shared = _merge(lead, _where(plain[:found[0][1].start()], track))
        lead_in, lead = lead, dict(_EMPTY)
        pairs = list(zip(found, found[1:]))
        sequence = bool(_FIRST.search(plain)) or any(_THEN.search(plain, x.end(), y.start()) for (_, x), (_, y) in pairs)
        alternates = bool(_ALT.search(plain))
        if items and re.match(r'(?:y |and )?(?:despues|luego|then|later|afterwards)\b', plain):
            sequence = True
            items[-1].setdefault('order', 1)
        if items and re.match(r'(?:y |and )?(?:otras(?: veces)?|other times|a veces|sometimes)\b', plain):
            alternates = True
            items[-1]['alternates'] = True
        own = [_where(plain[bounds[k]:bounds[k + 1]], track) for k in range(len(found))]
        if not (sequence or alternates):                       # "subvira y sobrevira en la entrada": for both
            for k in range(len(own) - 2, -1, -1):
                if not any(own[k][f] for f in _EMPTY):
                    own[k] = dict(own[k + 1])
        for k, (name, _m) in enumerate(found):
            if k == 0:
                where = _merge(lead_in, own[0])
            else:                    # the lead-in fills only what this symptom does not say itself; never a
                where = {f: own[k][f] or (shared[f] if not (f == 'phases' and (sequence or alternates))  # phase
                                          else own[k][f]) for f in _EMPTY}                          # across a sequence
            ph = (['exit'] if name == 'traction' else ['entry'] if name == 'braking_instability'
                  else [] if name in ('kerbs', 'slow_response') else where['phases'])
            last = items[-1] if items else None
            # "el morro no entra, se me abre la trazada en el vértice": one remark said twice, not two
            if last and k == 0 and last['symptom'] == name and not sequence and not alternates \
                    and (not last['corners'] or not where['corners'] or last['corners'] == where['corners']) \
                    and (not last['speed'] or not where['speed'] or last['speed'] == where['speed']) \
                    and last['conditions'] == where['conditions']:
                last.update(_merge(last, dict(where, phases=ph)))
                continue
            item = dict(where, symptom=name, phases=sorted(set(ph)), text=clause[:160])
            if sequence:
                prev = items[-1] if items and (k or 'order' in items[-1]) else None
                item['order'] = (prev.get('order', 1) + 1) if prev else 1
            if alternates and (k or len(found) > 1 or items and items[-1].get('alternates')):
                item['alternates'] = True
            items.append(item)
    return _review({'items': items, 'positives': positives}, questions)


def _review(parsed, base_questions=()):
    """Contradictions and the questions still open (with the remark each one is about), recomputed after every
    answer. ENG-V2/CTX: understeer AND oversteer in the same place and situation contradict each other (one
    change would undo the other): the engineer asks. Different phase, corner, named place or declared
    condition, a stated sequence or "a veces... otras" are two real behaviours, kept with their context."""
    items, positives = parsed['items'], parsed['positives']
    questions = [q for q in base_questions if not q.startswith('contradiction:')]
    for it in items:
        it.pop('conflict', None)
    live = [i for i in items if not i.get('dominated')]
    under = [i for i in live if i['symptom'] == 'understeer']
    over = [i for i in live if i['symptom'] in ('oversteer', 'instability')]
    for u in under:
        for o in over:
            if 'order' in u or 'order' in o or (u.get('alternates') and o.get('alternates')):
                continue
            if u.get('conditions', []) != o.get('conditions', []):
                continue
            if u.get('speed') and o.get('speed') and u['speed'] != o['speed']:      # slow vs fast corners
                continue
            if u['corners'] and o['corners'] and not set(u['corners']) & set(o['corners']):
                continue
            if _place_keys(u) and _place_keys(o) and not _place_keys(u) & _place_keys(o):
                continue
            shared = set(u['phases']) & set(o['phases'])
            # same sentence and NO phase for either ("subvira y sobrevira"); one without a phase is asked for it
            if shared or (u['text'] == o['text'] and not u['phases'] and not o['phases']):
                u['conflict'] = o['conflict'] = True
                questions.append('contradiction:' + (sorted(shared)[0] if shared else 'any'))
    first_conflict = next((n for n, i in enumerate(items) if i.get('conflict')), None)
    asks = [{'code': q, 'item': first_conflict if q.startswith('contradiction:') else None} for q in questions]
    for n, item in enumerate(items):
        if item.get('conflict') or item.get('dominated'):
            continue
        code = None
        if item['symptom'] in ('understeer', 'oversteer') and not item['phases']:
            code = f"phase:{item['symptom']}"
        if item['symptom'] == 'low_confidence' and not item['phases']:
            code = 'confidence_where'
        if code:
            questions.append(code)
            asks.append({'code': code, 'item': n})
        for p in item.get('places', ()):
            if p['status'] in ('ambiguous', 'other_circuit'):
                questions.append(f"place:{p['said']}")
                asks.append({'code': f"place:{p['said']}", 'item': n})
    alt = [n for n, i in enumerate(items) if i.get('alternates') and not i.get('dominated')]
    bare = [n for n in alt if not (items[n].get('conditions') or items[n]['corners'] or items[n].get('places'))]
    if len(alt) > 1 and bare:                                  # "a veces... otras": when does THIS one happen?
        code = f"alternates:{items[bare[0]]['symptom']}"
        questions.append(code)
        asks.append({'code': code, 'item': bare[0]})
    if not items and not positives and 'kerbs_how' not in questions:
        questions.append('nothing')
        asks.append({'code': 'nothing', 'item': None})
    seen, out = set(), []
    for a in asks:
        if a['code'] not in seen:
            seen.add(a['code'])
            out.append(a)
    return dict(parsed, questions=list(dict.fromkeys(questions)), asks=out)


ANSWERABLE = ('phase:', 'contradiction:', 'place:', 'alternates', 'confidence_where')


def answer(parsed, ask, reply, track=None):
    """ENG-CTX: a SHORT answer to one open question ("en el vértice", "solo con neumáticos fríos", "en C3",
    "domina el subviraje") completes the remark that question is about; the driver's description is never
    rewritten. Returns a new parsed dict; the answer is kept on the remark (`answers`) and in
    parsed['answers'] (provenance: the driver's answer, SUBJECTIVE like the description). ValueError when
    the question is not open or the answer adds nothing it can use."""
    import copy
    reply = (reply or '').strip()[:300]
    if ask not in parsed.get('asks', ()) or not ask['code'].startswith(ANSWERABLE) or not reply:
        raise ValueError('Not an open question')
    out = copy.deepcopy(parsed)
    items, text = out['items'], _plain(reply)
    where = _where(text, track)
    if ask['code'].startswith('contradiction:'):
        said = [n for n, rx in _SYMPTOMS if n in ('understeer', 'oversteer') and re.search(rx, text)]
        if len(said) != 1:
            raise ValueError('Say which one dominates')
        for it in items:
            if not it.get('conflict'):
                continue
            if (it['symptom'] == 'understeer') != (said[0] == 'understeer'):
                it['dominated'] = True                 # kept (the driver said it) but not acted on
            else:
                it.update(_merge({**_EMPTY, **{k: it.get(k, v) for k, v in _EMPTY.items()}}, where))
                it.setdefault('answers', []).append({'code': ask['code'], 'text': reply})
    else:
        target = ask['item']
        if target is None or not any(where[f] for f in _EMPTY):
            raise ValueError('Nothing usable in the answer')
        it = items[target]
        if ask['code'].startswith('place:'):
            said = ask['code'][6:]
            resolved = [p for p in where['places'] if p['status'] == 'resolved']
            if resolved:              # "la curva de Mulsanne": the open place is replaced, not added to
                it['places'] = [p for p in it.get('places', []) if p['said'] != said]
            where = dict(where, places=resolved)
        it.update(_merge({**_EMPTY, **{k: it.get(k, v) for k, v in _EMPTY.items()}}, where))
        it.setdefault('answers', []).append({'code': ask['code'], 'text': reply})
    out['answers'] = out.get('answers', []) + [{'code': ask['code'], 'item': ask['item'], 'text': reply}]
    return _review(out, [q for q in out['questions'] if q == 'kerbs_how'])


def codes(item):
    """Setup-option symptom codes of one remark ([] when it supports no setup change)."""
    s, ph = item['symptom'], item['phases']
    if s in ('understeer', 'oversteer'):
        return [f'{s}_{p}' for p in ph]
    if s == 'instability':
        return [f'oversteer_{p}' for p in ph] or ['oversteer_mid']
    return {'braking_instability': ['oversteer_entry'], 'traction': ['traction_exit'],
            'slow_response': ['slow_response'], 'kerbs': ['kerbs']}.get(s, [])


def feedback_entries(items):
    """Remarks the telemetry can check, in the coach's feedback format (aligned with `items`; None = not checkable)."""
    out = []
    for it in items:
        s = it['symptom']
        sym = 'oversteer' if s == 'instability' else s
        if sym not in coach.FEEDBACK_SYMPTOMS:
            out.append(None)
            continue
        phase = it['phases'][0] if sym in ('understeer', 'oversteer') and len(it['phases']) == 1 else 'any'
        # ENG-CTX: the driver's 'C3' is the driver's own label, the coach's C<n> is the n-th corner its detector found on the
        # reference lap: no verified correspondence, so the telemetry is checked over every detected corner.
        out.append({'symptom': sym, 'phase': phase, 'corners': []})
    return out


def relate(result, items):
    """Per item: coach relation (agrees / contradicts / not_seen / no_data) in `result`, or None."""
    entries = feedback_entries(items)
    checkable = [e for e in entries if e]
    if not result or not checkable:
        return [None] * len(items)
    relations, _ = coach.relate_feedback(result, checkable)
    by_entry = {repr(coach.validate_feedback([r['entry']])[0]): r for r in relations}
    return [by_entry.get(repr(coach.validate_feedback([e])[0])) if e else None for e in entries]


def _params(setup, key, axle):
    out = [p for p in setup.parameters if p.key.casefold() == key.casefold()
           and (axle is None or p.section.startswith('FRONT' if axle == 'F' else 'REAR'))
           and not any(w in p.annotation.casefold() for w in coach.NOT_ADJUSTABLE)]
    return out


def _same_change(change, key, section, direction):
    return change.get('key') == key and change.get('direction') == direction and (
        change.get('section') == section or not change.get('axle_paired'))


def _past(s, current=None):
    """One earlier test as the proposal shows it (ENG-V2: what was really applied, objective, conditions)."""
    r = s['result']
    from stintoryx.engineering.trial_context import applicability, similarity, stored
    trial = stored(r)
    legs = trial.get('legs')
    reference = (legs.get('A') or legs.get('B')) if isinstance(legs, dict) else None
    mismatch = applicability(reference, current)
    previous_goal, current_goal = s.get('objective'), (current or {}).get('objective')
    if previous_goal and current_goal and previous_goal != current_goal:
        mismatch.append('objective')
    return {'date': s['created'][:10], 'verdict': r['verdict'], 'decision': r['decision'],
            'attributed': _attributed(s) if not mismatch else None, 'revalidate': mismatch,
            'grade': trial.get('grade'), 'similarity': similarity(reference, current),
            'applied': r.get('applied'), 'objective': s.get('objective'), 'conditions': s.get('conditions') or '',
            'track': (s.get('context') or ['', '', ''])[2]}


def counts_as_worse(previous):
    """A 'worse' verdict counts against a change only when the driver applied it (a test not applied, or
    not reported as applied before ENG-V2, keeps its verdict visible but proves nothing about the change)."""
    return previous['verdict'] == 'worse' and previous.get('applied') != 'none' and not previous.get('revalidate')


def propose(items, setup, profile, evidence=None, prefs=None, history=(), relations=None, elsewhere=(), current=None):
    """Setup options for every remark, ranked; each carries why, risk, conflicts and past tests here.

    A remark the telemetry contradicts proposes nothing (same gate as the coach). Previous tests come
    from this driver/car/track only; their verdict is the driver's own judgement. `elsewhere` (same driver
    and car, OTHER circuits) is shown for information only: another circuit never ranks an option down.
    """
    if setup is None:
        return []
    prefs, relations = prefs or {}, relations or [None] * len(items)
    keeps = {p['area'] for p in (prefs.get('positives') or [])}
    done = [s for s in history if s.get('result')]
    other = [s for s in elsewhere if s.get('result')]
    out = []
    for i, item in enumerate(items):
        rel = relations[i]
        if item.get('dominated'):            # ENG-CTX: the driver said the other symptom dominates
            continue
        for code in codes(item):
            fast = item['speed'] == 'high'
            for rank, (key, axle, direction, risk) in enumerate(OPTIONS.get(code, ())):
                params = _params(setup, key, axle)
                if not params:
                    continue
                p = params[0]
                o = {'item': i, 'code': code, 'key': p.key, 'section': p.section, 'raw': p.raw,
                     'annotation': p.annotation, 'direction': direction, 'risk': risk,
                     'axle_paired': len(params) > 1, 'blocked': None, 'notes': []}
                o['conflicts'] = coach.conflicts(profile, direction, risk)
                if rel and rel['status'] == 'contradicts':
                    o['blocked'] = 'feedback_contradicts'
                if any(risk in _KEEPS.get(a, ()) for a in keeps):
                    o['notes'].append('keeps_risk')
                if direction == 'stiffer' and (prefs.get('kerbs') == 'high' or prefs.get('stiffness') == 'soft'):
                    o['notes'].append('track_prefers_soft')
                if direction == 'softer' and prefs.get('stiffness') == 'stiff':
                    o['notes'].append('track_prefers_stiff')
                o['mapping'] = coach.parameter_mapping(o, setup.car, evidence or {})
                o['previous'] = [_past(s, current) for s in done
                                 if any(_same_change(c, p.key, p.section, direction) for c in s.get('changes', []))]
                o['elsewhere'] = [_past(s) for s in other
                                  if any(_same_change(c, p.key, p.section, direction) for c in s.get('changes', []))]
                if item.get('conflict'):              # V2-QA: not selectable until the driver says which one
                    o['blocked'] = o['blocked'] or 'contradiction'
                aero_off = (key in coach._AERO) != fast if item['speed'] else False
                worse = any(counts_as_worse(x) for x in o['previous'])
                o['_rank'] = (bool(o['blocked']), bool(o['conflicts']) or bool(o['notes']), worse, aero_off, rank)
                out.append(o)
    out.sort(key=lambda o: (o['item'], o['_rank']))
    for o in out:
        o.pop('_rank')
    return out


def _attributed(session):
    """Measured verdict ('better'/'worse') ATTRIBUTABLE to this session's only change, else None."""
    r = session.get('result') or {}
    m = r.get('measured') or {}
    from stintoryx.engineering.trial_context import stored
    grade = stored(r).get('grade')
    return (m.get('measure') or {}).get('verdict') if (m.get('attributable') and len(session.get('changes') or ()) == 1
            and grade in (None, 'aba_replicated', 'controlled_ab_signal')) else None


def tier(option, relation):
    """'blocked', 'exploratory' (reversible test, no specific physical evidence) or 'backed': the symptom is
    MEASURED on this very file (exact values) AND this same change, tested alone here, gave an attributable
    measured improvement. The driver's verdict or an AI hypothesis never upgrade an option."""
    if option['blocked']:
        return 'blocked'
    measured = relation is not None and relation.get('status') == 'agrees'
    attributed = {p.get('attributed') for p in option.get('previous', ())}
    # ENGINEER-V4: an attributable 'worse' of the same change here disputes it: never backed (the tests stay shown)
    proven = 'better' in attributed and 'worse' not in attributed
    return 'backed' if measured and proven else 'exploratory'


def _balance(option):
    """Changes that move the car's balance (they interfere with each other when tested together)."""
    return option['code'].startswith(('understeer_', 'oversteer_', 'traction_'))


def package(options):
    """Coordinated changes: the best unblocked option of each remark, never the same setting twice and (ENG-SYM)
    at most ONE balance change: two balance changes tested together cannot be told apart, so the other remarks'
    balance options stay unticked with note 'interferes' (the driver may still tick them). A remark whose
    option is backed by evidence goes first."""
    chosen, keys, balance = [], set(), False
    backed = {o['item'] for o in options if o.get('tier') == 'backed' and not o['blocked']}
    for i in sorted({o['item'] for o in options}, key=lambda i: (i not in backed, i)):
        mine = [o for o in options if o['item'] == i and not o['blocked'] and (o['key'], o['section']) not in keys]
        mine.sort(key=lambda o: o.get('tier') != 'backed')        # specific evidence first (stable otherwise)
        if balance:
            for o in mine:
                if _balance(o) and 'interferes' not in o['notes']:
                    o['notes'].append('interferes')
            mine = [o for o in mine if not _balance(o)]
        if mine:
            worse = lambda o: any(counts_as_worse(p) for p in o.get('previous', ()))
            best = next((o for o in mine if not o['conflicts'] and not o['notes'] and not worse(o)),
                        next((o for o in mine if not worse(o)), mine[0]))
            chosen.append(best)
            keys.add((best['key'], best['section']))
            balance = balance or _balance(best)
    return sorted(chosen, key=lambda o: o['item'])


def plan(changes, items, objective):
    """Short test: laps, what to feel/check per remark, risks to watch, how to conclude."""
    if not changes:
        raise ValueError('No change to test')
    if len({(c['key'], c['section']) for c in changes}) != len(changes):
        raise ValueError('Same setting twice')
    return {'laps': TEST_LAPS if objective != 'qualifying' else coach.MIN_REPEAT_LAPS,
            'package': len(changes) > 1,
            'checks': [{'code': c['code'], 'corners': items[c['item']]['corners'] if c['item'] < len(items) else []}
                       for c in changes],
            'watch': sorted({c['risk'] for c in changes}), 'objective': objective}


# -- the driver's session log ----------------------------------------------------------------------
def _empty():
    return {'version': 1, 'sessions': [], 'track_prefs': {}}


def _check(data):
    if (not isinstance(data, dict) or data.get('version') != 1 or not isinstance(data.get('sessions'), list)
            or not isinstance(data.get('track_prefs'), dict)
            or any(not isinstance(s, dict) or not isinstance(s.get('id'), str) for s in data['sessions'])):
        raise ValueError('Invalid session log')


def load_log(path=SESSIONS_PATH):
    """(log, error code or None); a damaged file is reported and left untouched."""
    import json
    path = Path(path)
    if not path.exists():
        return _empty(), None
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
        _check(data)
        return data, None
    except (OSError, ValueError):
        return _empty(), 'log_unreadable'


def _update(path, change):
    from stintoryx.core.json_store import update_json

    def guarded(data):
        if data:
            _check(data)
        else:
            data.update(_empty())
        change(data)
    update_json(Path(path), guarded)


def context(driver, setup):
    """(driver, car, track) that keeps memories apart; the track as the .svm states or the driver confirmed."""
    return ((driver or '').strip()[:60], setup.car if setup else '', setup.track_identity[0] if setup else '')


def _same(a, b):
    """Same (driver, car, track) memory; the track compares by circuit identity ('Lemans' = 'Le Mans').
    Stored contexts are never rewritten: old records simply match their circuit's other spellings."""
    a, b = list(a), list(b)
    if len(a) == 3 and len(b) == 3:
        return _same(a[:2], b[:2]) and circuit_key(a[2] or '') == circuit_key(b[2] or '')
    return all((x or '').casefold() == (y or '').casefold() for x, y in zip(a, b))


def _texts(value, keys):
    return isinstance(value, dict) and all(isinstance(value.get(k), str) for k in keys)


def _list_of(value, check):
    return isinstance(value, list) and all(check(x) for x in value)


def readable(s):
    """Can the memory read this record (older formats included)? Every field it uses is checked, nested ones too;
    a record that fails stays in the file, untouched, and is simply not read."""
    ctx, result, ai_ = s.get('context'), s.get('result'), s.get('ai')
    return (isinstance(ctx, (list, tuple)) and len(ctx) == 3 and all(x is None or isinstance(x, str) for x in ctx)
            and isinstance(s.get('created'), str) and s.get('objective') in OBJECTIVES
            and _list_of(s.get('changes'), lambda c: _texts(c, ('key', 'section', 'direction')))
            and (ai_ is None or _list_of(ai_, lambda a: isinstance(a, dict)
                                         and (a.get('hypothesis') is None or isinstance(a['hypothesis'], dict))))
            and (not result or (isinstance(result, dict) and result.get('verdict') in VERDICTS
                                and result.get('decision') in DECISIONS
                                and result.get('applied') in (None, *APPLIED)
                                and (result.get('measured') is None or isinstance(result['measured'], dict)))))


def usable(s):
    """Readable and complete enough to be continued: shown as the pending test, closed or given an analysis."""
    test = s.get('plan')
    return (readable(s) and _texts(s.get('setup'), ('name', 'digest'))
            and isinstance(test, dict) and type(test.get('laps')) is int and isinstance(test.get('package'), bool)
            and _list_of(test.get('checks'), lambda c: isinstance(c, dict) and isinstance(c.get('code'), str)
                         and _list_of(c.get('corners'), lambda x: isinstance(x, str)))
            and _list_of(test.get('watch'), lambda w: isinstance(w, str))
            and all(_texts(c, ('raw', 'annotation')) for c in s['changes'])
            and (s.get('sensations') is None or isinstance(s['sensations'], str))
            and (s.get('answers') is None or _list_of(s['answers'], lambda a: isinstance(a, dict))))


def history(log, ctx, demo=False):
    """This driver's sessions with this car on this track, newest first.

    Demonstration sessions (`demo`: test mode, or records the owner confirmed were never driven) are kept in
    the same log for traceability but form a separate memory: never mixed with the real one, both ways.
    """
    return sorted((s for s in log['sessions'] if readable(s) and _same(s['context'], ctx) and bool(s.get('demo')) == demo),
                  key=lambda s: s.get('created', ''), reverse=True)


def history_elsewhere(log, ctx, demo=False):
    """ENG-V2: this driver's tests with this car on OTHER circuits (same demo/real separation), newest first."""
    return sorted((s for s in log['sessions'] if readable(s) and bool(s.get('demo')) == demo
                   and _same(s['context'][:2], ctx[:2]) and circuit_key(s['context'][2] or '') != circuit_key(ctx[2] or '')),
                  key=lambda s: s.get('created', ''), reverse=True)


def track_key(ctx, demo=False):
    return ('demo|' if demo else '') + f'{_plain(ctx[0])}|{circuit_key(ctx[2])}'


def track_prefs(log, ctx, demo=False):
    """Track preferences of this driver/circuit; keys written before circuit aliases (ENG-A) still count."""
    prefs, mine = log['track_prefs'], track_key(ctx, demo)
    head, _, circuit = mine.rpartition('|')
    out = {}

    def valid(value):                     # AUDIT-FIX-02: anything else in the file is kept there, never used
        allowed = {'kerbs': KERBS, 'stiffness': STIFFNESS}
        return {k: v for k, v in value.items() if v in allowed.get(k, ())} if isinstance(value, dict) else {}
    for key, value in prefs.items():      # older spellings of the same circuit first, the current key last
        h, _, c = key.rpartition('|')
        if key != mine and h == head and circuit_key(c) == circuit:
            out.update(valid(value))
    out.update(valid(prefs.get(mine)))
    return out


def save_prefs(ctx, path=SESSIONS_PATH, demo=False, **prefs):
    if any(k not in ('kerbs', 'stiffness') for k in prefs) or prefs.get('kerbs', 'low') not in KERBS \
            or prefs.get('stiffness', 'soft') not in STIFFNESS:
        raise ValueError('Invalid track preference')
    _update(path, lambda d: d['track_prefs'].setdefault(track_key(ctx, demo), {}).update(prefs))


def _clip(text, n):
    return str(text or '').strip()[:n]


def save_plan(ctx, setup, objective, conditions, sensations, parsed, changes, test, path=SESSIONS_PATH,
              reference=None, demo=False, session_id=None, race=None):
    """Store a planned test (status 'planned'); returns the session record.

    `reference`: recording_context() of the compatible recording the test is measured against (or None: the
    test is judged by the driver only). Its setup `link` level is stored with it, never upgraded.
    `demo`: test-mode session (separate memory, see history()). `session_id`: the HOST id already bound to an
    AI interpretation of these sensations (so that interpretation is kept with this very test). `race`
    (ENGINEER-V2): the race note this test was prepared from (stintoryx.engineering.engineer_cycle.race_note: provenance and
    hypotheses only; the setup of that race stays unknown).
    """
    if reference is not None and reference.get('telemetry') != 'compatible':
        raise ValueError('Reference recording is not compatible telemetry for this setup')
    if objective not in OBJECTIVES or setup is None or not changes:
        raise ValueError('Incomplete plan')
    if session_id is not None and not re.fullmatch(r'[0-9a-f]{12}', session_id):
        raise ValueError('Invalid session id')
    now = datetime.now(timezone.utc).isoformat()
    keep = ('code', 'item', 'key', 'section', 'raw', 'annotation', 'direction', 'risk', 'axle_paired', 'conflicts')
    record = {'id': session_id or uuid.uuid4().hex[:12], 'created': now, 'updated': now, 'context': list(ctx),
              'setup': {'name': setup.name[:200], 'digest': setup.digest}, 'objective': objective,
              'conditions': _clip(conditions, 300), 'sensations': _clip(sensations, 2000),
              'items': parsed['items'][:20], 'positives': parsed['positives'][:20],
              'answers': (parsed.get('answers') or [])[:20],          # ENG-CTX: the driver's short answers
              'answers_superseded': (parsed.get('answers_superseded') or [])[:20],   # ...and the corrected ones
              'changes': [dict({k: c[k] for k in keep}, tier=c.get('tier', 'exploratory'),
                               target=(c.get('mapping') or {}).get('target_raw'),
                               expected=(c.get('mapping') or {}).get('expected'),
                               mapping=(c.get('mapping') or {}).get('status', 'unverified')) for c in changes],
              'plan': test, 'status': 'planned', 'result': None,
              'reference': None if reference is None else {k: reference.get(k) for k in (
                  'file', 'sha', 'circuit', 'layout', 'session_type', 'recorded_at', 'diffs', 'telemetry', 'link',
                  'trial_context')}}
    if demo:
        record['demo'] = True
    if isinstance(race, dict):
        record['race'] = {k: race.get(k) for k in ('file', 'session', 'track', 'car', 'setup')}
        record['race']['hypotheses'] = [h.get('key') for h in race.get('hypotheses') or () if isinstance(h, dict)][:10]

    def change(data):
        if any(s['id'] == record['id'] for s in data['sessions']):
            raise ValueError('Session id already used')
        data['sessions'].append(record)
        del data['sessions'][:-MAX_SESSIONS]
    _update(path, change)
    return record


def _check_binding(binding, record):
    """An analysis belongs only to the driver, car, circuit and Base .svm (SHA-256) of its own session."""
    driver, car, track = record['context']
    circuit = binding.get('circuit') or ''
    mode = binding.get('_mode')
    if mode is not None and mode != ('demo' if record.get('demo') else 'real'):
        raise ValueError('Attachment bound to another mode')
    if (binding.get('setup_sha256') != record['setup']['digest']
            or (binding.get('driver_identity') or '').casefold() != (driver or 'driver').casefold()
            or (binding.get('car_metadata') or '').casefold() != (car or '').casefold()
            or not (circuit_key(circuit) == circuit_key(track or '') or (circuit == 'unknown' and not track))):
        raise ValueError('Attachment bound to another setup')


def attach_ai(session_id, attachment, path=SESSIONS_PATH):
    """AI-ENG-HOST-01: keep an offline-AI attachment with its planned session (HYPOTHESIS; never a result)."""
    from stintoryx.engineering.race_ai_engineer import guard
    guard(attachment)
    if not isinstance(attachment, dict) or attachment.get('binding', {}).get('host_session_id') != session_id:
        raise ValueError('Attachment bound to another session')

    def change(data):
        record = next((s for s in data['sessions'] if s['id'] == session_id), None)
        if record is None or record.get('result') or not usable(record):
            raise ValueError('Unknown or closed session')
        _check_binding(dict(attachment['binding'], _mode=attachment.get('mode')), record)
        entry = {k: v for k, v in attachment.items() if k != 'cycle'}
        record['ai'] = (record.get('ai') or [])[-4:] + [entry]
        if attachment.get('cycle') is not None:
            record['ai_cycle'] = attachment['cycle']      # the adapter's full private cycle, latest only
        record['updated'] = datetime.now(timezone.utc).isoformat()
    _update(path, change)


def change_text(c):
    target = f" -> #{c['target']}" + (f" ({c['expected']})" if c.get('expected') else '') if c.get('target') is not None else ''
    return f"{c['section']}/{c['key']}: {c['raw']} «{c['annotation']}» {c['direction']}{target}"


APPLIED = ('all', 'partial', 'none')


def record_result(session_id, verdict, decision, notes, path=SESSIONS_PATH, journal_path=None, measured=None,
                  applied=None):
    """Close a planned test with the driver's verdict and decision; also appended to the trial journal.

    `measured`: evaluate() of the test run against the plan's reference (kept beside the driver's verdict,
    never replacing it). `applied` (ENG-V2): what the driver says was really applied (all / partial / none;
    None = not reported, as every record before ENG-V2): DECLARED, the measured check stays in `measured`.
    """
    from stintoryx.setups.race_engineer import JOURNAL_PATH, _append_trial
    if verdict not in VERDICTS or decision not in DECISIONS or len(notes or '') > 1000 \
            or applied not in (None, *APPLIED):
        raise ValueError('Invalid result')
    log, error = load_log(path)
    if error:
        raise ValueError(error)
    record = next((s for s in log['sessions'] if s['id'] == session_id), None)
    if record is None or record.get('result') or not usable(record):
        raise ValueError('Unknown or closed session')
    now = datetime.now(timezone.utc).isoformat()
    result = {'verdict': verdict, 'decision': decision, 'notes': _clip(notes, 1000), 'time': now,
              'measured': measured if isinstance(measured, dict) else None, 'applied': applied}
    from stintoryx.engineering.trial_context import record as contextual_record
    result['trial_context'] = contextual_record(result['measured'], (record.get('reference') or {}).get('trial_context'),
                                                record['changes'], applied)
    if result['trial_context']['confounders'] and (result['measured'] or {}).get('attributable'):
        result['measured'] = dict(result['measured'], attributable=False)
    row = {'time': now, 'base': record['setup']['name'], 'base_hash': record['setup']['digest'], 'candidate_hash': '',
           'change': '; '.join(change_text(c) for c in record['changes'])[:1000],
           'symptom': (record['sensations'] or '—')[:1000],
           'result': f"{verdict}: {result['notes']}".strip(': ')[:1000], 'decision': decision,
           'verdict': verdict, 'notes': result['notes'],          # AUDIT-FIX-02: exact fields beside the joined text
           'kind': 'guided', 'session_id': session_id, 'subjective': True,
           'base_track': record['context'][2], 'package': len(record['changes']) > 1,
           'evidence': {'reference': record.get('reference'), 'measured': result['measured'],
                        'ai': record.get('ai') or [], 'tiers': [c.get('tier') for c in record['changes']],
                        'applied': applied, 'conditions': record.get('conditions') or '',
                        'trial_context': result['trial_context']}}
    if record.get('demo'):
        row['demo'] = True                      # kept for traceability, never read as real history
    stored = _append_trial(row, Path(journal_path) if journal_path else JOURNAL_PATH)
    if stored is not row:                       # retry after a save that failed halfway: one truth in both files
        result = _journaled(stored, result)

    def change(data):
        for s in data['sessions']:
            if s['id'] == session_id:
                s.update(result=result, status='done', updated=now)
    _update(path, change)
    return dict(record, result=result, status='done')


def _journaled(row, attempt):
    """The result the journal already holds for this session (a retry after a save that failed halfway). Rows
    since AUDIT-FIX-02 keep each field exactly; older ones only the joined text, read back as well as it allows.
    A retry that says something else is kept beside it as `conflict`: never applied, never dropped."""
    evidence = row.get('evidence') or {}
    if isinstance(row.get('verdict'), str) and isinstance(row.get('notes'), str):
        verdict, notes = row['verdict'], row['notes']
    else:
        verdict, _, notes = row['result'].partition(': ')
    saved = dict(attempt, verdict=verdict, decision=row['decision'], notes=notes, time=row['time'],
                 measured=evidence.get('measured'), applied=evidence.get('applied'))
    saved['trial_context'] = evidence.get('trial_context')
    said = {k: attempt[k] for k in ('verdict', 'decision', 'notes', 'applied', 'measured')}
    if any(saved[k] != v for k, v in said.items()):
        saved['conflict'] = said
    return saved


def strategy(objective, profile, past, prefs=None):
    """What to do in this session, from the objective, the profile and the tests already done here."""
    done = [s for s in past if s.get('result')]
    pending = [s for s in past if not s.get('result')]
    return {'objective': objective, 'priorities': list(profile.get('priorities', ())),
            'prefs': dict(prefs or {}), 'pending': pending[:1], 'last': done[:3],
            'avoid': [c for s in done if counts_as_worse(s['result']) for c in s['changes']][:4],
            'kept': [c for s in done if s['result']['decision'] in ('keep', 'evolve')
                     and s['result']['verdict'] in ('better', 'mixed') for c in s['changes']][:4]}


# -- ING-02: which recording may count as evidence for this setup ------------------------------------
# Two separate questions (ING-02 closure): are a recording's measurements about this car on this circuit
# (telemetry), and how does its recorded setup relate to this .svm (link)? Neither proves a file was loaded.
# Setting names are shared by every LMU car, so name coverage proves nothing about the car; the car model
# is the recording's setup space (min/max ranges) seen in recordings that started with a .svm of the same
# VehicleClassSetting, and the declared class is a cross-check. Nothing here guesses from file names.
def _tokens(text):
    return {t for t in re.split(r'[^a-z0-9]+', _plain(text)) if t}


def class_matches(recording_class, svm_car):
    """Declared class of the recording vs the .svm class string: True / False / None (nothing to compare)."""
    rec, svm = _tokens(recording_class), _tokens(svm_car)
    if not rec or not svm:
        return None
    return any(s.startswith(r) or r.startswith(s) for r in rec for s in svm if len(r) >= 3 and len(s) >= 3)


def setup_evidence(setup, setups, sessions):
    """{'spaces', 'circuits'} measured from recordings that started with one of the driver's .svm files.

    spaces: car models (setup ranges) of recordings run with a .svm of this VehicleClassSetting.
    circuits: the circuit most often run with the .svm files of this track (folder or TrackName); the
    folder name alone is not evidence ('Lemans' is recorded as 'Circuit de la Sarthe').
    """
    from collections import Counter
    from stintoryx.setups import race_setup_memory as mem
    car = [s for s in setups if s.car.casefold() == setup.car.casefold()] or [setup]
    track = setup.track_identity[0]
    here = [s for s in setups if track and circuit_key(s.track_identity[0]) == circuit_key(track)] or [setup]
    spaces, circuits = set(), Counter()
    for session in sessions:
        cs = getattr(session, 'car_setup', None) or {}
        if not cs.get('values'):
            continue
        ran = {s.digest for s in {*car, *here} if len(mem.compare(cs, s)['core']) <= mem.PROBABLE_MAX}
        if ran & {s.digest for s in car}:
            spaces.add(cs['space'])
        if ran & {s.digest for s in here}:
            circuits[(session.circuit_id, session.track_layout)] += 1
    top = max(circuits.values(), default=0)
    return {'spaces': spaces, 'circuits': {c for c, n in circuits.items() if n == top}}


def recording_context(session, setup, evidence=None, correction=None):
    """What a recording (catalog session) can and cannot say about this setup -> two separate axes.

    telemetry (are its MEASUREMENTS about this car on this circuit?): compatible | other_circuit |
    incompatible | unknown | none. Only `compatible` measurements are shown as evidence.
    link (how its recorded setup relates to this .svm): exact_values (every recorded value equals the
    file's; it still does not prove that this very file was loaded) | near_values (<= PROBABLE_MAX
    differences: a HYPOTHESIS) | declared (the driver linked it) | different | unknown. Only exact_values
    lets the measurements speak for the file's values in a proposal.
    """
    from stintoryx.setups import race_setup_memory as mem
    from stintoryx.engineering.trial_context import snapshot
    if session is None or setup is None:
        return {'telemetry': 'none', 'link': 'unknown', 'checks': []}
    evidence = evidence or {'spaces': set(), 'circuits': set()}
    cs = getattr(session, 'car_setup', None) or {}
    checks = []
    cls = class_matches(session.car_class, setup.car)
    checks.append(('class', 'unknown' if cls is None else 'ok' if cls else 'mismatch'))
    spaces = evidence['spaces']
    model = 'unknown' if not cs.get('values') or not spaces else 'ok' if cs['space'] in spaces else 'mismatch'
    checks.append(('model', model))
    link, diffs = 'unknown', None
    if cs.get('values'):
        diffs = len(mem.compare(cs, setup)['core'])
        link = ('exact_values' if diffs == 0 else
                'declared' if correction and correction.get('svm_sha') == setup.digest else
                'near_values' if diffs <= mem.PROBABLE_MAX else 'different')
    checks.append(('setup', link))
    # Circuit: the recording's circuit_id is what LMU MEASURED; the .svm's track is only DECLARED (inside the
    # file, confirmed by the driver or the folder it sits in). ENG-A: the declared circuit decides; where the
    # same .svm was run elsewhere is never used to replace it (one file may be run on several circuits).
    track, source = setup.track_identity
    same = None
    if track:
        verdicts = {same_circuit(track, name) for name in (session.circuit_id, session.track_layout) if name}
        same = True if True in verdicts else False if False in verdicts else None
    if same is True:
        circuit = 'ok'
    elif same is False:
        circuit = 'mismatch'
    elif not track:
        # Nothing declared: where these files were usually run is an inference, never a declaration.
        circuit = 'inferred' if (session.circuit_id, session.track_layout) in evidence['circuits'] else 'undeclared'
    elif _tokens(track) & (_tokens(session.circuit_id) | _tokens(session.track_layout)):
        circuit = 'ok'                  # unknown spelling, but the same words (e.g. 'Bahrain' / 'Bahrain ...')
    elif source in ('internal', 'user'):
        circuit = 'mismatch'
    else:
        circuit = 'unverified'          # an unknown folder name: not evidence either way
    checks.append(('circuit', circuit))
    if cls is False or model == 'mismatch':
        telemetry = 'incompatible'
    elif circuit == 'mismatch':
        telemetry = 'other_circuit'
    elif model == 'ok' and circuit == 'ok':
        telemetry = 'compatible'
    else:
        telemetry = 'unknown'           # no CarSetup, or car model/circuit not checkable: never evidence
    return {'telemetry': telemetry, 'link': link, 'checks': checks, 'diffs': diffs, 'file': session.file_name,
            'sha': session.file_sha256, 'circuit': session.circuit_id, 'layout': session.track_layout,
            'session_type': session.session_type, 'car_class': session.car_class,
            'date': session.session_date, 'recorded_at': recorded_at(session), 'space': cs.get('space'),
            'declared_track': track, 'declared_by': source, 'trial_context': snapshot(session)}


def recorded_at(session):
    """UTC start the recording declares in its own metadata (LMU 'RecordingTime'), or None. File names and
    catalog dates are not used: a renamed file would reorder the runs."""
    stamp = (getattr(session, 'raw_metadata', None) or {}).get('RecordingTime')
    try:
        return datetime.strptime(stamp, '%Y-%m-%dT%H_%M_%SZ').replace(tzinfo=timezone.utc).isoformat()
    except (TypeError, ValueError):
        return None


def chronology(reference, run):
    """'verified' (run started after the reference) | 'reversed' | 'unknown' (missing or equal stamps)."""
    a, b = recorded_at(reference), recorded_at(run)
    if a is None or b is None or a == b:
        return 'unknown'
    return 'verified' if b > a else 'reversed'


def lap_times(session):
    """Verified LMU lap times of a catalog session (the same laps the development guide measures)."""
    return [lap.recorded_lap_time_s for lap in session.laps if lap.comparable and lap.recorded_lap_time_s]


def _planned(change):
    name = change['key'].casefold()
    name = name[:-7] if name.endswith('setting') else name
    wheel = change['section'] if change['section'] in ('FRONTLEFT', 'FRONTRIGHT', 'REARLEFT', 'REARRIGHT') else None
    return wheel, name


def evaluate(reference, run, changes, objective):
    """The test run against its reference recording: CALCULATED from MEASURED lap times and CarSetup.

    Same car model and circuit/layout are required (measured identities); then the lap-time verdict uses
    the development guide's rule (noise = the runs' own spread, >= NOISE_FLOOR_S) and the recorded CarSetup
    says which planned changes were really applied and what else changed.
    """
    from stintoryx.setups import race_setup_development as dev
    from stintoryx.setups.race_setup_memory import ident
    from stintoryx.engineering.trial_context import snapshot
    if reference is None or run is None:
        return {'status': 'not_available', 'reason': 'no_recordings'}
    ref_cs, run_cs = reference.car_setup or {}, run.car_setup or {}
    if run.file_sha256 == reference.file_sha256:
        return {'status': 'not_available', 'reason': 'same_recording'}
    if (run.circuit_id, run.track_layout) != (reference.circuit_id, reference.track_layout):
        return {'status': 'not_available', 'reason': 'other_circuit'}
    if not ref_cs.get('values') or not run_cs.get('values') or ref_cs['space'] != run_cs['space']:
        return {'status': 'not_available', 'reason': 'other_car'}
    rows = dev.changes(ref_cs, run_cs)
    planned = {_planned(c): c for c in changes}

    def matches(row):
        for key in row['keys']:
            wheel, name = ident(key)
            for (p_wheel, p_name), c in planned.items():
                same_axle = p_wheel is None or wheel is None or wheel[:4] == p_wheel[:4]
                if p_name == name and (wheel == p_wheel or (c.get('axle_paired') and same_axle)):
                    return c
        return None
    def on_target(_row, c):
        # every key the planned change covers (both wheels of a paired axle) moved, and with a known target index
        # each one carries exactly that index (another value, the opposite direction or one side only is not it)
        p_wheel, p_name = _planned(c)
        keys = []
        for key in ref_cs['values']:
            wheel, name = ident(key)
            same_axle = p_wheel is None or wheel is None or wheel[:4] == p_wheel[:4]
            if key in run_cs['values'] and p_name == name and (wheel == p_wheel or (c.get('axle_paired') and same_axle)):
                keys.append(key)
        return bool(keys) and all(run_cs['values'][k][0] != ref_cs['values'][k][0] and
                                  (c.get('target') is None or run_cs['values'][k][0] == c['target']) for k in keys)
    applied = {id(c) for c, r in ((matches(r), r) for r in rows) if c is not None and on_target(r, c)}
    off = {id(c) for c, r in ((matches(r), r) for r in rows) if c is not None and not on_target(r, c)}
    unplanned = [f"{r['key']}: {r['old']} -> {r['new']}" for r in rows if matches(r) is None]
    missing = [f"{c['key']} [{c['section']}]" + ((f" ≠ #{c['target']}" if c.get('target') is not None else ' (partial)')
                                                  if id(c) in off else '')
               for c in changes if id(c) not in applied]
    measure = dev.measure(lap_times(reference), lap_times(run), 'qualifying' if objective == 'qualifying' else 'race')
    order = chronology(reference, run)
    # The lap-time difference is always reported (descriptive); it is only ATTRIBUTED to the planned change
    # when the run demonstrably came after the reference and carried exactly the planned changes.
    blocks = [r for r, bad in (('chronology_' + order, order != 'verified'), ('changes_not_applied', bool(missing)),
                               ('other_changes', bool(unplanned)),
                               ('not_measured', measure['verdict'] == 'not_measured')) if bad]
    return {'status': 'measured', 'reason': None, 'measure': measure, 'chronology': order,
            'attributable': not blocks and measure['verdict'] in ('better', 'worse'), 'blocks': blocks,
            'applied': len(applied), 'missing': missing, 'unplanned': unplanned[:8],
            'caveats': sorted(set(dev._caveats(reference, run))),
            'trial_legs': {'A': snapshot(reference), 'B': snapshot(run)},
            'reference': {'file': reference.file_name, 'recorded_at': recorded_at(reference)},
            'run': {'file': run.file_name, 'sha': run.file_sha256, 'recorded_at': recorded_at(run)}}

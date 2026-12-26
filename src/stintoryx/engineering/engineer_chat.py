"""ENGINEER-AI-01: the Engineer's conversation (no Qt).

Every turn is answered first by the existing deterministic engine (stintoryx.engineering.engineer_cycle over the Guided session's
facts, the Competition bar's lines and the Guided session's own sensation reader).
ENGINEER-AI-02: a local Ollama model, only when the driver opted in (config/engineer_ai.json), then answers in
structured claims. It may ask for more read-only topics the engine already built (selective retrieval), and every
claim must cite the facts that hold it; a claim with a value, setting, label, outcome, action or certainty its
sources do not hold is rejected. Nothing here writes a setup, a session or a file, except the opt-in settings.

Context: a conversation belongs to one driver, mode (DEMO/REAL) and Base; when any of them changes it starts again.
"""
from __future__ import annotations

from stintoryx.core.paths import USER_DIR
import ipaddress
import json
import re
from pathlib import Path
from urllib.parse import urlparse

from stintoryx.core.json_store import write_json

from stintoryx.engineering import engineer_cycle as cycle
from stintoryx.engineering import engineer_v4 as v4
from stintoryx.engineering import race_engineer_session as ses

MAX_TURNS = 12
_FOLLOW = re.compile(r'^(?:y|e|and|vale|ok|entonces|pues|so)\b|\b(?:eso|esto|ello|lo anterior|that|this|it)\b')
_WHY = re.compile(r'por que|porque|de donde|como lo sabes|fuente|procedencia|\bwhy\b|how do you know|source')
EXTRA = (('hypotheses', r'hipotesis|que estamos (?:probando|investigando)|que investigamos|hypothes'),
         ('coach_goals', r'objetivo|progreso|he mejorado|mejorad[oa]|evolucion|goal|progress|improved'),
         ('coach_drills', r'ejercicio|que entreno|entrenar|practicar|drill|what should i practi[cs]e'),
         ('coach_session', r'frenad|frenas|punto de frenada|aceler|vuelvo al gas|\bgas\b|traccion|velocidad minima|'
                           r'constancia|consistencia|sector|zona|\bz\d+\b|vueltas? rapidas|braking|throttle|'
                           r'consistency|minimum speed|fast laps'),
         ('coach', r'entrenador|entrenamiento|entreno|mi ritmo|coach|training|my pace'),
         ('proposals', r'propuesta|propones|que (?:cambio|pruebo|toco|ajusto)|proposal|what should i (?:change|try)'),
         ('strategy', r'estrateg|combustible|gasolina|parada|\bpit\b|stint|autonomia|consumo|fuel|strategy|\bstops?\b'),
         ('results', r'resultado|(?:frente|respecto|contra) al plan|plan frente|como (?:me )?(?:fue|salio) la carrera|'
                     r'que paso en la carrera|result|plan against|against the plan|how did the race go'))


def identity(f):
    """Whose conversation this is: driver, mode and Base (name, car, circuit)."""
    s = f.get('setup') or {}
    key = ((f.get('driver') or '').strip().casefold(), bool(f.get('demo')), s.get('name'), s.get('car'), s.get('track'))
    return (*key, s['digest']) if s.get('digest') else key


def _raw(kind, text, data=None):
    """A line written by another engine; `data` = its structured evidence (stintoryx.engineering.engineer_evidence), if any."""
    return dict({'kind': kind, 'key': 'raw', 'text': text}, **({'data': list(data)} if data else {}))


def _extra(item):
    """An extra line given as text, or as {'text', 'data'} by the Competition bar."""
    return _raw('text', item['text'], item.get('data')) if isinstance(item, dict) else _raw('text', item)


_ORD = (('1', r'\b(?:primer[ao]?|1a|1º|first|#?1)\b'), ('2', r'\b(?:segund[ao]|2a|2º|second|#?2)\b'),
        ('3', r'\b(?:tercer[ao]?|3a|3º|third|#?3)\b'), ('-1', r'\b(?:ultim[ao]|last)\b'))
_ZONE = re.compile(r'\bz(\d{1,2})\b')
_THAT_ZONE = re.compile(r'\b(?:esa|esta|la misma) zona\b|\bthat zone\b')


class Conversation:
    def __init__(self):
        self.turns, self.who, self.hypotheses = [], None, []

    def note_hypotheses(self, items):
        """Hypotheses and proposed tests worth following across turns: [{'text', 'sources' (texts), 'origin'}]
        (engine lines labelled HYPOTHESIS, or model claims that passed verification). Never a fact."""
        for h in items:
            if h['text'] not in (x['text'] for x in self.hypotheses):
                self.hypotheses.append({'text': h['text'], 'sources': list(h.get('sources') or ()),
                                        'origin': h.get('origin', 'engine')})
        self.hypotheses = self.hypotheses[-10:]

    def _ordinal(self, plain):
        for k, rx in _ORD:
            if re.search(rx, plain):
                n = int(k)
                return n - 1 if n > 0 else n
        return None

    def ask(self, question, f, extra=None):
        """{'intents', 'page', 'lines', 'words' (sensations to carry to Guided session, or None), 'notice'}."""
        extra = extra or {}
        question = (question or '').strip()[:300]
        notice = None
        who = identity(f)
        if self.who is not None and who != self.who:
            notice = 'context_changed'                 # another driver, mode or Base: nothing earlier carries over
            self.turns, self.hypotheses = [], []
        self.who = who
        plain = ses._plain(question)
        intents = self._intents(plain, f)
        previous = next((t for t in reversed(self.turns) if t['intents'] != ['provenance']), None)   # the topic
        follow = previous is not None and len(plain.split()) <= 12 and (_FOLLOW.search(plain) or _WHY.search(plain)) \
            and intents in ([], ['why'], ['unknown'])
        correcting = ses.has_correction(question)
        question_words = question
        if correcting:
            prior_words = next((turn['words'] for turn in reversed(self.turns) if turn['words']), None)
            if prior_words:
                intents = ['behaviour']
                question_words = prior_words.rstrip() + '\n' + question
                if len(question_words) > ses.MAX_SENSATION_CHARS:
                    intents = ['correction_context']
            else:
                intents = ['correction_context']
            follow = False
            self.hypotheses = []
        lines, page, words = [], None, None
        report = goals = None
        if notice:
            lines.append(cycle._line('na', 'context_changed'))
        ordinal = self._ordinal(plain) if self.hypotheses else None
        if ordinal is not None and (_WHY.search(plain) or 'hypotheses' in intents or len(plain.split()) <= 6) \
                and -len(self.hypotheses) <= ordinal < len(self.hypotheses):
            h = self.hypotheses[ordinal]                 # "¿por qué la segunda?": that hypothesis and what holds it
            lines.append(cycle._line('hypothesis', 'hyp_one', text=h['text'], origin=h['origin']))
            lines += [_raw('text', s) for s in h['sources']] or [cycle._line('na', 'hyp_no_source')]
            lines.append(cycle._line('na', 'hyp_check'))
            return self._keep(question, ['hypothesis_why'], 'session', lines, None, notice)
        zone = _ZONE.search(plain)
        if zone is None and _THAT_ZONE.search(plain) and previous is not None:
            zone = next((m for l in previous['lines'] for m in [_ZONE.search(ses._plain(l.get('text') or ''))] if m),
                        None)
        if zone is not None and 'coach_session' not in intents:
            intents = ['coach_session'] + [i for i in intents if i not in ('unknown', 'why')][:2]
        if follow and _WHY.search(plain):
            lines += provenance(previous['lines'])
            page, intents = previous['page'], ['provenance']
        elif follow:
            intents = previous['intents']
        if intents == ['go']:
            a = cycle.answer(question, f)
            return self._keep(question, ['go'], a['page'], lines + a['lines'], None, notice)
        for name in intents:
            if name == 'provenance':
                continue
            if name == 'behaviour':
                said = (previous['words'] or previous['question']) if follow else question_words
                parsed = ses.parse_sensations(said, (f.get('setup') or {}).get('track'))
                items = [i for i in parsed['items'] if not i.get('dominated')]
                if parsed.get('correction_pending'):
                    lines.append(cycle._line('na', 'correction_pending'))
                else:
                    lines += [cycle._line('subjective', 'heard', symptom=i['symptom'], phases=i['phases'], speed=i['speed'],
                                          declared_axle=i.get('declared_axle')) for i in items]
                    if not items and any(i.get('corrections') for i in parsed['items']):
                        lines.append(cycle._line('subjective', 'correction_withdrawn'))
                    lines.append(cycle._line('na', 'to_session' if f.get('setup') else 'to_session_no_base'))
                words, page = said, page or 'session'
            elif name == 'correction_context':
                lines.append(cycle._line('na', 'correction_context'))
            elif name in ('strategy', 'results'):
                got = extra.get(name) or []
                lines += [_extra(t) for t in got] or [cycle._line('na', f'no_{name}')]
                page = page or 'competition'
            elif name == 'proposals':
                lines += topic_lines(f)['proposals']
                page = page or 'session'
            elif name == 'coach':
                lines += coach_lines(f)
                page = page or 'coach'
            elif name in ('coach_session', 'coach_drills', 'coach_goals'):
                got = coach_lines(f, name.split('_', 1)[1])
                if zone is not None and name == 'coach_session':
                    tag = f'Z{zone.group(1)} '
                    got = [l for l in got if l['key'] != 'raw' or tag in l['text']] if any(
                        tag in l.get('text', '') for l in got) else got + [cycle._line('na', 'zone_not_found',
                                                                                        zone=tag.strip())]
                lines += got
                page = page or 'coach'
            elif name == 'hypotheses':
                lines += [cycle._line('hypothesis', 'hyp_list', n=k + 1, text=h['text'], origin=h['origin'])
                          for k, h in enumerate(self.hypotheses)] or [cycle._line('na', 'hyp_none')]
                page = page or 'session'
            elif name == 'test_report':
                got = v4.intake(question, (f.get('setup') or {}).get('track'))['reports']
                lines += [cycle._line('subjective', 'v4_report', said=r['said'], areas=r['areas'], text=r['text'])
                          for r in got]
                pending = (f.get('pending') or {}).get('id')
                feel = v4.report_feel(got)
                report = {'feel': feel, 'reports': got, 'pending': pending}
                lines.append(cycle._line('na', 'v4_report_fill' if pending and feel else
                                         'v4_report_areas' if pending else 'v4_report_no_test'))
                page = page or 'session'
            elif name == 'goals':
                got = v4.intake(question)
                goals = {'goals': got['goals'], 'areas': got['areas'],
                         **({'area_speed': got['area_speed']} if got.get('area_speed') else {})}
                lines.append(cycle._line('subjective', 'v4_goals', goals=got['goals'], areas=got['areas']))
                page = page or 'session'
            elif name in ('knowledge', 'diagnosis', 'test_plan', 'dossier'):
                lines += v4_lines(f, name)
                page = page or 'session'
            elif name == 'unknown':
                lines.append(cycle._line('na', 'clarify'))
            else:
                a = cycle.answer({'why': 'por que', 'next': 'que hago', 'missing': 'que falta', 'candidate': 'candidato',
                                  'last': 'ultima prueba', 'race': 'carrera', 'memory': 'memoria',
                                  'evidence': 'telemetria'}[name], f)
                lines += [l for l in a['lines'] if l not in lines]
                page = page or a['page']
        return self._keep(question, intents, page, lines, words, notice, report, goals)

    @staticmethod
    def _intents(plain, f):
        if not plain:
            return ['unknown']
        name, _page = cycle.intent(plain)
        if name == 'go':
            return ['go']
        got = v4.intake(plain)
        found = (['test_report'] if got['reports'] else []) + (['goals'] if got['goals'] or got['areas'] else [])
        found += [n for n, rx in v4.ASK if re.search(rx, plain)]
        if found:
            if got['sensations']['items'] and 'test_report' not in found:
                found.append('behaviour')
            return found[:3]
        if got['sensations']['items']:
            found.append('behaviour')
        found += [n for n, rx in EXTRA if re.search(rx, plain)]
        found += [n for n, rx in cycle.INTENTS if re.search(rx, plain) and n not in found]
        if ('results' in found or 'strategy' in found) and 'race' in found:
            found.remove('race')                        # "la estrategia / el resultado de la carrera": not the race note
        if 'behaviour' in found and 'why' in found:
            found.remove('why')                         # "¿por qué subvira?": a remark to diagnose, not a proposal
        if _PARAMS.search(plain) and 'proposals' not in found:
            found.append('proposals')                   # a setting named: what Guided session proposes for it
        if any(n.startswith('coach_') for n in found) and 'coach' in found:
            found.remove('coach')                       # the specific coach topic, not its summary
        if 'coach_goals' in found and 'last' in found:
            found.remove('last')
        return found[:3] or ['unknown']

    def _keep(self, question, intents, page, lines, words, notice, report=None, goals=None):
        turn = {'question': question, 'intents': intents, 'page': page, 'lines': lines, 'words': words,
                'notice': notice, 'report': report, 'goals': goals}
        self.turns = (self.turns + [turn])[-MAX_TURNS:]
        return turn


def v4_lines(f, topic):
    """ENGINEER-V4: the lines the V4 panel published for this topic, only for the same driver, mode and Base (the
    snapshot of another context is never read); else NOT AVAILABLE with where to build it."""
    snap = v4.snapshot()
    who = identity(f)
    if snap is None or tuple(snap.get('identity') or ()) != who:
        return [cycle._line('na', 'v4_none')]
    if topic == 'test_plan' and snap.get('pending') != (f.get('pending') or {}).get('id'):
        return [cycle._line('na', 'v4_no_test_plan')]       # the card shown belongs to another (or no) plan
    got = (snap.get('topics') or {}).get(topic) or []
    return [_raw(kind, text) for kind, text in got] or [cycle._line('na', f'v4_no_{topic}')]


_SOURCE = {'measured': 'src_measured', 'calculated': 'src_calculated', 'subjective': 'src_subjective',
           'hypothesis': 'src_hypothesis', 'na': 'src_na', 'text': 'src_text'}
_GUIDANCE = ('context_changed', 'go', 'to_session', 'to_session_no_base', 'clarify', 'hyp_check',
             'correction_context', 'correction_pending', 'v4_report_fill', 'v4_report_areas', 'v4_report_no_test')


def provenance(lines):
    """Where each line of an answer comes from, by its label; one line per label present."""
    kinds = list(dict.fromkeys(l['kind'] for l in lines if l.get('key') not in _GUIDANCE))
    return [cycle._line('calculated', _SOURCE.get(k, 'src_na')) for k in kinds] or [cycle._line('na', 'no_previous')]


# -- read-only queries: every topic the engine can answer, as labelled lines ----------------------------------------
TOPICS = ('next', 'missing', 'last', 'memory', 'candidate', 'race', 'evidence', 'proposals', 'strategy', 'results',
          'coach', 'coach_session', 'coach_drills', 'coach_goals')
_ASK = {'next': 'que hago', 'missing': 'que falta', 'candidate': 'candidato', 'last': 'ultima prueba',
        'race': 'carrera', 'memory': 'memoria', 'evidence': 'telemetria'}


def topic_lines(f, extra=None):
    """{topic: [line]} built only by the existing engine: the Guided session's facts and proposals and the
    Competition bar's lines. The model gets one of these only when it asks for it (selective retrieval)."""
    extra = extra or {}
    out = {t: cycle.answer(q, f)['lines'] for t, q in _ASK.items()}
    out['proposals'] = [cycle._line('rule' if p['tier'] == 'backed' else 'na' if p['tier'] == 'blocked'
                                    else 'hypothesis', 'proposal', param=p['key'], section=p['section'],
                                    direction=p['direction'], symptom=p['symptom'], tier=p['tier'])
                        for p in f.get('proposals') or ()] \
        or [cycle._line('na', 'no_proposals')]
    for name in ('strategy', 'results'):
        out[name] = [_extra(t) for t in extra.get(name) or ()] or [cycle._line('na', f'no_{name}')]
    out['coach'] = coach_lines(f)
    for part in ('session', 'drills', 'goals'):
        out[f'coach_{part}'] = coach_lines(f, part)
    return out


def coach_lines(f, part=None):
    """PERFORMANCE-COACH-01: the coach's published conclusions, only for the Base's circuit; they inform the
    conversation and are never fed into proposals (the car is an LMU entry, not confirmed to be the Base's).
    ENGINEER-AI-03: `part` = 'session' (its opportunities: braking, throttle, minimum speed, sectors, consistency),
    'drills' or 'goals' (progress and conclusions); each line keeps the label the coach gave it."""
    from stintoryx.driving import performance_coach as pc
    from stintoryx.core.race_identity import canonical_circuit
    snap = pc.snapshot()
    if snap is None or not (snap['lines'] if part is None else snap.get(part)):
        return [cycle._line('na', f'no_coach_{part}' if part else 'no_coach')]
    track = (f.get('setup') or {}).get('track')
    mine = canonical_circuit(track or '')
    if mine is None or mine not in (canonical_circuit(snap['identity'].get('layout') or ''),
                                    canonical_circuit(snap['identity'].get('circuit') or '')):
        return [cycle._line('na', 'coach_other', layout=snap['identity'].get('layout') or '—')]
    head = [cycle._line('calculated', 'coach_head', car=snap['identity']['car'], layout=snap['identity']['layout'])]
    if part is None:
        return head + [_raw('text', t) for t in snap['lines']]
    return head + [_raw(x[0], x[1], x[2] if len(x) > 2 else None) for x in snap[part]]


def identity_line(f):
    s = f.get('setup') or {}
    return cycle._line('measured' if s else 'na', 'identity', driver=f.get('driver') or '—', demo=bool(f.get('demo')),
                       base=s.get('name') or '—', car=s.get('car') or '—', track=s.get('track') or '—')


# -- the local model: opt-in for the Engineer, Ollama on this computer only ---------------------------------------
SETTINGS_PATH = USER_DIR / 'config' / 'engineer_ai.json'
SETTINGS_KIND = 'nexo.engineer_ai'


# ENGINEER-AI-03: inference costs. num_ctx bounds the model's context (RAM/VRAM); keep_alive '0' unloads it after
# every answer (frees VRAM, costs a reload next time); the facts budget keeps the prompt within num_ctx.
DEFAULTS = {'num_ctx': 4096, 'keep_alive': '5m'}
FACTS_BUDGET, HISTORY_CHARS = 6000, 400


def load_settings(path=SETTINGS_PATH):
    """{'enabled', 'model', 'num_ctx', 'keep_alive'}; absent or unreadable = off (an unreadable file is never
    overwritten silently)."""
    off = dict(DEFAULTS, enabled=False, model='')
    try:
        d = json.loads(Path(path).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return dict(off, error=None)
    except (OSError, ValueError, UnicodeError):
        return dict(off, error='unreadable')
    if not isinstance(d, dict) or d.get('kind') != SETTINGS_KIND or not isinstance(d.get('model'), str) \
            or not isinstance(d.get('enabled'), bool):
        return dict(off, error='foreign')
    ctx = d.get('num_ctx', DEFAULTS['num_ctx'])
    keep = d.get('keep_alive', DEFAULTS['keep_alive'])
    return {'enabled': d['enabled'], 'model': d['model'][:120], 'error': None,
            'num_ctx': ctx if type(ctx) is int and 1024 <= ctx <= 32768 else DEFAULTS['num_ctx'],
            'keep_alive': keep if isinstance(keep, str) and re.fullmatch(r'0|\d{1,3}[smh]', keep) else DEFAULTS['keep_alive']}


def save_settings(enabled, model, path=SETTINGS_PATH, **costs):
    """Only from the driver's own click; reversible (Desactivar, or delete the file). `costs`: num_ctx, keep_alive
    (kept from the file when not given)."""
    s = load_settings(path)
    if s['error']:
        raise ValueError('unreadable')
    data = {'kind': SETTINGS_KIND, 'version': 1, 'enabled': bool(enabled), 'model': (model or '')[:120],
            'num_ctx': costs.get('num_ctx', s['num_ctx']), 'keep_alive': costs.get('keep_alive', s['keep_alive'])}
    write_json(Path(path), data)


def _ollama(config):
    from stintoryx.ai.config_service import AIConfigService
    c = dict((config or AIConfigService()).get_provider_config('ollama'))
    host = urlparse(c.get('base_url') or 'http://127.0.0.1:11434').hostname or ''
    try:
        local = host == 'localhost' or ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = False
    return c, local


def server(config=None):
    """An OllamaProvider for listing models (no model needed), or None when the server is not on this computer."""
    if not MODEL_AVAILABLE:
        return None
    c, local = _ollama(config)
    if not local:
        return None
    from stintoryx.ai.providers.ollama_provider import OllamaProvider
    return OllamaProvider(c)


def local_provider(config=None, settings_path=SETTINGS_PATH):
    """(provider, None) or (None, why): 'disabled' | 'no_model' | 'not_local' | 'unreadable' | 'foreign'.
    The Engineer's own opt-in (config/engineer_ai.json) chooses the model; the server address is the HOST Ollama
    entry of ai_providers.json, accepted only on loopback. No cloud provider is ever used here."""
    if not MODEL_AVAILABLE:
        return None, 'disabled'
    s = load_settings(settings_path)
    if s['error']:
        return None, s['error']
    if not s['enabled']:
        return None, 'disabled'
    if not s['model']:
        return None, 'no_model'
    c, local = _ollama(config)
    if not local:
        return None, 'not_local'
    from stintoryx.ai.providers.ollama_provider import OllamaProvider
    p = OllamaProvider(dict(c, model=s['model']))
    p.costs = {'num_ctx': s['num_ctx'], 'keep_alive': s['keep_alive']}
    return p, None


from stintoryx.engineering import engineer_evidence as _ev  # noqa: E402  (the structured part of the claim contract)

MAX_CLAIMS, MAX_OUTPUT_TOKENS = 6, 1500
KINDS = ('measured', 'calculated', 'subjective', 'rule', 'hypothesis', 'test', 'missing')
SCHEMA = {'type': 'object', 'properties': {
    'queries': {'type': 'array', 'items': {'type': 'string', 'enum': list(TOPICS)}},
    'claims': {'type': 'array', 'maxItems': MAX_CLAIMS,
               'items': {'type': 'object', 'required': ['kind', 'text', 'sources'], 'properties': {
        'kind': {'type': 'string', 'enum': list(KINDS)}, 'text': {'type': 'string'},
        'assert': _ev.ASSERT_SCHEMA,
        'sources': {'type': 'array', 'items': {'type': 'string'}}}}}}}

try:
    from stintoryx.engineering._engineer_model_prompts import SYSTEM
except ModuleNotFoundError as exc:
    if exc.name != 'stintoryx.engineering._engineer_model_prompts':
        raise
    SYSTEM = None

MODEL_AVAILABLE = SYSTEM is not None


def _facts_block(facts):
    return '\n'.join(f"[{x['id']}] {x['text']}" for x in facts)


def model_request(question, facts, history, language):
    """(system prompt, messages): earlier turns as plain text, then this question and its facts as a data block."""
    if SYSTEM is None:
        raise RuntimeError('The experimental local model is not included in this build.')
    msgs = []
    for q, a in history[-4:]:                       # bounded: long conversations do not grow the prompt
        msgs += [{'role': 'user', 'content': q[:HISTORY_CHARS]}, {'role': 'assistant', 'content': a[:HISTORY_CHARS]}]
    msgs.append({'role': 'user', 'content': f"{question}\n\n<HECHOS>\n{_facts_block(facts)}\n</HECHOS>"})
    return SYSTEM.get(language, SYSTEM['es-ES']).format(topics=', '.join(TOPICS)), msgs


# -- verification: every claim against the facts it cites ------------------------------------------------------
_NUM = re.compile(r'\d+(?:[.,]\d+)?')
_ENUM = re.compile(r'\(\d\)|\b(?:propuesta|prueba|opcion|opción|option|test|paso|step)\s+\d\b|^\s*\d[.)\-–]\s', re.I)
_LAP_COUNT = re.compile(r'\b\d{1,2}(?:\s*[-–a]\s*\d{1,2})?\s+(?:vueltas?|tandas?|laps?|runs?|stints?)\b', re.I)
_ACTION = re.compile(r'\b(?:he (?:aplicado|cambiado|modificado|guardado|ajustado)|lo he (?:aplicado|cambiado)|'
                     r'ya (?:esta|está) (?:aplicado|cambiado)|i (?:have )?(?:applied|changed|modified|saved|set)|'
                     r"i've (?:applied|changed|modified|saved|set))\b", re.I)
_CERTAIN = re.compile(r'\b(?:sin duda|seguro que|con certeza|esta demostrado|está demostrado|demostrado que|'
                      r'definitely|certainly|without doubt|it is proven|proven that|guaranteed|garantizado)\b', re.I)
# Setup parameters a model could name; one the cited facts (or the driver) did not mention is an invented parameter.
_PARAMS = re.compile(r'\b(?:ala|alerón|aleron|wing|muelles?|springs?|amortiguad\w*|dampers?|bump|rebound|'
                     r'barras? estabilizador\w*|estabilizadora|anti-?roll|arb|presi[oó]n(?:es)?|pressures?|ca[ií]da|camber|'
                     r'convergencia|toe|altura|ride height|reparto de frenada|brake bias|diferencial|diff|preload|'
                     r'precarga|\btc\b|abs|radiador|radiator|marchas|gear(?:ing|s)?)\b', re.I)
# Causes: Stintoryx never states one; a model may only offer one as a possibility, labelled hypothesis.
_CAUSE = re.compile(r'\b(?:se debi[oó] al?|se debe al?|debido al?|a causa de|por culpa de|causad\w* por|provoc\w*|'
                    r'because|caused by|due to|is the cause|es la causa|explica que|explains why)\b', re.I)
_TENTATIVE = re.compile(r'\b(?:podr[ií]\w*|puede|pueda|quiz[aá]s?|tal vez|posibl\w*|might|could|may|possibl\w*|perhaps)\b',
                        re.I)
# Concepts a claim may only use when its sources (or the driver's question) mention them (accent-free stems).
_FAMILIES = (('subvir', 'underste'), ('sobrevir', 'overste'), ('neumat', 'goma', 'tyre', 'tire'), ('desgast', 'wear'),
             ('temperat', 'temp '), ('frenad', 'freno', 'frena', 'brak'), ('tracci', 'tracti'), ('combustib', 'fuel'),
             ('energ',), ('aero', 'downforce'), ('piano', 'kerb'), ('lluvia', 'rain'), ('trafico', 'traffic'),
             ('rebufo', 'slipstream'), ('altura',), ('sostenid', 'sustain', 'consolidad', 'definitiv'))
# Opposite outcomes: a claim that states one while every cited fact states the other contradicts them.
# "mejor" alone is often "best" (tu mejor vuelta): only a verb or "ir/ser mejor" states an improvement.
_POLES = ((r'\bmejora\w*|\bmejoro\b|\b(?:ir|va|vas|vaya|iria|irias|ira|iras|es|seria|serias|estaria|'
           r'estarias|esta|estas|fue|fuiste|era|eras|salio|saliste|resulto)\s+mejor\b|\bimprov\w*|\b(?:is|was|be|go|goes|went|would be)\s+better\b',
           r'\bpeor\b|\bempeor\w*|\bworse\b'),
          (r'\bcoincide\w*|\bmatch\w*|\blleva los cambios', r'\bdifiere\w*|\bdiffer\w*|\bno lleva'))
_LABELS = {'measured': ('MEDIDO', 'MEASURED'), 'calculated': ('CALCULADO', 'CALCULATED'),
           'na': ('NO DISPONIBLE', 'NOT AVAILABLE')}
_MAY_CITE = {'measured': {'measured'}, 'calculated': {'calculated', 'measured'}, 'subjective': {'subjective'},
             'rule': {'rule'}, 'missing': {'na'}}


def _nums(text):
    return {float(n.replace(',', '.')) for n in _NUM.findall(text)}


def _params(text):
    return {m.lower() for m in _PARAMS.findall(text)}


def fact_kinds(fact):
    """The labels a fact carries: its own kind, plus those written in a Competition bar line."""
    out = {fact['kind']}
    out |= {k for k, words in _LABELS.items() if any(w in fact['text'] for w in words)}
    return out


def check_claim(claim, facts, question=''):
    """None when the claim holds, else why: kind | source | unsupported | label | number | parameter | action |
    certainty | causal | concept | contradiction | outcome | empty | too_long."""
    by_id = {x['id']: x for x in facts}
    text = str(claim.get('text') or '').strip()
    kind, ids = claim.get('kind'), claim.get('sources')
    if kind not in KINDS:
        return 'kind'
    if not text:
        return 'empty'
    if len(text) > 500:
        return 'too_long'
    if not isinstance(ids, list) or any(not isinstance(i, str) or i not in by_id for i in ids):
        return 'source'                              # a source Stintoryx never gave it
    cited = [by_id[i] for i in ids]
    if not cited and kind != 'missing':
        return 'unsupported'
    if _ACTION.search(text):
        return 'action'                              # first: an instruction obeyed is the reason, whatever else fails
    if kind in _MAY_CITE and kind != 'missing' and not any(fact_kinds(x) & _MAY_CITE[kind] for x in cited):
        return 'label'                               # e.g. a hypothesis or a feeling presented as measured
    context = ' '.join(x['text'] for x in facts if 'Contexto:' in x['text'][:40] or 'Context:' in x['text'][:40])
    support = ' '.join(x['text'] for x in cited) + ' ' + question + ' ' + context
    counted = _ENUM.sub(' ', _LAP_COUNT.sub(' ', text) if kind == 'test' else text)
    known = _nums(support)
    if kind != 'measured':                           # "de 0,5 a 0,1: 0,4 menos" is the cited values' own difference
        known |= {round(abs(a - b), 3) for a in known for b in known} | {round(a + b, 3) for a in known for b in known}
    if {round(n, 3) for n in _nums(counted)} - {round(n, 3) for n in known}:
        return 'number'
    if kind != 'missing' and _params(text) - _params(support):
        return 'parameter'
    if _CERTAIN.search(text):
        return 'certainty'
    if _CAUSE.search(text) and not (kind == 'hypothesis' and _TENTATIVE.search(text)) and not _CAUSE.search(support):
        return 'causal'                              # an unjustified conclusion, whatever its label
    plain, said = ses._plain(text) + ' ', ses._plain(support) + ' '
    if kind != 'missing' and any(any(c in plain for c in fam) and not any(c in said for c in fam) for fam in _FAMILIES):
        return 'concept'                             # what is absent may be named: "no tengo temperatura de neumáticos"
    plain_text, plain_support = re.sub(r'\b(?:si|if)\b[^,.;:]*', ' ', ses._plain(text)), ses._plain(support)
    for a, b in _POLES:
        for said, other in ((a, b), (b, a)):
            if re.search(said, plain_text) and re.search(other, plain_support) and not re.search(said, plain_support):
                return 'contradiction'
    poles = [p for pair in _POLES for p in pair]
    stated = any(re.search(p, plain_text) for p in poles)
    if stated and _params(text) and kind != 'rule' and not any('rule' in fact_kinds(x) for x in cited):
        return 'setup_effect'                        # a setting's effect is never taken as shown without a BACKED rule
    if stated and not any(re.search(p, plain_support) for p in poles):
        return 'outcome'                             # "you improved": only when a cited fact gives that outcome
    from stintoryx.engineering import engineer_evidence            # ENGINEER-AI-04: what it states against the structured evidence
    return engineer_evidence.check(claim, cited)


SEMANTIC = ('unit', 'swapped', 'direction', 'magnitude', 'not_time_loss', 'segment_scope', 'loss_value', 'temporal', 'not_reached',
            'assert_mismatch')


def review_claim(claim, facts, question=''):
    """{'why', 'correction'}: when a claim misstates structured evidence it cites, the correction is that evidence's
    own engine text (never a rewording by the model); any other failure has no correction (the claim is withheld)."""
    why = check_claim(claim, facts, question)
    correction = None
    if why in SEMANTIC:
        by_id = {x['id']: x for x in facts}
        correction = next(({'fact': i, 'kind': by_id[i]['kind'], 'text': by_id[i]['text']}
                           for i in claim.get('sources') or () if i in by_id and by_id[i].get('data')), None)
    return {'why': why, 'correction': correction}


_CHANNEL_ALIASES = {
    'Steering Pos': r'angulo (?:de|del) volante|posicion del volante|steering (?:pos|angle|position)',
    'G Force Long': r'aceleracion lateral|lateral (?:acceleration|g)',
    'G Force Lat': r'aceleracion longitudinal|longitudinal (?:acceleration|g)',
    'TyresTempCentre': r'temperatura (?:de |del |de los )?(?:neumatic|goma)\w*|tyres? temp\w*|tires? temp\w*',
    'Track Temperature': r'temperatura (?:de |del )?pista|track temp\w*',
    'Tyres Wear': r'desgaste de (?:los )?(?:neumatic|goma)\w*|(?:tyre|tire)s? wear',
    'Fuel Level': r'nivel de combustible|fuel (?:level|remaining)',
    'ABS': r'\babs\b', 'TC': r'\btc\b|control de traccion|traction control',
    'Wheel Slip': r'(?:deslizamiento|patinaje|bloqueo) (?:real |medido )?(?:de (?:la |las )?)?(?:ruedas?|neumaticos?)|'
                  r'wheel ?slip|wheel ?spin|wheel lock',
    'Suspension Travel': r'recorrido (?:de (?:la )?)?suspension|suspension travel',
    'Dynamic Ride Height': r'altura dinamica|dynamic ride height|(?:front|rear) ride height|altura (?:delantera|trasera)',
    'TyresPressure': r'presion (?:de|en) (?:los )?neumaticos?|(?:tyre|tire) pressure',
    'Wind Speed': r'velocidad del viento|wind speed',
    'Wind Heading': r'direccion del viento|wind (?:heading|direction)',
    'Path Lateral': r'posicion lateral|lateral (?:path|position)',
    'SurfaceTypes': r'tipo de superficie|surface type',
}
_ACKNOWLEDGE = re.compile(r'\b(?:contradic\w*|discrepan\w*|disagree\w*|inconsisten\w*|'
                          r'no coinciden|no concuerdan|do not agree|conflicting|does not match)\b')


def unavailable_channels(report):
    """Only channels validated for this recording may support observations in the conversation."""
    from stintoryx.engineering.race_engineer_coach import _EXTRA, _UNCREDITED
    report = report or {}
    status = report.get('channel_status') or {}
    unavailable = [name for name in _EXTRA if status.get(name) != 'ok']
    if not ((report.get('summary') or {}).get('g_channel_check') or {}).get('ok'):
        unavailable += ['G Force Long', 'G Force Lat']
    if not report.get('events_on_gps_clock') or not report.get('abs_available'):
        unavailable.append('ABS')
    contract = report.get('channel_contract') or {}
    unavailable.extend(name for name in _UNCREDITED if (contract.get(name) or {}).get('state') != 'validated')
    return tuple(dict.fromkeys(unavailable + ['Wheel Slip', 'Suspension Travel', 'Dynamic Ride Height']))


def _unavailable_claim(claim, names):
    missing = re.compile(r'\b(?:no (?:hay|se mide|esta disponible|disponible|sincronizado)|sin datos|ausente|'
                         r'not available|unavailable|missing|no data|not (?:measured|aligned))\b')
    plain = ses._plain(str(claim.get('text') or ''))
    for clause in re.split(r'[;!?\n]|(?<!\d)[,.]|[,.](?!\d)|\b(?:pero|but|aunque|however|y|and)\b', plain):
        if (claim.get('kind') == 'missing' and missing.search(clause)
                and not re.search(r'\d|\b(?:demuestra|confirma|prove[sd]?|confirms?|shows?|indica)\b', clause)):
            continue
        if any(re.search(r'\b' + re.escape(ses._plain(name)) + r'\b', clause)
               or (name in _CHANNEL_ALIASES and re.search(_CHANNEL_ALIASES[name], clause)) for name in names):
            return True
    return False


_PHASES = (
    r'\b(?:en (?:la )?entrada|(?:corner |on )entry|turn[- ]in)\b',
    r'\b(?:a mitad de curva|en (?:el )?apoyo|mid[- ]corner)\b',
    r'\b(?:en (?:la )?salida|(?:corner |on )exit|al (?:dar|abrir) gas)\b',
)


def _wrong_phase(claim, facts):
    if claim.get('kind') not in ('measured', 'calculated'):
        return False
    sources = claim.get('sources')
    if not isinstance(sources, list):
        return False
    cited = ' '.join(ses._plain(f['text']) for f in facts if f['id'] in sources)
    stated = ses._plain(str(claim.get('text') or ''))
    return any(re.search(phase, stated) and not re.search(phase, cited) for phase in _PHASES)


def verify(claims, facts, question='', *, unavailable=(), contradictions=()):
    """(accepted, rejected): rejected = [(claim, why)]; a rejected claim may carry its deterministic correction
    under claim['_correction'] (the cited engine fact)."""
    accepted, rejected = [], []
    for c in claims if isinstance(claims, list) else []:
        if not isinstance(c, dict):
            rejected.append((c, 'kind'))
            continue
        if _unavailable_claim(c, unavailable):
            rejected.append((c, 'unavailable_channel'))
            continue
        if _wrong_phase(c, facts):
            rejected.append((c, 'phase'))
            continue
        r = review_claim(c, facts, question)
        if r['why'] is None:
            accepted.append(c)
        else:
            rejected.append((dict(c, _correction=r['correction']) if r['correction'] else c, r['why']))
    if accepted and contradictions:
        addressed = {fid for c in accepted if c['kind'] in ('missing', 'subjective', 'hypothesis')
                     and _ACKNOWLEDGE.search(ses._plain(str(c['text'])))
                     and not re.search(r'\b(?:no hay|no existe|sin|no|without) (?:una? |any |a )?'
                                       r'(?:contradic\w*|discrepan\w*|inconsisten\w*|conflict\w*)\b',
                                       ses._plain(str(c['text'])))
                     for fid in c['sources']}
        if set(contradictions) - addressed:
            rejected.append(({}, 'contradiction_omitted'))
    return accepted, rejected


ABSTAIN_ON = ('action', 'source', 'setup_effect', 'unavailable_channel', 'contradiction_omitted', 'phase')
# Turns about the conversation itself (or a page to open): the engine answers them fully, a model call would only cost.
NO_MODEL = (['hypotheses'], ['hypothesis_why'], ['go'], ['provenance'], ['correction_context'])


def abstain(accepted, rejected):
    """Why the whole model answer is withheld (None: show what passed). A model that claims an action, cites a source
    Stintoryx never gave it, or takes a setting's effect as shown is not trusted for the rest of that answer either; nor is
    an answer where most claims failed."""
    whys = {w for _c, w in rejected}
    if whys & set(ABSTAIN_ON):
        return sorted(whys & set(ABSTAIN_ON))[0]
    if rejected and len(rejected) > len(accepted):
        return 'mostly_rejected'
    return None


def budget(facts, limit=FACTS_BUDGET):
    """Keep the facts within the prompt budget: the engine's answer first, then lookups in order. Returns
    (kept, dropped count)."""
    kept, used = [], 0
    for x in facts:
        size = len(x['text']) + 8
        if used + size > limit and kept:
            return kept, len(facts) - len(kept)
        kept.append(x)
        used += size
    return kept, 0


def model_job(provider, question, base, topics, history, language, progress=None, rounds=2, *,
              unavailable=(), contradictions=()):
    """A job for stintoryx.ui.widgets.race_ai_worker.AiWorker. `base`: [(kind, text)] the engine already answered; `topics`:
    {topic: [(kind, text)]} the model may ask for. Returns {'claims', 'rejected', 'facts', 'asked', 'model'} or
    {'error': ...}; `progress` (a list) gets the stage names as they happen."""
    from stintoryx.ai.contracts import AIMessage, AIRequest
    import time
    say = progress.append if progress is not None else (lambda _s: None)
    facts = [dict({'id': f'F{n}', 'kind': x[0], 'text': x[1]}, **({'data': x[2]} if len(x) > 2 and x[2] else {}))
             for n, x in enumerate(base, 1)]
    if unavailable:
        prefix = 'Canales no disponibles en esta grabación' if language == 'es-ES' else 'Unavailable channels in this recording'
        facts.append({'id': f'F{len(facts) + 1}', 'kind': 'na', 'text': prefix + ': ' + ', '.join(unavailable)})
    required = []
    for message in contradictions:
        fid = f'F{len(facts) + 1}'
        facts.append({'id': fid, 'kind': 'na', 'text': message})
        required.append(fid)
    asked = []
    costs = dict(DEFAULTS, **(getattr(provider, 'costs', None) or {}))
    stats = {'calls': 0, 'latency_s': 0.0, 'input_tokens': 0, 'output_tokens': 0, 'dropped': 0}

    def done(out):
        stats['latency_s'] = round(stats['latency_s'], 2)
        return dict(out, stats=dict(stats, facts=len(facts), chars=sum(len(x['text']) for x in facts)))

    def job(cancel, timeout_s):
        for attempt in range(rounds + 1):
            if cancel.is_set():
                return done({'error': 'cancelled'})
            say('thinking' if attempt == 0 else 'reading')
            system, msgs = model_request(question, facts, history, language)
            if unavailable or required:
                system += (' Never report an unavailable channel as observed. Acknowledge every active contradiction '
                           'in a claim citing its own fact before proposing a test. Withhold a prescription for it.')
            t0 = time.perf_counter()
            r = provider.generate(AIRequest(messages=[AIMessage(role=m['role'], content=m['content']) for m in msgs],
                                            system_prompt=system,
                                            metadata={'format': SCHEMA, 'keep_alive': costs['keep_alive'], 'think': False,
                                                      'options': {'temperature': 0, 'num_ctx': costs['num_ctx'],
                                                                  'num_predict': MAX_OUTPUT_TOKENS}}))
            stats['calls'] += 1
            stats['latency_s'] += time.perf_counter() - t0
            if getattr(r, 'usage', None) is not None:
                stats['input_tokens'] += r.usage.input_tokens or 0
                stats['output_tokens'] += r.usage.output_tokens or 0
            if r.finish_reason == 'error':
                return done({'error': 'provider', 'detail': r.text[:200], 'model': r.model})
            try:
                data = json.loads(r.text)
                assert isinstance(data, dict)
            except (ValueError, AssertionError):
                return done({'error': 'format', 'detail': r.text[:120], 'model': r.model})
            wanted = [t for t in data.get('queries') or () if t in topics and t not in asked][:3]
            if wanted and not data.get('claims') and attempt < rounds:
                for t in wanted:                     # read-only: lines the engine already built
                    asked.append(t)
                    new = [dict({'id': f'F{len(facts) + k + 1}', 'kind': y[0], 'text': y[1]},
                                **({'data': y[2]} if len(y) > 2 and y[2] else {}))
                           for k, y in enumerate(topics[t])]
                    kept, dropped = budget(facts + new)
                    stats['dropped'] += dropped
                    facts[:] = kept
                continue
            if cancel.is_set():
                return done({'error': 'cancelled'})
            say('checking')
            accepted, rejected = verify(data.get('claims'), facts, question, unavailable=unavailable,
                                        contradictions=required)
            why = abstain(accepted, rejected)
            return done({'claims': [] if why else accepted, 'rejected': rejected, 'facts': facts, 'asked': asked,
                         'model': r.model or '?', 'abstained': why,
                         'withheld': accepted if why else []})
        return done({'claims': [], 'rejected': [], 'facts': facts, 'asked': asked, 'model': '?', 'abstained': None,
                     'withheld': []})
    return job

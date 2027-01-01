"""Answers about the driver's own data, in the Engineer's conversation (no Qt, no model, no network, no game).

The Engineer's chat (engineer_chat) answers from the open session; what it does not know comes here: the History, best
laps, pace, progress, comparisons, fuel, races, strategy, setups tried, journal, training and diagnosis.

* History catalogue (data/race_catalog_index.json, read-only, cached by size + mtime) interpreted ONLY through
  driving.performance_coach (identities, sessions, stats, evolution, comparable, certifiable): the Coach's own rules.
* Races, Strategy V3 evidence and the Coach's reading of one recording run in the isolated read process
  (core.isolated_read.run_isolated: cancellable, with a deadline).
* Engineer, Engineer V4 and Coach: the snapshots their pages publish, with their own labels (never re-reasoned).
* Competition: strategy.competition.load + events_for (REAL and DEMO never mix). Live: LIVE_BLOCKED -> NOT AVAILABLE.

One answer = one identity (car entry | class | circuit | layout) and one session type at a time. A question that
names another identity switches the focus and says so; several matches -> a numbered choice. Every line carries
its class: MEASURED, CALCULATED, HYPOTHESIS, ASSUMPTION, NOT_AVAILABLE (CONTEXT / INFO for framing).

Its own memory (engineering.driver_memory: DECLARED preferences and notes, the temporary continuity of the last
conversation, per mode) is consulted, changed and deleted from the chat; what the modules keep (profile, style, goals,
Engineer memory and lessons, Journal) is read where it lives and edited there. A question about several modules answers
each one in its own identity, side by side, never combined.
"""
from __future__ import annotations

import json
import logging
import os
import re
import statistics as st
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from stintoryx.driving import performance_coach as pc
from stintoryx.engineering.driver_answers_texts import text as T, label, kind_name
from stintoryx.core.command_cancellation import checkpoint
from stintoryx.core.race_identity import CARS, _BRAND, plain, circuits_mentioned, canonical_circuit, cars_mentioned

logger = logging.getLogger(__name__)
MAX_INDEX_BYTES = 64 * 1024 * 1024
MAX_ROWS = 6
DATA_INTENTS = ('sessions', 'best', 'pace', 'progress', 'compare', 'fuel', 'races', 'strategy', 'inventory',
                'memory', 'journal', 'training', 'diagnose')
CATALOG_INTENTS = ('sessions', 'best', 'pace', 'progress', 'compare', 'fuel', 'inventory')
KINDS = ('Practice', 'Qualify', 'Race')

INTENTS = tuple((name, re.compile(rx)) for name, rx in (
    ('reset', r'\b(?:olvida|reinicia|borra|resetea)\w* (?:el |todo el )?contexto\b|\bnuevo tema\b|'
              r'\b(?:reset|forget|clear) (?:the )?context\b'),
    ('context', r'\b(?:que|cual es el|en que) contexto\b|\bcon que (?:estas|estamos|trabajas)\b|\bwhat context\b|'
                r'\bcurrent context\b'),
    ('help', r'\bque (?:puedes|sabes) (?:hacer|responder|contestar)\b|\bque te puedo preguntar\b|'
             r'\bayuda del asistente\b|\bwhat can (?:you|i) (?:do|ask|answer)\b|\bassistant help\b'),
    # ASSISTANT-CORE-03: the assistant's own memory, continuity, several modules at once, other domains
    # «recuérdame cuál fue mi mejor vuelta» is a question: only «recuerda que …», «apunta …» or a preference saves
    ('remember', r'^(?:por favor |oye |)(?:(?:recuerda(?:lo|me)?|remember) (?:que|that|me llamo|mi nombre es|'
                 r'mi piloto|soy|por defecto|my name is|my driver|i am|by default)\b|apunta(?:te)?\b|memoriza\b|'
                 r'guarda en (?:tu )?memoria\b|note that\b|keep in mind\b|acuerdate (?:de )?que\b|no olvides que\b|'
                 r'(?:please )?don\'t forget that\b)'),
    ('update_item', r'^(?:cambia|corrige|modifica|actualiza|change|update|edit|correct)\b.*'
                    r'\b(?:nota|recuerdo|note|memory|mi piloto|my driver)\b'),
    ('forget_item', r'^(?:por favor |)(?:olvida|olvidate de|borra|elimina|forget|delete|remove)\b'),
    ('recall', r'\bque (?:recuerdas|sabes de mi|tienes (?:guardado|apuntado)|has guardado|te he dicho)\b|'
               r'\bque te dije\b|\bmis recuerdos\b|\btus recuerdos\b|\btu memoria\b|\bwhat do you remember\b|'
               r'\bwhat do you know about me\b|\bwhat (?:have i|did i) told? you\b|\byour memory\b'),
    ('resume', r'\bde que (?:hablamos|hablabamos|estabamos hablando)\b|\bdonde lo dejamos\b|'
               r'\bultima conversacion\b|\bretoma\w*\b|\bwhere (?:did we leave|were we)\b|'
               r'\bwhat were we talking\b|\blast conversation\b|\bpick up where\b'),
    ('overview', r'\bque sabes (?:de|del|sobre)\b|\bresumen (?:de|del|sobre)\b|\btodo (?:sobre|lo de)\b|'
                 r'\bwhat do you know about\b|\boverview\b|\bsummary (?:of|for)\b'),
    ('live', r'\ben (?:directo|vivo)\b|\bmuro de boxes\b|\bpit ?wall\b|\blive (?:data|session|telemetry)\b'),
    # APP-INTEGRATION-02: the engines and stores behind the Engineer, the Journal and the Coach, read directly
    ('memory', r'\bque (?:setups?|cambios|reglajes|ajustes) (?:he |hemos )?probad\w*\b|\bpruebas de (?:setup|reglaje)\b|'
               r'\bsetups? probados?\b|\bmemoria del ingeniero\b|\bque (?:hemos|he|ha) aprendido\b|\bconclusiones\b|'
               r'\bque cambio (?:de setup |de reglaje )?(?:pruebo|probar)\b|\bsetups? (?:i |we )?(?:have )?tried\b|'
               r'\bsetup tests\b|\bwhat (?:did|have) (?:we|i) learn\w*\b|\bconclusions\b|\bwhat setup change\b'),
    ('journal', r'\bdiario\b|\bmis notas\b|\bmis sensaciones\b|\bsensaciones anotadas\b|\bjournal\b|\bmy notes\b|'
                r'\bdiary\b'),
    ('training', r'\bque (?:debo |puedo |tengo que )?(?:entrenar|practicar|trabajar)\b|\bejercicios?\b|'
                 r'\bmis objetivos\b|\bentrenamiento\b|\bdrills?\b|\bwhat should i (?:practi[cs]e|train|work on)\b|'
                 r'\bmy goals\b|\btraining\b'),
    ('diagnose', r'\bdiagnos\w*\b|\bdonde pierdo\b|\banaliza (?:mi|la|esa) (?:ultima )?(?:sesion|tanda|grabacion)\b|'
                 r'\bwhere (?:do|am) i los\w*\b|\banaly[sz]e (?:my|the) (?:last )?session\b'),
    ('engineer', r'\bingenier[oa]\b|\bengineer\b'),
    ('coach', r'\bentrenador\b|\bcoach\b'),
    ('competition', r'\b(?:mis |los )?eventos\b|\bcompeticion\b|\b(?:my |the )?events\b|\bcompetition\b'),
    ('strategy', r'\bestrategia\b|\bcuantas paradas\b|\bstrategy\b|\bhow many (?:pit )?stops\b'),
    ('best', r'\bmejor(?:es)? vueltas?\b|\bvuelta (?:mas )?rapida\b|\bmi record\b|\bbest laps?\b|\bfastest laps?\b|'
             r'\bpersonal best\b'),
    ('progress', r'\bhe mejorado\b|\bmejorando\b|\bevolucion\b|\bprogreso\b|\btendencia\b|\bimprov(?:ed|ing)\b|'
                 r'\bprogress\b|\btrend\b'),
    ('compare', r'\bcompara(?:r|cion)?\b|\bversus\b|\bvs\b|\bcompare\b'),
    ('fuel', r'\bconsumo\b|\bcombustible\b|\bgasolina\b|\benergia virtual\b|\blitros\b|\bfuel\b|\bconsumption\b|'
             r'\bvirtual energy\b'),
    ('pace', r'\britmo\b|\bconsistencia\b|\bregularidad\b|\bpace\b|\bconsistency\b'),
    ('inventory', r'\bque (?:coches|circuitos|pistas|identidades)\b|\bcon que coches\b|\bdonde he (?:rodado|corrido)\b|'
                  r'\bwhat (?:cars|tracks|circuits)\b|\binventario\b'),
    ('races', r'\bcarreras\b|\b(?:mi |la )?ultima carrera\b|\bresultados?\b|\bcomo (?:termine|acabe|quede)\b|'
              r'\b(?:my |last )races?\b|\bresults?\b|\bhow did i (?:finish|do)\b'),
    ('sessions', r'\bsesion(?:es)?\b|\bgrabacion(?:es)?\b|\btandas?\b|\bsessions?\b|\brecordings?\b'),
))
_WHY = re.compile(r'^(?:y |and )?(?:por que|porque|de donde (?:sale|viene|lo sacas)|como lo sabes|fuentes?|'
                  r'explica(?:lo|melo|me)?|why|sources?|where does (?:it|that) come from|how do you know|explain(?: it)?)\b')
_GENERAL = re.compile(r'\ben general\b|\bque es\b|\bque significa\b|\bcomo funciona\b|\bexplica\w*\b|\bconviene\b|'
                      r'\brecomiend\w*\b|\bque pasa si\b|\bpor que\b|\bwhat is\b|\bin general\b|\bhow does\b|'
                      r'\bexplain\b|\bshould i\b|\bwhat happens if\b|\bwhy\b')
_DEFINITION = re.compile(r'\ben general\b|\bque es\b|\bque significa\b|\bcomo funciona\b|\bexplica\w*\b|'
                         r'\bwhat is\b|\bin general\b|\bhow does\b|\bexplain\b|\bwhat does\b')
PERSONAL_INTENTS = ('memory', 'journal', 'training', 'diagnose')
MEMORY_INTENTS = ('remember', 'update_item', 'forget_item', 'recall', 'resume')
_KIND_SAID = re.compile(r'\b(?:por defecto|normalmente|suelo (?:preguntar|mirar|correr)(?: por)?|prefiero|by default|usually)\b'
                        r'.*\b(carrera|practica|clasificacion|race|practice|qualifying)\b')
_KIND_WORD = {'carrera': 'Race', 'race': 'Race', 'practica': 'Practice', 'practice': 'Practice',
              'clasificacion': 'Qualify', 'qualifying': 'Qualify'}
_NAME_SAID = re.compile(r'\b(?:me llamo|mi nombre es|mi piloto es|el piloto soy|piloto\s*[:=]|my name is|my driver is|'
                        r'driver\s*[:=])\s*([^\W\d_][\w.\'-]*(?: [^\W\d_][\w.\'-]*){0,2})\s*\.?$', re.I)
_SOY = re.compile(r'^(?:soy|i am|i\'m)\s+([A-ZÁÉÍÓÚÑ][\w.\'-]*(?: [A-ZÁÉÍÓÚÑ][\w.\'-]*){0,2})\s*\.?$')   # a Name
_STOP = {'olvida', 'olvidate', 'borra', 'elimina', 'forget', 'delete', 'remove', 'nota', 'notas', 'recuerdo',
         'recuerdos', 'que', 'sobre', 'about', 'note', 'memory', 'recuerdas', 'sabes', 'the', 'that', 'what', 'esto',
         'eso', 'aquello', 'todo', 'cosa', 'porfa', 'favor'}
MODULE_PAGE = {'profile': {'page': 'coach'}, 'style': {'page': 'engineer', 'sub': 'session'},
               'goals': {'page': 'coach'}, 'memory': {'page': 'engineer', 'sub': 'memory'},
               'journal': {'page': 'engineer', 'sub': 'diary'}}
_ITEM_N = re.compile(r'\b(?:nota|recuerdo|note|memory|numero|number|n)\s*#?\s*(\d{1,3})\b')
_ALL_MEMORY = re.compile(r'\b(?:todo lo que recuerdas|todos (?:tus |los )?recuerdos|toda (?:tu|la) memoria|'
                         r'todo lo que sabes de mi|everything you remember|all (?:your )?memories|all of it)\b')
_CONFIRM = re.compile(r'^(?:si|yes)\b.*\b(?:borra|borralo|bórralo|delete|todo|all)\b')
_MODULE_DATA = (('profile', r'\bprioridad\w*|\bperfil\b|\bsuspension\b|\bpreferencias? de (?:reglaje|setup|suspension)|'
                            r'\bprofile\b|\bpriorit\w*'),
                ('style', r'\bestilo\b|\bstyle\b'),
                ('goals', r'\bobjetivos?\b|\bgoals?\b'),
                ('memory', r'\bpruebas de (?:setup|reglaje)\b|\bmemoria del ingeniero\b|\bsetup tests\b'),
                ('journal', r'\bdiario\b|\bjournal\b'))
_MINE = re.compile(r'\b(?:mi|mis|me|he|tengo|hice|my|mine|i|ive)\b|\bultim[oa]s?\b|\blast\b')
_CHOICE = re.compile(r'^(?:la |el |opcion |option |numero |number )?(\d{1,2})$')
_FOLLOW = re.compile(r'^(?:y|and|e|tambien|also)\b')
_KIND_RX = (('Practice', re.compile(r'\bpracticas?\b|\blibres\b|\bentrenamientos?\b|\bpractice\b')),
            ('Qualify', re.compile(r'\bclasificacion\b|\bqualy\b|\bqualif\w*\b|\bpole\b')),
            ('Race', re.compile(r'\b(?:en |de )carrera\b|\bin (?:the )?race\b|\brace pace\b|\brace laps?\b')))
_ALL_KINDS = re.compile(r'\btodas las sesiones\b|\bcualquier (?:tipo|sesion)\b|\ball sessions\b|\bany session\b')
_NUMBER = re.compile(r'#\s?(\d{1,3})\b|\b(?:dorsal|n[uú]mero|number) #?(\d{1,3})\b')
_DRIVER = re.compile(r'\b(?:piloto|driver)\s*[:=]\s*(\S.{0,39})$', re.I)
_MINUTES = re.compile(r'\b(\d{1,4}(?:[.,]\d+)?)\s*(?:min|mins|minutos|minutes)\b')
_HOURS = re.compile(r'\b(\d{1,2}(?:[.,]\d+)?)\s*(?:h|hora|horas|hour|hours)\b')
_CLASSES = {'hyper': 'hyper', 'hypercar': 'hyper', 'hypercars': 'hyper', 'lmh': 'hyper', 'lmdh': 'hyper',
            'lmp2': 'lmp2', 'lmp3': 'lmp3', 'gt3': 'gt3', 'lmgt3': 'gt3'}
_GENERIC = {'circuit', 'circuito', 'international', 'internacional', 'autodromo', 'nazionale', 'speedway', 'raceway',
            'park', 'del', 'the', 'grand', 'prix', 'road', 'michelin', 'track', 'team', 'racing', 'custom', 'with',
            'por', 'para', 'and', 'wec', 'elms', 'lmu1'}


class SourceUnavailable(Exception):
    """A source cannot be read; its reason code goes into a NOT AVAILABLE line."""


# -- answer ---------------------------------------------------------------------------------------------------------
@dataclass
class Reply:
    intent: str
    title: str = ''
    lines: list = field(default_factory=list)       # (kind, text)
    links: list = field(default_factory=list)       # {'label', 'target'}
    sources: list = field(default_factory=list)
    context: str = ''

    def add(self, kind, text):
        self.lines.append((kind, text))

    def link(self, label_text, **target):
        self.links.append({'label': label_text, 'target': target})

    def markdown(self):
        out = [f'**{self.title}**'] if self.title else []
        if self.context:
            out.append(self.context)
        out += [f'- **{label(k)}** · {t}' if k not in ('INFO',) else f'- {t}' for k, t in self.lines]
        if self.sources:
            out.append(f"{T('sources')}: " + '; '.join(self.sources))
        return '\n'.join(out)

    def plain(self):
        """The same answer for a label: no markup."""
        return self.markdown().replace('**', '')

    def to_data(self):
        return {'intent': self.intent, 'title': self.title, 'context': self.context,
                'lines': [[k, t] for k, t in self.lines], 'sources': list(self.sources),
                'links': [dict(x) for x in self.links]}


@dataclass
class Context:
    ident: dict | None = None        # one performance_coach identity row
    kind: str | None = None          # one session type, or None (each type shown apart)
    strategy: tuple | None = None    # (car model, track) of LMU results
    driver: str | None = None
    demo: bool = False
    pending: list | None = None      # numbered choice: [(kind, value)]
    pending_intent: str | None = None
    pending_text: tuple = ('', '')   # (raw, plain) of the question the choice answers
    last: Reply | None = None
    switched: tuple | None = None    # (old, new) labels, said once by the next answer
    memory: tuple | None = None      # (svm car, track, driver) of the Engineer's memory being discussed
    recall: list | None = None       # ASSISTANT-CORE-03: item ids as numbered by the last «¿qué recuerdas?»
    resumed: str | None = None       # the continuity line said once by the next answer
    restored: tuple = ()             # modes whose continuity was already offered
    confirm: str | None = None       # a destructive request waiting for «sí, bórralo todo»


# -- sources --------------------------------------------------------------------------------------------------------
def _sig(folder, suffix, limit=4000):
    try:
        with os.scandir(folder) as entries:
            items = []
            for e in entries:
                if e.name.lower().endswith(suffix) and len(items) < limit:
                    s = e.stat()
                    items.append((e.name, s.st_size, s.st_mtime_ns))
            return tuple(sorted(items))
    except (OSError, TypeError):
        return ()


class Sources:
    """Where the assistant reads. Every path is injectable (tests, sandbox demos)."""

    def __init__(self, index_path=None, results_dir=None, log_folder=None, events_path=None, run=None,
                 engineer_log=None, journal_path=None, training_path=None, plans_path=None, profile_path=None,
                 style_path=None):
        from stintoryx.sessions.race_catalog_index import DEFAULT_INDEX_PATH
        from stintoryx.strategy import competition
        from stintoryx.engineering import race_engineer_session as ses
        from stintoryx.setups.race_engineer import JOURNAL_PATH
        from stintoryx.strategy.race_strategy_plans import DEFAULT_PATH
        self.index_path = Path(index_path or DEFAULT_INDEX_PATH)
        self._results_dir = results_dir
        self.log_folder = log_folder
        self.events_path = Path(events_path or competition.EVENTS_PATH)
        self.engineer_log_path = Path(engineer_log or ses.SESSIONS_PATH)
        self.journal_path = Path(journal_path or JOURNAL_PATH)
        self.training_path = Path(training_path or pc.TRAINING_PATH)
        self.plans_path = Path(plans_path or DEFAULT_PATH)
        from stintoryx.engineering import race_engineer_coach as rec
        from stintoryx.engineering import engineer_v3
        self.profile_path = Path(profile_path or rec.PROFILE_PATH)         # ASSISTANT-CORE-03: read where they live
        self.style_path = Path(style_path or engineer_v3.STYLE_PATH)
        self._run = run
        self._index = (None, None)
        self._races = (None, None)
        self._v3 = {}
        self._coach = {}

    # APP-INTEGRATION-02: the stores the Engineer, the Journal, the Coach and Strategy keep (read-only here) -------
    def engineer_log(self):
        from stintoryx.engineering import race_engineer_session as ses
        return ses.load_log(self.engineer_log_path)

    def journal(self, demo):
        """(manual sessions [(Session, LapSummary, notes, trials)], legacy setup trials of this mode); HistoryError."""
        from stintoryx.setups.race_engineer import read_trials
        from stintoryx.sessions import HistoryStore
        from stintoryx.sessions.reports import recent_summaries
        store = HistoryStore(self.journal_path)
        rows = [(x.session, x.laps, store.list_notes(x.session.session_id), store.list_trials(x.session.session_id))
                for x in recent_summaries(store, limit=25)]
        try:
            legacy = read_trials(self.journal_path, demo=demo)
        except (OSError, ValueError):
            legacy = []
        return rows, legacy

    def training(self):
        return pc.load(self.training_path)

    def profile(self):
        """The driver profile (validated; defaults when absent) and whether the file exists."""
        from stintoryx.engineering import race_engineer_coach as rec
        return rec.load_profile(self.profile_path), self.profile_path.exists()

    def style(self):
        from stintoryx.engineering import engineer_v3
        return engineer_v3.load_style(self.style_path)

    def saved_plans(self):
        from stintoryx.strategy.race_strategy_plans import PlanStore, PlanStoreError
        try:
            return PlanStore(self.plans_path).plans()
        except (PlanStoreError, OSError, ValueError):
            return []

    def coach_session(self, session, goals=(), priorities=()):
        """The Coach's reading of ONE recording (isolated: DuckDB), cached by file signature, goals and the
        driver's documented priorities (ASSISTANT-CORE-03: they order the drills, as on the Coach page)."""
        try:
            s = os.stat(session['path'])
            key = (session['sha'], s.st_size, s.st_mtime_ns, tuple(sorted(g['id'] for g in goals)), tuple(priorities))
        except OSError:
            raise SourceUnavailable('missing') from None
        if key not in self._coach:
            row = {k: session[k] for k in ('path', 'sha', 'file', 'laps')}
            self._coach = {key: self.run('coach_session', {'session': row, 'goals': list(goals),
                                                           'profile': {'priorities': list(priorities)}}, timeout=110)}
        return self._coach[key]

    def run(self, operation, payload, timeout):
        if self._run is not None:
            return self._run(operation, payload, timeout=timeout)
        from stintoryx.core.isolated_read import run_isolated
        return run_isolated(operation, payload, timeout=timeout)

    def results_dir(self):
        value = self._results_dir() if callable(self._results_dir) else self._results_dir
        return str(value) if value else None

    def index(self):
        """The catalogue as performance_coach reads it ({'files': {...}}); SourceUnavailable(reason)."""
        try:
            stat = self.index_path.stat()
        except OSError:
            raise SourceUnavailable('missing') from None
        key = (stat.st_size, stat.st_mtime_ns)
        if self._index[0] == key:
            return self._index[1]
        if stat.st_size > MAX_INDEX_BYTES:
            raise SourceUnavailable('unreadable')
        try:
            data = json.loads(self.index_path.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError, UnicodeError, RecursionError):
            raise SourceUnavailable('unreadable') from None
        if not isinstance(data, dict) or not isinstance(data.get('files'), dict):
            raise SourceUnavailable('unreadable')
        self._index = (key, data)
        return data

    def index_stamp(self):
        try:
            return datetime.fromtimestamp(self.index_path.stat().st_mtime).strftime('%Y-%m-%d %H:%M')
        except OSError:
            return '—'

    def races(self):
        from stintoryx.live import race_log
        folder, logs = self.results_dir(), self.log_folder or race_log.LOG_DIR
        key = (folder, str(logs), _sig(folder, '.xml') if folder else (), _sig(logs, '.jsonl'))
        if self._races[0] == key:
            return self._races[1]
        data = self.run('race_list', {'results_dir': folder, 'log_folder': str(logs)}, timeout=90)
        self._races = (key, data)
        return data

    def strategy_evidence(self, rows):
        key = []
        for r in rows:
            try:
                s = os.stat(r['path'])
                key.append((r['path'], r['session'], s.st_size, s.st_mtime_ns))
            except OSError:
                key.append((r['path'], r['session'], None, None))
        key = tuple(key)
        if key not in self._v3:
            payload = [{'path': r['path'], 'session': r['session']} for r in rows]
            self._v3 = {key: self.run('strategy_evidence', {'races': payload}, timeout=110)}
        return self._v3[key]


# -- small helpers ----------------------------------------------------------------------------------------------------
def _t(seconds):
    if not isinstance(seconds, (int, float)):
        return T('na')
    m, s = divmod(float(seconds), 60)
    return f'{int(m)}:{s:06.3f}'


def _delta(d):
    return f'{d:+.3f} s' if isinstance(d, (int, float)) else T('na')


def _num(v, nd=2):
    return f'{v:.{nd}f}' if isinstance(v, (int, float)) else T('na')


def _date(s):
    s = str(s or '')
    return (s[:10] + (' ' + s[11:16].replace('_', ':') if len(s) >= 16 else '')).strip() or '—'


def _words(s):
    return {w for w in plain(s).split() if len(w) >= 3 and w not in _GENERIC and not w.isdigit()}


def _track(name):
    return canonical_circuit(name or '') or plain(name or '')


def _int(v):
    try:
        n = int(str(v).strip())
    except (TypeError, ValueError):
        return None
    return n if n >= 0 else None


def _float(v):
    try:
        n = float(str(v).strip().replace(',', '.'))
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


TARGET_KEYS = ('minutes', 'laps', 'fuel_budget_pct', 'fuel_reserve_pct', 've_budget_pct', 've_reserve_pct',
               'formation_laps', 'tyre_limit_laps', 'saving_cost_s_per_lap')


def ident_label(i):
    place = i['circuit'] if plain(i['circuit']) == plain(i['layout']) else f"{i['circuit']} / {i['layout']}"
    return f"{i['car']} · {i['car_class'] or '—'} · {place}"


def _filter(items, q, circuit_of, car_of, class_of=None, model_of=None):
    """(items that fit what the text names, what was named, model_unmapped). Circuit: race_identity aliases, else
    literal words; car: number (#83), class word, or literal words of the entry; a commercial model only when the
    item itself carries a model name (LMU results' CarType), never guessed from an entry string."""
    p = f' {plain(q)} '
    named, out = [], list(items)
    cids = circuits_mentioned(q)
    if cids:
        out = [i for i in out if any(canonical_circuit(c) in cids for c in circuit_of(i))]
        named.append('circuit')
    else:
        out, hit = _best_words(out, p, lambda i: set().union(*(_words(c) for c in circuit_of(i))))
        if hit:
            named.append('circuit')
    numbers = [a or b for a, b in _NUMBER.findall(q.lower())]
    if numbers:
        out = [i for i in out if any(re.search(rf'#{n}\b', car_of(i)) for n in numbers)]
        named.append('car')
    classes = {v for k, v in _CLASSES.items() if f' {k} ' in p}
    if classes and class_of is not None:
        out = [i for i in out if classes & set(plain(class_of(i)).replace('lmgt3', 'gt3').split()) or
               ('hyper' in classes and 'hyper' in plain(class_of(i)))]
        named.append('class')
    models = cars_mentioned(q)
    # words of the commercial model just named («ferrari», «499p») never confirm an entry: a brand is not a model
    model_words = {w for m in models for a in CARS[m][1] for w in plain(a).split()}
    out_w, hit = _best_words(out, p, lambda i: _words(car_of(i)) - {'hyper', 'lmp2', 'lmp3', 'gt3'} - model_words)
    if hit:
        out = out_w
        named.append('car')
    unmapped = False
    if models and 'car' not in named:
        if model_of is not None:
            def fits(i):          # a brand («BMW») covers its models, as race_identity.text_identity reads it
                own = cars_mentioned(model_of(i) or '')
                return any(o == m or (m in _BRAND and o.startswith(_BRAND[m])) for o in own for m in models)
            out = [i for i in out if fits(i)]
            named.append('car')
        else:
            unmapped = True
    return out, named, unmapped


def _best_words(items, p, words_of):
    """Items whose words appear most in the text (none named: unchanged)."""
    scored = [(len({w for w in words_of(i) if f' {w} ' in p}), i) for i in items]
    best = max((s for s, _ in scored), default=0)
    if best == 0:
        return items, False
    return [i for s, i in scored if s == best], True


# -- the assistant ----------------------------------------------------------------------------------------------------
class DriverAnswers:
    def __init__(self, sources=None, live_blocked=None, memory=None):
        from stintoryx.engineering.driver_memory import DriverMemory
        self.sources = sources or Sources()
        self.context = Context()
        self._live_blocked = live_blocked
        self._lock = threading.RLock()
        # ASSISTANT-CORE-03: the assistant's own memory (None path = in memory only, e.g. tests)
        self.memory = memory if memory is not None else DriverMemory(None)

    def expects(self, question):
        """The text only makes sense as a reply to this object's last answer: the number of a choice it offered, the
        confirmation it asked for, or «why?». The conversation then sends it here before trying its own topics."""
        ctx, q = self.context, plain(question or '')
        return bool((ctx.pending and _CHOICE.match(q)) or (ctx.confirm and _CONFIRM.match(q))
                    or (ctx.last is not None and _WHY.match(q) and len(q.split()) <= 6))

    # public ---------------------------------------------------------------------------------------------------------
    def reset(self):
        """Lock-free on purpose (called from the GUI thread): a question still running keeps writing to the old
        context object, which nothing reads any more. «Limpiar» also ends the saved continuity of that mode (the
        driver asked to start over); preferences and notes stay."""
        demo = self.context.demo
        self.memory.clear_continuity(demo)
        self.context = Context()                  # the declared preferences apply again; no conversation to resume

    def ask(self, question, context=None):
        """A Reply, or None when the text is not a question this assistant answers (it then goes on as before)."""
        if not isinstance(question, str) or not question.strip():
            return None
        with self._lock:
            ctx = context if context is not None else self.context
            self._writable = context is None      # a foreign context never writes or resumes memory
            q = plain(question)
            try:
                if self._writable:
                    self._restore(ctx)
                reply = self._dispatch(question.strip(), q, ctx)
            except SourceUnavailable as exc:
                reply = Reply('error', lines=[('NOT_AVAILABLE', T('none.catalog', why=T(f'why.{exc}')))])
            except TimeoutError:
                reply = Reply('error', lines=[('NOT_AVAILABLE', T('err.timeout', what=T('what.races')))])
            except Exception as exc:          # one source failing never crashes the chat; the reason is shown
                logger.warning('assistant failed (error_type=%s)', type(exc).__name__)
                reply = Reply('error', lines=[('NOT_AVAILABLE', T('err.read', what='Stintoryx', why=type(exc).__name__))])
            if reply is not None and reply.intent == 'error':
                ctx.last = None               # «¿de dónde sale?» never explains an older answer after a failure
            if reply is not None and reply.intent not in ('why', 'context', 'reset', 'error', 'choice', 'help',
                                                          *MEMORY_INTENTS):
                ctx.last = reply
                ctx.pending = ctx.pending_intent = None       # answered: an open choice is over
            if reply is not None and ctx.resumed and reply.intent not in ('resume', 'reset'):
                reply.lines.insert(0, ('CONTEXT', ctx.resumed))   # said once, with the first answer after a restart
            if reply is not None:
                ctx.resumed = None
            if reply is not None and self._writable and reply.intent not in ('reset', 'error', *MEMORY_INTENTS):
                self._save_continuity(ctx, reply)          # managing memories never re-saves what was just forgotten
            return reply

    # ASSISTANT-CORE-03 · continuity -------------------------------------------------------------------------------
    def _state(self, ctx):
        return {'ident': ctx.ident['key'] if ctx.ident else None, 'kind': ctx.kind, 'driver': ctx.driver,
                'strategy': list(ctx.strategy) if ctx.strategy else None,
                'memory': list(ctx.memory) if ctx.memory else None}

    def _save_continuity(self, ctx, reply):
        topic = {'intent': reply.intent, 'title': reply.title} if reply.intent in DATA_INTENTS + (
            'overview', 'engineer', 'coach', 'competition') else None
        self.memory.save_continuity(ctx.demo, self._state(ctx), topic)

    def _restore(self, ctx):
        """Once per mode: the declared driver and session type, and the last conversation's context if recent.
        The focus is looked up again in today's catalogue (a recording gone or renamed is not resumed)."""
        mode = 'demo' if ctx.demo else 'real'
        if mode in ctx.restored:
            return
        ctx.restored = tuple(ctx.restored) + (mode,)
        said = []
        if not ctx.driver:
            ctx.driver = self.memory.preference('driver', ctx.demo)
        cont = self.memory.continuity(ctx.demo)
        if cont:
            if cont.get('ident') and ctx.ident is None:
                try:
                    ctx.ident = next((i for i in pc.identities(self.sources.index()) if i['key'] == cont['ident']), None)
                except SourceUnavailable:
                    ctx.ident = None
                if ctx.ident is None:
                    said.append(T('resume.gone'))
            ctx.kind = ctx.kind or cont.get('kind')
            ctx.strategy = ctx.strategy or (tuple(cont['strategy']) if cont.get('strategy') else None)
            ctx.memory = ctx.memory or (tuple(cont['memory']) if cont.get('memory') else None)
            ctx.driver = ctx.driver or cont.get('driver')
        pref_kind = self.memory.preference('kind', ctx.demo)
        if ctx.kind is None and pref_kind:
            ctx.kind = pref_kind
        if cont and (ctx.ident or ctx.strategy or ctx.memory or cont.get('recent')):
            focus = ident_label(ctx.ident) if ctx.ident else ' · '.join(ctx.strategy) if ctx.strategy else \
                ' · '.join(x for x in (ctx.memory or ()) if x) or '—'
            ctx.resumed = ' '.join([T('resume.line', date=_date(cont['saved']), focus=focus,
                                      kind=T('ctx.kind', kind=kind_name(ctx.kind)) if ctx.kind else '',
                                      mode=T('mode.demo' if ctx.demo else 'mode.real'))] + said)
        if self.memory.error:
            ctx.resumed = ' '.join(x for x in (ctx.resumed, T('mem.unreadable', why=T('mem.why.' + self.memory.error)))
                                   if x)

    # routing --------------------------------------------------------------------------------------------------------
    def _dispatch(self, raw, q, ctx):
        if ctx.confirm:
            waiting, ctx.confirm = ctx.confirm, None
            if waiting == 'wipe' and _CONFIRM.match(q):
                return self._wipe(ctx)
        m = _DRIVER.search(raw)
        before = (ctx.driver, ctx.demo)
        if m:
            ctx.driver = m.group(1).strip()
        if re.search(r'\bdemo\b', q):
            ctx.demo = True
        elif re.search(r'\b(?:modo )?real\b', q) and re.search(r'\bmodo\b|\bmode\b', q):
            ctx.demo = False
        if (ctx.driver, ctx.demo) != before:
            ctx.memory = None             # another driver or mode: another memory, never carried over
            if ctx.demo != before[1] and getattr(self, '_writable', False):
                self._restore(ctx)        # ASSISTANT-CORE-03: that mode's own continuity and preferences
        if ctx.pending:
            c = _CHOICE.match(q)
            if c:
                return self._choose(int(c.group(1)), ctx)
        self._asking = (raw, q)
        if ctx.last is not None and _WHY.match(q) and len(q.split()) <= 6:
            return self._why(ctx)
        intent = next((name for name, rx in INTENTS if rx.search(q)), None)
        if intent in DATA_INTENTS and not self._about_my_data(raw, q, intent):
            return None                       # a general question that only contains a data word: the AI's
        previous = ctx.pending_intent or (ctx.last.intent if ctx.last is not None else None)
        if intent is None and previous in DATA_INTENTS:
            follow = _FOLLOW.match(q) or len(q.split()) <= 5
            mentions = circuits_mentioned(raw) or _NUMBER.search(raw.lower()) or self._kind(q)[1] \
                or (previous == 'strategy' and self._minutes(q)[0] is not None) or self._names_known(q)
            if follow and mentions:
                intent = previous
        if intent is None:
            if m or (ctx.driver, ctx.demo) != before:   # «piloto: Jon» / «modo demo» alone: acknowledged as context
                return self._context(raw, q, ctx)
            return None
        return getattr(self, f'_{intent}')(raw, q, ctx)

    def _about_my_data(self, raw, q, intent):
        """A data keyword alone is not enough: the question must name something of the driver's (a circuit, car,
        number, class, session type, «mi/mis/he…», «último») or be a short request («consumo», «mejor vuelta»).
        General phrasing («en general», «qué es», «conviene»…) needs a concrete name to stay here."""
        named = bool(circuits_mentioned(raw) or _NUMBER.search(raw.lower()) or cars_mentioned(raw)
                     or any(f' {k} ' in f' {q} ' for k in _CLASSES)
                     or (intent == 'strategy' and self._minutes(q)[0] is not None) or self._names_known(q))
        if intent in PERSONAL_INTENTS and not _DEFINITION.search(q):
            return True                       # «what should I practise?» is about the driver's own data
        if _GENERAL.search(q):
            return named                      # «qué es el ritmo de carrera»: a session type is not a name
        return named or self._kind(q)[1] or bool(_MINE.search(q) or _DRIVER.search(raw)) or len(q.split()) <= 4

    def _names_known(self, q):
        """Does the text name a circuit/car word of the catalogue? (cheap; a catalogue error means no)."""
        try:
            ids = pc.identities(self.sources.index())
        except SourceUnavailable:
            return False
        p = f' {q} '
        return any(f' {w} ' in p for i in ids for w in _words(i['circuit']) | _words(i['layout']) | _words(i['car']))

    @staticmethod
    def _kind(q):
        """(kind or None, stated): an explicit session type, 'all', or nothing said."""
        if _ALL_KINDS.search(q):
            return None, True
        for kind, rx in _KIND_RX:
            if rx.search(q):
                return kind, True
        return None, False

    # identity ---------------------------------------------------------------------------------------------------------
    def _resolve(self, raw, q, ctx, intent, required=True):
        """(identity row | None, blocking Reply | None, index). Never two identities in one answer."""
        idx = self.sources.index()
        ids = pc.identities(idx)
        if not ids:
            raise SourceUnavailable('missing')
        kind, stated = self._kind(q)
        if stated:
            ctx.kind = kind
        fits, named, unmapped = _filter(ids, raw, lambda i: (i['circuit'], i['layout']), lambda i: i['car'],
                                        lambda i: i['car_class'])
        if unmapped:
            r = Reply(intent, title=T('none.match', what=raw))
            r.add('NOT_AVAILABLE', T('model.unmapped', example=ids[0]['car']))
            return None, self._near(r, ids), idx
        if named:
            if not fits:
                r = Reply(intent, title=T('none.match', what=raw))
                near, _n, _u = _filter(ids, raw, lambda i: (i['circuit'], i['layout']), lambda i: '', None)
                return None, self._near(r, near if near and near != ids else ids), idx
            if ctx.ident is not None and any(i['key'] == ctx.ident['key'] for i in fits):
                return next(i for i in fits if i['key'] == ctx.ident['key']), None, idx
            if len(fits) == 1:
                return self._focus(ctx, fits[0]), None, idx
            return None, self._ask_choice(ctx, intent, fits), idx
        if ctx.ident is not None:
            same = next((i for i in ids if i['key'] == ctx.ident['key']), None)
            if same is not None:
                return same, None, idx
            ctx.ident = None
        if len(ids) == 1:
            return self._focus(ctx, ids[0]), None, idx
        if not required:
            return None, None, idx
        open_choice = [v for k, v in ctx.pending or () if k == 'ident']
        return None, self._ask_choice(ctx, intent, open_choice or ids), idx

    def _focus(self, ctx, ident):
        if ctx.ident is not None and ctx.ident['key'] != ident['key']:
            ctx.switched = (ident_label(ctx.ident), ident_label(ident))
            ctx.strategy = None      # the strategy identity belonged to the old focus: never carried over
            ctx.memory = None
        ctx.ident = ident
        return ident

    def _ask_choice(self, ctx, intent, rows, kind='ident'):
        rows = rows[:9]
        if kind == 'ident' and ctx.strategy is not None:
            track = canonical_circuit(ctx.strategy[1] or '') or plain(ctx.strategy[1])
            if not any((canonical_circuit(r['circuit']) or plain(r['circuit'])) == track for r in rows):
                ctx.strategy = None       # the driver moved to another circuit: its strategy identity goes
        ctx.pending = [(kind, r) for r in rows]
        ctx.pending_intent = intent
        ctx.pending_text = getattr(self, '_asking', ('', ''))
        r = Reply('choice', title=T('choose', n=len(rows)))
        for n, row in enumerate(rows, 1):
            if kind == 'ident':
                r.add('INFO', T('choose.row', n=n, ident=ident_label(row), s=row['sessions'], laps=row['laps']))
            else:
                r.add('INFO', f'{n}. {row[0]} · {row[1]}')
        r.add('INFO', T('choose.hint'))
        return r

    def _choose(self, n, ctx):
        options, intent = ctx.pending, ctx.pending_intent
        if not 1 <= n <= len(options):
            return Reply('choice', title=T('choose.invalid', n=len(options)))
        kind, value = options[n - 1]
        raw, q = ctx.pending_text
        ctx.pending = ctx.pending_intent = None
        if kind == 'ident':
            self._focus(ctx, value)
        elif kind == 'memory':
            ctx.memory = tuple(value)
        else:
            ctx.strategy = tuple(value)
        # the original question again (its length, session type…); its names now fit the chosen one
        return getattr(self, f'_{intent}')(raw, q, ctx)

    def _near(self, r, rows):
        r.add('INFO', T('none.match.near'))
        for row in rows[:MAX_ROWS]:
            r.add('INFO', f"{ident_label(row)} ({row['laps']})")
        return r

    def _frame(self, r, ctx, ident):
        switched = ctx.switched
        kind = T('ctx.kind', kind=kind_name(ctx.kind)) if ctx.kind else ''
        r.context = T('ctx.switched', old=switched[0], new=switched[1]) if switched else \
            T('ctx.focus', ident=ident_label(ident), kind=kind)
        ctx.switched = None
        return r

    def _catalog_sources(self, r, rows):
        idx = self.sources.index()
        r.sources.append(T('src.catalog', n=len(idx.get('files') or {}), when=self.sources.index_stamp()))
        if rows:
            files = ', '.join(f"{x['file']} ({x['sha'][:10]})" for x in rows[:4]) + (' …' if len(rows) > 4 else '')
            r.sources.append(T('src.files', files=files))

    def _rows(self, idx, ident, kind):
        return pc.sessions(idx, ident['key'], kind)

    def _kinds_of(self, rows, ctx):
        return [ctx.kind] if ctx.kind else [k for k in KINDS if any(r['type'] == k for r in rows)]

    # catalogue intents -------------------------------------------------------------------------------------------------
    def _sessions(self, raw, q, ctx):
        ident, block, idx = self._resolve(raw, q, ctx, 'sessions', required=False)
        if block:
            return block
        if ident is None:                                   # no focus: the latest recordings, each its own identity
            rows = []
            for i in pc.identities(idx):
                checkpoint()
                rows += [dict(s, _ident=i) for s in pc.sessions(idx, i['key'], ctx.kind)]
            rows.sort(key=lambda s: s['date'], reverse=True)
            r = Reply('sessions', title=T('sessions.global'))
            for s in rows[:MAX_ROWS]:
                r.add('MEASURED', f"{ident_label(s['_ident'])} — " + self._session_line(s))
            self._catalog_sources(r, rows[:MAX_ROWS])
            if rows:
                r.link(T('link.session'), page='telemetry', path=rows[0]['path'])
            return r
        rows = self._rows(idx, ident, ctx.kind)
        r = self._frame(Reply('sessions', title=T('sessions.title', ident=ident_label(ident))), ctx, ident)
        recent = rows[-MAX_ROWS:][::-1]
        for s in recent:
            r.add('MEASURED', self._session_line(s))
        if not recent:
            r.add('NOT_AVAILABLE', T('none.match', what=kind_name(ctx.kind)))
        excluded = {}
        for s in recent:
            for _n, why in s['excluded']:
                excluded[why] = excluded.get(why, 0) + 1
        if excluded:
            r.add('CALCULATED', T('sessions.excluded', n=sum(excluded.values()),
                                  why=', '.join(f"{v} {T('excl.' + k)}" for k, v in sorted(excluded.items()))))
        self._catalog_sources(r, recent)
        if recent:
            r.link(T('link.session'), page='telemetry', path=recent[0]['path'])
        r.link(T('link.coach'), page='coach', key=ident['key'])
        return r

    def _session_line(self, s):
        best = min(l['t'] for l in s['laps'])
        weather = f" · {s['weather']}" if s.get('weather') else ''
        return T('sessions.row', date=_date(s['date']), kind=kind_name(s['type']), n=len(s['laps']), best=_t(best),
                 weather=weather, file=s['file'])

    def _best(self, raw, q, ctx):
        ident, block, idx = self._resolve(raw, q, ctx, 'best')
        if block:
            return block
        rows = self._rows(idx, ident, ctx.kind)
        r = self._frame(Reply('best', title=T('best.title', ident=ident_label(ident))), ctx, ident)
        laps = [(l, s) for s in rows for l in s['laps']]
        if not laps:
            r.add('NOT_AVAILABLE', T('none.match', what=kind_name(ctx.kind)))
            return r
        lap, s = min(laps, key=lambda x: x[0]['t'])
        r.add('MEASURED', T('best.row', time=_t(lap['t']), lap=lap['n'], date=_date(s['date']), kind=kind_name(s['type']),
                            file=s['file']))
        if not ctx.kind:
            for k in KINDS:
                own = [(l, x) for l, x in laps if x['type'] == k]
                if own and k != s['type']:
                    bl, bs = min(own, key=lambda x: x[0]['t'])
                    r.add('MEASURED', T('best.kind', kind=kind_name(k), time=_t(bl['t']), lap=bl['n'],
                                        date=_date(bs['date'])))
        self._catalog_sources(r, [s])
        g = lap.get('gps') or (None, None)
        if all(isinstance(v, (int, float)) for v in g):
            r.link(T('link.lap'), page='lap', path=s['path'], start=g[0], end=g[1],
                   note=f"{kind_name(s['type'])} {_date(s['date'])} V{lap['n']}")
        r.link(T('link.coach'), page='coach', key=ident['key'])
        return r

    def _pace(self, raw, q, ctx):
        ident, block, idx = self._resolve(raw, q, ctx, 'pace')
        if block:
            return block
        rows = self._rows(idx, ident, ctx.kind)
        r = self._frame(Reply('pace', title=T('pace.title', ident=ident_label(ident))), ctx, ident)
        for k in self._kinds_of(rows, ctx):
            own = [s for s in rows if s['type'] == k]
            if not own:
                r.add('NOT_AVAILABLE', T('none.match', what=kind_name(k)))
                continue
            s_all = pc.stats([l['t'] for s in own for l in s['laps']])
            r.add('CALCULATED', T('pace.row', kind=kind_name(k), n=s_all['n'], s=len(own), best=_t(s_all['best']),
                                  median=_t(s_all['median']), mad=_delta(s_all['spread']).lstrip('+')))
            last = own[-1]
            s_last = pc.stats([l['t'] for l in last['laps']])
            r.add('CALCULATED', T('pace.last', kind=kind_name(k), date=_date(last['date']), n=s_last['n'],
                                  median=_t(s_last['median']), mad=_delta(s_last['spread']).lstrip('+')))
        self._catalog_sources(r, rows[-4:])
        r.link(T('link.coach'), page='coach', key=ident['key'])
        return r

    def _progress(self, raw, q, ctx):
        ident, block, idx = self._resolve(raw, q, ctx, 'progress')
        if block:
            return block
        rows = self._rows(idx, ident, ctx.kind)
        r = self._frame(Reply('progress', title=T('progress.title', ident=ident_label(ident))), ctx, ident)
        used = []
        for k in self._kinds_of(rows, ctx):
            own = [s for s in rows if s['type'] == k and len(s['laps']) >= pc.MIN_LAPS]
            if len(own) < 2:
                r.add('NOT_AVAILABLE', T('progress.few', kind=kind_name(k), s=len(own)))
                continue
            ev = pc.evolution(own)
            first, last = own[0], own[-1]
            r.add('CALCULATED', T('progress.row', kind=kind_name(k), first=_t(ev[0]['median']), d1=_date(first['date']),
                                  last=_t(ev[-1]['median']), d2=_date(last['date']),
                                  delta=_delta(ev[-1]['median'] - ev[0]['median']), s=len(own)))
            why = pc.certifiable(first, last)
            if why == 'ok':
                r.add('CALCULATED', T('progress.cert', d1=_date(first['date']), d2=_date(last['date'])))
            else:
                r.add('HYPOTHESIS', T('progress.noattr', why=T('cert.' + why)))
            used += [first, last]
        self._catalog_sources(r, used)
        r.link(T('link.coach'), page='coach', key=ident['key'])
        return r

    def _compare(self, raw, q, ctx):
        ident, block, idx = self._resolve(raw, q, ctx, 'compare')
        if block:
            return block
        rows = self._rows(idx, ident, ctx.kind)
        kind = ctx.kind or (rows[-1]['type'] if rows else None)
        own = [s for s in rows if s['type'] == kind]
        r = self._frame(Reply('compare', title=T('compare.title', kind=kind_name(kind), ident=ident_label(ident))),
                        ctx, ident)
        if len(own) < 2:
            r.add('NOT_AVAILABLE', T('compare.none', kind=kind_name(kind)))
            return r
        a, b = own[-2], own[-1]
        sa, sb = pc.stats([l['t'] for l in a['laps']]), pc.stats([l['t'] for l in b['laps']])
        r.add('CALCULATED', T('compare.row', d1=_date(a['date']), d2=_date(b['date']), b1=_t(sa['best']),
                              b2=_t(sb['best']), db=_delta(sb['best'] - sa['best']), m1=_t(sa['median']),
                              m2=_t(sb['median']), dm=_delta(sb['median'] - sa['median'])))
        why = pc.certifiable(a, b)
        if why == 'ok':
            r.add('CALCULATED', T('progress.cert', d1=_date(a['date']), d2=_date(b['date'])))
        else:
            r.add('HYPOTHESIS', T('progress.noattr', why=T('cert.' + why)))
        self._catalog_sources(r, [a, b])
        ba, bb = min(a['laps'], key=lambda l: l['t']), min(b['laps'], key=lambda l: l['t'])
        if ba.get('uid') and bb.get('uid'):
            r.link(T('link.ab'), page='ab', a=ba['uid'], b=bb['uid'])
        r.link(T('link.coach'), page='coach', key=ident['key'])
        return r

    def _fuel(self, raw, q, ctx):
        ident, block, idx = self._resolve(raw, q, ctx, 'fuel')
        if block:
            return block
        rows = self._rows(idx, ident, ctx.kind)
        raw_laps = {}
        shas = {s['sha'] for s in rows}
        for entry in idx['files'].values():
            s = entry.get('session') or {}
            if s.get('file_sha256') in shas:
                for lap in s.get('laps') or ():
                    raw_laps[lap.get('lap_uid')] = lap
        r = self._frame(Reply('fuel', title=T('fuel.title', ident=ident_label(ident))), ctx, ident)
        for k in self._kinds_of(rows, ctx):
            uids = [l['uid'] for s in rows if s['type'] == k for l in s['laps']]
            for what, value, status, key in (('fuel', 'fuel_used_l', 'fuel_status', 'fuel.fuel'),
                                             ('energy', 'energy_used_pct', 'energy_status', 'fuel.energy')):
                vals = [raw_laps[u][value] for u in uids if u in raw_laps and raw_laps[u].get(status) == 'ok'
                        and isinstance(raw_laps[u].get(value), (int, float))]
                if vals:
                    r.add('CALCULATED', T(key, kind=kind_name(k), median=_num(st.median(vals)), n=len(vals),
                                          lo=_num(min(vals)), hi=_num(max(vals))))
                else:
                    r.add('NOT_AVAILABLE', T('fuel.none', kind=kind_name(k), what=T('what.' + what)))
        self._catalog_sources(r, rows[-4:])
        return r

    def _inventory(self, raw, q, ctx):
        idx = self.sources.index()
        ids = pc.identities(idx)
        fits, named, _u = _filter(ids, raw, lambda i: (i['circuit'], i['layout']), lambda i: i['car'],
                                  lambda i: i['car_class'])
        rows = fits if named else ids
        r = Reply('inventory', title=T('inventory.title'))
        for i in rows[:12]:
            r.add('CALCULATED', T('inventory.row', ident=ident_label(i), s=i['sessions'], laps=i['laps']))
        if len(rows) > 12:
            r.add('INFO', f'… +{len(rows) - 12}')
        if not rows:
            r.add('NOT_AVAILABLE', T('none.match', what=raw))
        self._catalog_sources(r, [])
        return r

    # races and strategy ---------------------------------------------------------------------------------------------------
    def _race_rows(self, r):
        try:
            data = self.sources.races()
        except TimeoutError:
            r.add('NOT_AVAILABLE', T('err.timeout', what=T('what.races')))
            return None
        except (RuntimeError, OSError, ValueError) as exc:
            r.add('NOT_AVAILABLE', T('err.read', what=T('what.races'), why=type(exc).__name__))
            return None
        if not self.sources.results_dir():
            r.add('NOT_AVAILABLE', T('races.noresults'))
        if data.get('skipped'):
            r.add('INFO', T('races.skipped', n=sum(data['skipped'].values())))
        return data.get('races') or []

    def _races(self, raw, q, ctx):
        r = Reply('races')
        races = self._race_rows(r)
        if races is None:
            return r
        fits, named, unmapped = _filter(races, raw, lambda x: (x.get('track') or '', x.get('course') or ''),
                                        lambda x: x.get('car') or '', lambda x: x.get('car_class') or '',
                                        lambda x: x.get('car_type') or '')
        filt = ''
        if not named and ctx.ident is not None and not re.search(r'\btodas\b|\ball\b', q):
            # the chat focus: same circuit AND same entry, never only one of the two
            i = ctx.ident
            fits = [x for x in races if (x.get('car') or '') == i['car'] and
                    (canonical_circuit(x.get('track') or '') or plain(x.get('track'))) ==
                    (canonical_circuit(i['circuit']) or plain(i['circuit']))]
            filt = f' — {ident_label(i)}'
        elif named:
            filt = f' — «{raw}»'
        r.title = T('races.title', filt=filt)
        for x in fits[:MAX_ROWS]:
            src = 'lmu_log' if x.get('source') == 'lmu' and x.get('log') else x.get('source') or 'lmu'
            date = datetime.fromtimestamp(x['start_ts']).strftime('%Y-%m-%d %H:%M') if x.get('start_ts') else '—'
            dnf = T('dnf') if x.get('finish') and not str(x['finish']).startswith('Finished') else ''
            r.add('MEASURED', T('races.row', date=date, track=x.get('track') or '—', car=x.get('car') or '—',
                                p=x.get('position') or '—', cp=x.get('class_position') or '—',
                                cn=x.get('class_size') or '—', laps=x.get('laps') if x.get('laps') is not None else '—',
                                stops=x.get('stops') if x.get('stops') is not None else '—', dnf=dnf,
                                src=T('src.' + src)))
        if not fits:
            r.add('NOT_AVAILABLE', T('races.none', filt=filt))
            if races:
                r.add('INFO', T('races.all', n=len(races)))
        if self.sources.results_dir():
            r.sources.append(T('src.results', folder=self.sources.results_dir()))
        r.link(T('link.races'), page='races')
        return r

    def _strategy(self, raw, q, ctx):
        r = Reply('strategy')
        races = self._race_rows(r)
        if races is None:
            return r
        lmu = [x for x in races if x.get('source') == 'lmu' and x.get('session')]
        groups = {}
        for x in lmu:
            groups.setdefault((x.get('car_type') or x.get('car'), x.get('track')), []).append(x)
        keys = [{'key': k, 'car': k[0] or '', 'track': k[1] or '',
                 'entries': ' | '.join(sorted({x.get('car') or '' for x in v}))}
                for k, v in sorted(groups.items(), key=lambda kv: -len(kv[1]))]
        fits, named, _u = _filter(keys, raw, lambda g: (g['track'],), lambda g: g['entries'], None,
                                  lambda g: g['car'])
        chosen = None
        if named:
            if len(fits) == 1:
                chosen = fits[0]['key']
            elif ctx.strategy in [g['key'] for g in fits]:
                chosen = ctx.strategy
            elif fits:
                return self._ask_choice(ctx, 'strategy', [g['key'] for g in fits], kind='strategy')
        elif ctx.strategy in groups and (ctx.ident is None or (canonical_circuit(ctx.strategy[1] or '')
                                         or plain(ctx.strategy[1])) == (canonical_circuit(ctx.ident['circuit'])
                                                                        or plain(ctx.ident['circuit']))):
            chosen = ctx.strategy             # only while it agrees with the chat focus (never another circuit)
        elif any(k == 'strategy' for k, _v in ctx.pending or ()):
            return self._ask_choice(ctx, 'strategy', [v for k, v in ctx.pending if k == 'strategy'], kind='strategy')
        elif ctx.ident is not None:
            i = ctx.ident
            here = canonical_circuit(i['circuit']) or plain(i['circuit'])
            own = [g['key'] for g in keys if i['car'] in g['entries'].split(' | ')
                   and (canonical_circuit(g['track']) or plain(g['track'])) == here]
            if len(own) == 1:
                chosen = own[0]
            elif own or keys:                     # the focus has no LMU race of its own: its circuit's, else all
                same_track = [g['key'] for g in keys if (canonical_circuit(g['track']) or plain(g['track'])) == here]
                return self._ask_choice(ctx, 'strategy', own or same_track or [g['key'] for g in keys],
                                        kind='strategy')
        elif len(keys) == 1:
            chosen = keys[0]['key']
        elif keys:
            return self._ask_choice(ctx, 'strategy', [g['key'] for g in keys], kind='strategy')
        if chosen is None:
            r.title = T('strategy.none', filt=f' — «{raw}»' if raw else '')
            r.add('NOT_AVAILABLE', T('strategy.none', filt=''))
            return r
        if ctx.strategy is not None and ctx.strategy != chosen:
            r.context = T('ctx.switched', old=' · '.join(map(str, ctx.strategy)), new=' · '.join(map(str, chosen)))
        if ctx.ident is not None and (canonical_circuit(chosen[1] or '') or plain(chosen[1])) != \
                (canonical_circuit(ctx.ident['circuit']) or plain(ctx.ident['circuit'])):
            ctx.ident = None              # the newest naming wins: a focus on another circuit is dropped, not mixed
        ctx.strategy = chosen
        rows = groups[chosen]
        r.title = T('strategy.title', car=chosen[0], track=chosen[1])
        try:
            ev = self.sources.strategy_evidence(rows)
        except TimeoutError:
            r.add('NOT_AVAILABLE', T('err.timeout', what=T('what.strategy')))
            return r
        except (RuntimeError, OSError, ValueError) as exc:
            r.add('NOT_AVAILABLE', T('err.read', what=T('what.strategy'), why=type(exc).__name__))
            return r
        checkpoint()
        from stintoryx.strategy import strategy_v3 as sv
        items = ev.get('items') or []
        blocking = [e for e in ev.get('errors') or () if e.get('reason') != 'no_laps']   # no laps of yours: no sitting
        if blocking:
            r.add('NOT_AVAILABLE', T('strategy.errors', n=len(blocking),
                                     why=', '.join(sorted({e['reason'] for e in blocking}))))
        params = sv.parameters(items)
        if params['identity'] is None and any('evidence' in i for i in items):
            r.add('NOT_AVAILABLE', T('strategy.mixed'))
            return r
        for key in ('pace_s', 've_pct', 'fuel_pct', 'stop_loss_s', 'stint_laps', 'trend_s_per_lap'):
            p = params[key]
            name = T('p.' + key)
            if p['kind'] in ('na', 'insufficient') or p['base'] is None:
                r.add('NOT_AVAILABLE', T('strategy.param.na', name=name))
                continue
            base = _t(p['base']) if key == 'pace_s' else _num(p['base'], 3 if key == 'trend_s_per_lap' else 2)
            lo = _t(p['low']) if key == 'pace_s' else _num(p['low'])
            hi = _t(p['high']) if key == 'pace_s' else _num(p['high'])
            unit = '' if key == 'pace_s' else T('unit.' + p['unit'])
            r.add('CALCULATED', T('strategy.param', name=name, base=f'{base} {unit}'.strip(), lo=lo, hi=hi,
                                  n=p['n'], races=p['races']))
        minutes, src = self._minutes(q)
        plan, plan_src = self._plan_target(chosen, ctx)
        laps = None
        if minutes is None and (plan.get('minutes') or plan.get('laps')):
            minutes, laps, src = plan.get('minutes'), plan.get('laps'), 'plan'
        if minutes is None and laps is None and params.get('minutes'):
            minutes, src = float(params['minutes']), 'lmu'
        if minutes is None and laps is None:
            r.add('NOT_AVAILABLE', T('strategy.nolength'))
        else:
            target = {'minutes': minutes, 'laps': laps, 'fuel_budget_pct': 100.0, 'fuel_reserve_pct': 0.0,
                      've_budget_pct': 100.0 if params['ve_pct']['base'] is not None else None, 've_reserve_pct': 0.0,
                      'formation_laps': 0, 'tyre_limit_laps': None, 'saving_cost_s_per_lap': None}
            taken = {k: v for k, v in plan.items() if k not in ('minutes', 'laps') and v is not None}
            if 've_budget_pct' in taken and params['ve_pct']['base'] is None:
                taken.pop('ve_budget_pct')
            target.update(taken)
            if plan_src:
                shown = [f'{k}={v}' for k, v in sorted(taken.items())] + \
                    ([f'laps={laps}' if laps else f'minutes={_num(minutes, 0)}'] if src == 'plan' else [])
                r.add('CONTEXT', T('strategy.plan', src=plan_src, keys=', '.join(shown) or '—'))
            length = T('strategy.laps', laps=laps) if laps else T('strategy.minutes', minutes=_num(minutes, 0))
            r.add('ASSUMPTION', T('strategy.assume', length=length, src=T('strategy.src.' + src),
                                  fuel=_num(target['fuel_budget_pct'], 0), reserve=_num(target['fuel_reserve_pct'], 1),
                                  formation=target['formation_laps']))
            prep = sv.prepare(params, target)
            alts = {a['id']: a for a in prep['alternatives']}
            best = alts.get(prep['best'])
            if best is None:
                r.add('NOT_AVAILABLE', T('strategy.noplan'))
            else:
                r.add('CALCULATED', T('strategy.best', stops=best['stops'], stints='+'.join(map(str, best['stints'])),
                                      laps=best['base']['laps'], feasible=T('feasible.' + best['feasible'])))
                seen = {(best['stops'], tuple(best['stints']))}
                others = []
                for a in (alts[i] for i in prep['ranked'][1:]):
                    if (a['stops'], tuple(a['stints'])) not in seen and len(others) < 3:
                        seen.add((a['stops'], tuple(a['stints'])))
                        others.append(a)
                if others:
                    r.add('CALCULATED', T('strategy.alts', alts='; '.join(
                        f"{a['stops']} · {'+'.join(map(str, a['stints']))} · {T('feasible.' + a['feasible'])}"
                        for a in others)))
        r.sources.append(T('src.v3', n=len(rows)))
        if self.sources.results_dir():
            r.sources.append(T('src.results', folder=self.sources.results_dir()))
        r.link(T('link.strategy'), page='strategy', identity=list(chosen))
        return r

    def _plan_target(self, chosen, ctx):
        """({target key: value}, source text) from what the driver already declared for this car and circuit: the
        newest Strategy V3 plan frozen in a REAL Competition event of this car model and circuit (its whole target),
        else the newest saved Estrategia plan of this circuit (only the car-independent race format: length and
        formation laps; its litres are never turned into % of tank). ({}, None): nothing compatible."""
        from stintoryx.strategy import competition
        data, error = competition.load(self.sources.events_path)
        if not error and not ctx.demo:
            who = (ctx.driver or '').casefold()
            found = []
            for e in data['events']:
                if not competition.valid(e) or e['demo'] or (who and e['driver'].casefold() != who) or \
                        competition.race_fits(dict(e, demo=False), {'car': chosen[0], 'track': chosen[1]}) != 'ok':
                    continue
                for plan in e.get('plans') or ():
                    t = (plan.get('strategy') or {}).get('target') if isinstance(plan, dict) else None
                    if isinstance(t, dict):
                        found.append((plan.get('frozen_at') or '', e, t))
            if found:
                when, e, t = max(found, key=lambda x: x[0])
                return ({k: t[k] for k in TARGET_KEYS if isinstance(t.get(k), (int, float))
                         and not isinstance(t.get(k), bool)},
                        T('plan.event', name=e.get('name') or e['id'], driver=e['driver'], when=when[:10]))
        for plan in sorted(self.sources.saved_plans(), key=lambda x: x.updated_at or '', reverse=True):
            if _track(plan.circuit) != _track(chosen[1]):
                continue
            i, t = plan.inputs, {}
            if i.get('race_mode') == 'laps' and _int(i.get('race_laps')):
                t['laps'] = _int(i.get('race_laps'))
            elif _float(i.get('duration_minutes')):
                t['minutes'] = _float(i.get('duration_minutes'))
            if _int(i.get('formation_laps')) is not None:
                t['formation_laps'] = _int(i.get('formation_laps'))
            # shortcut: tyre limit and energy budget depend on the car, a saved plan has no car; only a V3 plan gives them
            return {k: v for k, v in t.items() if v is not None}, T('plan.saved', name=plan.name)
        return {}, None

    @staticmethod
    def _minutes(q):
        m = _MINUTES.search(q)
        if m:
            return float(m.group(1).replace(',', '.')), 'declared'
        h = _HOURS.search(q)
        if h:
            return float(h.group(1).replace(',', '.')) * 60, 'declared'
        return None, None

    # APP-INTEGRATION-02: Coach engine, Engineer memory and Journal, read directly ---------------------------------------
    def _goals(self, ctx, ident, idx):
        """Open REAL goals of the chat's driver for this identity (none without a driver or in DEMO)."""
        if ctx.demo or not ctx.driver:
            return []
        data, error = self.sources.training()
        if error:
            return []
        return [g for g in pc.goals_for(data, ctx.driver, ident['key'], idx) if not g.get('closed')]

    def _training(self, raw, q, ctx):
        return self._diagnose(raw, q, ctx, 'training')

    def _diagnose(self, raw, q, ctx, intent='diagnose'):
        """Telemetry analysis -> diagnosis -> exercise -> evaluation of earlier goals, with the Coach's own rules
        (performance_coach.detail_laps / zones / opportunities / drills / evaluate) on the focus' newest recording."""
        ident, block, idx = self._resolve(raw, q, ctx, intent)
        if block:
            return block
        rows = self._rows(idx, ident, ctx.kind)
        title = {'diagnose': 'diag.title', 'training': 'training.title', 'coach': 'coach.title'}[intent]
        r = self._frame(Reply(intent, title=T(title, ident=ident_label(ident))), ctx, ident)
        r.link(T('link.coach'), page='coach', key=ident['key'])
        usable = [x for x in rows if len(x['laps']) >= pc.MIN_LAPS and x.get('path')]
        if not usable:
            r.add('NOT_AVAILABLE', T('diag.few', min=pc.MIN_LAPS, kind=kind_name(ctx.kind)))
            return r
        s = usable[-1]
        goals = self._goals(ctx, ident, idx)
        checkpoint()
        try:
            prio = self.sources.profile()[0].get('priorities') or ()
            d = self.sources.coach_session(s, goals, prio)
        except TimeoutError:
            r.add('NOT_AVAILABLE', T('err.timeout', what=T('what.coach')))
            return r
        except SourceUnavailable:
            r.add('NOT_AVAILABLE', T('err.read', what=T('what.coach'), why=T('why.file')))
            return r
        except (RuntimeError, OSError, ValueError) as exc:
            r.add('NOT_AVAILABLE', T('err.read', what=T('what.coach'), why=type(exc).__name__))
            return r
        checkpoint()
        r.add('CONTEXT', T('diag.session', date=_date(s['date']), kind=kind_name(s['type']), file=s['file'],
                           n=d['laps'], x=len(d['excluded'])))
        for o in (d['opps'] or [])[:5]:
            if o['kind'] == 'consistency':
                r.add('CALCULATED', T('opp.consistency', median=_t(o['median']), best=_t(o['best']),
                                      size=_num(o['size'], 3), mad=_num(o['value'], 3)))
            elif o['kind'] == 'sector':
                r.add('CALCULATED', T('opp.sector', sector=o['sector'], value=_num(o['value'], 3),
                                      best=_num(o['best'], 3), size=_num(o['size'], 3), losing=o['losing'], n=o['n']))
            else:
                r.add('CALCULATED', T('opp.zone', zone=o['zone'], at=o['at_m'], metric=T('metric.' + o['metric']),
                                      value=_num(o['value'], 2), best=_num(o['best'], 2), n=o['n']))
            if o['class'] == 'conditions':
                r.add('HYPOTHESIS', T('opp.conditions', why=T('cond.' + str(o.get('why')))))
        if not d['opps']:
            r.add('NOT_AVAILABLE', T('diag.none'))
        for dr in d['drills'] or ():
            where = T('drill.zone', zone=dr['zone'], at=dr['at_m']) if dr.get('zone') else \
                T('drill.sector', sector=dr['sector']) if dr.get('sector') else T('drill.lap')
            r.add('RECOMMENDATION', T('drill.row', cat=T('cat.' + dr['category']), where=where, laps=dr['laps'],
                                      metric=T('metric.' + dr['metric']), base=_num(dr['baseline'], 3),
                                      target=_num(dr['target'], 3)))
        for g in goals:
            value, base = d['goals'].get(g['id']), g.get('base_session') or {}
            what = T('goal.row', cat=T('cat.' + str(g.get('category'))), metric=T('metric.' + str(g.get('metric'))),
                     base=_num(g.get('baseline'), 3), date=_date(base.get('date')))
            if base.get('sha') == s['sha'] or str(s['date']) <= str(base.get('date') or ''):
                r.add('INFO', T('goal.wait', goal=what))
                continue
            ev = pc.evaluate(g, [{'date': s['date'], 'sha': s['sha'], 'value': value, 'n': d['laps']}])
            r.add('CALCULATED', T('goal.eval', goal=what, value=_num(value, 3), status=T('goal.' + ev['status'])))
        if not ctx.driver:
            r.add('INFO', T('goal.nodriver'))
        r.add('INFO', T('diag.next'))
        self._catalog_sources(r, [s])
        r.sources.append(T('src.coach', file=s['file']))
        r.link(T('link.session'), page='telemetry', path=s['path'])
        return r

    def _memory_key(self, raw, q, ctx, log):
        """((car, track, driver) | None, blocking Reply | None, readable records of the other mode)."""
        from stintoryx.engineering import race_engineer_session as ses
        rows = [x for x in log.get('sessions') or () if ses.readable(x)]
        who = (ctx.driver or '').casefold()
        mine = [x for x in rows if not who or (x['context'][0] or '').casefold() == who]
        # ASSISTANT-CORE-03: tests saved without a driver's name are never given to the declared driver, but said
        self._unnamed = sum(1 for x in rows if who and not (x['context'][0] or '').strip()
                            and bool(x.get('demo')) == ctx.demo)
        other = sum(1 for x in mine if bool(x.get('demo')) != ctx.demo)
        groups = {}
        for x in mine:
            if bool(x.get('demo')) == ctx.demo:
                d, c, t = x['context']
                groups.setdefault((c or '', ses.circuit_key(t or ''), (d or '').casefold()), (c or '', t or '', d or ''))
        keys = list(groups.values())
        fits, named, _u = _filter(keys, raw, lambda k: (k[1],), lambda k: k[0])
        if not named and ctx.memory in keys:
            return ctx.memory, None, other
        if not named and ctx.ident is not None:
            fits = [k for k in keys if _track(k[1]) == _track(ctx.ident['circuit'])]
        if len(fits) == 1:
            return fits[0], None, other
        if fits:
            return None, self._ask_choice(ctx, 'memory', fits, kind='memory'), other
        return None, None, other

    def _memory(self, raw, q, ctx):
        """The Engineer's memory of closed setup tests for ONE driver, car (.svm) and circuit, in one mode:
        engineer_cycle.conclude (outcome, basis, next test) and engineer_v4.ledger (what each change showed)."""
        from stintoryx.engineering import race_engineer_session as ses
        from stintoryx.engineering import engineer_cycle as cycle
        from stintoryx.engineering import engineer_v4 as v4
        mode = T('mode.demo' if ctx.demo else 'mode.real')
        r = Reply('memory', title=T('memory.title'))
        r.link(T('link.memory'), page='engineer', sub='memory')
        log, error = self.sources.engineer_log()
        if error:
            r.add('NOT_AVAILABLE', T('memory.unreadable', why=error))
            return r
        key, block, other = self._memory_key(raw, q, ctx, log)
        if block:
            return block
        if key is None:
            where = f' — {ident_label(ctx.ident)}' if ctx.ident is not None else ''
            r.add('NOT_AVAILABLE', T('memory.none', where=where, mode=mode))
            if getattr(self, '_unnamed', 0):
                r.add('INFO', T('memory.unnamed', n=self._unnamed, driver=ctx.driver))
            if other:
                r.add('INFO', T('memory.other_mode', n=other, mode=T('mode.real' if ctx.demo else 'mode.demo')))
            return r
        ctx.memory = key
        car, track, driver = key
        hist = ses.history(log, (driver, car, track), ctx.demo)
        r.title = T('memory.title.for', car=car or '—', track=track or '—')
        r.context = T('memory.ctx', car=car or '—', track=track or '—', driver=driver or '—', mode=mode)
        changes = lambda x: ', '.join(f"{c['key']} {c['direction']}" for c in x.get('changes') or ()) or '—'
        for x in [x for x in hist if not x.get('result')][:2]:
            r.add('INFO', T('memory.open', date=x['created'][:10], changes=changes(x)))
        closed = [x for x in hist if x.get('result')]
        for x in closed[:4]:
            res = x['result']
            r.add('REPORTED', T('memory.feel', date=x['created'][:10], changes=changes(x),
                                verdict=T('verdict.' + res['verdict']), decision=T('decision.' + res['decision'])))
            try:
                c = cycle.conclude(x)
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
            if c['basis'] == 'measured':
                r.add('MEASURED', T('memory.measured', outcome=T('outcome.' + c['outcome'])))
            else:
                r.add('HYPOTHESIS', T('memory.subjective', outcome=T('outcome.' + c['outcome']),
                                      why=', '.join(T('reason.' + w) for w in c['reasons']) or '—'))
            if x is closed[0]:
                r.add('RECOMMENDATION', T('memory.next', next=T('next.' + c['next']['key'])))
        book = v4.ledger(hist, len(log.get('sessions') or ()) >= ses.MAX_SESSIONS)
        for e in list(book.values())[:5]:
            r.add('CALCULATED', T('memory.ledger', param=e['param'], direction=e['direction'],
                                  status=T('status.' + e['status']), n=len(e['entries'])))
        for l in v4.lessons(book)[:4]:                    # ASSISTANT-CORE-03: ENGINEER-V5 lessons, same rules
            feels = ', '.join(f"{T('area.' + a)} {T('verdict.' + f)}" for a, f in l['feels'])
            r.add('MEASURED' if l['cls'] == 'measured' else 'REPORTED',
                  T('memory.lesson', lesson=T('lesson.' + l['lesson']), param=l['param'], direction=l['direction'],
                    n=l['n'], feels=T('memory.feels', items=feels) if feels else '',
                    short=T('memory.short') if l['short'] else ''))
        felt = next((x for x in hist if x.get('sensations')), None)
        if felt:
            r.add('REPORTED', T('memory.sensations', date=felt['created'][:10], text=felt['sensations'][:200]))
        if not hist:
            r.add('NOT_AVAILABLE', T('memory.none', where='', mode=mode))
        if other:
            r.add('INFO', T('memory.other_mode', n=other, mode=T('mode.real' if ctx.demo else 'mode.demo')))
        r.sources.append(T('src.memory', file=self.sources.engineer_log_path.name, n=len(hist)))
        return r

    def _journal(self, raw, q, ctx):
        """The Journal (sessions.HistoryStore): manual sessions, notes and setup trials, plus the older guided
        trials of race_trials.json in the chat's mode. Filtered by the circuit named or the focus; never mixed."""
        from stintoryx.sessions import HistoryError
        r = Reply('journal', title=T('journal.title'))
        r.link(T('link.diary'), page='engineer', sub='diary')
        try:
            rows, legacy = self.sources.journal(ctx.demo)
        except (HistoryError, OSError, ValueError) as exc:
            r.add('NOT_AVAILABLE', T('err.read', what=T('what.journal'), why=type(exc).__name__))
            return r
        if ctx.demo:
            rows = []                         # manual sessions carry no DEMO mark: they are REAL entries
        fits, named, _u = _filter(rows, raw, lambda x: (x[0].track.label or '',), lambda x: x[0].car.label or '')
        lfits, lnamed, _u = _filter(legacy, raw, lambda x: (x.get('base_track') or '', x.get('symptom') or ''),
                                    lambda x: '')
        where = ''
        if not named and not lnamed and ctx.ident is not None:
            here = _track(ctx.ident['circuit'])
            fits = [x for x in rows if _track(x[0].track.label) == here]
            lfits = [x for x in legacy if _track(x.get('base_track')) == here]
            where = f' — {ident_label(ctx.ident)}'
        elif named or lnamed:
            where = f' — «{raw}»'
            fits, lfits = (fits if named else []), (lfits if lnamed else [])
        r.title = T('journal.title.for', where=where, mode=T('mode.demo' if ctx.demo else 'mode.real'))
        for sess, laps, notes, trials in fits[:4]:
            best = _t(laps.best_seconds) if laps.best_seconds is not None else T('na')
            r.add('REPORTED', T('journal.session', date=_date(sess.started_at), kind=sess.kind,
                                car=sess.car.label or '—', track=sess.track.label or '—', n=laps.recorded,
                                ok=laps.marked_complete, best=best))
            for n in notes[:3]:
                r.add('REPORTED', T('journal.note', kind=T('note.' + n.kind), text=n.message[:160]))
            for t in trials[:3]:
                r.add('REPORTED', T('journal.trial', keys=', '.join(t.changed_internal_keys) or '—',
                                    symptom=t.symptom[:100], result=t.result[:100], decision=T('decision.' + t.decision)))
                if t.controlled_single_change:
                    r.add('CALCULATED', T('journal.single'))
        for t in sorted(lfits, key=lambda x: x.get('time') or '', reverse=True)[:4]:
            r.add('REPORTED', T('journal.legacy', date=_date(t.get('time')), change=(t.get('change') or '')[:110],
                                result=T('verdict.' + t['result']) if t.get('result') in ('better', 'same', 'worse', 'mixed')
                                else (t.get('result') or '')[:80], decision=T('decision.' + str(t.get('decision')))))
        if not fits and not lfits:
            r.add('NOT_AVAILABLE', T('journal.none', where=where))
        r.sources.append(T('src.journal', file=self.sources.journal_path.name, s=len(fits), t=len(lfits)))
        return r

    # page snapshots ----------------------------------------------------------------------------------------------------
    def _engineer(self, raw, q, ctx):
        from stintoryx.engineering import engineer_cycle
        from stintoryx.engineering import engineer_v4
        r = Reply('engineer', title=T('engineer.title'))
        cycle, v4 = engineer_cycle.snapshot(), engineer_v4.snapshot()
        if cycle is None and v4 is None:      # page never opened: its memory and engine, read directly
            direct = self._memory(raw, q, ctx)
            if direct.intent == 'memory':
                direct.lines.insert(0, ('INFO', T('engineer.direct')))
            return direct
        if v4:
            ident = v4.get('identity') or ('', False, '')
            driver, demo, base = (list(ident) + ['', False, ''])[:3]
            r.add('CONTEXT', T('engineer.base', driver=driver or '—', mode=T('mode.demo' if demo else 'mode.real'),
                               base=base or '—'))
        for line in (cycle or [])[:8]:
            r.add('INFO', line)
        shown = 0
        for topic, items in ((v4 or {}).get('topics') or {}).items():
            for item in list(items)[:2]:
                kind, text_ = (item[0], item[1]) if isinstance(item, (list, tuple)) and len(item) >= 2 else ('INFO', item)
                kind = kind if kind in ('MEASURED', 'CALCULATED', 'HYPOTHESIS', 'NOT_AVAILABLE') else 'INFO'
                if shown < 8:
                    r.add(kind, T('engineer.topic', topic=topic, text=text_))
                    shown += 1
        if cycle is not None or v4 is not None:
            r.sources.append(T('src.snapshot', page=T('page.engineer')))
        r.link(T('link.engineer'), page='engineer', sub='session')
        return r

    def _coach(self, raw, q, ctx):
        r = Reply('coach', title=T('coach.title'))
        snap = pc.snapshot()
        if snap is None:                      # page never opened: the Coach's own engine on the focus
            direct = self._diagnose(raw, q, ctx, 'coach')
            if direct.intent == 'coach':
                direct.lines.insert(0, ('INFO', T('coach.direct')))
            return direct
        ident = snap['identity']
        coach_label = ident_label(dict(ident, circuit=ident.get('circuit') or ident.get('layout', ''),
                                       car_class=ident.get('car_class', '')))
        r.add('CONTEXT', T('coach.ident', ident=coach_label))
        if ctx.ident is not None and pc.ident_key(dict(ident, circuit=ident.get('circuit') or '')) != ctx.ident['key']:
            r.add('CONTEXT', T('coach.other', coach=coach_label, focus=ident_label(ctx.ident)))
        for line in snap['lines'][:6]:
            r.add('INFO', line)
        for part in pc.PARTS:
            for item in (snap.get(part) or [])[:3]:
                kind = item[0] if item[0] in ('MEASURED', 'CALCULATED', 'HYPOTHESIS', 'NOT_AVAILABLE') else 'INFO'
                r.add(kind, item[1])
        r.sources.append(T('src.snapshot', page=T('page.coach')))
        r.link(T('link.coach'), page='coach', key=pc.ident_key(dict(ident, circuit=ident.get('circuit') or '')))
        return r

    def _competition(self, raw, q, ctx):
        from stintoryx.strategy import competition
        r = Reply('competition')
        data, error = competition.load(self.sources.events_path)
        mode = T('mode.demo' if ctx.demo else 'mode.real')
        if error:
            r.title = T('comp.unreadable', why=error)
            r.add('NOT_AVAILABLE', T('comp.unreadable', why=error))
            return r
        drivers = sorted({e['driver'] for e in data['events'] if e['demo'] == ctx.demo})
        driver = ctx.driver or (drivers[0] if len(drivers) == 1 else None)
        if driver is None:
            r.title = T('comp.none', who='') if not drivers else T('comp.who', drivers=', '.join(drivers))
            r.add('NOT_AVAILABLE' if not drivers else 'INFO', r.title)
            r.link(T('link.competition'), page='competition')
            return r
        events = competition.events_for(data, driver, ctx.demo)
        r.title = T('comp.title', driver=driver, mode=mode)
        r.context = T('ctx.driver', driver=driver, mode=mode)
        for e in events[:MAX_ROWS]:
            race = T('comp.race', file=e['race']['file']) if e.get('race') else ''
            r.add('INFO', T('comp.row', name=e['name'] or e['id'], car=e['car'], track=e['track'],
                            plans=len(e.get('plans') or []), race=race))
        if not events:
            r.add('NOT_AVAILABLE', T('comp.none', who=f' — {driver} ({mode})'))
        r.sources.append(T('src.events', path=self.sources.events_path.name))
        r.link(T('link.competition'), page='competition')
        return r

    def _live(self, raw, q, ctx):
        if self._live_blocked is None:
            from stintoryx.live import LIVE_BLOCKED as blocked
        else:
            blocked = self._live_blocked
        r = Reply('live', title=T('link.live'))
        if blocked:
            r.add('NOT_AVAILABLE', T('live.blocked'))
        r.link(T('link.live'), page='live')
        return r


    # ASSISTANT-CORE-03 · the assistant's own memory ------------------------------------------------------------------
    def _readonly(self, intent):
        if getattr(self, '_writable', False):
            return None
        return Reply(intent, title=T('mem.readonly'), lines=[('NOT_AVAILABLE', T('mem.readonly'))])

    def _saved_or_failed(self, r, ok):
        if not ok:
            why = self.memory.error or 'full'
            r.add('NOT_AVAILABLE', T('mem.unsaved', why=T('mem.why.' + why)))
        return r

    def _remember(self, raw, q, ctx):
        """«recuerda que …»: a DECLARED preference the assistant uses (driver, session type) or a note it recalls."""
        r = self._readonly('remember')
        if r:
            return r
        body = re.sub(r'^\W*(?:por favor |oye )?(?:recu[eé]rda(?:lo|me)?|apunta|memoriza|guarda en (?:tu )?memoria|'
                      r'remember|note that|keep in mind)\W*(?:que |that )?', '', raw, flags=re.I).strip()
        r = Reply('remember', title=T('mem.saved.title'))
        if not body:
            r.title = T('mem.what')
            return r
        name = _NAME_SAID.search(body) or _SOY.search(body)
        kind = _KIND_SAID.search(plain(body))
        if name:
            item, prev = self.memory.set_preference('driver', name.group(1).strip().rstrip('.'), body, ctx.demo)
            if item:
                ctx.driver, ctx.memory = item['value'], None
                r.add('DECLARED', T('mem.pref.driver', value=item['value']))
                if prev and prev != item['value']:
                    r.add('INFO', T('mem.replaced', old=prev))
                r.add('INFO', T('mem.pref.driver.use'))
            return self._saved_or_failed(r, item is not None)
        if kind:
            value = _KIND_WORD[kind.group(1)]
            item, prev = self.memory.set_preference('kind', value, body, ctx.demo)
            if item:
                ctx.kind = value
                r.add('DECLARED', T('mem.pref.kind', value=kind_name(value)))
                if prev and prev != value:
                    r.add('INFO', T('mem.replaced', old=kind_name(prev)))
                r.add('INFO', T('mem.pref.kind.use'))
            return self._saved_or_failed(r, item is not None)
        item = self.memory.add_note(body, ctx.demo)
        if item:
            r.add('DECLARED', T('mem.note', text=item['text']))
            r.add('INFO', T('mem.note.use'))
        return self._saved_or_failed(r, item is not None)

    def _numbered(self, ctx, q):
        n = _ITEM_N.search(q)
        ids = ctx.recall or []
        if not n:
            return None, None
        k = int(n.group(1))
        if not ids:
            return None, T('mem.list_first')
        if not 1 <= k <= len(ids):
            return None, T('mem.bad_number', n=len(ids))
        return ids[k - 1], None

    def _update_item(self, raw, q, ctx):
        r = self._readonly('update_item')
        if r:
            return r
        r = Reply('update_item', title=T('mem.updated.title'))
        who = re.search(r'\b(?:mi piloto|my driver)\b.*?\b(?:a|por|to)\s+([^\W\d_][\w .\'-]{0,39})$', raw, re.I)
        if who:
            item, prev = self.memory.set_preference('driver', who.group(1).strip().rstrip('.'), raw, ctx.demo)
            if item:
                ctx.driver, ctx.memory = item['value'], None
                r.add('DECLARED', T('mem.pref.driver', value=item['value']))
                if prev:
                    r.add('INFO', T('mem.replaced', old=prev))
            return self._saved_or_failed(r, item is not None)
        item_id, problem = self._numbered(ctx, q)
        new = re.split(r':|\s(?:a|por|to)\s', raw, maxsplit=1)
        if problem:
            r.add('INFO', problem)
            return r
        if item_id is None or len(new) < 2 or not new[1].strip():
            r.add('INFO', T('mem.update_how'))
            return r
        item = self.memory.update_note(item_id, new[1].strip(), ctx.demo)
        if item is None and not self.memory.error:
            r.add('INFO', T('mem.not_note'))
            return r
        if item:
            r.add('DECLARED', T('mem.note', text=item['text']))
        return self._saved_or_failed(r, item is not None)

    def _forget_item(self, raw, q, ctx):
        """Delete from the assistant's own memory; module data is edited where it lives (never from here)."""
        r = self._readonly('forget_item')
        if r:
            return r
        r = Reply('forget_item', title=T('mem.forget.title'))
        if _ALL_MEMORY.search(q):
            n = len(self.memory.items(ctx.demo))
            ctx.confirm = 'wipe'
            r.title = T('mem.wipe.ask', n=n, mode=T('mode.demo' if ctx.demo else 'mode.real'))
            r.add('INFO', T('mem.wipe.how'))
            return r
        if re.search(r'\b(?:conversacion|lo que hablamos|continuidad|conversation)\b', q):
            self.memory.clear_continuity(ctx.demo)
            ctx.ident = ctx.strategy = ctx.memory = ctx.last = None
            r.add('INFO', T('mem.forget.conversation'))
            return r
        item_id, problem = self._numbered(ctx, q)
        if problem:
            r.add('INFO', problem)
            return r
        if item_id is not None:
            gone = [i for i in self.memory.items(ctx.demo) if i['id'] == item_id]
            n = self.memory.remove([item_id], ctx.demo)
            if n:
                ctx.recall = [x for x in ctx.recall if x != item_id]
                r.add('INFO', T('mem.forgot', text=self._item_text(gone[0])))
                self._unapply(ctx, gone[0])
            return self._saved_or_failed(r, bool(n) or not gone)
        for key, rx in (('driver', r'\b(?:mi piloto|mi nombre|quien soy|my driver|my name)\b'),
                        ('kind', r'\b(?:tipo de sesion|sesion por defecto|session type|default session)\b')):
            if re.search(rx, q):
                items = [i for i in self.memory.items(ctx.demo, 'preference') if i['key'] == key]
                if not items:
                    r.add('INFO', T('mem.nothing'))
                    return r
                n = self.memory.remove([i['id'] for i in items], ctx.demo)
                if n:
                    r.add('INFO', T('mem.forgot', text=self._item_text(items[0])))
                    self._unapply(ctx, items[0])
                return self._saved_or_failed(r, bool(n))
        module = next((m for m, rx in _MODULE_DATA if re.search(rx, q)), None)
        words = {w for w in re.findall(r'[a-z0-9]{4,}', q)} - _STOP
        hits = [i for i in self.memory.items(ctx.demo, 'note') if words & set(re.findall(r'[a-z0-9]{4,}', plain(i['text'])))]
        if module and not hits:
            r.add('NOT_AVAILABLE', T('mem.module', where=T('mod.' + module)))
            r.link(T('mod.link.' + module), **MODULE_PAGE[module])
            return r
        if len(hits) == 1:
            n = self.memory.remove([hits[0]['id']], ctx.demo)
            if n:
                r.add('INFO', T('mem.forgot', text=hits[0]['text']))
            return self._saved_or_failed(r, bool(n))
        if hits:
            ctx.recall = [i['id'] for i in hits[:9]]
            r.title = T('mem.which', n=len(ctx.recall))
            for k, i in enumerate(hits[:9], 1):
                r.add('DECLARED', f'{k}. {i["text"]}')
            r.add('INFO', T('mem.which.how'))
            return r
        r.add('INFO', T('mem.nothing'))
        return r

    def _unapply(self, ctx, item):
        if item['kind'] == 'preference' and item['key'] == 'driver' and ctx.driver == item['value']:
            ctx.driver, ctx.memory = None, None
        if item['kind'] == 'preference' and item['key'] == 'kind' and ctx.kind == item['value']:
            ctx.kind = None

    def _wipe(self, ctx):
        r = Reply('forget_item', title=T('mem.wiped', n=self.memory.wipe(ctx.demo),
                                         mode=T('mode.demo' if ctx.demo else 'mode.real')))
        ctx.recall, ctx.driver, ctx.memory = None, None, None
        ctx.ident = ctx.strategy = ctx.last = None          # the saved conversation went: so does its focus
        r.add('INFO', T('mem.wiped.kept'))
        return self._saved_or_failed(r, not self.memory.error)

    @staticmethod
    def _item_text(i):
        if i['kind'] == 'preference':
            return T('mem.pref.' + i['key'], value=kind_name(i['value']) if i['key'] == 'kind' else i['value'])
        return i['text']

    def _recall(self, raw, q, ctx):
        """Everything remembered about the driver, by where it lives: the assistant's own memory (numbered: it can be
        changed or deleted here), the last conversation, and the modules' stores (read here, edited there)."""
        r = self._readonly('recall')       # the read-only tool never reads the driver's memories either
        if r:
            return r
        mode = T('mode.demo' if ctx.demo else 'mode.real')
        r = Reply('recall', title=T('recall.title', mode=mode))
        about = re.search(r'\b(?:de|del|sobre|about)\s+(?!mi\b|me\b)(.+)$', q)
        words = ({w for w in re.findall(r'[a-z0-9]{3,}', about.group(1))} - _STOP) if about else set()
        items = self.memory.items(ctx.demo)
        if words:
            items = [i for i in items if words & set(re.findall(r'[a-z0-9]{3,}', plain(self._item_text(i))))]
        ctx.recall = [i['id'] for i in items[:30]]
        r.add('CONTEXT', T('recall.own', n=len(items)))
        for k, i in enumerate(items[:30], 1):
            r.add('DECLARED', f'{k}. {self._item_text(i)} ({_date(i["updated"] or i["created"])})')
        if not items:
            r.add('INFO', T('recall.own.none'))
        if self.memory.error:
            r.add('NOT_AVAILABLE', T('mem.unreadable', why=T('mem.why.' + self.memory.error)))
        if not words:
            cont = self.memory.continuity(ctx.demo)
            if cont:
                r.add('CONTEXT', T('recall.continuity', date=_date(cont['saved']), n=len(cont.get('recent') or ())))
            r.add('CONTEXT', T('recall.modules'))
            for kind, line, link in self._module_knowledge(ctx):
                r.add(kind, line)
                if link:
                    r.link(*link[:1], **link[1])
        r.add('INFO', T('recall.how'))
        r.sources.append(T('src.memory_file', file=self.memory.path.name if self.memory.path else '—'))
        return r

    def _module_knowledge(self, ctx):
        """[(kind, line, link)] of what the modules keep about this driver, read where it lives (never copied)."""
        from stintoryx.engineering import engineer_v3
        from stintoryx.engineering import engineer_v4 as v4
        from stintoryx.engineering import race_engineer_session as ses
        out = []
        profile, exists = self.sources.profile()
        if exists:
            prio = ', '.join(T('prio.' + p) + (T('prio.at.' + profile['focus'][p]) if p in profile.get('focus', {}) else '')
                             for p in profile['priorities']) or '—'
            stiff = T('recall.stiff', stiff=T('stiff.' + profile['stiffness']),
                      exc=', '.join(profile.get('stiffness_except') or ()) or '—') if profile.get('stiffness') else ''
            out.append(('DECLARED', T('recall.profile', prio=prio, stiff=stiff), (T('mod.link.profile'), MODULE_PAGE['profile'])))
        else:
            out.append(('NOT_AVAILABLE', T('recall.profile.none'), None))
        if ctx.driver:
            data, err = self.sources.style()
            hist = [] if err else engineer_v3.style_history(data, ctx.driver)
            out.append(('DECLARED' if hist else 'NOT_AVAILABLE',
                        T('recall.style', n=len(hist), date=_date(hist[-1]['at'])) if hist else T('recall.style.none'), None))
            if not ctx.demo:
                tdata, terr = self.sources.training()
                goals = [] if terr else [g for g in pc.goals_for(tdata, ctx.driver) if not g.get('closed')]
                out.append(('DECLARED' if goals else 'NOT_AVAILABLE',
                            T('recall.goals', n=len(goals)) if goals else T('recall.goals.none'),
                            (T('link.coach'), {'page': 'coach'})))
        else:
            out.append(('INFO', T('recall.nodriver'), None))
        log, error = self.sources.engineer_log()
        if not error:
            who = (ctx.driver or '').casefold()
            rows = [x for x in log.get('sessions') or () if ses.readable(x) and bool(x.get('demo')) == ctx.demo
                    and (not who or (x['context'][0] or '').casefold() == who)]
            groups = {}
            for x in rows:
                groups.setdefault((x['context'][1] or '', ses.circuit_key(x['context'][2] or '')), []).append(x)
            closed = sum(1 for x in rows if x.get('result'))
            out.append(('REPORTED' if closed else 'NOT_AVAILABLE',
                        T('recall.engineer', n=closed, g=len(groups)) if closed else T('recall.engineer.none'),
                        (T('link.memory'), {'page': 'engineer', 'sub': 'memory'})))
            for (car, track), hist in list(groups.items())[:3]:
                for l in v4.lessons(v4.ledger(hist))[:2]:
                    out.append(('MEASURED' if l['cls'] == 'measured' else 'REPORTED',
                                T('recall.lesson', lesson=T('lesson.' + l['lesson']), param=l['param'],
                                  direction=l['direction'], car=car or '—', track=track or '—'), None))
        if not ctx.demo:
            try:
                manual, _legacy = self.sources.journal(False)
                out.append(('REPORTED' if manual else 'NOT_AVAILABLE',
                            T('recall.journal', n=len(manual)) if manual else T('recall.journal.none'),
                            (T('link.diary'), {'page': 'engineer', 'sub': 'diary'})))
            except Exception:                  # the Journal failing never hides the rest
                out.append(('NOT_AVAILABLE', T('err.read', what=T('what.journal'), why='—'), None))
        return out

    def _resume(self, raw, q, ctx):
        r = self._readonly('resume')
        if r:
            return r
        mode = T('mode.demo' if ctx.demo else 'mode.real')
        r = Reply('resume', title=T('resume.title', mode=mode))
        cont = self.memory.continuity(ctx.demo)
        if not cont:
            r.add('NOT_AVAILABLE', T('resume.none', h=self._hours()))
            return r
        r.add('CONTEXT', T('resume.saved', date=_date(cont['saved'])))
        for t in (cont.get('recent') or ())[-5:]:
            r.add('INFO', T('resume.topic', date=_date(t['at']), title=t['title']))
        if ctx.ident is not None or ctx.strategy or ctx.memory:
            r.add('CONTEXT', T('resume.now'))
            for kind, line in self._context('', q, ctx).lines:
                r.add(kind, line)
        r.add('INFO', T('resume.how'))
        return r

    @staticmethod
    def _hours():
        from stintoryx.engineering.driver_memory import CONTINUITY_HOURS
        return CONTINUITY_HOURS

    # ASSISTANT-CORE-03 · several modules about one focus, each in its own identity ---------------------------------------
    def _overview(self, raw, q, ctx):
        ident, block, idx = self._resolve(raw, q, ctx, 'overview')
        if block:
            return block
        r = self._frame(Reply('overview', title=T('ov.title', ident=ident_label(ident))), ctx, ident)
        r.link(T('link.coach'), page='coach', key=ident['key'])

        def section(head, part, n=6):
            r.add('CONTEXT', head + (f' — {part.context}' if part.context else ''))
            for k, t in part.lines[:n]:
                r.add(k, t)
            r.sources += [x for x in part.sources if x not in r.sources]
            r.links += [x for x in part.links if x not in r.links]
        section(T('ov.catalog'), self._best('', '', ctx), 4)
        log, error = self.sources.engineer_log()
        key, choice = (None, None) if error else self._memory_key('', '', ctx, log)[:2]
        if key is not None:
            section(T('ov.engineer'), self._memory('', '', ctx), 7)
            r.add('INFO', T('ov.cross'))
        else:
            r.add('CONTEXT', T('ov.engineer'))
            if choice is not None:
                ctx.pending = ctx.pending_intent = None    # several Engineer memories: never a choice inside a summary
                r.add('INFO', T('ov.engineer.many', n=len(choice.lines) - 1))
            else:
                r.add('NOT_AVAILABLE', T('memory.unreadable', why=error) if error else
                      T('memory.none', where=f' — {ident_label(ident)}', mode=T('mode.demo' if ctx.demo else 'mode.real')))
        from stintoryx.engineering import engineer_v4 as v4
        profile, exists = self.sources.profile()
        prefs = v4.preferences(profile, ident['circuit']) if exists else None
        r.add('CONTEXT', T('ov.prefs'))
        if prefs and (prefs['areas'] or prefs['stiffness']):
            areas = ', '.join(T('area.' + a) + (T('prio.at.' + sp) if sp else '') for a, sp in prefs['areas'].items())
            stiff = '' if not prefs['stiffness'] else T('ov.stiff.' + prefs['stiffness_from'],
                                                         stiff=T('stiff.' + prefs['stiffness']), circuit=prefs['excepted'] or '')
            r.add('DECLARED', T('ov.prefs.row', areas=areas or '—', stiff=stiff))
        else:
            r.add('NOT_AVAILABLE', T('recall.profile.none'))
        r.add('CONTEXT', T('ov.goals'))
        goals = self._goals(ctx, ident, idx)
        for g in goals[:3]:
            r.add('DECLARED', T('goal.row', cat=T('cat.' + str(g.get('category'))), metric=T('metric.' + str(g.get('metric'))),
                                base=_num(g.get('baseline'), 3), date=_date((g.get('base_session') or {}).get('date'))))
        if not goals:
            r.add('NOT_AVAILABLE', T('ov.goals.none') if ctx.driver and not ctx.demo else T('goal.nodriver'))
        section(T('ov.journal'), self._journal('', '', ctx), 4)
        words = _words(ident['circuit']) | _words(ident['layout']) | _words(ident['car'])
        notes = [i for i in self.memory.items(ctx.demo, 'note') if getattr(self, '_writable', False)
                 and words & set(re.findall(r'[a-z0-9]{3,}', plain(i['text'])))]
        if notes:
            r.add('CONTEXT', T('ov.notes'))
            for i in notes[:3]:
                r.add('DECLARED', i['text'])
        r.add('INFO', T('ov.apart'))
        return r

    # conversation --------------------------------------------------------------------------------------------------------
    def _help(self, raw, q, ctx):
        r = Reply('help', title=T('help.title'))
        for line in T('help.body').split('\n'):
            r.add('INFO', line[2:] if line.startswith('- ') else line)
        r.add('INFO', T('help.memory'))
        return r

    def _context(self, raw='', q='', ctx=None):
        r = Reply('context', title=T('ctx.focus', ident='', kind='').rstrip(': '))
        if ctx.ident is None and ctx.strategy is None:
            r.add('CONTEXT', T('ctx.none'))
        if ctx.ident is not None:
            kind = T('ctx.kind', kind=kind_name(ctx.kind)) if ctx.kind else ''
            r.add('CONTEXT', T('ctx.focus', ident=ident_label(ctx.ident), kind=kind))
        if ctx.strategy is not None:
            r.add('CONTEXT', T('ctx.focus', ident=' · '.join(map(str, ctx.strategy)), kind=''))
        if ctx.memory is not None:
            r.add('CONTEXT', T('memory.ctx', car=ctx.memory[0] or '—', track=ctx.memory[1] or '—',
                               driver=ctx.memory[2] or '—', mode=T('mode.demo' if ctx.demo else 'mode.real')))
        if ctx.driver or ctx.demo or re.search(r'\bmod[oe]\b', q):
            r.add('CONTEXT', T('ctx.driver', driver=ctx.driver or '—', mode=T('mode.demo' if ctx.demo else 'mode.real')))
        return r

    def _reset(self, raw, q, ctx):
        if getattr(self, '_writable', False):
            self.memory.clear_continuity(ctx.demo)       # ASSISTANT-CORE-03: not resumed after a restart either
        ctx.ident = ctx.kind = ctx.strategy = ctx.driver = ctx.pending = ctx.pending_intent = ctx.last = None
        ctx.memory = ctx.recall = None
        ctx.demo = False
        if getattr(self, '_writable', False):         # ASSISTANT-CORE-03: declared preferences outlive the context
            ctx.driver = self.memory.preference('driver', False)
            ctx.kind = self.memory.preference('kind', False)
        r = Reply('reset', title=T('ctx.reset'))
        return r

    def _why(self, ctx):
        last = ctx.last
        r = Reply('why', title=T('why.title', intent=last.title or last.intent))
        counts = {}
        for k, _t_ in last.lines:
            counts[k] = counts.get(k, 0) + 1
        r.add('INFO', ', '.join(f'{label(k)} ×{n}' for k, n in counts.items() if k != 'INFO') or '—')
        for s in last.sources:
            r.add('INFO', s)
        r.add('INFO', T('why.labels'))
        return r

"""ENGINEER-AI-04: structured evidence and its deterministic physical verification (no Qt, no model).

The existing engines (performance coach, Competition bar review and plan, training goals, session A/B comparison,
Guided session proposals) already compute every value; this module only gives each of them a structured form next to
its text, with a CLASS that says how far a conclusion may go:
  fact          a measured or calculated value (your sector median against your best sector);
  correlation   an association (what your fast laps did in a braking zone): never a cause, never time per lap;
  hypothesis    a proposal of the rules (exploratory, reversible);
  recommendation a drill or test to run;
  demonstrated  only what Stintoryx measured as a result (a BACKED rule, a goal reached/sustained by its evaluation).
Evidence: {'q', 'unit', 'cls', 'yours', 'ref', 'ref_name'} (+ 'zone', 'sector', 'loss' for time, 'a'/'b' with their
names for an A/B comparison, 'baseline'/'target'/'series' for a goal).

check(claim, cited_facts) reads a claim in plain words (ES/EN) and compares what it states with that evidence:
units, magnitudes, signs, who is higher/lower/earlier/later, time losses, before/after and goals. Any LLM may write
the words; it never becomes the authority on the data: a wrong statement is rejected, and the correction is the
engine's own fact, never a rewording by the model.
"""
from __future__ import annotations

import re

TIME_Q = ('lap_time', 'sector_time', 'segment_time')   # the only quantities whose differences are time per lap
SCOPED_Q = ('segment_time',)                  # COACH-02: a lab segment's time; a loss must name its segment
_LAP_TOTAL = re.compile(r'\btotal\b|toda la vuelta|vuelta (?:completa|entera)|en la vuelta\b|whole lap|entire lap|full lap|over the lap|lap total|in the lap\b')
UNITS = {'s': ('s', 'seg', 'segundo', 'segundos', 'sec', 'second', 'seconds'), 'm': ('m', 'metro', 'metros', 'meters'),
         'km/h': ('km/h', 'kmh'), 'laps': ('vuelta', 'vueltas', 'lap', 'laps'), '%': ('%',)}
CONTRACT = 'nexo.engineer_claims/2'


# -- structured evidence from the existing engines ------------------------------------------------------------------
def from_opportunity(o):
    """A performance-coach opportunity (stintoryx.driving.performance_coach.opportunities)."""
    if o['kind'] == 'consistency':
        return {'q': 'lap_time', 'unit': 's', 'cls': 'fact', 'yours': o['median'], 'ref': o['best'], 'ref_name': 'best',
                'loss': o['size']}
    if o['kind'] == 'sector':
        return {'q': 'sector_time', 'unit': 's', 'cls': 'fact', 'sector': o['sector'], 'yours': o['value'],
                'ref': o['best'], 'ref_name': 'best', 'loss': o['size']}
    q = {'min_kmh': 'min_speed', 'brake_m': 'brake_point', 'gas_s': 'gas_delay'}[o['metric']]
    unit = {'min_speed': 'km/h', 'brake_point': 'm', 'gas_delay': 's'}[q]
    return {'q': q, 'unit': unit, 'cls': 'correlation', 'zone': o['zone'], 'yours': o['value'], 'ref': o['best'],
            'ref_name': 'fast_laps'}


def from_review(r):
    """A Competition bar plan-against-race row (stintoryx.strategy.competition.review)."""
    if r['planned'] is None or r['actual'] is None:
        return None
    q = {'laps': 'laps', 'stops': 'stops', 'lap_s': 'lap_time', 'nrg_per_lap': 'energy', 'max_stint': 'max_stint'}[r['key']]
    unit = {'laps': 'laps', 'stops': 'stops', 'lap_time': 's', 'energy': '%', 'max_stint': 'laps'}[q]
    return {'q': q, 'unit': unit, 'cls': 'fact', 'yours': r['actual'], 'ref': r['planned'], 'ref_name': 'plan'}


def from_goal(g):
    """A training goal with its evaluation (stintoryx.driving.performance_coach): distance to the reference, lower is better."""
    rows = [(r['date'][:10], r['value']) for r in (g.get('evaluation') or {}).get('rows') or () if r.get('value') is not None]
    status = (g.get('evaluation') or {}).get('status')
    return {'q': 'goal_distance', 'unit': {'min_kmh': 'km/h', 'brake_m': 'm'}.get(g['metric'], 's'),
            'cls': 'demonstrated' if status in ('sustained', 'reached') else 'fact', 'zone': g.get('zone'),
            'baseline': g['baseline'], 'target': g['target'], 'series': rows, 'status': status}


def from_segment(row):
    """A lab segment (stintoryx.driving.performance_lab.table row): median segment time against your fast reference (median of
    your fastest laps there), CALCULATED from interpolated GPS Time at fixed Lap Dist; loss = that gap, in that
    segment only (never a lap total)."""
    return {'q': 'segment_time', 'unit': 's', 'cls': 'fact', 'zone': row['seg'], 'yours': row['median'],
            'ref': row['fast'], 'ref_name': 'fast_laps', 'loss': row['gap'], 'from_m': row['from_m'], 'to_m': row['to_m']}


def from_compare(q, a, b, a_name, b_name, sector=None, zone=None):
    unit = {'sector_time': 's', 'lap_time': 's', 'min_speed': 'km/h', 'brake_point': 'm', 'segment_time': 's'}[q]
    return {'q': q, 'unit': unit, 'cls': 'fact', 'a': a, 'b': b, 'a_name': a_name, 'b_name': b_name,
            'sector': sector, 'zone': zone}


# -- reading a claim ----------------------------------------------------------------------------------------------------
def _plain(text):
    import unicodedata
    t = unicodedata.normalize('NFKD', text or '').encode('ascii', 'ignore').decode('ascii').lower()
    return re.sub(r'(\d),(\d)', r'\1.\2', t)


_WORDNUM = {'una': 1, 'un': 1, 'uno': 1, 'one': 1, 'dos': 2, 'two': 2, 'tres': 3, 'three': 3, 'cuatro': 4, 'four': 4}
_NUM = re.compile(r'(?<![\w.])(\d+(?:\.\d+)?|una|un|uno|one|dos|two|tres|three|cuatro|four)(?![\w])'
                  r'(?:\s*(km/h|kmh|segundos?|seg|sec(?:onds?)?|s|metros?|meters|m|vueltas?|laps?|%)(?![\w/]))?')
_Q = {'gas_delay': r'vuelv\w* al gas|vuelta al gas|retorno al gas|reaplic\w*|acelerador|abr\w* (?:el )?gas|throttle|'
                   r'back on the (?:gas|power)|on the gas',
      'brake_point': r'punto de frenada|frena\w*|frenan|braking point|brak\w*',
      'min_speed': r'velocidad minima|de minima|\bminima\b|minimum speed|min(?:imum)? speed|apex speed',
      'sector_time': r'\bsector\b',
      'segment_time': r'\btramos?\b|\bsegments?\b',
      'lap_time': r'vuelta mediana|mediana de vuelta|tu mediana|vuelta media|tiempo de vuelta|mejor vuelta|lap time|'
                  r'median lap|best lap|\bmediana\b|por vuelta',
      'laps': r'\bvueltas?\b|\blaps?\b', 'max_stint': r'\bstint\b', 'stops': r'parada|\bstops?\b',
      'energy': r'energia|energy', 'goal_distance': r'distancia|objetivo|\bmeta\b|\bgoal\b|target|referencia'}
_REF = re.compile(r'(?:\btus?\s+|\byour\s+)?(?:vueltas? (?:mas )?rapidas|tus mejores vueltas|mejor vuelta|mejor sector|tu mejor\b|fast(?:est)? laps|'
                  r'best lap|best sector|best\b|\bel plan\b|\bdel plan\b|al plan\b|planificad\w*|previst\w*|\bplan\b|referencia|reference)')
_YOU = re.compile(r'\btu\b|\btus\b|\bte\b|\byou\b|\byour\b|\bvuelves|\bllevas|\bfrenas|\breaplicas|\bdiste|\bcompletaste|'
                  r'\bcarrera\b|\brace\b|\bmediana\b|\bmedian\b')
_STRIP = re.compile(r'stint mas largo|longest stint|vuelta media limpia|mejor vuelta|mejor sector|mejores vueltas|'
                    r'vueltas? (?:mas )?rapidas|fast(?:est)? laps|best lap|best sector|tu mejor|your best')
_HIGHER = (r'mas tarde|despues|mayor|superior|super[oóa]\w*|superaste|exced\w*|exceed\w*|mas alt\w*|sube|subio|subiste|aumenta\w*|later|higher|greater|more|longer|'
           r'mas larg\w*|excesiv\w*|demasiad\w* alt\w*|too high|de mas\b|\bmas\b')
_LOWER = (r'antes|mas pronto|menor|inferior|mas baj\w*|bajas?\b|bajo\b|bajaste|reduc\w*|earlier|lower|fewer|less|'
          r'decrease\w*|shorter|mas cort\w*|qued\w* cort\w*|corto de|short of|insuficiente|too low|\bmenos\b')
_FAST, _SLOW = r'mas rapid\w*|faster|quicker', r'mas lent\w*|slower'
_EQUAL = (r'\bigual\w*|identic\w*|coincid\w*|exactamente|sin desviacion|todas las|completaste|cumpliste|same as|equal|'
          r'matched|all the')
_LOSS = re.compile(r'pierd\w*|perdi\w*|perdid\w*|perdida|ganas\b|gana\b|ganan\b|ganaria\w*|ganar\b|\blose\b|losing|\blost\b|'
                   r'\bgain\w*|cuesta\w*|\bcosts?\b')
_FROM_TO = re.compile(r'\bde\s+(\d+(?:\.\d+)?)\s*(?:\S+\s+)?a\s+(\d+(?:\.\d+)?)|\bfrom\s+(\d+(?:\.\d+)?)\s*(?:\S+\s+)?to\s+(\d+(?:\.\d+)?)')
_REACHED = re.compile(r'(alcanzad\w*|alcanzaste|cumplid\w*|logrado|lograste|superad\w*|reached|achieved|met)\b')
_NEG = re.compile(r'\b(?:no|aun no|todavia no|not|yet to)\s+(?:\w+\s+){0,2}$')
_COND = re.compile(r'\b(?:si|if)\b[^,;:]*')


def _numbers(s):
    out = []
    for m in _NUM.finditer(s):
        raw = m.group(1)
        value = float(_WORDNUM[raw]) if raw in _WORDNUM else float(raw)
        unit = m.group(2)
        norm = next((u for u, names in UNITS.items() if unit and unit.rstrip('s') in [x.rstrip('s') for x in names]), None)
        if raw in _WORDNUM and norm is None:
            continue                                 # "un paso", "una tanda": not a value
        dec = len(raw.split('.')[1]) if '.' in raw else 0
        out.append({'v': value, 'unit': norm, 'pos': m.start(), 'end': m.end(), 'tol': 0.5 * 10 ** -dec + 1e-9})
    return out


def _close(a, b, tol=1e-9):
    """Two engine values are the same only when equal; a stated number (`tol` from its own decimals) when its
    rounding allows it ("0.4" for 0.41 s, never "3052" for 3061 m)."""
    return abs(a - b) <= tol


def _relation(s, q):
    """('higher' | 'lower' | 'equal', position) of the first comparison word, in the quantity's own sense."""
    hits = []
    for rel, rx in (('equal', _EQUAL), ('higher', _HIGHER), ('lower', _LOWER)):
        hits += [(m.start(), -len(m.group(0)), rel) for m in re.finditer(rx, s)]
    timeish = q in TIME_Q or q in ('gas_delay',)
    for rx, rel in ((_FAST, 'lower' if timeish else 'higher'), (_SLOW, 'higher' if timeish else 'lower')):
        hits += [(m.start(), -len(m.group(0)), rel) for m in re.finditer(rx, s)]
    if not hits:
        return None, None
    pos, _l, rel = sorted(hits)[0]
    return rel, pos


def _subject(s, upto, ev):
    """Whose value the sentence speaks about first: 'ref'/'yours', or 'a'/'b' for an A/B comparison."""
    head = s[:upto] if upto is not None else s
    if 'a' in ev:
        cand = []
        for name, k in ((ev['a_name'], 'a'), (ev['b_name'], 'b')):
            t = re.search(r'(\d{1,2})[:_.h](\d{2})(?!.*\d{1,2}[:_.h]\d{2})', _plain(name))
            m = re.search(rf'\b{t.group(1)}[:_.h]?{t.group(2)}\b', s) if t else None
            if m:
                cand.append((m.start(), k))
        return min(cand)[1] if cand else None
    r, y = _REF.search(head), _YOU.search(head)
    if r and (not y or r.start() <= y.start() or (y and r.start() < y.end())):
        return 'ref'
    return 'yours'


def _pair(ev):
    return (ev['a'], ev['b']) if 'a' in ev else (ev.get('yours'), ev.get('ref'))


def _sentences(text):
    t = _COND.sub(' ', _plain(text))                   # a condition states nothing about the data
    return [x for x in re.split(r'(?<!\d)[.;!?](?!\d)', t) if x.strip()]


def _clauses(sentence):
    return [x for x in re.split(r',?\s(?:pero|mientras que|aunque|but|while|whereas)\s', sentence) if x.strip()]


def _bind(sentence, evidence):
    """The cited evidence this sentence talks about (zone/sector named, or the only one of a mentioned quantity)."""
    z = re.search(r'\bz(\d{1,2})\b', sentence)
    sec = re.search(r'\bsector\s*(\d)', sentence)
    cands = [e for e in evidence if re.search(_Q[e['q']], sentence)]
    if z:
        cands = [e for e in cands if (e.get('zone') or '').lower() == f'z{z.group(1)}'] or \
                [e for e in evidence if (e.get('zone') or '').lower() == f'z{z.group(1)}']
    if sec:
        cands = [e for e in cands if e.get('sector') == int(sec.group(1))] or cands
    return cands[0] if len(cands) == 1 else (cands[0] if cands and len({e['q'] for e in cands}) == 1 and z else None)


def check(claim, facts):
    """None when what the claim states agrees with its cited evidence, else the reason: unit | swapped | direction |
    magnitude | not_time_loss | segment_scope | loss_value | temporal | not_reached | assert_mismatch. A claim about evidence it does
    not cite, or that Stintoryx has no structure for, is left to the other checks (None here)."""
    evidence = [dict(e, fact=f['id']) for f in facts for e in f.get('data') or ()]
    if not evidence:
        return None
    why = _check_assert(claim.get('assert'), evidence)
    if why:
        return why
    for sentence in _sentences(claim.get('text', '')):
        prev = None
        for clause in _clauses(sentence):
            ev = _bind(clause, evidence) or prev
            if ev is None and len(evidence) == 1 and (_numbers(clause) or _relation(clause, evidence[0]['q'])[0]):
                ev = evidence[0]
            if ev is None:
                continue
            prev = ev
            why = _check_sentence(clause, ev)
            if why:
                return why
    return None


def _check_sentence(s, ev):
    nums = _numbers(s)
    if ev['q'] == 'goal_distance':
        return _check_goal(s, ev, nums)
    yours, ref = _pair(ev)
    if yours is None or ref is None:
        return None
    # units: a value of this evidence written with another unit
    for n in nums:
        if n['unit'] and n['unit'] != ev['unit'] and any(_close(n['v'], x, n['tol']) for x in (yours, ref)) and \
                not (ev['unit'] == 'laps' and n['unit'] == 'laps'):
            return 'unit'
    # time per lap: only lap and sector times are time; a telemetry difference is not
    if _LOSS.search(s) and any(n['unit'] == 's' for n in nums):
        if ev['q'] not in TIME_Q:
            return 'not_time_loss'
        if ev['q'] in SCOPED_Q:
            named = set(re.findall(r'\bz(\d{1,2})\b', s))
            if not named and not re.search(r'\btramo|\bsegment', s):
                return 'segment_scope'             # a segment's loss stated as if it were the lap's
            if named and (ev.get('zone') or '').lower().lstrip('z') not in named:
                return 'segment_scope'             # CODEX-UI-REVIEW-01: the loss of another segment than the cited one
            if _LAP_TOTAL.search(s):
                return 'segment_scope'             # CODEX-UI-REVIEW-01: a segment's loss given as the lap total
        stated = [n for n in nums if n['unit'] == 's' and not any(_close(n['v'], x, n['tol']) for x in (yours, ref))]
        good = [x for x in (ev.get('loss'), abs(yours - ref)) if x is not None]
        if stated and not any(_close(n['v'], g, n['tol']) for n in stated for g in good):
            return 'loss_value'
    strip = _STRIP.sub(lambda m: ' ' * len(m.group(0)), s)
    rel, pos = _relation(strip, ev['q'])
    subject = _subject(s, pos, ev)
    # pairs "X frente a Y": X is the sentence's subject, Y the other side
    for m in re.finditer(r'(\d+(?:\.\d+)?)\s*(?:km/h|s|m)?\s*(?:frente a|vs\.?|contra|against|compared to|and)\s*'
                         r'(?:tus?\s+|your\s+)?(\d+(?:\.\d+)?)', s):
        x, y = float(m.group(1)), float(m.group(2))
        first, second = (yours, ref) if subject in ('yours', 'a') else (ref, yours)
        tx = 0.5 * 10 ** -(len(m.group(1).split('.')[1]) if '.' in m.group(1) else 0)
        ty = 0.5 * 10 ** -(len(m.group(2).split('.')[1]) if '.' in m.group(2) else 0)
        if _close(x, second, tx) and _close(y, first, ty) and not _close(first, second):
            return 'swapped'
    # single values next to a side: "en tus vueltas rápidas 0,62 s"
    for n in nums:
        before = s[max(0, n['pos'] - 45):n['pos']]
        side = None
        r_m, y_m = list(_REF.finditer(before)), list(_YOU.finditer(before))
        if 'a' not in ev:
            last_r = r_m[-1].end() if r_m else -1
            last_y = y_m[-1].end() if y_m else -1
            side = 'ref' if last_r > last_y else 'yours' if last_y > last_r else None
        if side and not _close(yours, ref):
            mine, other = (yours, ref) if side == 'yours' else (ref, yours)
            if _close(n['v'], other, n['tol']) and not _close(n['v'], mine, n['tol']) and not re.search(r'frente a|vs|contra|against', s[n['end']:n['end'] + 14]):
                if not re.search(r'frente a|vs|contra|against', s[max(0, n['pos'] - 14):n['pos']]):
                    return 'swapped'
    if rel is None or subject is None:
        return None
    first, second = (yours, ref) if subject in ('yours', 'a') else (ref, yours)
    if subject == 'b':
        first, second = ev['b'], ev['a']
    negated = bool(_NEG.search(strip[:pos]))
    if _comparison_holds(first, second, rel) == negated:
        return 'direction'
    if negated or rel == 'equal':
        return None
    # the size stated right next to the comparison ("0,21 s después", "23 m antes", "una vuelta menos")
    near = [n for n in nums if 0 <= pos - n['end'] <= 14]
    delta = abs(first - second)
    if near and not any(_close(n['v'], delta, n['tol']) or (ev.get('loss') is not None and _close(n['v'], ev['loss'], n['tol']))
                        or any(_close(n['v'], x, n['tol']) for x in (first, second)) for n in near):
        return 'magnitude'
    return None


def _check_goal(s, ev, nums):
    values = [ev['baseline']] + [v for _d, v in ev['series']]
    for m in _FROM_TO.finditer(s):
        raw = [x for x in m.groups() if x is not None][:2]
        a, b = [float(x) for x in raw]
        ta, tb = [0.5 * 10 ** -(len(x.split('.')[1]) if '.' in x else 0) + 1e-9 for x in raw]
        ia = next((i for i, v in enumerate(values) if _close(v, a, ta)), None)
        ib = next((i for i, v in enumerate(values) if _close(v, b, tb)), None)
        if ia is not None and ib is not None and ia > ib:
            return 'temporal'                        # "de A a B" with B recorded before A
        rel, _p = _relation(s[:m.start()] + ' ' + s[m.end():], 'goal_distance')
        if rel in ('higher', 'lower') and (rel == 'higher') != (b > a):
            return 'direction'
    for m in _REACHED.finditer(s):
        if _NEG.search(s[:m.start()]):
            continue
        last = values[-1]
        if ev['target'] is not None and last > ev['target'] and ev.get('status') != 'reached':
            return 'not_reached'
    return None


def _comparison_holds(first, second, relation):
    if _close(first, second):
        return relation == 'equal'
    return relation == ('higher' if first > second else 'lower')


def _check_assert(a, evidence):
    """The optional structured part of a claim (contract nexo.engineer_claims/2): every value it gives must be the
    evidence's own value and its relation the evidence's own sign."""
    if a is None:
        return None
    if not isinstance(a, dict):
        return 'assert_mismatch'
    ev = next((e for e in evidence if e['fact'] == a.get('fact') and e['q'] == a.get('quantity')), None)
    if ev is None:
        return 'assert_mismatch'
    yours, ref = _pair(ev)
    sides = {'yours': yours, 'reference': ref, 'a': ev.get('a'), 'b': ev.get('b')}
    subject = a.get('subject')
    if not isinstance(subject, str) or sides.get(subject) is None:
        return 'assert_mismatch'
    mine = sides[a['subject']]
    other = ref if a['subject'] == 'yours' else yours if a['subject'] == 'reference' else \
        ev.get('b') if a['subject'] == 'a' else ev.get('a')
    if 'value' in a and (type(a['value']) not in (int, float) or not _close(a['value'], mine, 0.005)):
        return 'assert_mismatch'
    if 'relation' in a and (other is None or not _comparison_holds(mine, other, a['relation'])):
        return 'assert_mismatch'
    return None


ASSERT_SCHEMA = {'type': 'object', 'properties': {
    'fact': {'type': 'string'}, 'quantity': {'type': 'string', 'enum': list(_Q)},
    'subject': {'type': 'string', 'enum': ['yours', 'reference', 'a', 'b']},
    'relation': {'type': 'string', 'enum': ['higher', 'lower', 'equal']}, 'value': {'type': 'number'}}}

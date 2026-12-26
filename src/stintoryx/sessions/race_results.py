"""STINT-01: LMU session results (UserData/Log/Results/*.xml), read-only and safely parsed. No Qt.

Safety at the trust boundary (files written by the game, but still untrusted input):
* size and structure caps; the file is decoded HERE, strictly, from one of a few encodings (a byte order mark wins
  over the declared one), and expat always gets the same checked text as UTF-8: it never detects an encoding itself;
* every LMU result starts with the same INERT document type: <!DOCTYPE rF [<!ENTITY rFEnt "rFactor Entity">]>
  (observed identical in all 308 local files, never referenced). Exactly that block, right after the XML
  declaration, is removed; ANY other DOCTYPE or ENTITY anywhere is rejected ('dtd_rejected') before parsing,
  whatever the encoding, so no entity can be expanded;
* a malformed file is skipped with its reason, never repaired or guessed.
What is read is MEASURED by LMU (its classification, laps, sectors, pit stops, incidents); statistics over many
files are CALCULATED here. Other drivers' names are shown, never stored by Stintoryx.
"""
from __future__ import annotations

from math import isfinite
import json
import re
from pathlib import Path
from statistics import median

MAX_BYTES = 32 * 1024 * 1024
MAX_FILES = 2000
MAX_MARKUP = 2_000_000      # '<' in one file (real races: under 50 000)
_DECL = re.compile(r'<\?xml[^>]*\?>\s*')
_ENCODING = re.compile(rb'<\?xml[^>]*?\sencoding\s*=\s*["\']([A-Za-z0-9._-]+)["\']')
_ENCODINGS = ('utf-8', 'us-ascii', 'iso-8859-1', 'windows-1252')
_KNOWN_DTD = ('<!DOCTYPE rF [\n<!ENTITY rFEnt "rFactor Entity">\n]>',
              '<!DOCTYPE rF [\r\n<!ENTITY rFEnt "rFactor Entity">\r\n]>')
_CONTACT = re.compile(r'reported contact \((\d+(?:\.\d+)?)\)')
_INCIDENT = re.compile(r'^(.*?)\s?\((\d+)\) reported contact \((\d+(?:\.\d+)?)\) with '
                       r'(?:another vehicle (.*?)\(\d+\)|(.*))$')
SESSION_KINDS = ('Race', 'Qualify', 'Warmup', 'Practice')


def _decode(raw: bytes) -> str:
    if raw.startswith((b'\xff\xfe\0\0', b'\0\0\xfe\xff')):      # UTF-32 (its first two bytes also read as UTF-16)
        raise ValueError('unsupported_encoding')
    if raw.startswith(b'\xef\xbb\xbf'):
        encoding = 'utf-8-sig'
    elif raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        encoding = 'utf-16'
    elif raw.startswith((b'<\0', b'\0<')):
        encoding = 'utf-16-le' if raw[0] else 'utf-16-be'
    else:
        m = _ENCODING.match(raw)
        encoding = m.group(1).decode('ascii').lower() if m else 'utf-8'
        if encoding not in _ENCODINGS:
            raise ValueError('unsupported_encoding')
    try:
        return raw.decode(encoding)
    except UnicodeDecodeError:
        raise ValueError('malformed') from None


def safe_text(raw: bytes) -> str:
    """The document without its declaration and LMU's inert DTD; ValueError('dtd_rejected') for any other DTD/ENTITY."""
    text = _decode(raw)
    if '\0' in text:
        raise ValueError('malformed')
    m = _DECL.match(text)
    body = text[m.end():] if m else text
    for dtd in _KNOWN_DTD:
        if body.startswith(dtd):
            body = body[len(dtd):]
            break
    if '<!DOCTYPE' in body or '<!ENTITY' in body or '<!doctype' in body[:4096].lower():
        raise ValueError('dtd_rejected')
    if body.count('<') > MAX_MARKUP:
        raise ValueError('too_complex')
    return body


def _float(text):
    try:
        v = float(text)
    except (TypeError, ValueError):
        return None
    return v if isfinite(v) else None


def _int(text):
    try:
        return int(text)
    except (TypeError, ValueError):
        return None


def _kind(tag):
    return next((k for k in SESSION_KINDS if tag.startswith(k)), None)


def parse(path, player_laps_only=False) -> dict:
    """One result file -> {'file', 'time', 'track', 'course', 'event', 'game_version', 'sessions': [...]}.
    `player_laps_only`: the other cars come without their laps (their header fields are complete) - what the
    listing needs (summary() reads only the player's laps); every analysis reads the whole file."""
    import xml.etree.ElementTree as ET
    path = Path(path)
    if not path.is_file():
        raise ValueError('invalid_file')
    with path.open('rb') as stream:                      # bounded on the open file: it may grow after any check
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError('invalid_file')
    body = safe_text(raw)
    try:
        root = ET.fromstring(body.encode('utf-8'), parser=ET.XMLParser(encoding='utf-8'))
    except ET.ParseError:
        raise ValueError('malformed') from None
    rr = root.find('RaceResults') if root.tag == 'rFactorXML' else None
    if rr is None:
        raise ValueError('not_lmu_results')
    out = {'file': path.name, 'time': (rr.findtext('TimeString') or '').strip(),
           'timestamp': _int(rr.findtext('DateTime')), 'track': (rr.findtext('TrackVenue') or '').strip(),
           'course': (rr.findtext('TrackCourse') or '').strip(), 'event': (rr.findtext('TrackEvent') or '').strip(),
           'setting': (rr.findtext('Setting') or '').strip(), 'game_version': (rr.findtext('GameVersion') or '').strip(),
           'sessions': []}
    for node in rr:
        kind = _kind(node.tag)
        if kind is None or node.find('Driver') is None:
            continue
        drivers = [_driver(d, not player_laps_only or (d.findtext('isPlayer') or '').strip() == '1')
                   for d in node.findall('Driver')]
        contacts = _contacts(node.find('Stream'), next((d['name'] for d in drivers if d['player']), None))
        out['sessions'].append({'tag': node.tag, 'kind': kind, 'time': (node.findtext('TimeString') or '').strip(),
                                'timestamp': _int(node.findtext('DateTime')),      # UTC epoch written by LMU
                                'minutes': _int(node.findtext('Minutes')), 'laps_setting': _int(node.findtext('Laps')),
                                'drivers': drivers, 'player_contacts': contacts,
                                'incidents': incidents(node.find('Stream'))})
    return out


def _driver(d, with_laps=True):
    laps = []
    for lap in d.findall('Lap') if with_laps else ():
        a = lap.attrib
        laps.append({'num': _int(a.get('num')), 'position': _int(a.get('p')), 'time_s': _float((lap.text or '').strip()),
                     'et': _float(a.get('et')),                    # session time when the lap ended (RACE-LOG-02)
                     's1': _float(a.get('s1')), 's2': _float(a.get('s2')), 's3': _float(a.get('s3')),
                     'fuel': _float(a.get('fuel')), 'fuel_used': _float(a.get('fuelUsed')),
                     've': _float(a.get('ve')), 've_used': _float(a.get('veUsed')),
                     'pit': a.get('pit') == '1',
                     'wear': [_float(a.get(k)) for k in ('twfl', 'twfr', 'twrl', 'twrr')],
                     'compound': [a.get(k) for k in ('FL', 'FR', 'RL', 'RR')]})
    t = lambda k: (d.findtext(k) or '').strip()
    return {'name': t('Name'), 'player': t('isPlayer') == '1', 'car': t('CarType'), 'vehicle': t('VehName'),
            'car_class': t('CarClass'), 'number': t('CarNumber'), 'team': t('TeamName'),
            'position': _int(t('Position')), 'class_position': _int(t('ClassPosition')),
            'grid': _int(t('GridPos')), 'class_grid': _int(t('ClassGridPos')), 'laps_done': _int(t('Laps')),
            'pitstops': _int(t('Pitstops')), 'finish': t('FinishStatus'), 'dnf_reason': t('DNFReason'),
            'best_lap_s': _float(t('BestLapTime')), 'laps': laps}


def incidents(stream):
    """RACE-LOG-02: every contact LMU reported in a session stream: et, who, magnitude and the other party."""
    out = []
    for inc in stream.findall('Incident') if stream is not None else ():
        m = _INCIDENT.match((inc.text or '').strip())
        if m:
            out.append({'et': _float(inc.get('et')), 'driver': m.group(1), 'slot': _int(m.group(2)),
                        'magnitude': _float(m.group(3)), 'other': (m.group(4) or m.group(5) or '').strip()})
    return out


def _contacts(stream, player):
    """The player's reported contacts in the session stream: count and the largest magnitude LMU wrote."""
    if stream is None or not player:
        return {'count': 0, 'max_magnitude': None}
    mags = []
    for inc in stream.findall('Incident'):
        text = inc.text or ''
        if text.startswith(player + '(') or text.startswith(player + ' ('):
            m = _CONTACT.search(text)
            mags.append(float(m.group(1)) if m else None)
    known = [m for m in mags if m is not None]
    return {'count': len(mags), 'max_magnitude': max(known) if known else None}


def summary(result) -> list:
    """One row per session with the player in it (what the History table shows)."""
    rows = []
    for s in result['sessions']:
        me = next((d for d in s['drivers'] if d['player']), None)
        if me is None:
            continue
        valid = [lap['time_s'] for lap in me['laps'] if lap['time_s']]
        cls = [d for d in s['drivers'] if d['car_class'] == me['car_class']]
        rows.append({'file': result['file'], 'time': s['time'] or result['time'], 'timestamp': result['timestamp'],
                     'track': result['track'], 'course': result['course'], 'session': s['tag'], 'kind': s['kind'],
                     'car': me['car'], 'vehicle': me['vehicle'], 'car_class': me['car_class'],
                     'position': me['position'], 'class_position': me['class_position'], 'class_size': len(cls),
                     'field_size': len(s['drivers']), 'grid': me['grid'], 'laps_done': me['laps_done'],
                     'valid_laps': len(valid), 'best_lap_s': me['best_lap_s'] or (min(valid) if valid else None),
                     'median_lap_s': round(median(valid), 3) if valid else None, 'pitstops': me['pitstops'],
                     'finish': me['finish'], 'contacts': s['player_contacts']['count'],
                     'max_contact': s['player_contacts']['max_magnitude']})
    return rows


def stats(rows) -> list:
    """CALCULATED per car + track + session kind: sessions, best and median of best laps, race results."""
    groups = {}
    for r in rows:
        groups.setdefault((r['car'], r['track'], r['kind']), []).append(r)
    out = []
    for (car, track, kind), items in sorted(groups.items()):
        best = [r['best_lap_s'] for r in items if r['best_lap_s']]
        races = [r for r in items if kind == 'Race']
        out.append({'car': car, 'track': track, 'kind': kind, 'sessions': len(items),
                    'best_lap_s': min(best) if best else None,
                    'median_best_lap_s': round(median(best), 3) if best else None,
                    'laps': sum(r['laps_done'] or 0 for r in items),
                    'finished': sum(1 for r in races if (r['finish'] or '').lower().startswith('finished')),
                    'dnf': sum(1 for r in races if (r['finish'] or '').upper() == 'DNF'),
                    'best_class_position': min((r['class_position'] for r in races if r['class_position']),
                                               default=None),
                    'contacts': sum(r['contacts'] for r in items)})
    return out


def scan(directory=None, files=()) -> dict:
    """All result files of a folder (or the given files): rows + skipped reasons (no file is ever written)."""
    paths = [Path(f) for f in files] if files else sorted(Path(directory).glob('*.xml')) if directory else []
    rows, skipped = [], {}
    for path in paths[:MAX_FILES]:
        try:
            rows += summary(parse(path, player_laps_only=True))
        except ValueError as exc:
            skipped[str(exc)] = skipped.get(str(exc), 0) + 1
        except OSError:
            skipped['unreadable'] = skipped.get('unreadable', 0) + 1
    rows.sort(key=lambda r: r['timestamp'] or 0, reverse=True)
    return {'rows': rows, 'stats': stats(rows), 'skipped': skipped, 'files': min(len(paths), MAX_FILES),
            'truncated': len(paths) > MAX_FILES}


def detail(path, session_tag) -> dict:
    """The player's laps and the class classification of one session (for the detail view)."""
    result = parse(path)
    s = next((x for x in result['sessions'] if x['tag'] == session_tag), None)
    if s is None:
        raise ValueError('session_missing')
    me = next((d for d in s['drivers'] if d['player']), None)
    cls = sorted((d for d in s['drivers'] if me and d['car_class'] == me['car_class']),
                 key=lambda d: (d['class_position'] or 999))
    return {'session': session_tag, 'player': me,
            'class': [{k: d[k] for k in ('name', 'car', 'number', 'class_position', 'laps_done', 'best_lap_s',
                                         'pitstops', 'finish', 'player')} for d in cls[:60]]}


def main():
    import sys
    out = sys.stdout
    try:
        request = json.loads(sys.stdin.readline(1024 * 1024))
        if request.get('mode') == 'detail':
            item = {'type': 'detail', 'detail': detail(request['path'], request['session'])}
        else:
            item = {'type': 'scan', 'scan': scan(request.get('directory'), request.get('files') or ())}
        out.write(json.dumps(item, allow_nan=False) + '\n')
        out.write(json.dumps({'type': 'done'}) + '\n')
    except ValueError as exc:
        reason = str(exc) if str(exc).replace('_', '').isalnum() else 'read_failed'
        out.write(json.dumps({'type': 'error', 'reason': reason}) + '\n')
    except Exception:
        out.write(json.dumps({'type': 'error', 'reason': 'read_failed'}) + '\n')
    out.flush()


if __name__ == '__main__':
    main()

"""ENG-CTX: corner catalogue per circuit and layout (assets/tracks/<dir>/corners.json), with provenance.

What the driver NAMES is matched against the catalogue of the Base's circuit:
* 'resolved'      : one catalogue entry (documented / cartographic name, or a Stintoryx alias of it);
* 'ambiguous'     : the words fit several entries ('Mulsanne' = straight or corner): the engineer asks;
* 'unresolved'    : a known name of ANOTHER circuit's catalogue that is not distinctive ('Dunlop'), or the Base's
                    circuit has no catalogue: kept as the driver said it, never guessed;
* 'other_circuit' : a DISTINCTIVE name documented for another circuit ('Tertre Rouge' on a Fuji Base): a warning.
Numbers ('C3', 'curva 3') are the driver's own labels; they are resolved only where a catalogue documents a
numbering (none does today) and are never the corner detector's C<n>. Positions (chainage_m) are Stintoryx's
cartography, not LMU Lap Dist: nothing here is matched to telemetry.
"""
from __future__ import annotations

import json
from functools import lru_cache

from stintoryx.core.race_identity import canonical_circuit, plain

from stintoryx.core.paths import APP_DIR

ROOT = APP_DIR / 'assets' / 'tracks'
CATALOGUES = {'lemans': 'circuit_de_la_sarthe'}      # canonical circuit id -> asset folder
FORMAT = 'NEXO_CORNERS/1'


@lru_cache(maxsize=None)
def catalogue(cid):
    """The validated catalogue of a canonical circuit id, or None (no catalogue / unreadable / wrong format)."""
    folder = CATALOGUES.get(cid)
    if folder is None:
        return None
    try:
        data = json.loads((ROOT / folder / 'corners.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if data.get('format') != FORMAT or data.get('circuit') != cid or not isinstance(data.get('corners'), list):
        return None
    sources = data.get('sources') or {}
    for c in data['corners']:
        if not c.get('id') or not c.get('aliases') or any(src not in sources for _, src in c['aliases']):
            return None                                  # every name must say where it comes from
    return data


def _aliases(data):
    """plain alias -> [(entry, source)]"""
    out = {}
    for c in data['corners']:
        for alias, src in c['aliases']:
            out.setdefault(plain(alias), []).append((c, src))
    return out


def places_mentioned(text, track):
    """Named places in the driver's words for the Base's circuit `track` (longest alias first, whole words).
    -> [{'status', 'said', 'id'?, 'name'?, 'source'?, 'options'?, 'circuit'?}]"""
    t, out = f' {plain(text)} ', []
    mine = canonical_circuit(track or '')
    tables = [(cid, catalogue(cid)) for cid in (([mine] if mine in CATALOGUES else []) +
                                               [c for c in CATALOGUES if c != mine])]
    for cid, data in tables:
        if data is None:
            continue
        table = _aliases(data)
        for alias in sorted(table, key=len, reverse=True):
            if f' {alias} ' not in t:
                continue
            t = t.replace(f' {alias} ', ' | ')
            hits = table[alias]
            if cid != mine:
                distinctive = [c for c, _ in hits if c.get('distinctive')]
                out.append({'status': 'other_circuit', 'said': alias, 'circuit': cid, 'name': distinctive[0]['name']}
                           if distinctive else {'status': 'unresolved', 'said': alias})
            elif len({c['id'] for c, _ in hits}) > 1:
                out.append({'status': 'ambiguous', 'said': alias, 'options': sorted({c['id'] for c, _ in hits})})
            else:
                c, src = hits[0]
                out.append({'status': 'resolved', 'said': alias, 'id': c['id'], 'name': c['name'], 'source': src})
    return out


def entry(cid, corner_id):
    data = catalogue(cid)
    return next((c for c in (data or {}).get('corners', ()) if c['id'] == corner_id), None)

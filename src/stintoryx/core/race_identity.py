"""ENG-A: one place that says when two names denote the same circuit or car (no Qt, no I/O).

Identity keeps its provenance elsewhere (Setup.track_identity: internal / user / folder / unknown; the
recording's circuit_id is what LMU MEASURED). This module only answers "same circuit / same car?" so
that 'Lemans', 'Le Mans' and 'Circuit de la Sarthe' stop being three contexts. Unknown names are never
guessed: canonical_circuit() returns None and callers fall back to their literal comparison.

Every alias group starts with the names observed in this installation (LMU setup folder names and the
circuit_id LMU writes in recordings, catalog 13/11/2026); the remaining spellings are the usual
public names of the same venue.
"""
from __future__ import annotations

import re
import unicodedata


def plain(text):
    """Accent-free, case-free, single-spaced words: 'Portimão ' -> 'portimao'."""
    text = ''.join(c for c in unicodedata.normalize('NFKD', text or '') if not unicodedata.combining(c))
    return ' '.join(re.split(r'[^a-z0-9]+', text.casefold())).strip()


# canonical id -> (display name, aliases). The id is the folder-style key already used by the session log
# ('fuji' was stored as '|fuji'), so existing track preferences keep their key.
CIRCUITS = {
    'lemans': ('Circuit de la Sarthe (Le Mans)',
               ('Lemans', 'Le Mans', 'Circuit de la Sarthe', 'La Sarthe', 'Sarthe', '24h Le Mans')),
    'fuji': ('Fuji Speedway', ('Fuji', 'Fuji Speedway')),
    'portimao': ('Algarve International Circuit (Portimão)',
                 ('Portimao', 'Portimão', 'Algarve', 'Algarve International Circuit', 'Autodromo Internacional do Algarve')),
    'road atlanta': ('Michelin Raceway Road Atlanta', ('Road Atlanta', 'Michelin Raceway Road Atlanta')),
    'spa': ('Circuit de Spa-Francorchamps', ('Spa', 'Spa-Francorchamps', 'Circuit de Spa-Francorchamps')),
    'imola': ('Autodromo Enzo e Dino Ferrari (Imola)', ('Imola', 'Autodromo Enzo e Dino Ferrari')),
    'sebring': ('Sebring International Raceway', ('Sebring', 'Sebring International Raceway')),
    'long beach': ('Grand Prix of Long Beach', ('Long Beach', 'Grand Prix of Long Beach')),
    # ENGINEER-V5: setup folder 'Monza' and LMU's circuit_id 'Autodromo Nazionale Monza' (catalog 25/11/2026)
    'monza': ('Autodromo Nazionale Monza', ('Monza', 'Autodromo Nazionale Monza')),
}
_CIRCUIT_BY_ALIAS = {plain(a): cid for cid, (display, aliases) in CIRCUITS.items() for a in (display, *aliases)}


def canonical_circuit(name):
    """Canonical id of a circuit name (any alias, accents/case ignored), or None when unknown."""
    return _CIRCUIT_BY_ALIAS.get(plain(name))


def circuit_display(cid):
    return CIRCUITS[cid][0] if cid in CIRCUITS else ''


def same_circuit(a, b):
    """True / False when both names are known circuits; None when either is unknown (caller decides)."""
    ca, cb = canonical_circuit(a), canonical_circuit(b)
    if ca is None or cb is None:
        return None
    return ca == cb


def circuit_key(name):
    """Stable memory key: the canonical id, else the plain literal (unknown names stay apart, as before)."""
    return canonical_circuit(name) or plain(name)


def circuits_mentioned(text):
    """Canonical ids of the known circuits a free text names (longest alias first, whole words only)."""
    t = f' {plain(text)} '
    found = []
    for alias in sorted(_CIRCUIT_BY_ALIAS, key=len, reverse=True):
        if f' {alias} ' in t:
            cid = _CIRCUIT_BY_ALIAS[alias]
            if cid not in found:
                found.append(cid)
            t = t.replace(f' {alias} ', ' | ')
    return found


# Cars: the LMU .svm VehicleClassSetting is the identity (read from the file). Commercial names are only
# used to tell whether the driver's words talk about THIS car or another one. Model tokens observed in
# VehicleClassSetting strings of this installation -> commercial aliases.
CARS = {
    'bmw': ('BMW M Hybrid V8', ('BMW M Hybrid V8', 'BMW M Hybrid', 'BMW Hybrid')),
    'cadillac': ('Cadillac V-Series.R', ('Cadillac V-Series.R', 'Cadillac V-Series R', 'Cadillac V lmdh', 'Cadillac')),
    'ferrari_499p': ('Ferrari 499P', ('Ferrari 499P', '499P', 'Ferrari 499')),
    'toyota': ('Toyota GR010 Hybrid', ('Toyota GR010 Hybrid', 'Toyota GR010', 'GR010', 'TR010', 'Toyota')),
    'oreca': ('Oreca 07', ('Oreca 07', 'Oreca', 'LMP2')),
    'genesis': ('Genesis GMR-001', ('Genesis GMR-001', 'Genesis GMR001', 'GMR-001', 'Genesis')),
    'valkyrie': ('Aston Martin Valkyrie', ('Aston Martin Valkyrie', 'Valkyrie')),
    'mclaren_gt3': ('McLaren 720S GT3 Evo', ('McLaren 720S GT3 Evo', 'McLaren 720S', 'McLaren')),
    'mustang_gt3': ('Ford Mustang GT3', ('Ford Mustang GT3', 'Mustang GT3', 'Ford Mustang', 'Mustang')),
    'amg_gt3': ('Mercedes-AMG GT3', ('Mercedes-AMG GT3', 'Mercedes AMG GT3', 'Mercedes-AMG', 'Mercedes', 'AMG')),
    # V2-QA: other LMU cars, by name only (identity, no physics), so naming them is never silently 'none'.
    # A brand alone («Ferrari», «Porsche», «BMW») never confirms a model: 'unconfirmed' on a Base of that brand.
    'ferrari': ('Ferrari', ('Ferrari',)),
    'ferrari_296': ('Ferrari 296 GT3', ('Ferrari 296 GT3', 'Ferrari 296', '296 GT3')),
    'porsche': ('Porsche', ('Porsche',)),
    'porsche_963': ('Porsche 963', ('Porsche 963', '963')),
    'porsche_gt3': ('Porsche 911 GT3 R', ('Porsche 911 GT3 R', 'Porsche 911', '911 GT3')),
    'bmw_m4': ('BMW M4 GT3', ('BMW M4 GT3', 'BMW M4', 'M4 GT3')),
    'bmw_brand': ('BMW', ('BMW',)),
    'peugeot': ('Peugeot 9X8', ('Peugeot 9X8', '9X8', 'Peugeot')),
    'alpine': ('Alpine A424', ('Alpine A424', 'A424', 'Alpine')),
    'lamborghini': ('Lamborghini SC63', ('Lamborghini SC63', 'SC63', 'Lamborghini', 'Lambo')),
    'isotta': ('Isotta Fraschini Tipo 6', ('Isotta Fraschini Tipo 6', 'Isotta Fraschini', 'Isotta')),
    'glickenhaus': ('Glickenhaus 007', ('Glickenhaus 007', 'Glickenhaus')),
    'vanwall': ('Vanwall Vandervell 680', ('Vanwall Vandervell 680', 'Vanwall')),
    'vantage_gt3': ('Aston Martin Vantage GT3', ('Aston Martin Vantage GT3', 'Aston Martin Vantage', 'Vantage')),
    'corvette_gt3': ('Corvette Z06 GT3.R', ('Corvette Z06 GT3.R', 'Corvette Z06', 'Corvette')),
    'lexus_gt3': ('Lexus RC F GT3', ('Lexus RC F GT3', 'Lexus RC F', 'Lexus')),
}
_NOT_CARS = (r'\bporsche curves?\b', r'\bcurvas? (?:de )?porsche\b', r'\bford chicanes?\b',
             r'\bchicanes? (?:de )?ford\b', r'\benzo e dino ferrari\b', r'\bdino ferrari\b',
             r'\b(?:virage|curva) (?:porsche|corvette)\b', r'\blas (?:porsche|ford)\b')   # Le Mans corner names
_BRAND = {'ferrari': 'ferrari', 'porsche': 'porsche', 'bmw_brand': 'bmw'}   # brand alias id -> id prefix it covers
# VehicleClassSetting token sets (all must be present) -> car id; checked in order.
_SVM_CARS = ((('bmw', 'hybrid'), 'bmw'), (('cadillac',), 'cadillac'), (('ferrari', '499p'), 'ferrari_499p'),
             (('toyota',), 'toyota'), (('oreca',), 'oreca'), (('genesis',), 'genesis'), (('valkyrie',), 'valkyrie'),
             (('mclaren', '720s'), 'mclaren_gt3'), (('mustang',), 'mustang_gt3'), (('mercedes', 'amg'), 'amg_gt3'),
             (('ferrari', '296'), 'ferrari_296'), (('porsche', '963'), 'porsche_963'), (('porsche', '911'), 'porsche_gt3'),
             (('bmw', 'm4'), 'bmw_m4'), (('peugeot',), 'peugeot'), (('alpine',), 'alpine'),
             (('lamborghini',), 'lamborghini'), (('isotta',), 'isotta'), (('glickenhaus',), 'glickenhaus'),
             (('vanwall',), 'vanwall'), (('vantage',), 'vantage_gt3'),
             # COACH-SETUP-LINK-01: LMU's internal id of the Vantage GT3 (owner's Monza/Vantage_Vintage.svm declares
             # "AMR_LMGT3 GT3 WEC2026"; it is the only Aston Martin LMGT3 in LMU)
             (('amr', 'lmgt3'), 'vantage_gt3'), (('corvette',), 'corvette_gt3'),
             (('lexus',), 'lexus_gt3'))
_CAR_BY_ALIAS = {plain(a): cid for cid, (_, aliases) in CARS.items() for a in aliases}


def svm_car(vehicle_class):
    """Car id of an .svm VehicleClassSetting ('BMW_M_Hybrid Hypercar WEC2026' -> 'bmw'), or None."""
    tokens = set(plain(vehicle_class.replace('_', ' ')).split())
    return next((cid for need, cid in _SVM_CARS if all(t in tokens for t in need)), None)


def cars_mentioned(text):
    """Car ids the driver's words name ('el BMW M Hybrid V8' -> ['bmw']); whole words, longest alias first."""
    t = f' {plain(text)} '
    for place in _NOT_CARS:                       # corners / circuits named after a brand are not cars
        t = re.sub(place, ' | ', t)
    found = []
    for alias in sorted(_CAR_BY_ALIAS, key=len, reverse=True):
        if f' {alias} ' in t:
            cid = _CAR_BY_ALIAS[alias]
            if cid not in found:
                found.append(cid)
            t = t.replace(f' {alias} ', ' | ')
    return found


def text_identity(text, car_class, track):
    """What the driver's words say about identity vs the Base .svm -> {'car': ok|unconfirmed|other|none|unknown,
    'track': ok|other|none|unknown, 'cars': [...], 'tracks': [...]}. 'other' = the words name ANOTHER car or
    circuit than the Base: the sensations may belong to a different context (never silently merged)."""
    cars, tracks = cars_mentioned(text), circuits_mentioned(text)
    mine_car, mine_track = svm_car(car_class or ''), canonical_circuit(track or '')

    def verdict(named, mine):
        if not named:
            return 'none'
        if mine is None:
            return 'unknown'
        return 'ok' if named == [mine] else 'other'

    def car_verdict(named, mine):
        # A brand alone never confirms the model: the Base's own brand is 'unconfirmed' (the .svm keeps the
        # context, nothing is blocked), another brand is 'other'. A model named beside it decides.
        same_brand = [n for n in named if n in _BRAND and mine is not None and mine.startswith(_BRAND[n])]
        models = [n for n in named if n not in same_brand]
        if same_brand and not models:
            return 'unconfirmed'
        return verdict(models, mine)
    return {'car': car_verdict(cars, mine_car), 'track': verdict(tracks, mine_track), 'cars': cars, 'tracks': tracks}

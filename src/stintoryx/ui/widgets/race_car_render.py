"""RE-UX-UNIFY-03: 2D views (top and side) of the vehicle models for the garage.

Selection (pick): 1. a Vehicle Studio model whose vehicle.json lists the .svm VehicleClassSetting exactly;
2. the one whose manifest is the default of a class token of that string (LMP2: every LMU LMP2 is an
Oreca 07); 3. a generic model of the class (assets without vehicle.json), said to be generic; 4. a plain
2D silhouette. Never by substring of a team or model name. The views are top.png (nose up) and side.png
(nose right): textured studio renders (scripts/import_vehicle_studio.py) or clay renders of the generic
models (scripts/build_vehicle_views.py). Author and licence travel with every model.
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath

from stintoryx.ui.i18n import tr

CLASS_TO_CATEGORY = (('hyper', 'hypercar'), ('lmh', 'hypercar'), ('lmdh', 'hypercar'), ('lmp2', 'lmp2'),
                     ('lmp', 'lmp2'), ('gt3', 'lmgt3'), ('gte', 'lmgt3'))
_cache: dict = {}


def category_for(car_text):
    text = (car_text or '').casefold()
    return next((cat for key, cat in CLASS_TO_CATEGORY if key in text), None)


def _manifest(asset):
    import json
    try:
        return json.loads((asset.folder / 'vehicle.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def pick(car_text, root=None):
    """(asset or None, 'exact' | 'class_default' | 'generic' | None) for a .svm VehicleClassSetting."""
    from stintoryx.tracks.race_vehicle_assets import DEFAULT_DIR, list_assets
    assets = [(a, _manifest(a)) for a in list_assets(root or DEFAULT_DIR)]
    text, tokens = (car_text or '').strip(), set((car_text or '').split())
    for kind, hit in (('exact', lambda m: text in m.get('nexo_host', {}).get('svm_vehicle_classes_exact', ())),
                      ('class_default', lambda m: tokens & set(m.get('lmu', {}).get('default_for_classes', ())))):
        found = [a for a, m in assets if m and hit(m)]
        if len(found) == 1:
            return found[0], kind
    category = category_for(text)
    generic = next((a for a, m in assets if m is None and a.category == category), None) if category else None
    return (generic, 'generic') if generic else (None, None)


def views(car_text):
    """(top QImage, side QImage, credit line or None for the silhouette)."""
    if car_text not in _cache:
        asset, kind = pick(car_text)
        top, side = (QImage(str(asset.folder / n)) for n in ('top.png', 'side.png')) if asset else (QImage(), QImage())
        if top.isNull() or side.isNull():
            _cache[car_text] = (_silhouette_top(360), _silhouette_side(720), None)
        else:
            m = _manifest(asset) if kind != 'generic' else None
            source = f'{asset.author} · {asset.license}'
            # A studio model declared as another spec of the car (e.g. 2023 V-Series.R for the LMU 2026 Evo)
            # is named a representation, never "this car": the package says so in lmu.evidence.spec_gap.
            gap = m and (m.get('lmu', {}).get('evidence') or {}).get('spec_gap')
            _cache[car_text] = (top, side, tr('race_garage.credit').format(credit=f'{asset.title} · {source}')
                                if m is None else tr('race_garage.credit_representation').format(
                                    name=m.get('display_name', asset.title), model=m.get('model', ''), credit=source)
                                if gap else tr(f'race_garage.credit_{kind}').format(
                                    name=m.get('display_name', asset.title), credit=source))
    return _cache[car_text]



def side_wheels(car_text):
    """((rear x, y, r), (front x, y, r)) wheel centres in side.png pixels, the wheelbase (m) and the
    image scale (px per metre), from a
    Vehicle Studio manifest (side view nose right, cropped to the car: x = 0 at the tail, ground at the
    bottom); None for generic models and silhouettes, which carry no pivots."""
    asset, kind = pick(car_text)
    _top, side, credit = views(car_text)
    m = _manifest(asset) if asset and kind != 'generic' and credit else None
    try:
        g = m['geometry']
        length = float(g['dimensions_m'][0])
        px = side.width() / length
        wheels = tuple(((x + length / 2) * px, side.height() - z * px, z * px)
                       for x, _y, z in (g['wheel_centres_m'][k] for k in ('RL', 'FL')))
        return wheels, float(g['wheelbase_m']), px
    except (TypeError, KeyError, ValueError, ZeroDivisionError):
        return None

def _paint(w, h, draw):
    image = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QColor('#5b6b85'))
    p.setBrush(QColor('#1c2433'))
    draw(p)
    p.end()
    return image


def _silhouette_top(w):
    h = int(w * 2.2)

    def draw(p):
        body = QPainterPath()
        body.addRoundedRect(QRectF(w * .18, h * .04, w * .64, h * .92), w * .2, w * .2)
        p.drawPath(body)
        for x, y in ((.04, .14), (.80, .14), (.04, .72), (.80, .72)):
            p.drawRoundedRect(QRectF(w * x, h * y, w * .16, h * .14), 4, 4)
        p.drawRoundedRect(QRectF(w * .36, h * .34, w * .28, h * .2), 10, 10)
    return _paint(w, h, draw)


def _silhouette_side(w):
    h = int(w * .28)

    def draw(p):
        p.drawPolygon([QPointF(w * x, h * y) for x, y in
                       ((.02, .78), (.06, .5), (.42, .38), (.55, .1), (.72, .12), (.98, .45), (.98, .78))])
        for x in (.2, .8):
            p.drawEllipse(QPointF(w * x, h * .8), h * .18, h * .18)
    return _paint(w, h, draw)

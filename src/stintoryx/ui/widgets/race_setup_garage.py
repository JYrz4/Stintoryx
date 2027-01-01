"""RE-UX-SETUP-GARAGE-04: car-centred visual garage of the active .svm (read-only).

Structure follows the LMU garage (tabs Basic / Driveline / Tyres & brakes / Suspension / Dampers /
Chassis & aero, settings grouped by axle, wheel and component); composition follows ACC (the car in
the middle, seen from above for wheel-by-wheel pages and from the side for driveline and chassis).
* Basic: the main settings of every tab around the car (compounds at the wheels; fuel, aids, wing).
* Tyres & brakes, Suspension, Dampers: one box per wheel at its corner, the third element of each
  axle in a column beside them (LMU's '3rd spring' column), the brakes beside it.
* Driveline, Chassis & aero: LMU group columns over the side view; the chassis page marks the
  declared ride heights under the wheels and the rake computed from them when the units agree.
* Info panel: the REAL value from the .svm (and its raw index), the Candidate's, an optional
  HYPOTHETICAL index explored with < > (memory only: no .svm is ever written; its menu text is shown
  only when the driver's own .svm files of this car contain it) and general, unverified explanations.
The car is an illustration (generic CC-BY model of the class), never the driver's car.
"""
from __future__ import annotations

import math
import re

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
                               QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from stintoryx.ui.i18n import has_key, tr
from stintoryx.ui.theme import COLORS

# .svm sections in LMU garage order (used by the Compare table); the label is display only.
GARAGE = (('GENERAL', 'fuel'), ('FRONTWING', 'aero'), ('REARWING', 'aero'), ('BODYAERO', 'aero'),
          ('LEFTFENDER', 'aero'), ('RIGHTFENDER', 'aero'), ('SUSPENSION', 'suspension'), ('FRONTLEFT', 'corners'),
          ('FRONTRIGHT', 'corners'), ('REARLEFT', 'corners'), ('REARRIGHT', 'corners'), ('CONTROLS', 'controls'),
          ('ENGINE', 'engine'), ('DRIVELINE', 'driveline'))
_GROUP = dict(GARAGE)
_ORDER = {section: i for i, (section, _) in enumerate(GARAGE)}
# LMU garage tabs, in its order.
CATEGORIES = ('basic', 'driveline', 'tyres', 'suspension', 'dampers', 'chassis')
CORNERS = {'FRONTLEFT': 'FL', 'FRONTRIGHT': 'FR', 'REARLEFT': 'RL', 'REARRIGHT': 'RR'}
HIDDEN_KEYS = {'vehicleclasssetting', 'upgradesetting', 'notes', 'trackname', 'symmetric'}
FIXED = ('non-adjustable', 'n/a', 'n/d', 'fixed', 'desacoplada', 'detached')
_TYRE = ('pressure', 'camber', 'compound', 'brakedisc', 'brakepad')
_DAMPER = ('slowbump', 'fastbump', 'slowrebound', 'fastrebound')
_BRAKES = ('rearbrake', 'brakemigration', 'brakepressure', 'abs', 'antilock', 'handbrake', 'handfrontbrake')
# Basic tab: the LMU summary of the other tabs (the same settings, shown again).
_BASIC = {'fuel': 'fuel', 'virtualenergy': 'fuel', 'rearbrake': 'electronics', 'tractioncontrolmap': 'electronics',
          'tcpowercutmap': 'electronics', 'tcslipanglemap': 'electronics', 'antilockbrakesystemmap': 'electronics',
          'rw': 'aero', 'compound': None}
# Group columns of the side-view pages (LMU columns; the chassis page puts the rear on the left like the car).
_COLUMNS = {'driveline': (('engine', 'electronics'), ('diff',), ('gears',)),
            'chassis': (('rear', 'body', 'weight', 'advanced', 'other'), ('platform',), ('front',))}
_EXTRAS = {'basic': ('fuel', 'electronics', 'aero'), 'tyres': ('brakes',)}
# First column the side view sits under: on Driveline the tall Engine + Electronics column runs full height
# and the car takes the height Differential and Gears leave (ACC's electronics page), not just the leftover.
_CAR_FROM = {'driveline': 1, 'chassis': 0}


def garage_label(section):
    group = _GROUP.get(section)
    return f"{tr(f'race_nav.garage_{group}')} · {section}" if group else section


def garage_key(pair):
    p = pair[0] or pair[1]
    return _ORDER.get(p.section, len(GARAGE)), p.section, p.key


def short(key):
    return (key[:-7] if key.casefold().endswith('setting') else key).casefold()


def readable(key):
    """'FrontAntiSwaySetting' -> catalog name, else 'Front Anti Sway'."""
    name = key[:-7] if key.casefold().endswith('setting') else key
    k = f'race_garage.p.{name.casefold()}'
    if has_key(k):
        return tr(k)
    numbered = re.fullmatch(r'([a-z]+?)(\d+)', name.casefold())          # Gear3, Pitstop1, ChassisAdj02
    if numbered and has_key(f'race_garage.p.{numbered[1]}_n'):
        return tr(f'race_garage.p.{numbered[1]}_n').format(n=int(numbered[2]))
    for prefix in ('front3rd', 'rear3rd'):            # third element: the axle box already names the axle
        rest = f'race_garage.p.{name.casefold()[len(prefix):]}'
        if name.casefold().startswith(prefix) and has_key(rest):
            return f"{tr('race_garage.third')} · {tr(rest)}"
    return re.sub(r'(?<=[a-z0-9])(?=[A-Z])', ' ', name)


def fixed(p):
    return any(w in (p.annotation or '').casefold() for w in FIXED) or (p.annotation or '').strip() in ('', '-')


def place(p):
    """(tab, slot) as in the LMU garage: slot FL/FR/RL/RR for a wheel, F/R for the third element of an
    axle, else the LMU group (engine, electronics, diff, gears, brakes, front, rear, body, weight, ...)."""
    k, s = short(p.key), p.section
    if s in CORNERS:
        tab = 'tyres' if k.startswith(_TYRE) else 'dampers' if k.startswith(_DAMPER) else 'suspension'
        return tab, CORNERS[s]
    if s == 'SUSPENSION':
        if k.startswith(('front3rd', 'rear3rd')):
            return ('dampers' if k.endswith(_DAMPER) else 'suspension'), 'F' if k.startswith('front') else 'R'
        if k.startswith('chassisadj'):
            return 'chassis', 'advanced'
        return 'chassis', 'rear' if k.startswith('rear') else 'front'
    if s == 'CONTROLS':
        if k.startswith(_BRAKES):
            return 'tyres', 'brakes'
        return ('chassis', 'front') if k == 'steerlock' else ('driveline', 'electronics')
    if s == 'ENGINE':
        return 'driveline', 'electronics' if k.startswith(('regeneration', 'electricmotor')) else 'engine'
    if s == 'GENERAL':
        if k.startswith(('fuel', 'virtualenergy')):
            return 'driveline', 'engine'
        return ('chassis', 'weight') if k.startswith(('cg', 'wedge')) else ('basic', 'fuel')
    if s == 'BODYAERO':
        return ('driveline', 'engine') if 'radiator' in k else ('tyres', 'brakes') if 'brakeduct' in k \
            else ('chassis', 'body')
    if s in ('FRONTWING', 'REARWING'):
        return 'chassis', 'front' if s == 'FRONTWING' else 'rear'
    if s in ('LEFTFENDER', 'RIGHTFENDER'):
        return 'chassis', 'body'
    if s == 'DRIVELINE':
        return 'driveline', 'diff' if k.startswith(('diff', 'frontdiff', 'rearsplit')) else 'gears'
    return 'chassis', 'other'


def entries(base, candidate=None):
    """Visible settings by tab: (param, slot, candidate param or None when equal/absent); hidden count.
    The Basic tab repeats the main settings of the other tabs, as LMU does."""
    other = {(p.section, p.key.casefold()): p for p in candidate.parameters} if candidate else {}
    out = {c: [] for c in CATEGORIES}
    hidden = 0
    for p in base.parameters:
        if p.key.casefold() in HIDDEN_KEYS or p.section == 'ROOT':
            continue
        if fixed(p):
            hidden += 1
            continue
        c = other.get((p.section, p.key.casefold()))
        c = c if c is not None and c.raw != p.raw else None
        tab, slot = place(p)
        out[tab].append((p, slot, c))
        k = short(p.key)
        if tab != 'basic' and k in _BASIC:
            out['basic'].append((p, _BASIC[k] or slot, c))
        if k == 'rideheight' and slot in CORNERS.values():   # Chassis & aero: the heights that pose the car
            out['chassis'].append((p, 'platform', c))
    for rows in out.values():
        rows.sort(key=lambda r: _ORDER.get(r[0].section, len(GARAGE)))
    return out, hidden


def metres(text):
    """Declared length in metres ('4.1 cm' -> 0.041), None for anything else."""
    from stintoryx.engineering.race_engineer_coach import parse_annotation
    a = parse_annotation(text)
    scale = {'cm': .01, 'mm': .001, 'm': 1.0}.get(a[2]) if a[0] == 'quantity' else None
    return a[1] * scale if scale else None


def interpolate(points, raw):
    """Text of index `raw` from the {index: text} seen in the driver's files, when every known value
    has the same unit and one constant step per index and `raw` lies between known indices; else None."""
    from stintoryx.engineering.race_engineer_coach import parse_annotation
    known = {}
    for index, text in points.items():
        a = parse_annotation(text)
        if a[0] != 'quantity':
            return None
        known[int(index)] = (a[1], a[2], text.split()[0])
    order = sorted(known)
    if len(order) < 2 or len({u for _, u, _ in known.values()}) != 1 or not order[0] <= raw <= order[-1]:
        return None
    steps = {round((known[b][0] - known[a][0]) / (b - a), 9) for a, b in zip(order, order[1:])}
    if len(steps) != 1:
        return None
    decimals = max(len(n.split('.')[1]) if '.' in n else 0 for _, _, n in known.values())
    value = known[order[0]][0] + steps.pop() * (raw - order[0])
    return f'{value:.{decimals}f} {known[order[0]][1]}'


def ride_heights(base):
    """Declared front/rear ride heights (left wheel of each axle) and the rake when the units agree."""
    from stintoryx.engineering.race_engineer_coach import parse_annotation
    found = {}
    for p in base.parameters:
        if short(p.key) == 'rideheight' and p.section in ('FRONTLEFT', 'REARLEFT') and not fixed(p):
            found['front' if p.section == 'FRONTLEFT' else 'rear'] = p.annotation
    rake = None
    if len(found) == 2:
        a, b = parse_annotation(found['front']), parse_annotation(found['rear'])
        if a[0] == b[0] == 'quantity' and a[2] == b[2]:
            rake = (round(b[1] - a[1], 3), a[2])
    return found.get('front'), found.get('rear'), rake


class CarView(QWidget):
    """The pre-rendered car on a soft accent glow with a thin accent outline, scaled with its aspect
    ratio (DPI-aware). `marks` are (x as a share of the image width, text) callouts
    drawn under it; the x is the usual wheel position of the class, an illustration, not a measure."""

    def __init__(self, image, marks=(), hug=True, wheels=(), px_per_m=0.0, aero=False):
        super().__init__()
        self._image = image
        self._hug = hug
        self._marks = marks
        # Side view with studio pivots: the body (wheels cut out) rises by `lift` metres at each axle
        # (rear, front) at the image's real scale; the wheels stay on the ground.
        self._wheels, self._px_m, self._aero = wheels, px_per_m, aero
        self._lift = (0.0, 0.0)
        self.show_aero = aero
        self._body = QImage(image)
        if wheels:
            cut = QPainter(self._body)
            cut.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            cut.setPen(Qt.PenStyle.NoPen)
            cut.setBrush(Qt.GlobalColor.black)
            for x, y, r in wheels:
                cut.drawEllipse(QPointF(x, y), r * 1.04, r * 1.04)
            cut.end()
        self._profile = _profile(self._body) if aero else []
        self._outline = QImage(self._body)       # the silhouette in the theme accent, drawn offset around the car
        if not image.isNull():
            tint = QPainter(self._outline)
            tint.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
            tint.fillRect(self._outline.rect(), QColor(COLORS['accent']))
            tint.end()
        self.setMinimumSize(80, 60)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def paintEvent(self, event):
        if self._image.isNull():
            return
        band = self.fontMetrics().height() * 2 if self._marks else 0
        head = int(self.height() * .15) if self._aero else 0      # room for the flow lines over the car
        size = self._image.size().scaled(self.width(), self.height() - band - head, Qt.AspectRatioMode.KeepAspectRatio)
        target = QRect((self.width() - size.width()) // 2, head + (self.height() - band - head - size.height()) // 2,
                       size.width(), size.height())
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        glow = QRadialGradient(QPointF(target.center()), max(target.width(), target.height()) * .62)
        accent = QColor(COLORS['accent'])
        accent.setAlpha(70)
        glow.setColorAt(0, accent)
        glow.setColorAt(1, QColor(0, 0, 0, 0))
        p.fillRect(self.rect(), glow)
        scale = target.width() / self._image.width()

        def at(x, y):
            return QPointF(target.left() + x * scale, target.top() + y * scale)
        p.save()
        if self._wheels:                         # move the front axle point by its lift, turn to the rear's
            (rx, ry, _), (fx, fy, _) = self._wheels
            rear, front = (d * self._px_m for d in self._lift)
            turn = math.atan2(ry - rear - (fy - front), rx - fx) - math.atan2(ry - fy, rx - fx)
            p.translate(at(fx, fy - front))
            p.rotate(math.degrees(turn))
            p.translate(-at(fx, fy))
        for dx, dy in ((-1.5, 0), (1.5, 0), (0, -1.5), (0, 1.5)):
            p.drawImage(QRectF(target).translated(dx, dy), self._outline)
        p.drawImage(target, self._body)
        if self.show_aero and self._profile:
            self._draw_aero(p, at)
        p.restore()
        for x, y, r in self._wheels:             # wheels stay on the ground: only the body moves
            clip = QPainterPath()
            clip.addEllipse(at(x, y), r * 1.04 * scale, r * 1.04 * scale)
            p.setClipPath(clip)
            p.drawImage(target, self._image)
        p.setClipping(False)
        p.setPen(QPen(QColor(COLORS['accent']), 1.5))
        for share, text in self._marks:
            x = target.left() + share * target.width()
            p.drawLine(QPointF(x, target.bottom() + 2), QPointF(x, target.bottom() + band * .35))
            p.drawText(QRectF(x - 140, target.bottom() + band * .35, 280, band * .65),
                       Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, text)
        p.end()

    def _draw_aero(self, p, at):
        """ACC-like flow lines that follow this car's own outline. Qualitative: no load, percentage or
        flow is computed."""
        accent, h = QColor(COLORS['accent']), self._image.height()
        nose_first = self._profile[::-1]             # air comes from the nose (right) to the tail (left)
        unit = at(1, 0).x() - at(0, 0).x()
        for lift, alpha in ((.06, 190), (.15, 120), (.24, 60)):
            accent.setAlpha(alpha)
            p.setPen(QPen(accent, 1.6))
            points = [at(x, top - lift * h) for x, top, _ in nose_first]
            path = QPainterPath(points[0] + QPointF(.25 * h * unit, .1 * h * unit))
            for a, b in zip(points, points[1:]):
                path.quadTo(a, (a + b) / 2)
            path.lineTo(points[-1] - QPointF(.3 * h * unit, 0))
            p.drawPath(path)
        middle = self._profile[len(self._profile) // 3: 2 * len(self._profile) // 3]
        if middle:
            accent.setAlpha(110)
            p.setPen(QPen(accent, 1.4, Qt.PenStyle.DashLine))
            y = sorted(bottom for _, _, bottom in middle)[len(middle) // 2] + .03 * h
            p.drawLine(at(self._profile[0][0], y), at(self._profile[-1][0], y))

    def set_lift(self, lift):
        """Body rise (rear, front) in metres over the pose rendered for the .svm values."""
        self._lift = lift
        self.update()

    def resizeEvent(self, event):
        # A tall top view only needs the width its height allows: the boxes then hug the car.
        if self._hug and not self._image.isNull() and self._image.height() > self._image.width():
            self.setMinimumWidth(int(self.height() * self._image.width() / self._image.height()) + 24)
        super().resizeEvent(event)


class SettingRow(QWidget):
    selected = Signal(object)
    stepped = Signal(object, int)

    def __init__(self, p, candidate, suffix=''):
        super().__init__()
        self.param = p
        self.setObjectName('RaceGarageRow')
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setProperty('changed', candidate is not None)
        row = QHBoxLayout(self)
        row.setContentsMargins(6, 1, 2, 1)
        row.setSpacing(4)
        side = {'LEFTFENDER': 'race_garage.side_left', 'RIGHTFENDER': 'race_garage.side_right'}.get(p.section)
        self.name = QPushButton(readable(p.key) + (f' · {tr(side)}' if side else '') + (f' · {suffix}' if suffix else ''))
        self.name.setObjectName('RaceGarageName')
        self.name.setFlat(True)
        self.name.setCursor(Qt.CursorShape.PointingHandCursor)
        self.name.setToolTip(f'{p.section} · {p.key}')
        self.name.clicked.connect(lambda: self.selected.emit(self.param))
        row.addWidget(self.name, 1)
        down, up = QPushButton('‹'), QPushButton('›')
        for sign, button in ((-1, down), (1, up)):
            button.setObjectName('RaceGarageStep')
            button.setFixedWidth(24)
            button.setAccessibleName(tr('race_garage.step_down' if sign < 0 else 'race_garage.step_up')
                                     .format(name=readable(p.key)))
            button.clicked.connect(lambda _c=False, s=sign: self.stepped.emit(self.param, s))
        self.value = QLabel(p.annotation)
        self.value.setObjectName('RaceGarageValue')
        self.value.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.value.setMinimumWidth(96)
        row.addWidget(down)
        row.addWidget(self.value)
        row.addWidget(up)
        self.cand = QLabel(tr('race_garage.candidate_short').format(value=candidate.annotation) if candidate else '')
        self.cand.setObjectName('RaceGarageDiff')
        self.cand.setVisible(candidate is not None)
        row.addWidget(self.cand)

    def show_value(self, text, hypothetical):
        self.value.setText(text)
        _restyle(self.value, hypothetical=hypothetical)


def _profile(image, columns=72):
    """(x, top y, bottom y) of the opaque pixels in `columns` image columns, tail to nose."""
    out = []
    for i in range(columns):
        x = int((i + .5) * image.width() / columns)
        ys = [y for y in range(0, image.height(), 2) if image.pixelColor(x, y).alpha() > 40]
        if ys:
            out.append((x, ys[0], ys[-1]))
    return out


def _restyle(widget, **props):
    for name, value in props.items():
        widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


class SetupGarage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('RaceSetupGarage')
        self._base = self._candidate = None
        self._evidence = {}
        self._hypo = {}          # (section, key) -> raw index explored in memory only
        self._rows = {}
        self._selected = None
        self._credit = None
        self._category = 'basic'
        self._show_aero = True   # chassis page flow lines (illustrative); the driver can hide them
        self._narrow = False     # side groups wrapped below: the wide layout does not fit this window
        self._need = 0           # width the wide layout needed when it last did not fit
        self._fit_timer = QTimer(self)
        self._fit_timer.setSingleShot(True)
        self._fit_timer.timeout.connect(self._check_fit)
        c = COLORS
        self.setStyleSheet(
            f"QPushButton#RaceGarageTab {{ background:transparent; color:{c['text_dim']}; border:none; "
            f"border-bottom:2px solid transparent; padding:6px 14px; font-weight:700; letter-spacing:1px; }}"
            f"QPushButton#RaceGarageTab:hover {{ color:{c['text']}; }}"
            f"QPushButton#RaceGarageTab:checked {{ color:{c['text']}; border-bottom:2px solid {c['accent']}; }}"
            f"QWidget#RaceGarageRow {{ border-left:2px solid transparent; border-radius:3px; }}"
            f"QWidget#RaceGarageRow[changed=\"true\"] {{ border-left:2px solid {c['accent']}; }}"
            f"QWidget#RaceGarageRow[selected=\"true\"] {{ background:{c['bg_active']}; }}"
            f"QPushButton#RaceGarageName {{ text-align:left; border:none; background:transparent; "
            f"padding:3px 2px; color:{c['text']}; }}"
            f"QPushButton#RaceGarageName:hover {{ color:{c['accent']}; }}"
            f"QPushButton#RaceGarageStep {{ padding:0; min-height:22px; background:transparent; "
            f"border:1px solid transparent; color:{c['text_dim']}; font-weight:700; }}"
            f"QPushButton#RaceGarageStep:hover {{ color:{c['accent']}; border-color:{c['accent']}; }}"
            f"QLabel#RaceGarageValue {{ font-family:Bahnschrift, 'Segoe UI'; font-weight:600; color:{c['text']}; "
            f"background:{c['bg_input']}; border:1px solid {c['border']}; border-radius:4px; padding:2px 8px; }}"
            f"QLabel#RaceGarageValue[hypothetical=\"true\"] {{ color:{c['warn']}; border-color:{c['warn']}; "
            f"font-style:italic; }}"
            f"QLabel#RaceGarageMeta {{ color:{c['text_dim']}; }}"
            f"QLabel#RaceGarageCandidate {{ color:{c['accent']}; font-weight:600; }}")
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)
        head = QHBoxLayout()
        head.setSpacing(14)
        self._title = QLabel(tr('race_garage.empty'))
        self._title.setObjectName('SectionHeading')
        self._subtitle = QLabel('')
        self._subtitle.setObjectName('RaceGarageMeta')
        self._subtitle.setWordWrap(True)
        head.addWidget(self._title)
        head.addWidget(self._subtitle, 1, Qt.AlignmentFlag.AlignBottom)
        root.addLayout(head)
        self._cand_line = QLabel('')
        self._cand_line.setObjectName('RaceGarageCandidate')
        root.addWidget(self._cand_line)
        bar = QHBoxLayout()
        bar.setSpacing(4)
        bar.addStretch(1)
        self._rail = QButtonGroup(self)
        self._rail.setExclusive(True)
        for key in CATEGORIES:
            button = QPushButton(tr(f'race_garage.cat_{key}').upper())
            button.setObjectName('RaceGarageTab')
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setProperty('category', key)
            button.setAccessibleName(tr(f'race_garage.cat_{key}'))
            button.clicked.connect(lambda _c=False, k=key: self.show_category(k))
            self._rail.addButton(button)
            bar.addWidget(button)
        bar.addStretch(1)
        root.addLayout(bar)
        rule = QFrame()
        rule.setFrameShape(QFrame.Shape.HLine)
        rule.setStyleSheet(f"color:{c['border']};")
        root.addWidget(rule)
        body = QHBoxLayout()
        body.setSpacing(14)
        self._stage = QScrollArea()
        self._stage.setWidgetResizable(True)
        self._stage.setFrameShape(QFrame.Shape.NoFrame)
        self._stage.viewport().setObjectName('StintoryxScrollViewport')
        body.addWidget(self._stage, 1)
        self._info = QFrame()
        self._info.setObjectName('StatusCard')
        self._info.setMinimumWidth(280)
        self._info.setMaximumWidth(420)
        info = QVBoxLayout(self._info)
        info.setContentsMargins(14, 12, 14, 12)
        self._info_title = QLabel('')
        self._info_title.setObjectName('CardLabel')
        self._info_text = QLabel('')
        self._info_text.setWordWrap(True)
        self._info_text.setTextFormat(Qt.TextFormat.RichText)
        self._info_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._info_text.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._reset = QPushButton(tr('race_garage.reset'))
        self._reset.clicked.connect(self.reset_hypothetical)
        info.addWidget(self._info_title)
        info.addWidget(self._info_text, 1)
        info.addWidget(self._reset)
        body.addWidget(self._info)
        root.addLayout(body, 1)
        self._entries, self._hidden = {c: [] for c in CATEGORIES}, 0
        self._render()

    # -- data ---------------------------------------------------------------------
    def set_setups(self, base, candidate=None, evidence=None):
        if base is not self._base:
            self._hypo.clear()
            self._selected = None
        self._base, self._candidate = base, candidate
        self._evidence = evidence or {}
        self._entries, self._hidden = entries(base, candidate) if base else ({c: [] for c in CATEGORIES}, 0)
        if base and not self._entries[self._category]:
            self._category = next((c for c in CATEGORIES if self._entries[c]), self._category)
        self._render()

    def show_category(self, key):
        self._category = key
        self._selected = None
        self._render()

    def tiles(self):
        """(name, value, raw, slot, candidate text or None) of the category shown (tests and a11y)."""
        return [(readable(p.key), p.annotation, p.raw, slot, c.annotation if c else None)
                for p, slot, c in self._entries[self._category]]

    def hypothetical(self):
        return dict(self._hypo)

    def step(self, p, sign):
        """Explore another index in memory, never below 0. The .svm and the loaded setup stay untouched."""
        ident = (p.section, p.key)
        try:
            real = int(p.raw)
        except ValueError:
            return
        target = max(0, self._hypo.get(ident, real) + sign)
        if target == real:
            self._hypo.pop(ident, None)
        else:
            self._hypo[ident] = target
        self._refresh_row(p)
        self.select(p)
        self._update_pose()

    def reset_hypothetical(self):
        self._hypo.clear()
        for row in list(self._rows.values()):
            self._refresh_row(row.param)
        self._show_info()
        self._update_pose()

    def select(self, p):
        self._selected = p
        for row in self._rows.values():
            _restyle(row, selected=row.param is p)
        self._show_info()

    def _known(self, p, raw):
        return self._evidence.get((p.section, p.key), {}).get(raw)

    def _hypo_text(self, p, raw):
        """(text or None, derived): the menu text seen in the driver's files, else for a ride height the
        value interpolated between them (constant step only)."""
        known = self._known(p, raw)
        if known is not None or short(p.key) != 'rideheight':
            return known, False
        derived = interpolate(self._evidence.get((p.section, p.key), {}), raw)
        return derived, derived is not None

    def _lift(self):
        """Body rise (rear, front) in metres from the hypothetical ride heights (mean of each axle) over the
        .svm ones; None when a height has no known or derivable value."""
        real, now = {'F': [], 'R': []}, {'F': [], 'R': []}
        for p in self._base.parameters:
            if short(p.key) != 'rideheight' or p.section not in CORNERS or fixed(p):
                continue
            raw = self._hypo.get((p.section, p.key))
            r = metres(p.annotation)
            n = r if raw is None else metres(self._hypo_text(p, raw)[0])
            if r is None or n is None:
                return None
            real[CORNERS[p.section][0]].append(r)
            now[CORNERS[p.section][0]].append(n)
        if not (real['F'] and real['R']):
            return None
        return tuple(sum(now[a]) / len(now[a]) - sum(real[a]) / len(real[a]) for a in 'RF')

    def _update_pose(self):
        if self._category != 'chassis' or self._base is None or getattr(self, '_pose_note', None) is None:
            return
        lift = self._lift() if self._pivots else None
        if lift is not None:
            self._car.set_lift(lift)
        front, rear, rake = ride_heights(self._base)
        text = tr('race_garage.heights').format(rear=rear or '—', front=front or '—') + (
            tr('race_garage.rake').format(value=f'{rake[0]:+g}', unit=rake[1]) if rake else tr('race_garage.no_rake'))
        if lift and any(lift):
            text += tr('race_garage.pose_preview').format(rear=f'{lift[0] * 1000:+.0f}', front=f'{lift[1] * 1000:+.0f}')
        self._heights.setText(text)
        self._pose_note.setText(tr('race_garage.no_pose') if not self._pivots else
                                tr('race_garage.pose_unknown') if lift is None else tr('race_garage.pose_note'))

    def _refresh_row(self, p):
        row = self._rows.get((p.section, p.key))
        if row is None:
            return
        raw = self._hypo.get((p.section, p.key))
        if raw is None:
            row.show_value(p.annotation, False)
        else:
            text, derived = self._hypo_text(p, raw)
            row.show_value(tr('race_garage.unknown_text').format(raw=raw) if text is None else
                           f'≈ {text}' if derived else text, True)

    # -- view ---------------------------------------------------------------------
    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._base is None:
            return
        if not self._narrow:
            self._check_fit()
        elif self._stage.viewport().width() >= self._need:
            self._render()                       # room again for the wide layout
        else:
            self._fit_side_car()

    def _check_fit(self):
        """Wide layout wider than the window (not maximised): wrap the side groups below, no side scroll."""
        layout = self._stage.widget().layout()
        for _ in range(2):                       # the top-view car widens itself once it knows its height
            layout and layout.activate()
        need = self._stage.widget().minimumSizeHint().width()
        if not self._narrow and self._base is not None and need > self._stage.viewport().width():
            self._need = need
            self._render(narrow=True)

    def _render(self, narrow=False):
        base, cand = self._base, self._candidate
        self._narrow = narrow
        for button in self._rail.buttons():
            key = button.property('category')
            diff = sum(1 for *_, c in self._entries[key] if c is not None)
            label = tr(f'race_garage.cat_{key}').upper()
            button.setText(f'{label}  ·  {diff}≠' if diff else label)
            button.setVisible(bool(self._entries[key]) or base is None)
            button.setChecked(key == self._category)
        own = [r for tab, rows in self._entries.items() for r in rows if place(r[0])[0] == tab]  # Basic repeats once
        if base is None:
            self._title.setText(tr('race_garage.empty'))
            self._subtitle.setText(tr('race_garage.empty_hint'))
            self._cand_line.setText('')
        else:
            track, source = base.track_identity
            self._title.setText(base.name)
            self._subtitle.setText(tr('race_garage.subtitle').format(
                car=base.car, track=track or tr('race.unknown_track'), source=tr(f'race.source.{source}'),
                count=len(own), hidden=self._hidden))
            self._cand_line.setText('' if cand is None else tr('race_garage.candidate_line').format(
                name=cand.name, diff=sum(1 for *_, c in own if c is not None)))
        self._cand_line.setVisible(cand is not None)
        stage = QWidget()
        stage.setObjectName('StintoryxScrollContent')
        stage.setAutoFillBackground(False)
        self._rows = {}
        self._credit = None
        if base is not None:
            from stintoryx.ui.widgets.race_car_render import views
            top, side, self._credit = views(base.car)
            if self._category in _COLUMNS:
                self._side(stage, side)
            else:
                self._corners(stage, top)
        self._stage.setWidget(stage)
        for row in list(self._rows.values()):
            self._refresh_row(row.param)
        if self._selected is not None and (self._selected.section, self._selected.key) in self._rows:
            _restyle(self._rows[(self._selected.section, self._selected.key)], selected=True)
        self._show_info()
        if not narrow:
            self._fit_timer.start(0)   # after the car has taken the width its height needs

    def _box(self, title, rows):
        box = QFrame()
        box.setObjectName('StatusCard')
        box.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        layout = QVBoxLayout(box)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(1)
        head = QLabel(title.upper())
        head.setObjectName('CardLabel')
        layout.addWidget(head)
        for p, slot, c in rows:
            row = SettingRow(p, c, tr(f'race_garage.{CORNERS[p.section].lower()}') if slot == 'platform' else '')
            row.selected.connect(self.select)
            row.stepped.connect(self.step)
            self._rows[(p.section, p.key)] = row
            layout.addWidget(row)
        return box

    def _slot(self, slot):
        return [r for r in self._entries[self._category] if r[1] == slot]

    def _group(self, slot):
        return self._box(tr(f'race_garage.group.{slot}'), self._slot(slot))

    def _flow(self, boxes):
        """Boxes two per row when two fit the window side by side, else one per row."""
        flow = QGridLayout()
        flow.setSpacing(10)
        widest = max((b.minimumSizeHint().width() for b in boxes), default=0)
        columns = 2 if 2 * widest + 10 <= self._stage.viewport().width() else 1
        for i, box in enumerate(boxes):
            flow.addWidget(box, i // columns, i % columns, Qt.AlignmentFlag.AlignTop)
        return flow

    def _corners(self, stage, top):
        """ACC wheel pages: the car from above (nose up), each wheel's box at its corner, the third
        element of each axle level with its wheels and the page's other LMU groups beside them."""
        grid = QGridLayout(stage)
        grid.setContentsMargins(0, 4, 0, 0)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(10)
        used = [0, 2]
        below = []                               # narrow window: the axle and LMU groups wrap under the car
        for slot, r, label in (('F', 1, 'front_axle'), ('R', 2, 'rear_axle')):   # LMU's '3rd spring' column
            if self._slot(slot):
                box = self._box(tr(f'race_garage.{label}'), self._slot(slot))
                if self._narrow:
                    below.append(box)
                    continue
                grid.addWidget(box, r, 3, Qt.AlignmentFlag.AlignTop if r == 1 else Qt.AlignmentFlag.AlignBottom)
                used.append(3)
        for slot, r, c in (('FL', 1, 0), ('FR', 1, 2), ('RL', 2, 0), ('RR', 2, 2)):
            grid.addWidget(self._box(tr(f'race_garage.{slot.lower()}'), self._slot(slot)), r, c,
                           Qt.AlignmentFlag.AlignTop if r == 1 else Qt.AlignmentFlag.AlignBottom)
        car = CarView(top, hug=not self._narrow)      # narrow window: the car shrinks instead of pushing
        car.setMinimumSize(160 if self._narrow else 200, 340)
        grid.addWidget(car, 1, 1, 2, 1)
        extras = [g for g in _EXTRAS.get(self._category, ()) if self._slot(g)]
        if self._narrow:
            grid.addLayout(self._flow(below + [self._group(slot) for slot in extras]), 3, 0, 1, 3)
        elif extras:
            column = QVBoxLayout()
            column.setSpacing(10)
            for slot in extras:
                column.addWidget(self._group(slot))
            column.addStretch(1)
            grid.addLayout(column, 1, 4, 2, 1)
            used.append(4)
        for column in used:                      # the car keeps the width its height needs; the boxes take the rest
            grid.setColumnStretch(column, 1)
        grid.setRowStretch(1, 1)
        grid.setRowStretch(2, 1)

    def _side(self, stage, side):
        """ACC side-view pages: LMU group columns above the car (rear left, nose right as rendered)."""
        grid = QGridLayout(stage)
        grid.setContentsMargins(0, 4, 0, 0)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(10)
        start, count = _CAR_FROM[self._category], len(_COLUMNS[self._category])
        car_row = 1
        if self._narrow:                         # narrow window: the car first, the groups in two columns under it
            car_row = 0                          # (they scroll; the car never ends below them at its minimum)
            grid.addLayout(self._flow([self._group(g) for groups in _COLUMNS[self._category]
                                       for g in groups if self._slot(g)]), 4, 0)
            start, count = 0, 1
        for i, groups in enumerate(() if self._narrow else _COLUMNS[self._category]):
            column = QVBoxLayout()
            column.setSpacing(10)
            for slot in groups:
                if self._slot(slot):
                    column.addWidget(self._group(slot))
            column.addStretch(1)
            grid.addLayout(column, 0, i, 2 if i < start else 1, 1)
            grid.setColumnStretch(i, 1)
        marks, extra = (), {}
        self._pose_note = None
        if self._category == 'chassis':
            from stintoryx.ui.widgets.race_car_render import side_wheels
            front, rear, rake = ride_heights(self._base)
            name = tr('race_garage.p.rideheight')
            self._pivots = side_wheels(self._base.car)
            shares = (tuple(w[0] / side.width() for w in self._pivots[0]) if self._pivots else (.2, .8))
            marks = ((shares[0], f'{name} {rear or "—"}'), (shares[1], f'{name} {front or "—"}'))
            extra = {'aero': True}
            if self._pivots:                        # real scale: px per metre of this render
                extra.update(wheels=self._pivots[0], px_per_m=self._pivots[2])
        car = CarView(side, marks, **extra)
        self._car = car
        if marks:
            car.setMinimumHeight(170)               # room for the ride-height callouts
        if self._narrow:
            self._fit_side_car()
        grid.addWidget(car, car_row, start, 1, count - start)
        grid.setRowStretch(car_row, 1)
        if self._category == 'chassis':
            heights = QLabel()
            heights.setObjectName('CardValue')
            heights.setWordWrap(True)
            heights.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._heights = heights
            note = QLabel()
            self._pose_note = note
            note.setObjectName('RaceGarageMeta')
            note.setWordWrap(True)
            lines = QCheckBox(tr('race_garage.aero_lines'))
            lines.setChecked(self._show_aero)
            lines.setToolTip(tr('race_garage.aero_note'))
            lines.toggled.connect(self._toggle_aero)
            row = QHBoxLayout()
            row.addWidget(note, 1)
            row.addWidget(lines)
            grid.addWidget(heights, 2, 0, 1, count)
            grid.addLayout(row, 3, 0, 1, count)
            car.show_aero = self._show_aero
            self._update_pose()

    def _fit_side_car(self):
        """Narrow side page: the car's height from the stage viewport (half of it at most, never taller than the
        full width needs), so it is visible and whole without growing the window's minimum size."""
        car, vp = getattr(self, '_car', None), self._stage.viewport()
        if car is None or car._image.isNull() or self._category not in _COLUMNS:
            return
        band = car.fontMetrics().height() * 2 if car._marks else 0
        head = .15 if car._aero else 0.0
        need = vp.width() * car._image.height() / car._image.width()
        h = int(min(vp.height() * .5, (need + band) / (1 - head)))
        car.setMinimumHeight(max(170 if car._marks else 120, h))

    def _toggle_aero(self, on):
        self._show_aero = on
        self._car.show_aero = on
        self._car.update()

    def _effect_key(self, p):
        k = short(p.key)
        for prefix in ('', 'front3rd', 'rear3rd', 'front', 'rear'):   # 'Front3rdSpring' -> the spring text
            if k.startswith(prefix) and has_key(f'race_garage.fx.{k[len(prefix):]}'):
                return f'race_garage.fx.{k[len(prefix):]}'
        return None

    def _show_info(self):
        from html import escape
        cat = self._category
        p = self._selected
        self._info_title.setText((readable(p.key) if p is not None else tr(f'race_garage.cat_{cat}')).upper())
        parts = []
        if self._base is None:
            parts.append(f"<p>{escape(tr('race_garage.empty_hint'))}</p>")
        elif p is None:
            parts.append(f"<p>{escape(tr('race_garage.pick_setting'))}</p>")
        else:
            cand = next((c for q, _, c in self._entries[cat] if q is p), None)
            parts.append(f"<p style='color:#94a3b8'>{escape(p.section)} · {escape(p.key)}</p>")
            parts.append(f"<p><b>{escape(tr('race_garage.real'))}</b> «{escape(p.annotation)}» · "
                         f"{escape(tr('race_garage.raw').format(raw=p.raw))}</p>")
            if cand is not None:
                parts.append(f"<p>{escape(tr('race_garage.candidate_value').format(value=cand.annotation))}</p>")
            raw = self._hypo.get((p.section, p.key))
            if raw is not None:
                known, derived = self._hypo_text(p, raw)
                text = (tr('race_garage.hypo_unknown').format(raw=raw) if known is None else
                        tr('race_garage.hypo_derived' if derived else 'race_garage.hypo_known').format(raw=raw, value=known))
                parts.append(f"<p style='color:{COLORS['warn']}'><b>{escape(tr('race_garage.hypothetical'))}</b> "
                             f"{escape(text)}</p>")
            fx = self._effect_key(p)
            if fx:
                parts.append(f"<p><b>{escape(tr('race_garage.effect'))}</b> {escape(tr(fx))}</p>")
        parts.append(f"<p><b>{escape(tr('race_garage.about'))}</b> {escape(tr(f'race_garage.about_{cat}'))}</p>")
        if self._credit:
            parts.append(f"<p style='color:#94a3b8'>{escape(self._credit)}</p>")
        elif self._base is not None:
            parts.append(f"<p style='color:#94a3b8'>{escape(tr('race_garage.no_model'))}</p>")
        self._info_text.setText(''.join(parts))
        self._reset.setVisible(bool(self._hypo))

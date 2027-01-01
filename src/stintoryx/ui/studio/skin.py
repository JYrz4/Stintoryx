"""Studio materials, typography and scoped styling for the native workflows."""
from dataclasses import dataclass
from functools import lru_cache
import re
import sys

from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QPalette
from PySide6.QtWidgets import QWidget

from stintoryx.core.paths import UI_ASSETS
from stintoryx.ui.appearance import contrast_text

from . import glass, relieve

LOOKS = {
    "theme": ("Del tema", None), "lima": ("Lima", "#c7f477"),
    "cian": ("Cian", "#95dce7"), "ambar": ("Ámbar", "#f2c58b"),
}
SCALES = {"small": .91, "normal": 1., "large": 1.12}


@dataclass(frozen=True)
class Material:
    name: str
    canvas: str
    chrome: str
    surface: str
    well: str
    raised: str
    rule: str
    ink: str
    muted: str
    accent: str
    light: bool = False
    radius: int = 7


THEMES = {
    "apex": Material("Apex", "#101214", "#191d1f", "#202528", "#15191b", "#2b3234",
                     "#394247", "#f5f5ed", "#bbc4c4", "#cbf77b"),
    "carbon": Material("Carbon", "#101012", "#171719", "#1d1d21", "#121215", "#28282c",
                       "#35353c", "#f3f1f2", "#c0b9be", "#ff9a91", radius=3),
    "endurance": Material("Endurance", "#101721", "#172333", "#1e2d40", "#111c2a", "#283b51",
                          "#38506a", "#edf4fb", "#b3c4d9", "#9edfff", radius=10),
    "silverstone": Material("Silverstone", "#e9e9e3", "#dce0dc", "#f7f7f0", "#eef0eb", "#d6dfd8",
                           "#a6b2aa", "#202924", "#4a5e53", "#356729", light=True, radius=4),
}
# Glass is the product identity. Relieve and THEMES above stay available until the owner retires them.
IDENTITIES = {"glass": ("Glass, oscura", glass.GLASS), "noche": ("Noche, oscura", relieve.NIGHT), "dia": ("Día, clara", relieve.DAY)}
# The three review builds share the actual window and native data.
STUDIES = {
    "signature": THEMES["apex"],
    "engineering": Material("Engineering Pro", "#101820", "#182633", "#213142", "#141f2b", "#2a4153",
                            "#3f5b72", "#edf5fa", "#a9bed1", "#94e8ed", radius=3),
    "atelier": Material("Motorsport Atelier", "#1a1714", "#25201b", "#302820", "#211b17", "#3c3127",
                        "#574a3b", "#fff6e8", "#d2bfac", "#e7ce9c", radius=9),
}


def blend(first, second, ratio):
    a, b = QColor(first), QColor(second)
    return QColor(*(round(x + (y - x) * ratio) for x, y in zip(a.getRgb()[:3], b.getRgb()[:3]))).name()


def luminance(color):
    def linear(value):
        return value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4
    c = QColor(color)
    return sum(weight * linear(channel) for weight, channel in zip(
        (.2126, .7152, .0722), (c.redF(), c.greenF(), c.blueF())))


def readable(color, background, toward):
    low, high = sorted((luminance(color), luminance(background)))
    if (high + .05) / (low + .05) >= 4.5:
        return color
    for step in range(1, 21):
        candidate = blend(color, toward, step / 20)
        low, high = sorted((luminance(candidate), luminance(background)))
        if (high + .05) / (low + .05) >= 4.5:
            return candidate
    return toward


def palette_for(material, look):
    accent = readable(LOOKS[look][1] or material.accent, material.surface, material.ink)
    return {
        "bg": material.canvas, "bg_panel": material.surface, "bg_input": material.well,
        "bg_hover": material.raised, "bg_active": blend(material.raised, accent, .10),
        "border": material.rule, "text": material.ink, "text_dim": material.muted,
        "accent": accent, "accent_dim": blend(material.rule, accent, .48),
        "ok": "#146446" if material.light else "#86dfad",
        "warn": "#8c490f" if material.light else "#ffcb88",
        "err": "#a92722" if material.light else "#ffac9e",
        "info": "#155d7d" if material.light else "#a2d6ee",
        "user_bubble": material.raised, "jarvis_bubble": material.surface,
        "chrome": material.chrome, "on_accent": contrast_text(accent),
        "act": accent, "brand": accent, "on_act": contrast_text(accent), "control": material.rule, "shade": material.canvas,
        "terrain": blend(material.rule, accent, .48), "gain": "#146446" if material.light else "#86dfad",
        "loss": "#a92722" if material.light else "#ffac9e", "loss_text": "#a92722" if material.light else "#ffac9e",
        "brake": "#9d3d2b" if material.light else "#edaf91", "throttle": "#1f7a5c" if material.light else "#8ed5c8",
        "versus": "#1660d0" if material.light else "#6fb0ff",
    }


def identity_palette(variant, mark="rojo"):
    tokens = IDENTITIES[variant][1]
    brand = glass.MARKS[mark][1] if variant == "glass" else tokens["act"]
    return {**tokens, "brand": brand, "user_bubble": tokens["bg_hover"], "jarvis_bubble": tokens["bg_panel"],
            "chrome": tokens["bg_input"], "on_accent": contrast_text(tokens["accent"])}


COLORS = identity_palette("glass")
_applied = {"theme": "glass"}


def is_glass():
    return _applied["theme"] == "glass"


@lru_cache(maxsize=1)
def family():
    """Encode Sans from the application folder; Bahnschrift when Qt cannot read it."""
    loaded = QFontDatabase.addApplicationFont(str(UI_ASSETS / "EncodeSans.ttf"))
    return "Encode Sans" if loaded >= 0 else "Bahnschrift"


def face(pixels, weight=400, width=100):
    """Interface font with figures of equal width; `width` is the family's own axis, 75 narrow to 125 wide."""
    font = QFont(family())
    font.setPixelSize(max(1, round(pixels)))
    font.setWeight(QFont.Weight(weight))
    font.setFeature(QFont.Tag("tnum"), 1)
    if width != 100:
        font.setVariableAxis(QFont.Tag("wdth"), width)
    return font


def apply(window, compact, look, theme="glass", scale="normal", study=None, mark="rojo"):
    from stintoryx.ui.theme import COLORS as inherited, build_stylesheet

    own = not study and theme in IDENTITIES
    _applied["theme"] = theme if own else ""
    if own:
        p = identity_palette(theme, mark)
        material = Material(IDENTITIES[theme][0], p["bg"], p["bg_input"], p["bg_panel"], p["bg_input"], p["bg_hover"],
                            p["border"], p["text"], p["text_dim"], p["accent"], light=theme == "dia", radius=4)
    else:
        material = STUDIES[study] if study else THEMES[theme]
        p = palette_for(material, look)
    # Native panels bake the palette into their own sheets: carry those sheets to the new one.
    changed = {old.lower(): p[key] for key, old in reversed(inherited.items()) if key in p and old != p[key]}
    COLORS.update(p)
    inherited.update(p)
    if changed:
        pattern = re.compile("|".join(map(re.escape, changed)), re.IGNORECASE)
        for child in window.findChildren(QWidget):
            if sheet := child.styleSheet():
                themed = pattern.sub(lambda m: changed[m.group(0).lower()], sheet)
                if themed != sheet:
                    child.setStyleSheet(themed)
    size = SCALES[scale]
    font = face(14 * size)
    if not own:
        font.setFamily("Segoe UI")
        font.setPointSizeF((9.5 if compact else 10.5) * size)
    window.setFont(font)
    palette = QPalette()
    for role, key in {
        QPalette.Window: "bg", QPalette.WindowText: "text", QPalette.Base: "bg_input",
        QPalette.AlternateBase: "bg_panel", QPalette.Text: "text", QPalette.Button: "bg_panel",
        QPalette.ButtonText: "text", QPalette.Highlight: "bg_active",
        QPalette.HighlightedText: "text", QPalette.PlaceholderText: "text_dim",
    }.items():
        palette.setColor(role, QColor(p[key]))
    window.setPalette(palette)
    window.setStyleSheet(build_stylesheet(p, "compact" if compact else "comfortable")
                         + stylesheet(p, material, compact, size, study)
                         + (relieve.sheet(p, compact, size) if own else "")
                         + (glass.sheet(p, compact, size) if is_glass() else "") + glass.home(p, size))
    native_caption(window, p)


def stylesheet(p, m, compact, size, study):
    check, chevron = ((UI_ASSETS / name).as_posix() for name in ("check.svg", "chevron_down.svg"))
    pad = 5 if compact else 7
    title = round((24 if compact else 30) * size)
    hero_title = round((30 if compact else 40) * size)
    hero_number = round((32 if compact else 44) * size)
    mono = round(12 * size)
    radius = m.radius
    soft_rule = blend(m.canvas, m.rule, .63)
    selected = blend(m.raised, p["accent"], .12)
    card = m.surface if m.light else m.chrome
    off = blend(m.canvas, m.muted, .55)
    display = "Georgia" if study == "atelier" else "Bahnschrift"
    title_weight = 400 if study == "atelier" else 600
    return f"""
        QWidget#RootFrame, QWidget#StintoryxScrollContent, QWidget#StintoryxScrollViewport {{ background:{m.canvas}; }}
        QScrollArea > QWidget > QWidget {{ background:transparent; }}
        QPushButton, QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit, QDateTimeEdit {{
          padding:{pad}px 12px; min-height:18px; border:1px solid {m.rule}; border-radius:{radius}px; }}
        QPushButton {{ background:{m.raised}; font-weight:600; }}
        QPushButton:hover {{ border-color:{p['accent_dim']}; }}
        QPushButton:pressed {{ background:{m.well}; }}
        QPushButton:disabled {{ background:transparent; color:{off}; border-color:{soft_rule}; }}
        QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit, QDateTimeEdit {{ background:{m.well}; }}
        QComboBox {{ padding-right:30px; }}
        QComboBox::drop-down {{ border:none; width:26px; }}
        QCheckBox::indicator {{ border-radius:3px; background:{m.well}; }}
        QTableView::indicator {{ width:17px; height:17px; border-radius:3px; border:1px solid {p['border']}; background:{m.well}; }}
        QTableView::indicator:checked {{ background:{p['accent']}; border-color:{p['accent']}; image:url("{check}"); }}
        #CardValue {{ font:600 {round(20 * size)}px "Bahnschrift"; color:{m.ink}; }}
        #RaceCatalogStatus[state="failed"] {{ color:{p['err']}; }}
        #RaceCatalogStatus[state="loading"] {{ color:{p['info']}; }}
        #RaceCatalogStatus[state="loaded"] {{ color:{p['ok']}; }}
        QPushButton#AccentButton, QPushButton#RaceStrategyCalculate {{ color:{p['on_accent']}; background:{p['accent']}; }}
        QPushButton#AccentButton:disabled, QPushButton#RaceStrategyCalculate:disabled {{
           color:{m.muted}; background:{m.raised}; }}
        QFrame#Rail {{ background:transparent; border:none; }}
        QFrame#Top {{ background:{m.canvas}; border-bottom:1px solid {soft_rule}; }}
        QFrame#PageHead {{ border:none; }}
        QFrame#Now {{ background:{m.chrome}; border-bottom:1px solid {soft_rule}; }}
        QLabel#NowWord {{ font:700 {round(20 * size)}px "Bahnschrift"; color:{p['accent']}; }}
        QLabel#NowText {{ font:600 {round(19 * size)}px "Bahnschrift"; }}
        QLabel#Hero, QLabel#Delta {{ font:700 {round(64 * size)}px "Bahnschrift"; }}
        QLabel#Hero[fit="s"], QLabel#Delta {{ font-size:{round(40 * size)}px; }}
        QLabel#Delta {{ color:{p['loss_text']}; }}
        QLabel#Delta[even="true"] {{ color:{p['text']}; }}
        QLabel#StateTitle {{ font:600 {round(22 * size)}px "Bahnschrift"; }}
        QLabel#Foot {{ color:{m.muted}; font-size:{mono}px; padding:8px 0 0 14px; }}
        QLabel#Pill {{ background:{m.ink}; color:{m.canvas}; border-radius:9px; padding:2px 10px; font-weight:600; }}
        QFrame#Paper, QFrame#Section, QFrame#StatusCard, QFrame#Hero, QFrame#SignatureStrip, QFrame#FlightDeck {{
          background:{card}; border:1px solid {soft_rule}; border-radius:{radius}px;
        }}
        QFrame#Pillar, QFrame#TelemetryWell, QWidget#StudioCoachFocus, QWidget#StudioAssociation {{
          background:{m.well}; border:1px solid {soft_rule}; border-radius:{radius}px;
        }}
        QFrame#Inset {{ background:transparent; border:none; }}
        QLabel#FutureHubSection {{ font:600 {round(17 * size)}px "Bahnschrift"; padding-top:14px; }}
        QFrame#Reading {{ background:transparent; border:none; }}
        QLabel#Brand {{ font:700 {round(16 * size)}px "Bahnschrift"; letter-spacing:1.4px; }}
        QLabel#Version {{ color:{m.muted}; font-size:{mono}px; padding:8px 0 0 10px; }}
        QLabel#Context {{ color:{m.muted}; }}
        QLabel#Kicker {{ color:{m.muted}; font-size:{mono + 1}px; }}
        QLabel#Kicker[state="ready"] {{ color:{p['ok']}; }}
        QLabel#Kicker[state="loading"] {{ color:{p['info']}; }}
        QLabel#Kicker[state="partial"] {{ color:{p['warn']}; }}
        QLabel#Kicker[state="error"] {{ color:{p['err']}; }}
        QLabel#Title {{ font:{title_weight} {title}px "{display}"; }}
        QLabel#HeroTitle {{ font:{title_weight} {hero_title}px "{display}"; }}
        QLabel#HeroNumber {{ font:600 {hero_number}px "Bahnschrift"; color:{p['accent']}; }}
        QLabel#Number {{ font:600 {round((20 if compact else 25) * size)}px "Bahnschrift"; color:{m.ink}; }}
        QLabel#Chapter {{ font:600 {round((20 if compact else 25) * size)}px "{display}"; }}
        QLabel#CardTitle, QLabel#RaceCoachTitle, QLabel#SectionHeading, QLabel#SectionTitle {{
          font:600 {round((15 if compact else 17) * size)}px "Bahnschrift"; color:{m.ink}; }}
        QLabel#Caption, QLabel#Note, QLabel#RaceCardHint {{ color:{m.muted}; }}
        QLabel#RaceCardHint[partial="true"] {{ color:{p['warn']}; }}
        QLabel#RaceGarageDiff {{ color:{p['accent']}; font-weight:600; }}
        QLabel#EvidenceLedger {{ background:{m.well}; border-left:2px solid {m.rule}; padding:6px 9px; }}
        QLabel#Small {{ color:{m.muted}; font-size:{mono}px; }}
        QLabel#Clock {{ font:600 {round(15*size)}px "Bahnschrift"; color:{m.ink}; }}
        QLabel#Badge {{ padding:0 0 0 10px; color:{m.muted}; border-left:1px solid {m.rule}; font-size:{mono}px; }}
        QPushButton#Primary {{ padding:{pad}px 14px; border:1px solid {p['accent']}; border-radius:{radius}px;
          background:{p['accent']}; color:{p['on_accent']}; font-weight:700; }}
        QPushButton#Primary:hover {{ background:{blend(p['accent'], p['on_accent'], .13)}; }}
        QPushButton#Primary:disabled {{ background:{m.raised}; color:{m.muted}; border-color:{m.rule}; }}
        QPushButton#Quiet, QToolButton#Menu, QComboBox#Select {{
          padding:{pad}px 12px; border:1px solid {m.rule}; border-radius:{radius}px;
          background:{m.raised}; color:{m.ink}; font-weight:600;
        }}
        QComboBox#Select {{ background:{m.well}; padding-right:30px; font-weight:400; }}
        QToolButton#Menu {{ padding-right:28px; }}
        QToolButton#Menu::menu-indicator {{ image:url("{chevron}"); width:11px; height:11px;
          subcontrol-origin:border; subcontrol-position:center right; right:9px; }}
        QPushButton#Quiet:hover, QToolButton#Menu:hover {{ border-color:{p['accent_dim']}; }}
        QPushButton#Switch, QPushButton#RaceNavButton, QPushButton#StudioStep {{
          padding:{pad}px 12px; border:none; border-bottom:2px solid transparent;
          background:transparent; color:{m.muted}; font-weight:600;
        }}
        QPushButton#StudioStep, QPushButton#Switch, QPushButton#RaceNavButton {{ border-radius:0px; }}
        EngineerCyclePanel QPushButton#StudioStep {{ padding:{pad}px 8px; }}
        QPushButton#Switch:checked, QPushButton#RaceNavButton:checked, QPushButton#StudioStep[stage="current"] {{
          background:transparent; border-bottom-color:{p['accent']}; color:{m.ink}; }}
        QPushButton#StudioStep[stage="blocked"] {{ border-bottom-color:{p['warn']}; color:{p['warn']}; }}
        QPushButton#StudioStep[stage="done"] {{ border-bottom-color:{p['ok']}; color:{m.ink}; }}
        QPushButton#Switch:hover, QPushButton#RaceNavButton:hover, QPushButton#StudioStep:hover {{ background:{m.chrome}; color:{m.ink}; }}
        QPushButton#RailItem {{ text-align:left; padding:{pad + 1}px 10px; color:{m.muted};
          border-radius:{radius}px; background:transparent; border:1px solid transparent; }}
        QPushButton#RailItem:hover {{ background:{m.raised}; color:{m.ink}; }}
        QPushButton#RailItem:checked {{ background:{selected}; color:{m.ink}; }}
        QPushButton#Quiet:focus, QPushButton#RailItem:focus, QPushButton#Switch:focus,
        QPushButton#StudioStep:focus, QPushButton#RaceNavButton:focus,
        QToolButton#Menu:focus, QComboBox#Select:focus, QPushButton#Primary:focus {{ border-bottom:2px solid {p['accent']}; }}
        QDockWidget::title {{ background:{m.chrome}; padding:8px; text-align:left; }}
        QMainWindow::separator {{ background:{soft_rule}; width:4px; height:4px; }}
        QSplitter::handle {{ background:transparent; }}
        QMainWindow::separator:hover, QSplitter::handle:hover {{ background:{p['accent_dim']}; }}
        QTabBar::tab {{ padding:7px 11px; background:{m.chrome}; color:{m.muted}; }}
        QTabBar::tab:selected {{ color:{m.ink}; border-bottom:2px solid {p['accent']}; }}
        QHeaderView::section {{ padding:7px 8px; background:{m.chrome}; color:{m.muted};
           border:none; border-bottom:1px solid {m.rule}; }}
        QTableView, QTableView#DataTable {{ background:{m.canvas}; alternate-background-color:{m.well};
          border:none; selection-background-color:{selected}; selection-color:{m.ink}; gridline-color:{soft_rule}; }}
        QHeaderView {{ background:transparent; border:none; }}
        QTableView::item, QTableView#DataTable::item {{ padding:3px 8px; border-bottom:1px solid {soft_rule}; }}
        QTextBrowser, QPlainTextEdit, QListWidget, QTreeWidget {{
          background:{m.well}; color:{m.ink}; border:1px solid {m.rule}; border-radius:{radius}px;
          selection-background-color:{selected}; selection-color:{m.ink};
        }}
        QTableCornerButton::section {{ background:{m.chrome}; border:none; }}
        QGroupBox {{ background:transparent; border:0; border-top:1px solid {m.rule}; border-radius:0; padding-top:12px; }}
        QGroupBox::title {{ subcontrol-origin:margin; left:0; padding:0 7px; color:{m.ink}; }}
        QSlider::groove:horizontal {{ height:3px; background:{m.rule}; border-radius:1px; }}
        QSlider::sub-page:horizontal {{ background:{p['accent_dim']}; }}
        QSlider::handle:horizontal {{ background:{p['accent']}; width:11px; border-radius:3px; margin:-5px 0; }}
        QMenu, QComboBox QAbstractItemView {{ background:{m.surface}; color:{m.ink}; border:1px solid {m.rule}; }}
        QTreeWidget::item {{ padding:5px 2px; }}
        QTreeWidget::item:selected {{ background:{selected}; color:{m.ink}; }}
        QMenu::item:selected {{ background:{selected}; color:{m.ink}; }}
        QDialog {{ background:{m.chrome}; }}
    """


def native_caption(window, palette):
    """Tint the system caption while keeping its native buttons and hit testing."""
    if sys.platform != "win32" or not window.isVisible() or QGuiApplication.platformName() != "windows":
        return
    if sys.getwindowsversion().build < 22000:
        return
    import ctypes
    from ctypes import wintypes

    set_attribute = ctypes.windll.dwmapi.DwmSetWindowAttribute
    set_attribute.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
    set_attribute.restype = ctypes.c_long
    for attribute, key in ((35, "chrome"), (36, "text")):
        color = QColor(palette[key])
        value = wintypes.DWORD(color.red() | color.green() << 8 | color.blue() << 16)
        set_attribute(int(window.winId()), attribute, ctypes.byref(value), ctypes.sizeof(value))

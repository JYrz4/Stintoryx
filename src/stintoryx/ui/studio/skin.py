"""Studio materials, typography and scoped styling for the native workflows."""
from dataclasses import dataclass
import sys

from PySide6.QtGui import QColor, QFont, QGuiApplication, QPalette

from stintoryx.ui.appearance import contrast_text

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
    }


COLORS = palette_for(THEMES["apex"], "theme")


def apply(window, compact, look, theme="apex", scale="normal", study=None):
    from stintoryx.ui.theme import COLORS as inherited, build_stylesheet

    material = STUDIES[study] if study else THEMES[theme]
    p = palette_for(material, look)
    COLORS.update(p)
    inherited.update(p)
    size = SCALES[scale]
    font = QFont("Segoe UI")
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
                         + stylesheet(p, material, compact, size, study))
    native_caption(window, p)


def stylesheet(p, m, compact, size, study):
    pad = 6 if compact else 8
    title = round((31 if compact else 41) * size)
    hero_title = round((38 if compact else 58) * size)
    hero_number = round((37 if compact else 55) * size)
    mono = round(12 * size)
    radius = m.radius
    machined = blend(m.chrome, m.ink, .045 if not m.light else .14)
    soft_rule = blend(m.canvas, m.rule, .63)
    edge = blend(m.rule, m.ink, .22 if not m.light else .10)
    selected = blend(m.raised, p["accent"], .12)
    formin = blend(m.well, m.surface, .22)
    display = "Georgia" if study == "atelier" else "Bahnschrift"
    title_weight = 400 if study == "atelier" else 600
    return f"""
        QWidget#RootFrame, QWidget#StintoryxScrollContent, QWidget#StintoryxScrollViewport {{ background:{m.canvas}; }}
        #CardValue {{ font:700 {round(21 * size)}px "Consolas"; color:{p['accent']}; }}
        #RaceCatalogStatus[state="failed"] {{ color:{p['err']}; }}
        #RaceCatalogStatus[state="loading"] {{ color:{p['info']}; }}
        #RaceCatalogStatus[state="loaded"] {{ color:{p['ok']}; }}
        QPushButton#AccentButton, QPushButton#RaceStrategyCalculate {{ color:{p['on_accent']}; background:{p['accent']}; }}
        QPushButton#AccentButton:disabled, QPushButton#RaceStrategyCalculate:disabled {{
           color:{m.muted}; background:{m.raised}; }}
        QFrame#Rail {{ border-right:1px solid {soft_rule}; background:
          qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 {m.chrome},stop:1 {m.well}); }}
        QFrame#Top {{ background:{m.chrome}; border-bottom:1px solid {m.rule}; }}
        QFrame#PageHead {{ border-bottom:1px solid {m.rule}; }}
        QFrame#Paper, QFrame#Section, QFrame#StatusCard {{
          background:{m.surface}; border:none; border-radius:{radius}px;
        }}
        QFrame#Pillar, QFrame#TelemetryWell, QWidget#StudioCoachFocus, QWidget#StudioAssociation {{
          background:{m.well}; border-left:1px solid {m.rule}; border-radius:{radius}px;
        }}
        QFrame#Inset {{ background:transparent; border:none; }}
        QFrame#SignatureStrip {{ background:{m.chrome}; border-top:1px solid {m.rule};
          border-bottom:1px solid {soft_rule}; }}
        QFrame#FlightDeck {{ background:{m.chrome}; border-top:1px solid {edge};
          border-bottom:1px solid {soft_rule}; border-radius:{radius}px; }}
        QLabel#Brand {{ font:700 {round(16 * size)}px "Bahnschrift"; letter-spacing:2px; }}
        QLabel#Kicker {{ color:{m.muted}; font:600 {mono}px "Consolas"; letter-spacing:1.1px; }}
        QLabel#Kicker[state="ready"] {{ color:{p['ok']}; }}
        QLabel#Kicker[state="loading"] {{ color:{p['info']}; }}
        QLabel#Kicker[state="partial"] {{ color:{p['warn']}; }}
        QLabel#Kicker[state="error"] {{ color:{p['err']}; }}
        QLabel#Title {{ font:{title_weight} {title}px "{display}"; }}
        QLabel#HeroTitle {{ font:{title_weight} {hero_title}px "{display}"; }}
        QLabel#HeroNumber {{ font:700 {hero_number}px "Consolas"; letter-spacing:-1px; }}
        QLabel#Number {{ font:700 {round((22 if compact else 28) * size)}px "Consolas"; color:{p['accent']}; }}
        QLabel#Chapter {{ font:600 {round((20 if compact else 25) * size)}px "{display}"; }}
        QLabel#CardTitle, QLabel#RaceCoachTitle, QLabel#SectionHeading {{
          font:600 {round((16 if compact else 19) * size)}px "Bahnschrift"; color:{m.ink}; }}
        QLabel#Caption, QLabel#Note, QLabel#RaceCardHint {{ color:{m.muted}; }}
        QLabel#EvidenceLedger {{ background:{m.well}; border-left:2px solid {m.rule}; padding:6px 9px; }}
        QLabel#Small {{ color:{m.muted}; font-size:{mono}px; }}
        QLabel#Clock {{ font:700 {round(14*size)}px "Consolas"; color:{p['accent']}; }}
        QLabel#Badge {{ padding:3px 7px; background:{m.well}; color:{m.muted};
          border:1px solid {m.rule}; border-radius:3px; font:{mono}px "Consolas"; }}
        QPushButton#Primary {{ padding:{pad}px 14px; border:1px solid {p['accent']}; border-radius:{radius}px;
          background:{p['accent']}; color:{p['on_accent']}; font-weight:700; }}
        QPushButton#Primary:hover {{ background:{blend(p['accent'], p['on_accent'], .13)}; }}
        QPushButton#Primary:disabled {{ background:{m.raised}; color:{m.muted}; border-color:{m.rule}; }}
        QPushButton#Quiet, QToolButton#Menu, QComboBox#Select {{
          padding:{pad}px 10px; border:1px solid {m.rule}; border-top-color:{edge}; border-radius:{radius}px;
          background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {m.raised},stop:1 {formin});
          color:{m.ink};
        }}
        QToolButton#Menu {{ padding-right:19px; }}
        QToolButton#Menu[collapsed="true"] {{ padding:6px; }}
        QToolButton#Menu[collapsed="true"]::menu-indicator {{ image:none; width:0; }}
        QPushButton#Quiet:hover, QToolButton#Menu:hover {{ border-color:{p['accent_dim']}; background:{m.raised}; }}
        QPushButton#Switch, QPushButton#RaceNavButton, QPushButton#StudioStep {{
          padding:{pad}px 8px; border:none; border-bottom:2px solid {soft_rule};
          background:transparent; color:{m.muted}; font-weight:600;
        }}
        QPushButton#StudioStep, QPushButton#Switch, QPushButton#RaceNavButton {{ border-radius:0px; }}
        QPushButton#Switch:checked, QPushButton#RaceNavButton:checked, QPushButton#StudioStep[stage="current"] {{
          background:{m.surface}; border-bottom-color:{p['accent']}; color:{p['accent']}; }}
        QPushButton#StudioStep[stage="blocked"] {{ border-bottom-color:{p['warn']}; color:{p['warn']}; }}
        QPushButton#StudioStep[stage="done"] {{ border-bottom-color:{p['ok']}; color:{m.ink}; }}
        QPushButton#Switch:hover, QPushButton#RaceNavButton:hover, QPushButton#StudioStep:hover {{ background:{m.raised}; }}
        QPushButton#RailItem {{ text-align:left; padding:{pad + 3}px 9px; color:{m.muted};
          border-radius:{radius}px; background:transparent; border:1px solid transparent; border-left:2px solid transparent; }}
        QPushButton#RailItem:hover {{ background:{m.raised}; color:{m.ink}; }}
        QPushButton#RailItem:checked {{ background:
          qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 {selected},stop:1 {m.chrome});
          border-left-color:{p['accent']}; color:{m.ink}; font-weight:700; }}
        QPushButton#Quiet:focus, QPushButton#RailItem:focus, QPushButton#Switch:focus,
        QPushButton#StudioStep:focus, QPushButton#RaceNavButton:focus,
        QToolButton#Menu:focus, QComboBox#Select:focus, QPushButton#Primary:focus {{ border-bottom:2px solid {p['accent']}; }}
        QDockWidget::title {{ background:{machined}; padding:8px; text-align:left; }}
        QMainWindow::separator, QSplitter::handle {{ background:{soft_rule}; width:4px; height:4px; }}
        QMainWindow::separator:hover, QSplitter::handle:hover {{ background:{p['accent_dim']}; }}
        QTabBar::tab {{ padding:7px 11px; background:{m.chrome}; color:{m.muted}; }}
        QTabBar::tab:selected {{ color:{m.ink}; border-bottom:2px solid {p['accent']}; }}
        QHeaderView::section {{ padding:7px 8px; background:{m.chrome}; color:{m.muted};
           border:none; border-bottom:1px solid {m.rule}; }}
        QTableView, QTableView#DataTable {{ background:{m.canvas}; alternate-background-color:{m.well};
          border:none; selection-background-color:{selected}; selection-color:{m.ink}; gridline-color:{soft_rule}; }}
        QTableView::item, QTableView#DataTable::item {{ padding:3px 8px; border-bottom:1px solid {soft_rule}; }}
        QTextBrowser, QPlainTextEdit, QListWidget {{
          background:{m.well}; color:{m.ink}; border:1px solid {m.rule}; border-radius:{radius}px;
          selection-background-color:{selected}; selection-color:{m.ink};
        }}
        QTableCornerButton::section {{ background:{m.chrome}; border:none; }}
        QGroupBox {{ border:0; border-top:1px solid {m.rule}; border-radius:0; padding-top:12px; }}
        QGroupBox::title {{ subcontrol-origin:margin; left:0; padding:0 7px; color:{m.ink}; }}
        QSlider::groove:horizontal {{ height:3px; background:{m.rule}; border-radius:1px; }}
        QSlider::sub-page:horizontal {{ background:{p['accent_dim']}; }}
        QSlider::handle:horizontal {{ background:{p['accent']}; width:11px; border-radius:3px; margin:-5px 0; }}
        QMenu, QComboBox QAbstractItemView {{ background:{m.surface}; color:{m.ink}; border:1px solid {m.rule}; }}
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

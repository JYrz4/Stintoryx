"""Relieve, the Stintoryx identity: night and day tokens and the sheet that applies them.

Appended to the shared sheet, so the native panels keep their structure and take these rules.
"""
from stintoryx.core.paths import UI_ASSETS

FAMILY = '"Encode Sans", "Bahnschrift", "Segoe UI"'

# `gain` and `loss` mean measured lap time and nothing else. Speed and height are `terrain`; pedals have their own inks.
NIGHT = {
    "bg": "#123a3f", "bg_panel": "#123a40", "bg_input": "#0a2529", "bg_hover": "#19484e", "bg_active": "#1a4a50",
    "border": "#1d5359", "text": "#f1ead9", "text_dim": "#a9bfbc", "accent": "#f7ad1e", "accent_dim": "#7ea5a3",
    "ok": "#a3d2cc", "warn": "#f7ae20", "err": "#ff8a63", "info": "#bcd3d0",
    "act": "#f7ad1e", "on_act": "#1b1405", "act_hover": "#ffc04a", "control": "#7ea5a3",
    "loss": "#ff6b3d", "loss_text": "#ff8a63", "gain": "#8fd3cf", "terrain": "#4f8283", "shade": "#0c2b2f",
    "brake": "#e3a6c9", "throttle": "#86d69a", "versus": "#62b2ff",
}
DAY = {
    "bg": "#eff4f2", "bg_panel": "#eff4f3", "bg_input": "#dfe7e4", "bg_hover": "#ffffff", "bg_active": "#fefefe",
    "border": "#c3d2ce", "text": "#0a2529", "text_dim": "#43605f", "accent": "#875400", "accent_dim": "#5f7f7d",
    "ok": "#17605d", "warn": "#885501", "err": "#b4350d", "info": "#2f5a5c",
    "act": "#f7ad1e", "on_act": "#1b1405", "act_hover": "#e59c0c", "control": "#5f7f7d",
    "loss": "#d8481c", "loss_text": "#b4350d", "gain": "#0f6b68", "terrain": "#7fb9b6", "shade": "#cfdbd7",
    "brake": "#8d3f6c", "throttle": "#2f7a3d", "versus": "#1660d0",
}


def sheet(p, compact, size):
    """`p` is the palette, `size` the reader's text scale."""
    def px(value):
        return round(value * size)

    check, chevron = ((UI_ASSETS / name).as_posix() for name in ("check.svg", "chevron_down.svg"))
    pad = 5 if compact else 8
    control = f"min-height:{px(20)}px; padding:{pad}px 14px;"
    act = f"background:{p['act']}; color:{p['on_act']}; border:1px solid {p['act']};"
    primary = ("QPushButton#Primary", "QPushButton#AccentButton", "QPushButton#RaceStrategyCalculate")
    tabs = ("QPushButton#Switch", "QPushButton#RaceNavButton", "QPushButton#StudioStep")

    def each(names, state=""):
        return ", ".join(name + state for name in names)

    return f"""
        * {{ font-family:{FAMILY}; font-size:{px(14)}px; }}
        QWidget#RootFrame, QWidget#StintoryxScrollContent, QWidget#StintoryxScrollViewport, QStackedWidget {{ background:{p['bg']}; }}
        QFrame#Rail, QFrame#Segments {{ background:transparent; border:none; }}
        QFrame#Top {{ background:{p['bg']}; border:none; border-bottom:1px solid {p['border']}; }}
        QFrame#Now {{ background:{p['bg_hover']}; border:none; }}
        QFrame#Paper, QFrame#Section, QFrame#StatusCard, QFrame#SignatureStrip, QFrame#FlightDeck {{
          background:transparent; border:none; border-top:1px solid {p['border']}; border-radius:0; }}
        QFrame#Pillar, QFrame#TelemetryWell, QWidget#StudioCoachFocus, QWidget#StudioAssociation {{
          background:{p['bg_input']}; border:none; border-radius:0; }}
        QFrame#Inset, QFrame#Reading, QFrame#Hero {{ background:transparent; border:none; }}

        QLabel#Brand {{ font:700 {px(17)}px {FAMILY}; letter-spacing:0px; }}
        QLabel#Title {{ font:600 {px(24)}px {FAMILY}; letter-spacing:0px; }}
        QLabel#NowWord {{ font:700 {px(22)}px {FAMILY}; color:{p['accent']}; }}
        QLabel#NowText {{ font:600 {px(20)}px {FAMILY}; }}
        QLabel#Hero {{ font:700 {px(88)}px {FAMILY}; }}
        QLabel#Hero[fit="m"] {{ font-size:{px(64)}px; }}
        QLabel#Hero[fit="s"] {{ font-size:{px(48)}px; }}
        QLabel#Delta {{ font:700 {px(64)}px {FAMILY}; padding-top:{px(21)}px; color:{p['loss_text']}; }}
        QLabel#Delta[even="true"] {{ color:{p['text']}; }}
        QLabel#Delta[fit="m"] {{ font-size:{px(48)}px; padding-top:{px(14)}px; }}
        QLabel#Delta[fit="s"] {{ font-size:{px(34)}px; padding-top:{px(12)}px; }}
        QLabel#HeroTitle, QLabel#StateTitle {{ font:600 {px(24)}px {FAMILY}; }}
        QLabel#HeroNumber {{ font:700 {px(48)}px {FAMILY}; color:{p['text']}; }}
        QLabel#Number, QLabel#Chapter {{ font:700 {px(28)}px {FAMILY}; }}
        QLabel#CardTitle, QLabel#RaceCoachTitle, QLabel#SectionHeading, QLabel#SectionTitle, QLabel#FutureHubSection {{
          font:600 {px(18)}px {FAMILY}; color:{p['text']}; }}
        QLabel#Clock {{ font:600 {px(18)}px {FAMILY}; }}
        #CardValue {{ font:600 {px(20)}px {FAMILY}; }}
        QLabel#Context, QLabel#Caption, QLabel#Note, QLabel#RaceCardHint {{ color:{p['text_dim']}; font-weight:400; }}
        QLabel#Small, QLabel#Kicker, QLabel#Foot, QLabel#Version {{ color:{p['text_dim']}; font-size:{px(13)}px; }}
        QLabel#Foot {{ padding:10px 0 4px 20px; }}
        QLabel#Kicker[state="ready"], QLabel#Kicker[state="loading"], QLabel#Kicker[state="partial"] {{ color:{p['text_dim']}; }}
        QLabel#Pill {{ background:{p['text']}; color:{p['bg']}; border-radius:{px(11)}px; padding:3px 11px;
          font:600 {px(13)}px {FAMILY}; }}

        QPushButton, QToolButton#Menu {{ {control} background:transparent; color:{p['text']}; font-weight:600;
          border:1px solid {p['control']}; border-radius:{px(10) + pad}px; }}
        QPushButton:hover, QToolButton#Menu:hover {{ border-color:{p['text']}; background:{p['bg_hover']}; }}
        QPushButton:pressed {{ background:{p['bg_input']}; }}
        QPushButton:disabled {{ color:{p['text_dim']}; background:transparent; border:1px dashed {p['control']}; }}
        {each(primary)} {{ {control} {act} border-radius:{px(10) + pad}px; font-weight:600; }}
        {each(primary, ':hover')} {{ background:{p['act_hover']}; border-color:{p['act_hover']}; color:{p['on_act']}; }}
        {each(primary, ':disabled')} {{ color:{p['text_dim']}; background:transparent; border:1px dashed {p['control']}; }}
        QPushButton#Quiet {{ {control} background:transparent; border:1px solid {p['control']}; border-radius:{px(10) + pad}px; }}
        QToolButton#Menu {{ border-color:transparent; font-weight:400; color:{p['text_dim']}; padding-right:28px; }}
        QToolButton#Menu::menu-indicator {{ image:url("{chevron}"); width:11px; height:11px;
          subcontrol-origin:border; subcontrol-position:center right; right:10px; }}

        QPushButton#RailItem {{ text-align:left; min-height:{px(22)}px; padding:8px 0 8px 14px; margin:0 10px; border:none; border-radius:4px;
          border-left:3px solid transparent; background:transparent; color:{p['text_dim']}; font-weight:400; }}
        QPushButton#RailItem:hover {{ background:{p['bg']}; color:{p['text']}; }}
        QPushButton#RailItem:checked {{ background:{p['bg_hover']}; color:{p['text']}; font-weight:600;
          border-left:3px solid {p['act']}; }}

        {each(tabs)} {{ min-height:{px(20)}px; padding:{pad}px 4px; margin-right:16px; border:none; border-radius:0;
          border-bottom:3px solid transparent; background:transparent; color:{p['text_dim']}; font-weight:600; }}
        {each(tabs, ':hover')} {{ background:transparent; color:{p['text']}; border-bottom-color:{p['control']}; }}
        QPushButton#Switch:checked, QPushButton#RaceNavButton:checked, QPushButton#StudioStep[stage="current"] {{
          background:transparent; color:{p['text']}; font-weight:600; border-bottom:3px solid {p['act']}; }}
        EngineerCyclePanel QPushButton#StudioStep {{ padding:{pad}px 4px; margin-right:4px; }}
        QTabBar::tab {{ padding:8px 4px; margin-right:16px; background:transparent; color:{p['text_dim']}; border:none;
          border-bottom:3px solid transparent; }}
        QTabBar::tab:selected {{ color:{p['text']}; border-bottom:3px solid {p['act']}; }}

        QComboBox, QComboBox#Select, QSpinBox, QDoubleSpinBox, QLineEdit, QDateTimeEdit {{
          min-height:{px(20)}px; padding:{pad}px 12px; background:{p['bg_input']}; color:{p['text']};
          border:1px solid {p['control']}; border-radius:4px; font-weight:400; }}
        QComboBox, QComboBox#Select {{ padding-right:30px; }}
        QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover, QLineEdit:hover {{ border-color:{p['text']}; }}
        QTextBrowser, QPlainTextEdit, QListWidget, QTreeWidget {{ background:{p['bg_input']}; border:1px solid {p['border']}; border-radius:4px; }}
        QCheckBox::indicator, QTableView::indicator {{ width:18px; height:18px; border-radius:4px; border:1px solid {p['control']}; background:{p['bg_input']}; }}
        QCheckBox::indicator:checked, QTableView::indicator:checked {{ background:{p['act']}; border-color:{p['act']}; image:url("{check}"); }}
        QSlider::groove:horizontal {{ height:4px; background:{p['border']}; border-radius:2px; }}
        QSlider::sub-page:horizontal {{ background:{p['control']}; border-radius:2px; }}
        QSlider::handle:horizontal {{ background:{p['text']}; width:12px; border-radius:6px; margin:-4px 0; }}

        QTableView, QTableView#DataTable {{ background:{p['bg']}; alternate-background-color:{p['bg']}; border:none;
          selection-background-color:{p['bg_hover']}; selection-color:{p['text']}; }}
        QTableView::item, QTableView#DataTable::item {{ padding:3px 8px; border-bottom:1px solid {p['border']}; }}
        QHeaderView::section {{ padding:7px 8px; background:{p['bg']}; color:{p['text_dim']}; border:none;
          border-bottom:1px solid {p['control']}; font-weight:400; }}
        QGroupBox {{ background:transparent; border:none; border-top:1px solid {p['border']}; }}
        QDockWidget::title {{ background:{p['bg_input']}; padding:9px 12px; }}
        QMainWindow::separator {{ background:{p['border']}; width:4px; height:4px; }}
        QSplitter::handle {{ background:transparent; }}
        QSplitter::handle:hover {{ background:{p['border']}; border-radius:2px; }}
        QMenu, QComboBox QAbstractItemView {{ background:{p['bg_hover']}; color:{p['text']}; border:1px solid {p['control']}; }}
        QTreeWidget::item {{ padding:5px 2px; }}
        QTreeWidget::item:selected {{ background:{p['border']}; color:{p['text']}; }}
        QMenu::item:selected {{ background:{p['bg_input']}; }}
        QMenu::item:disabled {{ color:{p['text_dim']}; }}
        QToolTip {{ background:{p['bg_hover']}; color:{p['text']}; border:1px solid {p['control']}; padding:4px 7px; }}
        QDialog {{ background:{p['bg']}; }}
        QScrollBar:vertical {{ background:transparent; width:10px; }}
        QScrollBar::handle:vertical {{ background:{p['control']}; border-radius:3px; margin:0 2px; min-height:28px; }}

        QPushButton:focus, QToolButton#Menu:focus, QPushButton#Quiet:focus, QPushButton#RailItem:focus, {each(primary, ':focus')},
        {each(tabs, ':focus')}, QComboBox:focus, QComboBox#Select:focus, QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus,
        QTextBrowser:focus, QPlainTextEdit:focus, QListWidget:focus, QTableView:focus {{ border:2px solid {p['text']}; }}
        QCheckBox:focus {{ border:2px solid {p['text']}; border-radius:4px; }}
    """

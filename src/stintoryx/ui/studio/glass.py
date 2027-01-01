"""Glass, the Stintoryx identity: satin graphite, dark glass and one small configurable accent.

The sheet goes after Relieve's, whose structure it keeps; surface.py paints the stage and the panes.
"""
FAMILY = '"Encode Sans", "Bahnschrift", "Segoe UI"'

# `gain` and `loss` mean measured lap time and nothing else. White is the reference, `info` (blue) what is compared
# with it. `brand` only marks the identity and where you are; it never carries data.
GLASS = {
    "bg": "#0f1215", "bg_panel": "#1a1e23", "bg_input": "#090b0d", "bg_hover": "#262b32", "bg_active": "#2c323a",
    "border": "#2b3138", "text": "#f1f3f5", "text_dim": "#a8b0ba", "accent": "#f4f1ea", "accent_dim": "#8b949e",
    "ok": "#b7e07d", "warn": "#ffb05b", "err": "#ff8580", "info": "#6fb0ff",
    "act": "#efede7", "on_act": "#121417", "act_hover": "#ffffff", "control": "#78818b",
    "loss": "#ffb05c", "loss_text": "#ffb05c", "gain": "#b7e07c", "terrain": "#68717b", "shade": "#050607",
    "brake": "#ff5f5a", "throttle": "#4fd6a0", "versus": "#6fb0ff", "brand": "#d8212b",
}
# No blue, amber or green here: those already mean something in the charts.
MARKS = {"rojo": ("Rojo", "#d8212b"), "marfil": ("Marfil", "#e8e3d8"), "cobre": ("Cobre", "#b8683e")}


def home(p, size):
    """Home's own roles, the same in every appearance."""
    def px(value):
        return round(value * size)
    veil = "rgba(255,255,255,{})" if int(p["bg"][1:3], 16) < 128 else "rgba(0,0,0,{})"
    return f"""
        QLabel#BestLap {{ font:600 {px(68)}px {FAMILY}; color:{p['text']}; }}
        QLabel#BestLap[fit="m"] {{ font-size:{px(56)}px; }}
        QLabel#BestLap[fit="s"] {{ font-size:{px(44)}px; }}
        QLabel#Headline {{ font:600 {px(28)}px {FAMILY}; }}
        QLabel#Headline[fit="m"] {{ font-size:{px(24)}px; }}
        QLabel#Headline[fit="s"] {{ font-size:{px(22)}px; }}
        QLabel#Reading {{ font:600 {px(30)}px {FAMILY}; color:{p['text']}; }}
        QLabel#Reading[even="true"] {{ color:{p['text_dim']}; }}
        QLabel#Figure {{ font:600 {px(16)}px {FAMILY}; }}
        QLabel#RowTitle {{ font:600 {px(14)}px {FAMILY}; }}
        QPushButton#Row {{ background:transparent; border:1px solid transparent; border-radius:10px; padding:0; min-height:0; }}
        QPushButton#Row:hover {{ background:{veil.format(16)}; }}
        QPushButton#Row:pressed {{ background:{veil.format(34)}; }}
        QPushButton#Row:focus {{ border:1px solid {p['info']}; }}
        QPushButton#Row[on="true"] {{ background:{veil.format(26)}; }}
        QFrame#Said {{ background:{veil.format(26)}; border:none; border-radius:14px; border-bottom-right-radius:4px; }}
        QFrame#Model {{ background:transparent; border:1px dashed {veil.format(70)}; border-radius:12px; }}
        QLabel#Kind {{ font:600 {px(13)}px {FAMILY}; }}
        QLabel#Ask {{ font:600 {px(15)}px {FAMILY}; color:{p['text']}; }}
        QPlainTextEdit#Composer {{ font-size:{px(15)}px; }}
    """


def sheet(p, compact, size):
    def px(value):
        return round(value * size)

    down = "qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {}, stop:1 {})".format
    pad = 4 if compact else 7
    # The three-stop fill is the optic of the control: light on the upper edge, clear in the middle, a glow underneath.
    lens = "qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(255,255,255,{}), stop:.5 rgba(255,255,255,{}), stop:1 rgba(255,255,255,{}))".format
    edge = "border:1px solid rgba(255,255,255,{}); border-top-color:rgba(255,255,255,{}); border-bottom-color:rgba(255,255,255,{});".format
    face = f"background:{lens(46, 24, 32)}; {edge(34, 104, 52)} color:{p['text']};"
    bright = f"background:{down('#ffffff', '#d9d6cf')}; border:1px solid #d5d2ca; border-top-color:#ffffff; color:{p['on_act']};"
    well = "background:rgba(4,6,8,158); border:1px solid rgba(255,255,255,30); border-top-color:rgba(0,0,0,150); border-bottom-color:rgba(255,255,255,48);"
    shape = f"min-height:{px(20)}px; padding:{pad}px 15px; border-radius:11px; font-weight:600;"
    off = f"background:rgba(255,255,255,8); color:{p['text_dim']}; border:1px solid rgba(255,255,255,20);"
    primary = "QPushButton#Primary{0}, QPushButton#AccentButton{0}, QPushButton#RaceStrategyCalculate{0}".format
    capsule = "QPushButton#Switch{0}, QPushButton#RaceNavButton{0}, QTabBar::tab{0}".format
    return f"""
        QWidget#StintoryxScrollContent, QWidget#StintoryxScrollViewport, QStackedWidget, QFrame#Top, QFrame#Now {{
          background:transparent; border:none; }}
        QFrame#Rail, QFrame#Segments {{ background:transparent; border:none; }}
        QFrame#RailRule, QFrame#Rule {{ background:rgba(255,255,255,22); border:none; }}
        QFrame#Pillar, QFrame#TelemetryWell, QWidget#StudioCoachFocus, QWidget#StudioAssociation {{
          background:rgba(5,7,9,120); border:1px solid rgba(255,255,255,20); border-radius:13px; }}

        QLabel#Brand {{ font:600 {px(18)}px {FAMILY}; }}
        QLabel#Title {{ font:600 {px(25)}px {FAMILY}; }}
        QLabel#StateTitle {{ font:600 {px(28)}px {FAMILY}; }}
        QLabel#StateTitle[fit="m"] {{ font-size:{px(24)}px; }}
        QLabel#StateTitle[fit="s"] {{ font-size:{px(22)}px; }}
        QLabel#NowText {{ font:600 {px(20)}px {FAMILY}; }}
        QLabel#Delta, QLabel#Delta[fit="m"], QLabel#Delta[fit="s"] {{ font:600 {px(17)}px {FAMILY}; padding:0; color:{p['loss_text']}; }}
        QLabel#CardTitle, QLabel#RaceCoachTitle, QLabel#SectionHeading, QLabel#SectionTitle, QLabel#FutureHubSection {{
          font:600 {px(17)}px {FAMILY}; }}
        QLabel#Pill {{ background:transparent; color:{p['warn']}; border:1px solid rgba(255,176,91,130); border-radius:9px;
          padding:1px 9px; font:600 {px(13)}px {FAMILY}; }}

        QPushButton, QPushButton#Quiet {{ {shape} {face} }}
        QPushButton:hover, QPushButton#Quiet:hover {{ background:{lens(70, 40, 52)}; {edge(52, 150, 80)} }}
        QPushButton:pressed, QPushButton#Quiet:pressed {{ background:{lens(8, 18, 30)}; {edge(26, 20, 70)} }}
        QPushButton:disabled, QPushButton#Quiet:disabled {{ {off} }}
        {primary('')} {{ {shape} {bright} }}
        {primary(':hover')} {{ background:#ffffff; border-color:#ffffff; color:{p['on_act']}; }}
        {primary(':pressed')} {{ background:#cfcdc7; border-color:#b5b3ad; }}
        {primary(':disabled')} {{ {off} }}
        QToolButton#Menu {{ min-height:{px(20)}px; padding:{pad}px 28px {pad}px 12px; background:transparent; border:1px solid transparent;
          border-radius:11px; color:{p['text']}; font-weight:600; }}
        QToolButton#Menu:hover, QToolButton#Menu:pressed, QToolButton#Fold:hover {{ background:rgba(255,255,255,20); border-color:transparent; }}
        QToolButton#Fold {{ background:transparent; border:1px solid transparent; border-radius:8px; padding:6px; }}

        QPushButton#RailItem {{ min-height:{px(24 if compact else 26)}px; padding:7px 0 7px 17px; margin:0 10px; border:1px solid transparent;
          border-radius:13px; background:transparent; color:#b8bfc8; font-weight:500; font-size:{px(15)}px; }}
        QPushButton#RailItem:hover {{ background:rgba(255,255,255,15); color:{p['text']}; }}
        QPushButton#RailItem:checked {{ background:transparent; color:{p['text']}; font-weight:600; border:1px solid transparent; }}
        QPushButton#RailItem[slim="true"] {{ padding-left:0; padding-right:0; text-align:center; }}
        QLabel#Foot {{ padding:10px 0 4px 28px; color:#8d96a0; }}

        {capsule('')} {{ min-height:{px(19)}px; padding:{pad - 1}px 14px; margin:0; background:transparent; border:1px solid transparent;
          border-radius:10px; color:{p['text_dim']}; font-weight:600; }}
        {capsule(':hover')} {{ background:rgba(255,255,255,14); border:1px solid transparent; color:{p['text']}; }}
        QPushButton#RaceNavButton:checked, QTabBar::tab:selected {{ background:{lens(50, 26, 34)}; {edge(34, 112, 56)} color:{p['text']}; }}
        QPushButton#Switch:checked {{ background:transparent; border:1px solid transparent; color:{p['text']}; }}
        QTabBar::tab {{ margin-right:4px; }}
        QTabWidget::pane {{ border:none; }}
        QPushButton#StudioStep {{ font-weight:600; padding:{pad}px 14px; background:transparent; border:none; border-bottom:2px solid rgba(255,255,255,30);
          border-radius:0; }}
        QPushButton#StudioStep:hover {{ background:transparent; border:none; border-bottom:2px solid {p['control']}; }}
        QPushButton#StudioStep[stage="done"] {{ border-bottom:2px solid {p['ok']}; }}
        QPushButton#StudioStep[stage="blocked"] {{ border-bottom:2px solid {p['warn']}; }}
        QPushButton#StudioStep[stage="current"] {{ border-bottom:2px solid {p['brand']}; color:{p['text']}; }}

        QComboBox, QComboBox#Select, QSpinBox, QDoubleSpinBox, QLineEdit, QDateTimeEdit {{ {well} border-radius:11px; }}
        QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover, QLineEdit:hover {{ border-color:rgba(255,255,255,84); }}
        QTextBrowser, QPlainTextEdit, QListWidget, QTreeWidget {{ {well} border-radius:12px; padding:4px; }}
        QCheckBox::indicator, QTableView::indicator {{ border-radius:5px; }}
        QTableView, QTableView#DataTable {{ background:rgba(4,6,8,130); alternate-background-color:rgba(255,255,255,7);
          border:1px solid rgba(255,255,255,18); border-radius:12px; selection-background-color:rgba(111,176,255,46); }}
        QTableView::item, QTableView#DataTable::item {{ padding:4px 10px; border:none; }}
        QHeaderView::section {{ background:transparent; padding:8px 10px; border:none; border-bottom:1px solid rgba(255,255,255,34); }}
        QTableCornerButton::section {{ background:transparent; }}
        QMenu {{ background:{down('rgba(52,59,67,250)', 'rgba(27,31,36,252)')}; {edge(40, 120, 60)} padding:7px; border-radius:14px; }}
        QComboBox QAbstractItemView {{ background:#23282e; border:1px solid #4d5660; padding:5px; outline:none; }}
        QComboBox QAbstractItemView::item {{ min-height:{px(28)}px; padding:2px 8px; border-radius:8px; }}
        QComboBox QAbstractItemView::item:selected, QComboBox QAbstractItemView::item:hover {{ background:rgba(255,255,255,30); color:{p['text']}; }}
        QMenu::item {{ padding:8px 28px 8px 28px; border-radius:8px; }}
        QTreeWidget::item {{ padding:5px 2px; }}
        QTreeWidget::item:selected {{ background:rgba(255,255,255,30); color:{p['text']}; }}
        QMenu::item:selected {{ background:rgba(255,255,255,30); }}
        QMenu::separator {{ height:1px; background:rgba(255,255,255,30); margin:6px 8px; }}
        #CardLabel {{ letter-spacing:0; color:{p['text_dim']}; font:500 {px(13)}px {FAMILY}; }}
        QStatusBar {{ background:#0a0c0e; border:none; }}
        QMainWindow::separator {{ background:rgba(255,255,255,18); }}
        QSplitter::handle {{ background:transparent; }}
        QSplitter::handle:hover {{ background:rgba(255,255,255,40); border-radius:2px; }}
        QSlider::groove:horizontal {{ height:4px; background:rgba(255,255,255,34); border-radius:2px; }}
        QSlider::sub-page:horizontal {{ background:rgba(255,255,255,120); border-radius:2px; }}
        QSlider::handle:horizontal {{ background:{down('#ffffff', '#cfd4da')}; border:1px solid #0b0d10; width:18px; margin:-6px 0; border-radius:9px; }}
        QScrollBar::handle:vertical {{ background:rgba(255,255,255,52); }}
        QScrollBar::handle:vertical:hover {{ background:rgba(255,255,255,92); }}

        QTabBar {{ qproperty-drawBase:0; }}
        QDockWidget::title {{ background:rgba(255,255,255,10); padding:9px 14px; }}
        QScrollBar:horizontal {{ background:transparent; height:8px; border:none; }}
        QScrollBar::handle:horizontal {{ background:rgba(255,255,255,52); border-radius:3px; min-width:28px; margin:1px; }}
        QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width:0; border:none; background:transparent; }}
        QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background:transparent; }}

        QPushButton:focus, QToolButton#Menu:focus, QToolButton#Fold:focus, QPushButton#Quiet:focus, QPushButton#Row:focus, QComboBox:focus,
        QComboBox#Select:focus, QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QTextBrowser:focus, QPlainTextEdit:focus,
        QListWidget:focus, QTableView:focus {{ border:1px solid {p['info']}; }}
        {primary(':focus')} {{ border:2px solid {p['info']}; }}
        QPushButton#RailItem:focus, {capsule(':focus')} {{ border:1px solid {p['info']}; }}
        QPushButton#StudioStep:focus {{ border:none; border-bottom:2px solid {p['info']}; }}
        QCheckBox:focus {{ border:1px solid {p['info']}; }}
    """

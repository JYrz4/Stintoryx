"""Stintoryx — ui/theme.py

Stylesheet QSS oscuro, limpio, tecnológico. Sin efectos GPU.

Paleta basada en azul JARVIS + grises profundos. Ajustable en un solo sitio.
"""

from __future__ import annotations


# Paleta central — cambiar aquí afecta a toda la app.
COLORS = {
    "bg":            "#0a0e1a",  # fondo principal
    "bg_panel":      "#11151f",  # paneles
    "bg_input":      "#0e1219",  # inputs
    "bg_hover":      "#1a1f2e",  # hover de nav
    "bg_active":     "#1e2a3a",  # item activo en nav
    "border":        "#1f2738",  # bordes
    "text":          "#e6edf3",  # texto principal
    "text_dim":      "#7d8590",  # texto secundario
    "accent":        "#3b82f6",  # azul JARVIS
    "accent_dim":    "#1e40af",  # azul oscuro
    "ok":            "#22c55e",  # verde
    "warn":          "#f59e0b",  # naranja
    "err":           "#ef4444",  # rojo
    "user_bubble":   "#1e2a3a",  # burbuja de usuario
    "jarvis_bubble": "#0e1219",  # burbuja de JARVIS
}


# Stylesheet QSS aplicado al QApplication.
# Mantiene todo en una sola string para fácil mantenimiento.
def build_stylesheet(colors: dict[str, str], density: str = "comfortable", theme_id: str = "default") -> str:
    spacing = "6px" if density == "compact" else "10px"
    from stintoryx.ui.appearance import THEMES, HOME_IDENTITIES, contrast_text
    action_text = contrast_text(colors['accent']) if theme_id in HOME_IDENTITIES else 'white'
    family = THEMES.get(theme_id, THEMES['default']).family
    radius = '4px' if family == 'Motorsport' else ('8px' if density == 'compact' else '12px')
    special = ''
    if family == 'Motorsport':
        special = f"""#TopBar {{ border-bottom: 2px solid {colors['accent']}; }}
            #CardValue {{ font-family: 'Consolas', monospace; font-size: 15px; }}
            #GamingToggle:checked {{ border-bottom: 3px solid {colors['text']}; }}
        """
    elif theme_id in ('cyberpunk', 'retro', 'synthwave'):
        special = f"""#TopBar {{ border-bottom: 2px solid {colors['accent']}; }}
            #Title {{ letter-spacing: 3px; }}
            #CardLabel {{ letter-spacing: 2px; }}
        """
    elif theme_id == 'oled':
        special = "#StatusCard, #TopBar { border-radius:0px; }"
    # Controlled surface and navigation finishes: the theme identity is not
    # restricted to the illustrations. Keep all size rules untouched.
    identity = ''
    if theme_id == 'stealth':
        identity = f"""QFrame#StatusCard {{ border-left:2px solid {colors['accent']}; }}
            QListWidget#NavList::item:selected {{ border-left:2px solid {colors['accent']}; }}"""
    elif theme_id == 'titanium':
        identity = f"""QFrame#StatusCard {{ border-top:2px solid {colors['accent_dim']};
             border-bottom:1px solid {colors['text_dim']}; }}
            #TopBar {{ border-bottom:2px solid {colors['text_dim']}; }}"""
    elif theme_id == 'neon_blue':
        identity = f"""QFrame#StatusCard {{ border-left:3px solid {colors['accent']}; }}
             #TopBar {{ border-bottom:2px solid {colors['accent']}; }}"""
    elif theme_id == 'purple':
        identity = f"""QFrame#StatusCard {{ border-top:2px solid {colors['accent_dim']}; }}
            QListWidget#NavList::item:selected {{ border-left:3px solid {colors['accent']}; }}"""
    elif theme_id == 'arctic':
        identity = f"""QFrame#StatusCard {{ border-left:2px solid {colors['accent']}; }}
            #TopBar {{ border-bottom:2px solid {colors['accent_dim']}; }}"""
    elif theme_id == 'carbon':
        identity = f"""QFrame#StatusCard {{ border-bottom:2px solid {colors['accent_dim']};
            border-top:1px solid {colors['text_dim']}; }}"""
    # Flagship Cyberpunk is a whole-window visual system. Dark shell surfaces
    # expose the QPainter atmosphere underneath; controls retain contrast.
    cyberpunk_skin = ''
    if theme_id == 'cyberpunk':
        cyberpunk_skin = f'''
/* CYBERPUNK MATERIAL PASS - premium virtual shell. */
QWidget#AppCentral, QStackedWidget,
QWidget#StintoryxDashboard, QWidget#StintoryxGaming, QWidget#StintoryxChat,
QWidget#StintoryxSettings, QWidget#qt_scrollarea_viewport,
QWidget#StintoryxScrollViewport, QWidget#StintoryxScrollContent {{
    background: transparent;
}}
QScrollArea {{ background: transparent; border: none; }}
QFrame#Sidebar {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                                stop:0 rgba(7, 11, 22, 244),
                                stop:0.45 rgba(8, 15, 28, 234),
                                stop:1 rgba(6, 12, 24, 226));
    border-right: 1px solid rgba(242, 221, 84, 105);
}}
QListWidget#NavList {{ background: transparent; border: none; }}
QListWidget#NavList::item {{
    margin: 4px 7px; padding: 11px 14px;
    border: 1px solid transparent;
    border-radius: 3px;
    color: #b8c3cd;
    background: transparent;
}}
QListWidget#NavList::item:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                stop:0 rgba(30, 50, 63, 150),
                                stop:1 rgba(13, 27, 39, 96));
    color: #f2fbff;
    border-left: 2px solid #34d8e8;
    border-top: 1px solid rgba(70, 186, 201, 44);
}}
QListWidget#NavList::item:selected {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                stop:0 rgba(86, 77, 28, 184),
                                stop:0.65 rgba(35, 45, 42, 128),
                                stop:1 rgba(14, 24, 34, 102));
    color: #fff7b2;
    border: 1px solid rgba(223, 204, 90, 130);
    border-left: 4px solid {colors['accent']};
    border-top: 1px solid rgba(255, 244, 170, 72);
    border-radius: 3px;
}}
QFrame#TopBar {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                stop:0 rgba(8, 14, 25, 245),
                                stop:0.5 rgba(9, 17, 29, 232),
                                stop:1 rgba(8, 14, 25, 224));
    border-bottom: 1px solid rgba(224, 204, 76, 118);
}}
QLabel#Title {{ font-weight: 800; color: {colors['accent']}; letter-spacing: 2px; }}
QLabel#SectionHeading {{ color: #f5e39d; font-size: 21px; font-weight: 760; }}
QLabel#DashboardTitle, QLabel#CardLabel {{ color: #67cfda; letter-spacing: 1.5px; }}
QLabel#DashboardCoreState {{ color: {colors['accent']}; font-size: 27px; }}
/* Command Center: true responsive composition, with connected surfaces. */
QFrame#StintoryxHomeHero {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                                stop:0 rgba(11, 23, 39, 236),
                                stop:0.6 rgba(10, 21, 33, 224),
                                stop:1 rgba(15, 31, 40, 214));
    border: 1px solid rgba(213, 196, 79, 120);
    border-left: 3px solid {colors['accent']};
    border-radius: 3px;
}}
QFrame#StintoryxCoreReadout {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                                stop:0 rgba(15, 43, 56, 232),
                                stop:1 rgba(13, 34, 43, 214));
    border: 1px solid rgba(87, 201, 219, 110);
    border-left: 2px solid #31cfe0;
    border-bottom: 1px solid rgba(125, 218, 229, 58);
    border-radius: 3px;
}}
QFrame#StintoryxHomePanel {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                stop:0 rgba(10, 22, 34, 228),
                                stop:0.55 rgba(8, 18, 29, 218),
                                stop:1 rgba(7, 16, 25, 214));
    border: 1px solid rgba(60, 129, 140, 124);
    border-top: 2px solid rgba(223, 207, 92, 135);
    border-radius: 3px;
}}
QLabel#StintoryxEyebrow {{
    color: #47d0df;
    font-size: 11px;
    font-weight: 760;
    letter-spacing: 2px;
}}
QLabel#StintoryxPanelHeading {{
    color: #f2df88;
    font-size: 12px;
    font-weight: 760;
    letter-spacing: 1.5px;
    padding: 3px 0 8px 0;
}}
QLabel#StintoryxActivityLine {{
    color: #b9ced2;
    font-size: 12px;
    padding: 8px 12px;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                stop:0 rgba(22, 39, 49, 188),
                                stop:1 rgba(14, 27, 37, 145));
    border-left: 2px solid rgba(68, 151, 163, 150);
}}
QLabel#StintoryxHomeError {{ color: #ff8b7d; font-size: 12px; padding: 7px; }}
QProgressBar#StintoryxMetricProgress {{
    border: 1px solid rgba(46, 110, 118, 84);
    border-radius: 2px;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                stop:0 rgba(23, 49, 58, 214),
                                stop:1 rgba(15, 31, 39, 164));
}}
QProgressBar#StintoryxMetricProgress::chunk {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                stop:0 rgba(80, 236, 247, 255),
                                stop:1 rgba(53, 200, 214, 255));
    border-radius: 2px;
}}
QFrame#StatusCard {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                stop:0 rgba(23, 43, 52, 232),
                                stop:0.1 rgba(29, 57, 68, 222),
                                stop:1 rgba(16, 31, 40, 228));
    border: 1px solid rgba(73, 141, 152, 136);
    border-top: 1px solid rgba(255, 242, 163, 76);
    border-left: 2px solid rgba(206, 190, 79, 150);
    border-radius: 3px;
}}
QFrame#StatusCard[role="state"] {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                stop:0 rgba(18, 44, 53, 235),
                                stop:1 rgba(16, 35, 45, 228));
    border-left: 2px solid rgba(61, 182, 196, 175);
}}
QFrame#GamingSessionCard, QFrame#GamingVisionCard,
QFrame#FutureHubHero, QFrame#FutureHubModule {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                stop:0 rgba(14, 29, 37, 228),
                                stop:1 rgba(10, 22, 31, 216));
    border: 1px solid rgba(64, 122, 131, 120);
    border-left: 2px solid rgba(174, 160, 72, 138);
    border-radius: 3px;
}}
QTextBrowser#ChatHistory {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                stop:0 rgba(8, 17, 27, 226),
                                stop:1 rgba(7, 14, 23, 214));
    border: 1px solid rgba(57, 113, 124, 138);
    border-left: 2px solid rgba(219, 205, 83, 150);
    border-radius: 3px;
    padding: 16px;
}}
QLineEdit#ChatInput {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                stop:0 rgba(10, 19, 28, 242),
                                stop:1 rgba(7, 15, 24, 236));
    border: 1px solid rgba(53, 123, 132, 150);
    border-bottom: 2px solid rgba(220, 197, 69, 180);
    border-radius: 3px;
    padding: 9px 13px;
    selection-background-color: rgba(103, 96, 42, 210);
}}
QLineEdit#ChatInput:focus {{ border: 1px solid {colors['accent']}; border-bottom: 2px solid #35d8e5; }}
QPushButton {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                stop:0 rgba(28, 48, 58, 235),
                                stop:1 rgba(17, 33, 42, 228));
    border: 1px solid rgba(76, 114, 123, 150);
    border-top: 1px solid rgba(174, 221, 227, 38);
    border-radius: 3px;
    padding: 7px 13px;
}}
QPushButton:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                stop:0 rgba(39, 71, 82, 238),
                                stop:1 rgba(27, 52, 62, 230));
    border: 1px solid rgba(104, 229, 239, 165);
}}
QPushButton#AccentButton, QPushButton#SendButton {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                stop:0 rgba(255, 235, 92, 255),
                                stop:1 rgba(235, 219, 58, 255));
    color: #161b20;
    font-weight: 760;
    border: 1px solid rgba(255, 242, 160, 190);
    border-radius: 3px;
}}
QPushButton#AccentButton:hover, QPushButton#SendButton:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                stop:0 rgba(255, 248, 173, 255),
                                stop:1 rgba(255, 232, 109, 255));
    color: #0f1620;
}}
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox {{
    border-radius: 3px; background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                                     stop:0 rgba(13, 25, 34, 236),
                                                     stop:1 rgba(10, 18, 27, 228));
    border: 1px solid rgba(67, 114, 125, 155);
    min-height: 25px;
}}
QComboBox::drop-down {{
    border-left: 1px solid rgba(89, 127, 138, 135);
    width: 30px;
    background: rgba(16, 29, 38, 88);
}}
QCheckBox::indicator {{
    border-radius: 2px;
    border: 1px solid rgba(94, 130, 144, 160);
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                stop:0 rgba(16, 28, 36, 240),
                                stop:1 rgba(10, 19, 28, 220));
}}
QCheckBox::indicator:checked {{ background-color: {colors['accent']}; border-color: {colors['accent']}; }}
QGroupBox {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                stop:0 rgba(12, 24, 33, 214),
                                stop:1 rgba(9, 18, 28, 198));
    border: 1px solid rgba(57, 88, 100, 134);
    border-top: 1px solid rgba(170, 154, 67, 146);
    border-radius: 3px;
}}
QListWidget#SettingsCategories::item:selected {{
    background-color: rgba(59, 61, 43, 194);
    border-left: 3px solid {colors['accent']};
    border-radius: 1px;
}}
QScrollBar:vertical {{ background: rgba(8, 14, 23, 155); width: 8px; border: 0; }}
QScrollBar::handle:vertical {{ background: rgba(56, 93, 102, 200); border-radius: 4px; min-height: 22px; }}
QFrame#FooterBar {{ background: rgba(8, 14, 23, 222); border-top: 1px solid rgba(54, 81, 91, 155); }}
'''
    if theme_id == 'cyberpunk':
        # Surface-only color pass. Explicit user colors take precedence over
        # the suggested gradient stops; controls keep solid readable fills.
        preset = THEMES['cyberpunk']
        night = '#0C1020' if colors['bg'] == preset.bg else colors['bg']
        violet = '#24203D' if colors['bg_panel'] == preset.panel else colors['bg_panel']
        petrol = '#173F55' if colors['bg_panel'] == preset.panel else colors['bg_panel']
        cyan = '#3AD9E6' if colors['accent'] == preset.accent else colors['accent']
        cyberpunk_skin += f"""
/* Cyberpunk gradient palette: large surfaces, not every control. */
QFrame#Sidebar, QFrame#TopBar {{
    background: qlineargradient(x1:0,y1:0,x2:1,y2:1,
        stop:0 {night}, stop:0.48 {violet}, stop:1 {petrol});
    border-color: {colors['border']};
}}
QFrame#StintoryxHomeHero, QFrame#StintoryxHomePanel, QFrame#StatusCard,
QFrame#StatusCard[role="state"], QFrame#GamingSessionCard, QFrame#GamingVisionCard,
QFrame#StintoryxCoreReadout, QGroupBox {{
    background: qlineargradient(x1:0,y1:0,x2:1,y2:1,
        stop:0 {violet}, stop:1 {petrol});
    color: {colors['text']};
    border-color: {colors['border']};
}}
QTextBrowser#ChatHistory {{
    background: qlineargradient(x1:0,y1:0,x2:1,y2:1,
        stop:0 {night}, stop:0.65 {violet}, stop:1 {petrol});
    color: {colors['text']};
}}
QListWidget#NavList::item {{ color: {colors['text']}; }}
QListWidget#NavList::item:selected, QListWidget#SettingsCategories::item:selected {{
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 {violet},stop:1 {petrol});
    color: {colors['accent']}; border-left:3px solid {colors['accent']};
}}
QListWidget#NavList::item:hover {{ background:{petrol}; color:{colors['text']}; border-left:2px solid {cyan}; }}
QLabel#SectionHeading, QLabel#Title {{ color:{colors['accent']}; }}
QLabel#DashboardTitle, QLabel#CardLabel {{ color:{cyan}; }}
QComboBox, QLineEdit, QLineEdit#ChatInput, QSpinBox, QDoubleSpinBox {{
    background:{colors['bg_input']}; color:{colors['text']};
    selection-background-color:{colors['accent']}; selection-color:{contrast_text(colors['accent'])};
}}
QPushButton#AccentButton, QPushButton#SendButton,
QPushButton#AccentButton:hover, QPushButton#SendButton:hover {{
    background:{colors['accent']}; color:{contrast_text(colors['accent'])};
}}
"""
    from stintoryx.core.paths import UI_ASSETS
    icon_dir = UI_ASSETS.as_posix()
    return f"""
* {{
    font-family: 'Segoe UI', 'Inter', 'Helvetica Neue', Arial, sans-serif;
    font-size: 13px;
    color: {colors['text']};
    outline: none;
}}

QMainWindow, QWidget#AppCentral, QStackedWidget {{
    background-color: {colors['bg']};
}}

/* Sidebar nav ----------------------------------------------------------- */
#Sidebar {{
    background-color: {colors['bg_panel']};
    border-right: 1px solid {colors['border']};
}}
QListWidget#NavList {{
    background-color: transparent;
    border: none;
    padding: 8px 4px;
    outline: none;
}}
QListWidget#NavList::item {{
    font-size: 12px;
    padding: {spacing} 16px;
    margin: 2px 4px;
    border-radius: {radius};
    color: {colors['text_dim']};
}}
QListWidget#NavList::item:hover {{
    background-color: {colors['bg_hover']};
    color: {colors['text']};
}}
QListWidget#NavList::item:selected {{
    background-color: {colors['bg_active']};
    color: {colors['text']};
    border-left: 3px solid {colors['accent']};
}}

/* Future screens: an honest, non-interactive preview of upcoming work. */
QFrame#FutureHubHero {{ background-color: {colors['bg_panel']};
    border: 1px solid {colors['border']}; border-radius: {radius}; }}
QFrame#FutureHubModule {{ background-color: {colors['bg_input']};
    border: 1px solid {colors['border']}; border-radius: {radius}; }}
QLabel#FutureHubTag {{ color: {colors['accent']}; font-weight: 700; font-size: 11px; }}
QLabel#FutureHubSection {{ color: {colors['text']}; font-weight: 650; font-size: 15px; }}
/* Top bar --------------------------------------------------------------- */
#TopBar {{
    background-color: {colors['bg_panel']};
    border-bottom: 1px solid {colors['border']};
}}
#Title {{
    font-size: 16px;
    font-weight: 600;
    letter-spacing: 1px;
    color: {colors['text']};
}}
#StatusDotOnline {{
    color: {colors['ok']};
    font-size: 14px;
}}
#StatusDotOffline {{
    color: {colors['err']};
    font-size: 14px;
}}

/* Dashboard ------------------------------------------------------------- */
#DashboardTitle {{
    font-size: 12px;
    font-weight: 600;
    color: {colors['text_dim']};
    letter-spacing: 1.5px;
    padding: 4px 0;
}}
#DashboardCoreState {{
    font-size: 28px;
    font-weight: 700;
    color: {colors['accent']};
    letter-spacing: 2px;
}}
#DashboardMessage {{
    font-size: 14px;
    color: {colors['text_dim']};
    padding: 8px 0 16px 0;
}}
QFrame#StatusCard {{
    background-color: {colors['bg_panel']};
    border: 1px solid {colors['border']};
    border-radius: {radius};
}}
QFrame#StintoryxHomeHero, QFrame#StintoryxCoreReadout, QFrame#StintoryxHomePanel {{
    background-color: {colors['bg_panel']};
    border: 1px solid {colors['border']};
    border-radius: {radius};
}}
QLabel#StintoryxEyebrow, QLabel#StintoryxPanelHeading {{
    color: {colors['accent']}; font-size: 12px; font-weight: 700;
}}
QLabel#StintoryxActivityLine {{
    color: {colors['text_dim']}; font-size: 12px;
    padding: 7px; background-color: {colors['bg_input']};
}}
QLabel#StintoryxHomeError {{ color: {colors['err']}; font-size: 12px; }}
QProgressBar#StintoryxMetricProgress {{
    background-color: {colors['bg_hover']}; border: none; border-radius: 2px;
}}
QProgressBar#StintoryxMetricProgress::chunk {{
    background-color: {colors['accent']}; border-radius: 2px;
}}
#CardLabel {{
    font-size: 11px;
    color: {colors['text_dim']};
    letter-spacing: 1.2px;
}}
#CardValue {{
    font-size: 14px;
    font-weight: 500;
    color: {colors['text']};
}}

/* Chat ------------------------------------------------------------------ */
QTextBrowser#ChatHistory {{
    background-color: {colors['bg']};
    border: 1px solid {colors['border']};
    border-radius: {radius};
    padding: 8px;
}}
QLineEdit#ChatInput {{
    background-color: {colors['bg_input']};
    border: 1px solid {colors['border']};
    border-radius: {radius};
    padding: 10px 14px;
    color: {colors['text']};
    selection-background-color: {colors['accent_dim']};
}}
QLineEdit#ChatInput:focus {{
    border: 1px solid {colors['accent']};
}}
QPushButton#SendButton {{
    background-color: {colors['accent']};
    color: {action_text};
    border: none;
    border-radius: {radius};
    padding: 8px 20px;
    font-weight: 600;
    letter-spacing: 1px;
}}
QPushButton#SendButton:hover {{
    background-color: {colors['accent_dim']};
}}
QPushButton#SendButton:pressed {{
    background-color: {colors['accent_dim']};
}}
QPushButton#SendButton:disabled {{
    background-color: {colors['bg_hover']};
    color: {colors['text_dim']};
}}

/* Toggle (gaming mode) ------------------------------------------------- */
QPushButton#GamingToggle {{
    background-color: {colors['bg_input']};
    border: 1px solid {colors['border']};
    border-radius: 12px;
    padding: 6px 14px;
    color: {colors['text_dim']};
    min-width: 80px;
}}
QPushButton#GamingToggle:checked {{
    background-color: {colors['accent']};
    color: {action_text};
    border: 1px solid {colors['accent']};
}}

/* Menus (e.g. tray, context menus) ------------------------------------- */
QMenu {{
    background: {colors['bg_panel']}; border: 1px solid {colors['border']};
    color: {colors['text']}; padding: 6px;
}}
QMenu::item {{ padding: 6px 28px 6px 16px; border-radius: 5px; }}
QMenu::item:selected {{ background: {colors['bg_active']}; }}
QMenu::separator {{ height: 1px; background: {colors['border']}; margin: 5px 10px; }}
/* Stintoryx shared controls --------------------------------------------------- */
QPushButton, QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit {{
    background-color: {colors['bg_input']}; color: {colors['text']};
    border: 1px solid {colors['border']};
    border-radius: {radius}; padding: 6px 10px; min-height: 22px;
}}
QPushButton:hover, QComboBox:hover, QSpinBox:hover, QLineEdit:hover {{
    border-color: {colors['accent']};
}}
QPushButton:disabled, QComboBox:disabled, QSpinBox:disabled, QLineEdit:disabled {{
    color: {colors['text_dim']}; background: {colors['bg_panel']};
}}
QPushButton:focus, QComboBox:focus, QSpinBox:focus, QLineEdit:focus {{ border-color: {colors['accent']}; }}
QComboBox {{ padding-right: 34px; }}
QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: top right;
    width: 30px; border: none; border-left: 1px solid {colors['border']};
    background: transparent; }}
QComboBox::down-arrow {{ image: url("{icon_dir}/chevron_down.svg"); width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{ background-color: {colors['bg_panel']};
    color: {colors['text']}; border: 1px solid {colors['accent']};
    padding: 4px; selection-background-color: {colors['bg_active']};
    selection-color: {colors['text']}; outline: 0; }}
QCheckBox {{ spacing: 9px; background: transparent; color: {colors['text']}; min-height: 25px; }}
QCheckBox::indicator {{ width: 17px; height: 17px; border: 1px solid {colors['border']};
    border-radius: 5px; background: {colors['bg_input']}; }}
QCheckBox::indicator:hover {{ border-color: {colors['accent']}; }}
QCheckBox::indicator:checked {{ background-color: {colors['accent']}; border-color: {colors['accent']};
    image: url("{icon_dir}/check.svg"); }}
QCheckBox::indicator:disabled {{ background: {colors['bg_panel']}; border-color: {colors['border']}; }}
QGroupBox {{ background: {colors['bg_panel']}; border: 1px solid {colors['border']};
    border-radius: {radius}; margin-top: 24px; padding-top: 6px; font-weight: 600; }}
/* Title sits above the border, not across it (a line through the text). */
QGroupBox::title {{ subcontrol-origin: margin; subcontrol-position: top left;
    left: 2px; top: 0px; padding: 0 0 6px 0; color: {colors['text']}; }}
QListWidget#SettingsCategories {{ background: transparent; border: 0; outline: none; }}
QListWidget#SettingsCategories::item {{ border-radius: {radius}; padding: 12px 14px;
    color: {colors['text_dim']}; margin: 2px 0; }}
QListWidget#SettingsCategories::item:selected {{ color: {colors['text']};
    background: {colors['bg_active']}; border-left: 3px solid {colors['accent']}; }}
QListWidget#SettingsCategories::item:hover {{ background: {colors['bg_hover']}; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: {colors['bg']}; width: 8px; border: 0; }}
QScrollBar::handle:vertical {{ background: {colors['border']}; border-radius: 4px; min-height: 22px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
#FooterBar {{ background: {colors['bg_panel']}; border-top: 1px solid {colors['border']}; }}
#FooterText {{ color: {colors['text_dim']}; font-size: 10px; }}
#NavSettingsButton {{ text-align:left; font-weight:600; margin:8px; }}
#SectionHeading {{ color:{colors['text']}; font-size:22px; font-weight:700; }}
#SectionDescription {{ color:{colors['text_dim']}; font-size:12px; }}
#AccentButton {{ background-color:{colors['accent']}; color:{colors['bg']}; font-weight:700; }}
#AppearancePanel {{ background:transparent; }}
QToolButton#CustomizeColors {{ background:{colors['bg_input']}; color:{colors['text_dim']};
    border:1px solid {colors['border']}; border-radius:8px; min-width:34px; min-height:34px;
    font-size:17px; }}
QToolButton#CustomizeColors:hover {{ color:{colors['text']}; border-color:{colors['accent']}; }}
QToolButton#CustomizeColors:checked {{ color:{colors['accent']}; border-color:{colors['accent']}; }}
QToolButton#ColorReset {{ background:transparent; color:{colors['text_dim']}; border:1px solid {colors['border']};
    border-radius:6px; min-width:28px; min-height:28px; font-size:15px; }}
QToolButton#ColorReset:hover {{ color:{colors['text']}; border-color:{colors['accent']}; }}
QToolButton#ColorReset:disabled {{ color:{colors['border']}; }}

/* Compatibility: previously these two gaming cards had local QSS. */
QFrame#GamingSessionCard, QFrame#GamingVisionCard {{
    background-color: {colors['bg_panel']};
    border: 1px solid {colors['border']};
    border-radius: {radius};
    padding: 16px;
}}

{special}
{identity}
{cyberpunk_skin}

/* Placeholder (Coming in next milestone) ------------------------------- */
#Placeholder {{
    color: {colors['text_dim']};
    font-size: 14px;
}}
"""

APP_STYLESHEET = build_stylesheet(COLORS)


def recolor_inline_styles(html: str, before: dict[str, str], after: dict[str, str]) -> str:
    """Retint only CSS style attributes in an already escaped chat document.

    Never alter text nodes or hrefs (including feedback links). QTextBrowser
    serializes spans as style attributes; old responses would otherwise become
    invisible when switching between dark and light themes.
    """
    import re

    def replace_style(match):
        style = match.group('value')
        for key, old in before.items():
            if key in after and old != after[key]:
                style = re.sub(r'(?i)(?<![0-9a-f])' + re.escape(old) +
                               r'(?![0-9a-f])', '@@STINTORYX_PALETTE_' + key + '@@', style)
        for key, color in after.items():
            style = style.replace('@@STINTORYX_PALETTE_' + key + '@@', color)
        return f"{match.group('prefix')}{match.group('quote')}{style}{match.group('quote')}"

    return re.sub(r'(?P<prefix>\bstyle\s*=\s*)(?P<quote>["\'])(?P<value>.*?)(?P=quote)',
                  replace_style, html, flags=re.IGNORECASE | re.DOTALL)
